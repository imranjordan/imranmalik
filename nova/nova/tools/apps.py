"""Application and window control.

Windows is the target platform; the Windows-only paths are imported lazily so the
module still loads (and the rest of the suite still tests) on other systems.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import webbrowser

from ..safety.permissions import Risk
from .registry import ToolContext, tool

IS_WINDOWS = sys.platform == "win32"

# Friendly name -> executable. Extend this as users ask for more.
KNOWN_APPS: dict[str, str] = {
    "chrome": "chrome.exe",
    "edge": "msedge.exe",
    "firefox": "firefox.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "terminal": "wt.exe",
    "cmd": "cmd.exe",
    "powershell": "powershell.exe",
    "task manager": "taskmgr.exe",
    "settings": "ms-settings:",
    "vscode": "code",
    "vs code": "code",
    "spotify": "spotify.exe",
    "discord": "discord.exe",
    "steam": "steam.exe",
}


@tool(
    description=(
        "Launch an application by name, optionally opening a file or folder with it. "
        "Understands common names like 'chrome', 'notepad', 'vscode', 'spotify'."
    ),
    risk=Risk.CAUTION,
    params={"name": "Application name or executable", "target": "Optional file, folder or URL to open with it"},
)
def launch_app(ctx: ToolContext, name: str, target: str = "") -> str:
    exe = KNOWN_APPS.get(name.strip().lower(), name)
    args: list[str] = [exe]
    if target:
        # A path must be inside the workspace; a URL passes through untouched.
        if "://" in target:
            args.append(target)
        else:
            args.append(str(ctx.guard.resolve(target)))

    if ctx.dry_run:
        return f"[dry run] would launch {' '.join(args)}"

    try:
        if IS_WINDOWS:
            subprocess.Popen(args, shell=False, close_fds=True)
        else:
            if not shutil.which(exe):
                return f"No executable named {exe!r} found on PATH."
            subprocess.Popen(args, start_new_session=True)
    except FileNotFoundError:
        return f"Could not find {exe!r}. Is it installed and on PATH?"
    except OSError as exc:
        return f"Failed to launch {exe!r}: {exc}"
    return f"Launched {name}" + (f" with {target}" if target else "")


@tool(
    description="Open a URL in the user's default browser.",
    risk=Risk.CAUTION,
    params={"url": "Full URL including https://"},
)
def open_url(ctx: ToolContext, url: str) -> str:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    if ctx.dry_run:
        return f"[dry run] would open {url}"
    webbrowser.open(url)
    return f"Opened {url}"


@tool(
    description="List the titles of currently open application windows. Windows only.",
    risk=Risk.SAFE,
)
def list_windows(ctx: ToolContext) -> str:
    if not IS_WINDOWS:
        return "Window enumeration is only available on Windows."
    try:
        import pygetwindow as gw  # type: ignore
    except ImportError:
        return "pygetwindow is not installed; run: pip install pygetwindow"
    titles = [t for t in gw.getAllTitles() if t.strip()]
    if not titles:
        return "No open windows with titles."
    return f"{len(titles)} open window(s):\n" + "\n".join(f"  {t}" for t in titles)


@tool(
    description="Bring a window to the foreground by (partial) title match. Windows only.",
    risk=Risk.CAUTION,
    params={"title": "Part of the window title to match"},
)
def focus_window(ctx: ToolContext, title: str) -> str:
    if not IS_WINDOWS:
        return "Window control is only available on Windows."
    try:
        import pygetwindow as gw  # type: ignore
    except ImportError:
        return "pygetwindow is not installed; run: pip install pygetwindow"
    matches = [w for w in gw.getAllWindows() if title.lower() in w.title.lower() and w.title.strip()]
    if not matches:
        return f"No open window matching {title!r}."
    if ctx.dry_run:
        return f"[dry run] would focus {matches[0].title!r}"
    win = matches[0]
    if win.isMinimized:
        win.restore()
    win.activate()
    return f"Focused {win.title!r}"


@tool(
    description="Close a window by (partial) title match. Windows only.",
    risk=Risk.DESTRUCTIVE,
    params={"title": "Part of the window title to match"},
)
def close_window(ctx: ToolContext, title: str) -> str:
    if not IS_WINDOWS:
        return "Window control is only available on Windows."
    try:
        import pygetwindow as gw  # type: ignore
    except ImportError:
        return "pygetwindow is not installed; run: pip install pygetwindow"
    matches = [w for w in gw.getAllWindows() if title.lower() in w.title.lower() and w.title.strip()]
    if not matches:
        return f"No open window matching {title!r}."
    if ctx.dry_run:
        return f"[dry run] would close {matches[0].title!r}"
    win = matches[0]
    closed = win.title
    win.close()
    return f"Closed {closed!r}"
