# desktop-pet

A tiny pixel cat that walks back and forth along the bottom of your screen,
always on top of every window, and announces whatever song is currently
playing.

## Run

```sh
./run.sh
```

- **Left-click + drag**: pick the pet up and move it (it falls back to the floor on release).
- **Double-click**: meow.
- **Right-click**: quit menu.

## Sprites

Current sprites (`sprites/*.png`) are cropped/resized frames from a CC0 asset
pack — see `sprites/CREDITS.md` for the source.

`gen_sprites.py` generates an alternate procedural pixel-art cat with no
external assets if you want to switch back:

```sh
uv run gen_sprites.py
```
Note: the procedural set uses 16x16 square frames, so `SPRITE_W`/`SPRITE_H`
and the per-state frame filenames in `pet.py` would need to be adjusted back
to match if you switch.

## Now-playing bubble

`mpris_watcher.py` watches every [MPRIS2](https://specifications.freedesktop.org/mpris-spec/latest/)-compatible
media player on the session D-Bus (Spotify, VLC, mpv, browsers, MPD via
mpDris2, etc.) and pops a speech bubble above the pet whenever the track
changes, showing the bold centered title, artist, and album art (if the
player exposes `mpris:artUrl`) as a thumbnail — local `file://` art loads
directly, remote `http(s)://` art is fetched asynchronously via
`QNetworkAccessManager`. No config needed — it picks up any player that
speaks MPRIS automatically, including ones that start after the pet does.

## Meow

Double-clicking the pet plays `sounds/meow.wav` via `QtMultimedia` — see
`sounds/CREDITS.md` for the source (CC0).

## Notes

- This is a KDE **Wayland** session, so `run.sh` forces `QT_QPA_PLATFORM=xcb` to run
  the pet through XWayland. Native Wayland windows can't be repositioned by the
  client, which would break roaming entirely.
- The window is sized to just the sprite (64x84px), not fullscreen, so it never
  intercepts clicks outside its own bounds.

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
