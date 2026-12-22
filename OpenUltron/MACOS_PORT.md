# macOS port of OpenUltron

This folder is a copy of [OpenUltron](https://github.com/codeWithNitish01/OpenUltron)
(Apache 2.0, see `LICENSE` and `NOTICE`), taken from upstream commit
`cdee88ece2882efa520047ee186d23624feee4b8`. The aim is to make the
Windows-only features work on macOS too.

## Left out of this copy

- `desktop/src-tauri/binaries/ollama-aarch64-apple-darwin` (77 MB prebuilt
  Ollama binary). Install Ollama with `brew install ollama` instead.

## Plan

| Step | Windows code | macOS replacement | Status |
|---|---|---|---|
| 1. Mouse clicks and typing | Win32 `SendInput` via `ctypes` | Quartz `CGEvent` (pyobjc) | Written, not yet run on a Mac |
| 2. Reading buttons and fields | UI Automation (`uiautomation`) in `src/ultron/server/desktop_control.py` | Accessibility API (`AXUIElement`, pyobjc) in `desktop_control_mac.py` | Written, not yet run on a Mac |
| 3. Pilot mode | `src/ultron/server/pilot_mode.py` | Uses steps 1 and 2; Esc-twice stop and Mac prompt added | Written, not yet run on a Mac |
| 4. AI cursor and status pill | Win32 layered windows (`pilot_cursor.py`) | Click-through `NSWindow` | Not started (skipped on Mac for now; the real pointer still moves) |
| 5. Floating orb and tray icon | tkinter, pystray, Win32 in `src/ultron/ultron_desktop.py` | tkinter + menu-bar icon on the main thread | Not started |
| 6. Launcher | `Start Ultron.cmd` | `Start Ultron.command` (server + HUD in the browser) | Written, not yet run on a Mac |

## macOS permissions needed

System Settings → Privacy & Security: **Accessibility** (click and type),
**Screen Recording** (window snapshots), **Microphone** (voice).

## How it works on a Mac

`desktop_control.py` replaces itself with `desktop_control_mac.py` when it is
imported on macOS, so Pilot mode, the brain and `pc_control` use it unchanged.
A "window handle" there is the app's process id. Windows shortcuts the model
writes (ctrl+s, alt+f4, f5) are pressed as their Mac versions (cmd+s, cmd+w,
cmd+r), and risky ones (cmd+q, cmd+w, cmd+backspace, Force Quit, ...) still
wait for a yes. `tests/test_desktop_control_mac.py` checks that logic with fake
pyobjc modules, so it runs on any OS.

To check on a Mac which controls Ultron sees in the front window:

    uv run python -m ultron.server.desktop_control_mac

## Testing

Each step must be run on a real Mac; the code cannot be tested on Linux.
