# desktop-pet

A tiny animal that walks back and forth along the bottom of your screen,
always on top of every window, announces whatever song is currently playing,
and can be switched between six critters from the right-click menu.

## Run

```sh
./run.sh
```

- **Left-click + drag**: pick the pet up and move it (it falls back to the floor on release).
  25% of the time it just ignores you instead — stays put and shows a
  speech bubble with `assets/dog_ignoring.png` (no text).
- **Double-click**: pet-specific sound (meow, quack, squeak, growl...).
- **Right-click → Switch pet**: Cat, Bunny, Duck, Penguin, Polar Bear, or Teddy Bear.
- **Right-click → Quit pet**.

## Pets

Each pet lives in `pets/<key>/`: a `sprites/` folder (`idle_*.png`,
`walk_*.png`, `fall_*.png`, `drag_*.png` — frame counts can differ per pet,
they're discovered by globbing), a `sound.wav` for double-click, and a
`CREDITS.md` for sourcing. `pets.py` is the registry — dropping in a new
`pets/<key>/` folder with those files makes it selectable automatically, no
code changes needed. The last-picked pet is remembered across restarts in
`~/.config/desktop-pet/state.json`.

`gen_sprites.py` generates an alternate procedural pixel-art cat with no
external assets, written to `pets/cat-pixel/sprites/` (add a matching
`sound.wav` to make it selectable):

```sh
uv run gen_sprites.py
```

## Now-playing bubble

`mpris_watcher.py` watches every [MPRIS2](https://specifications.freedesktop.org/mpris-spec/latest/)-compatible
media player on the session D-Bus (Spotify, VLC, mpv, browsers, MPD via
mpDris2, etc.) and pops a speech bubble above the pet whenever the track
changes, showing the bold centered title, artist, and album art (if the
player exposes `mpris:artUrl`) as a thumbnail — local `file://` art loads
directly, remote `http(s)://` art is fetched asynchronously via
`QNetworkAccessManager`. No config needed — it picks up any player that
speaks MPRIS automatically, including ones that start after the pet does.

## Walking on windows

On KDE Plasma the pet also climbs onto windows. `kwin_bridge.py` loads a small KWin script
(`kwin_windows.js`) that reports where the visible windows are, so the pet can stand on their
title bars (`surfaces.py`). It also captures thin strips of the screen through KWin's
ScreenShot2 interface and walks on the strong horizontal edges it finds there, such as toolbars,
dividers and the tops of images (`contrast.py`).

KWin only grants that capture to apps with an installed desktop file that asks for it, so
`run.sh` writes one to `~/.local/share/applications/desktop-pet.desktop` (it also puts the pet
in the app launcher). On other desktops the pet keeps to the bottom of the screen.

## Notes

- This is a KDE **Wayland** session, so `run.sh` forces `QT_QPA_PLATFORM=xcb` to run
  the pet through XWayland. Native Wayland windows can't be repositioned by the
  client, which would break roaming entirely.
- The window is sized to just the sprite (varies per pet, ~50-65px wide x
  84px tall), not fullscreen, so it never intercepts clicks outside its own
  bounds. Switching pets resizes the window and re-floors it.

## Development

Managed with [uv](https://docs.astral.sh/uv/); dependencies and the lockfile
live in `pyproject.toml` / `uv.lock`.

```sh
uv sync                    # install/update the environment
uv run ruff check .        # lint
uv run ruff format .       # format
uv run ty check .          # type-check
```

`ty` is Astral's type checker and still young; the `# ty:ignore[...]`
comments in `mpris_watcher.py` suppress known false positives from
`dbus_next`'s dynamically-generated D-Bus proxy methods, which no static
checker can see without hand-written stubs.
