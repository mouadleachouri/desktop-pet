#!/usr/bin/env bash
# Launches the desktop pet. Forces XWayland (QT_QPA_PLATFORM=xcb) because
# native Wayland windows can't be positioned by the client -- the pet
# would be unable to roam the screen without it.
set -euo pipefail
cd "$(dirname "$0")"

# Desktop entry: doubles as the app-launcher entry (Name/Icon/Categories)
# and as ScreenShot2 authorization -- KWin only grants its restricted
# screenshot interface (used to find contrast edges to walk on) to processes
# whose /proc/<pid>/exe matches the Exec= of an installed desktop file
# carrying the X-KDE-DBUS-Restricted-Interfaces key. /proc/<pid>/exe is
# always the kernel-resolved real binary no matter which path launched it,
# so KWin's own comparison copes with a symlink here -- but Python's venv
# detection does NOT: it needs the .venv/bin/python3 symlink itself (not its
# resolved target) so it can find .venv/pyvenv.cfg and see the venv's
# installed packages. Resolving it (e.g. with `readlink -f`) silently
# launches the bare interpreter with no PySide6 et al. Regenerated whenever
# the venv changes so `uv sync` upgrades can't silently break it.
uv sync --quiet
PYBIN="$PWD/.venv/bin/python3"
if [[ -x "$PYBIN" ]]; then
  DESKTOP_FILE="$HOME/.local/share/applications/desktop-pet.desktop"
  CONTENT="[Desktop Entry]
Type=Application
Name=Desktop Pet
Comment=A tiny animal that roams your screen
Icon=$PWD/assets/icon.png
Exec=$PYBIN $PWD/pet.py
Path=$PWD
Terminal=false
Categories=Utility;
X-KDE-DBUS-Restricted-Interfaces=org.kde.KWin.ScreenShot2"
  if [[ "$(cat "$DESKTOP_FILE" 2>/dev/null)" != "$CONTENT" ]]; then
    mkdir -p "$(dirname "$DESKTOP_FILE")"
    printf '%s\n' "$CONTENT" > "$DESKTOP_FILE"
    command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
  fi
fi

export QT_QPA_PLATFORM=xcb
exec uv run pet.py "$@"
