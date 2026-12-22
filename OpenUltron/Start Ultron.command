#!/bin/bash
# macOS launcher: double-click in Finder. Starts the Ultron server and the HUD and
# opens it in your browser (http://localhost:5173/ultron). Close this window to quit.
# The first time, macOS asks for the Microphone; for Pilot also allow this Terminal in
# System Settings > Privacy & Security > Accessibility (and Screen Recording).
cd "$(dirname "$0")" || exit 1
if ! command -v uv >/dev/null 2>&1; then
  echo "uv is not installed. Install it with: brew install uv"
  read -r -p "Press Enter to close."
  exit 1
fi
exec uv run ultron gui
