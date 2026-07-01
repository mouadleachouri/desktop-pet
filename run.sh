#!/usr/bin/env bash
# Launches the desktop pet. Forces XWayland (QT_QPA_PLATFORM=xcb) because
# native Wayland windows can't be positioned by the client -- the pet
# would be unable to roam the screen without it.
set -euo pipefail
cd "$(dirname "$0")"
export QT_QPA_PLATFORM=xcb
exec uv run pet.py "$@"
