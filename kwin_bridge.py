"""Bridge to KWin: live window geometry plus on-demand region screenshots.

Two capabilities share one background asyncio thread and one D-Bus
connection (same thread-plus-Qt-signal pattern as MprisWatcher):

* Window tracking -- dynamically loads kwin_windows.js into KWin's scripting
  engine at startup (and unloads it on quit). The script pushes the visible
  window list, bottom -> top in stacking order, to the D-Bus service we
  export here on every relevant change; we re-emit it as `windows_changed`.
  Fully event-driven, no polling. On non-KDE sessions loading simply fails
  and the pet just keeps its plain screen-bottom floor.

* Region capture -- org.kde.KWin.ScreenShot2.CaptureArea, which writes raw
  pixels into a pipe we pass over the bus. It is a *restricted* interface:
  KWin only honors callers whose /proc/<pid>/exe resolves to the Exec= of an
  installed desktop file carrying
  X-KDE-DBUS-Restricted-Interfaces=org.kde.KWin.ScreenShot2. run.sh installs
  that desktop file; without it `capture_ok` stays False and contrast
  surfaces silently disable themselves.
"""

import asyncio
import json
import os
import sys
import threading

from dbus_next import BusType, Message, MessageType, Variant
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, method
from PySide6.QtCore import QObject, Signal

KWIN_SCRIPT = os.path.join(os.path.dirname(__file__), "kwin_windows.js")
PLUGIN_NAME = "desktop-pet-windows"
SERVICE_NAME = "local.desktop_pet"
OBJECT_PATH = "/desktop_pet"


class _WindowSink(ServiceInterface):
    def __init__(self, bridge):
        super().__init__(SERVICE_NAME)
        self._bridge = bridge

    @method()
    def UpdateWindows(self, payload: "s"):  # noqa: F821  # ty:ignore[unresolved-reference] -- dbus_next reads the D-Bus signature from the annotation
        try:
            wins = json.loads(payload)
        except ValueError:
            return
        self._bridge.windows_changed.emit(wins)


class KWinBridge(QObject):
    windows_changed = Signal(object)  # list of {id, x, y, w, h}, bottom -> top
    capture_ready = Signal(int, object)  # token, {width,height,stride,format,data} or None

    def __init__(self):
        super().__init__()
        self.windows_ok = False
        self.capture_ok = False
        self._loop = None
        self._bus = None
        self._thread = threading.Thread(target=self._thread_main, daemon=True)

    def start(self):
        self._thread.start()

    def request_capture(self, token, x, y, w, h):
        """Thread-safe; the result arrives later via capture_ready(token, ...)."""
        loop = self._loop
        if loop is None or not self.capture_ok:
            self.capture_ready.emit(token, None)
            return
        asyncio.run_coroutine_threadsafe(self._capture_and_emit(token, x, y, w, h), loop)

    def stop(self):
        """Unload the KWin script; call once at app exit."""
        loop = self._loop
        if loop is not None and self.windows_ok:
            future = asyncio.run_coroutine_threadsafe(self._unload_script(), loop)
            try:
                future.result(timeout=1)
            except Exception:
                pass

    def _thread_main(self):
        try:
            asyncio.run(self._run())
        except Exception:
            pass  # background bridge; never take the app down with it

    async def _run(self):
        self._bus = await MessageBus(bus_type=BusType.SESSION, negotiate_unix_fd=True).connect()
        self._bus.export(OBJECT_PATH, _WindowSink(self))
        await self._bus.request_name(SERVICE_NAME)
        self._loop = asyncio.get_running_loop()

        try:
            await self._load_script()
            self.windows_ok = True
        except Exception as exc:
            print(f"desktop-pet: KWin window tracking unavailable ({exc})", file=sys.stderr)

        self.capture_ok = await self._capture(0, 0, 1, 1) is not None
        if not self.capture_ok:
            print(
                "desktop-pet: screenshot access denied; contrast surfaces disabled (see README)",
                file=sys.stderr,
            )

        await asyncio.Event().wait()  # keep serving pushes/captures forever

    async def _scripting_call(self, member, signature="", body=None):
        assert self._bus is not None
        reply = await self._bus.call(
            Message(
                destination="org.kde.KWin",
                path="/Scripting",
                interface="org.kde.kwin.Scripting",
                member=member,
                signature=signature,
                body=body or [],
            )
        )
        assert reply is not None  # only no-reply-expected calls return None
        if reply.message_type == MessageType.ERROR:
            raise RuntimeError(reply.body[0] if reply.body else reply.error_name)
        return reply.body[0] if reply.body else None

    async def _load_script(self):
        # a stale copy survives if a previous pet crashed without unloading
        await self._scripting_call("unloadScript", "s", [PLUGIN_NAME])
        script_id = await self._scripting_call("loadScript", "ss", [KWIN_SCRIPT, PLUGIN_NAME])
        if not isinstance(script_id, int) or script_id < 0:
            raise RuntimeError(f"loadScript returned {script_id!r}")
        await self._scripting_call("start")

    async def _unload_script(self):
        try:
            await self._scripting_call("unloadScript", "s", [PLUGIN_NAME])
        except Exception:
            pass

    async def _capture_and_emit(self, token, x, y, w, h):
        try:
            result = await self._capture(x, y, w, h)
        except Exception:
            result = None
        self.capture_ready.emit(token, result)

    async def _capture(self, x, y, w, h):
        if w <= 0 or h <= 0:
            return None
        assert self._bus is not None
        read_fd, write_fd = os.pipe()
        try:
            reply = await self._bus.call(
                Message(
                    destination="org.kde.KWin",
                    path="/org/kde/KWin/ScreenShot2",
                    interface="org.kde.KWin.ScreenShot2",
                    member="CaptureArea",
                    signature="iiuua{sv}h",
                    body=[int(x), int(y), int(w), int(h), {"native-resolution": Variant("b", False)}, 0],
                    unix_fds=[write_fd],
                )
            )
        except Exception:
            os.close(write_fd)
            os.close(read_fd)
            raise
        os.close(write_fd)  # our copy; KWin holds the one sent over the bus
        assert reply is not None
        if reply.message_type == MessageType.ERROR:
            os.close(read_fd)
            return None
        meta = {key: variant.value for key, variant in reply.body[0].items()}
        total = meta["height"] * meta["stride"]
        data = await asyncio.get_running_loop().run_in_executor(None, self._read_all, read_fd, total)
        if data is None or len(data) < total:
            return None
        meta["data"] = data
        return meta

    @staticmethod
    def _read_all(fd, total):
        chunks, got = [], 0
        try:
            with os.fdopen(fd, "rb") as f:
                while got < total:
                    chunk = f.read(total - got)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    got += len(chunk)
        except OSError:
            return None
        return b"".join(chunks)
