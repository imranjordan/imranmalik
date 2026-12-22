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
| 1. Mouse clicks and typing | Win32 `SendInput` via `ctypes` | Quartz `CGEvent` (pyobjc) | Not started |
| 2. Reading buttons and fields | UI Automation (`uiautomation`) in `src/ultron/server/desktop_control.py` | Accessibility API (`AXUIElement`, pyobjc) | Not started |
| 3. Pilot mode | `src/ultron/server/pilot_mode.py` | Uses steps 1 and 2 | Not started |
| 4. AI cursor, status pill, "Esc twice" stop | Win32 windows and hooks | Click-through `NSWindow`, `NSEvent` global monitor | Not started |
| 5. Floating orb and tray icon | tkinter, pystray, Win32 in `src/ultron/ultron_desktop.py` | tkinter + menu-bar icon on the main thread | Not started |
| 6. Launcher | `Start Ultron.cmd` | `Start Ultron.command` | Not started |

## macOS permissions needed

System Settings → Privacy & Security: **Accessibility** (click and type),
**Screen Recording** (window snapshots), **Microphone** (voice).

## Testing

Each step must be run on a real Mac; the code cannot be tested on Linux.
