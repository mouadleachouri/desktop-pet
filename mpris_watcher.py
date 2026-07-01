"""Watches MPRIS-compatible media players over D-Bus and reports track changes.

MPRIS2 (https://specifications.freedesktop.org/mpris-spec/latest/) is the
standard Linux desktop convention for exposing "now playing" info -- Spotify,
VLC, mpv, browsers, and MPD (via the mpDris2 bridge) all implement it as
org.mpris.MediaPlayer2.<name> services on the session bus. We watch every
such service for PropertiesChanged signals carrying new track Metadata, and
also watch for new players appearing after we've started.

Runs its own asyncio loop in a background thread (dbus_next is asyncio-based)
and reports back to Qt via a signal, which is safe to emit cross-thread since
this QObject is constructed on -- and so lives on -- the Qt main thread.

The `# ty:ignore[unresolved-attribute]` comments below are on ProxyInterface
calls (call_list_names, on_properties_changed, etc.) -- dbus_next generates
these methods dynamically at runtime from live D-Bus introspection, so no
static type checker can see them without hand-written stubs.
"""

import asyncio
import threading

from dbus_next import BusType
from dbus_next.aio import MessageBus
from dbus_next.errors import DBusError
from PySide6.QtCore import QObject, Signal

MPRIS_PREFIX = "org.mpris.MediaPlayer2."
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
PROPS_IFACE = "org.freedesktop.DBus.Properties"


def parse_metadata(metadata: dict) -> tuple[str, str, str] | None:
    """raw {str: Variant} MPRIS Metadata map -> (title, artist, art_url); artist/art_url may be ''."""
    title_v = metadata.get("xesam:title")
    title = title_v.value if title_v else None
    if not title:
        return None
    artist_v = metadata.get("xesam:artist")
    artists = artist_v.value if artist_v else None
    artist = ", ".join(artists) if artists else ""
    art_url_v = metadata.get("mpris:artUrl")
    art_url = art_url_v.value if art_url_v else ""
    return title, artist, art_url


class MprisWatcher(QObject):
    track_changed = Signal(str, str, str)  # title, artist, art_url (each may be '')

    def __init__(self):
        super().__init__()
        self._last_key = None
        self._thread = threading.Thread(target=self._thread_main, daemon=True)

    def start(self):
        self._thread.start()

    def _thread_main(self):
        try:
            asyncio.run(self._run())
        except Exception:
            pass  # background watcher; never take the app down with it

    async def _run(self):
        bus = await MessageBus(bus_type=BusType.SESSION).connect()
        dbus_intro = await bus.introspect("org.freedesktop.DBus", "/org/freedesktop/DBus")
        dbus_obj = bus.get_proxy_object("org.freedesktop.DBus", "/org/freedesktop/DBus", dbus_intro)
        dbus_iface = dbus_obj.get_interface("org.freedesktop.DBus")

        names = set(await dbus_iface.call_list_names())  # ty:ignore[unresolved-attribute]

        # nudge any dbus-activatable MPRIS bridges (e.g. mpDris2 for MPD) awake
        try:
            activatable = await dbus_iface.call_list_activatable_names()  # ty:ignore[unresolved-attribute]
        except DBusError:
            activatable = []
        for name in activatable:
            if name.startswith(MPRIS_PREFIX) and name not in names:
                try:
                    await dbus_iface.call_start_service_by_name(name, 0)  # ty:ignore[unresolved-attribute]
                    names.add(name)
                except DBusError:
                    pass

        watched = set()

        async def watch_player(bus_name):
            if bus_name in watched:
                return
            watched.add(bus_name)
            try:
                intro = await bus.introspect(bus_name, "/org/mpris/MediaPlayer2")
                obj = bus.get_proxy_object(bus_name, "/org/mpris/MediaPlayer2", intro)
                props = obj.get_interface(PROPS_IFACE)
            except (DBusError, Exception):
                watched.discard(bus_name)
                return

            def on_props_changed(interface_name, changed, _invalidated):
                if interface_name != PLAYER_IFACE:
                    return
                metadata_v = changed.get("Metadata")
                if metadata_v is None:
                    return
                self._announce(metadata_v.value)

            props.on_properties_changed(on_props_changed)  # ty:ignore[unresolved-attribute]

            try:
                player = obj.get_interface(PLAYER_IFACE)
                status = await player.get_playback_status()  # ty:ignore[unresolved-attribute]
                if status == "Playing":
                    self._announce(await player.get_metadata())  # ty:ignore[unresolved-attribute]
            except (DBusError, Exception):
                pass

        for name in names:
            if name.startswith(MPRIS_PREFIX):
                await watch_player(name)

        def on_name_owner_changed(name, _old_owner, new_owner):
            if name.startswith(MPRIS_PREFIX) and new_owner:
                asyncio.ensure_future(watch_player(name))

        dbus_iface.on_name_owner_changed(on_name_owner_changed)  # ty:ignore[unresolved-attribute]

        await asyncio.Event().wait()  # keep the loop alive forever

    def _announce(self, metadata):
        parsed = parse_metadata(metadata)
        if not parsed:
            return
        title, artist, art_url = parsed
        key = (title, artist)
        if key == self._last_key:
            return
        self._last_key = key
        self.track_changed.emit(title, artist, art_url)
