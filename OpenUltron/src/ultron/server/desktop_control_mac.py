"""Ultron desktop control on macOS: real mouse clicks and key presses in any Mac app.

The macOS twin of desktop_control.py (Windows), with the same tools, safety rules
and public names, so Pilot mode and the brain use it unchanged. On a Mac,
desktop_control.py loads this module in its own place.

Where Windows reads the screen with UI Automation, this reads the macOS
Accessibility API (AXUIElement): every button's name and on-screen rectangle.
Where Windows sends input with SendInput/mouse_event, this posts Quartz CGEvents.

A "window handle" here is the app's process id (pid): the window itself is that
app's focused window, or the one whose title matched what was asked for.

Needs, in System Settings > Privacy & Security, for the app that runs Ultron
(Terminal, iTerm, or Ultron's own app):
  * Accessibility    - read controls, click and type
  * Screen Recording - only for desktop_point's picture of a window

Safety is the same as on Windows: anything that sounds destructive or outbound
(delete, send, buy, install, ...) and risky key combos (Cmd+Q, Cmd+W, Alt+F4,
Cmd+Delete, ...) are only *prepared* ({"confirm": ...}) and run after the user's
"yes". Password fields (AXSecureTextField) are never typed into.
"""

from __future__ import annotations

import functools
import math
import os
import re
import time
from typing import Any, NamedTuple

import psutil

# pyobjc: Quartz for input and the window list, ApplicationServices for the
# Accessibility API, AppKit to bring an app to the front.
import ApplicationServices as AS  # type: ignore[import-not-found]
import Quartz as Q  # type: ignore[import-not-found]
from AppKit import NSRunningApplication  # type: ignore[import-not-found]

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "desktop_elements",
            "description": "List the buttons, links, menus, fields and section headings visible in a desktop app window "
            "(any app, incl. the browser's own prompts), numbered in page order. Use before desktop_click. The numbers are only ids: "
            "'the first result/video' is the first one under the matching heading, not #1.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app": {
                        "type": "string",
                        "description": "App name, e.g. Safari, Chrome, Finder, System Settings, TextEdit; empty = the active window",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_click",
            "description": "Really click (with the mouse) an item in a desktop app window: its number "
            "from desktop_elements (id, preferred: exact) or its visible name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "name": {"type": "string"},
                    "app": {"type": "string"},
                    "double": {"type": "boolean"},
                    "right": {"type": "boolean"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_point",
            "description": "Last resort, by sight: when what you need isn't in desktop_elements (an icon "
            "without a name, a picture, something only visible) or clicks there do nothing, describe "
            "it and Ultron looks at the window and clicks it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "What it looks like and where, e.g. 'the heart icon under the video'",
                    },
                    "app": {"type": "string"},
                    "double": {"type": "boolean"},
                    "right": {"type": "boolean"},
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_type",
            "description": "Type text with the real keyboard into a field (its number from desktop_elements "
            "as id, or its name) or the focused field of a desktop app.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "id": {"type": "integer"},
                    "field": {"type": "string"},
                    "app": {"type": "string"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_keys",
            "description": "Press a real key or shortcut in a desktop app, e.g. 'f12', 'cmd+s', 'cmd+l', "
            "'enter', 'cmd+tab'. Windows spellings work too: ctrl+s is pressed as Cmd+S on a Mac.",
            "parameters": {
                "type": "object",
                "properties": {"keys": {"type": "string"}, "app": {"type": "string"}},
                "required": ["keys"],
            },
        },
    },
]
NAMES = {t["function"]["name"] for t in TOOLS}

_RISKY = re.compile(
    r"\b(delete|remove|erase|format|uninstall|install|send|post|publish|submit|buy|pay|purchase|order|"
    r"transfer|empty trash|empty bin|move to (the )?trash|move to (the )?bin|reset|sign out|log ?out|"
    r"shut ?down|restart|turn off|allow|grant|accept|agree)\b"
    r"|^close( tab| window)?$|^quit\b",
    re.I,
)
_TEXT_BOXES = {"Edit", "Document", "ComboBox"}
_RISKY_KEYS = {
    # Windows spellings (the model is often taught those)
    "alt+f4",
    "ctrl+w",
    "ctrl+shift+w",
    "shift+delete",
    "delete",
    "ctrl+shift+delete",
    "ctrl+alt+delete",
    "win+l",
    # Mac spellings
    "cmd+q",  # quit the app
    "cmd+shift+q",  # log out
    "cmd+alt+shift+q",
    "ctrl+cmd+q",  # lock the screen
    "cmd+w",
    "cmd+shift+w",
    "cmd+alt+w",
    "cmd+delete",  # Finder: move to Trash
    "cmd+backspace",
    "cmd+shift+delete",  # Finder: empty Trash
    "cmd+shift+backspace",
    "cmd+alt+shift+backspace",
    "cmd+alt+esc",  # Force Quit
    "cmd+alt+shift+esc",
    "ctrl+cmd+power",
}
# Enter in a message or post box sends it, so the "say yes before Send/Post" rule
# covers the keys too, not only clicks on a button named Send.
_SUBMIT_KEYS = {"enter", "return", "ctrl+enter", "ctrl+return", "cmd+enter", "cmd+return"}
_OUTBOUND = re.compile(
    r"\b(send|post|publish|submit|reply|tweet|comment|share|buy|pay|purchase|"
    r"place order|checkout|check out|transfer)\b",
    re.I,
)
_SEARCH_BOX = re.compile(r"search|address|find|filter|url|go to", re.I)


# Spellings press() treats as the same key, so the approval check sees them too.
_KEY_ALIASES = {
    "control": "ctrl",
    "del": "delete",
    "command": "cmd",
    "⌘": "cmd",
    "meta": "cmd",
    "super": "cmd",
    "option": "alt",
    "opt": "alt",
    "⌥": "alt",
    "esc": "esc",
    "escape": "esc",
    "return": "enter",
}
_MODIFIERS = ("ctrl", "cmd", "shift", "alt", "win")


def _parts(combo: str) -> list[str]:
    return [
        _KEY_ALIASES.get(k.strip().lower(), k.strip().lower())
        for k in combo.split("+")
        if k.strip()
    ]


def _canon(keys: list[str]) -> str:
    mods = sorted((k for k in keys if k in _MODIFIERS), key=_MODIFIERS.index)
    rest = [k for k in keys if k not in _MODIFIERS]
    return "+".join(mods + rest)


# A Windows shortcut the model knows -> what does the same on a Mac.
_WIN_TO_MAC = {
    "alt+tab": "cmd+tab",
    "alt+shift+tab": "cmd+shift+tab",
    "alt+f4": "cmd+w",
    "ctrl+alt+delete": "cmd+alt+esc",
    "win+l": "ctrl+cmd+q",
    "win+d": "f11",
    "win+e": "cmd+alt+space",
    "f5": "cmd+r",
    "ctrl+f5": "cmd+shift+r",
    "ctrl+shift+i": "cmd+alt+i",
    "ctrl+shift+j": "cmd+alt+j",
    "ctrl+y": "cmd+shift+z",
    "ctrl+h": "cmd+y",  # browser history
    "shift+delete": "cmd+delete",
    "ctrl+home": "cmd+up",
    "ctrl+end": "cmd+down",
    "home": "cmd+left",
    "end": "cmd+right",
    # Control (not Command) keeps these on a Mac too
    "ctrl+tab": "ctrl+tab",
    "ctrl+shift+tab": "ctrl+shift+tab",
}


def mac_combo(combo: str) -> str:
    """The Mac keys for *combo*: Windows' Ctrl/Win become Cmd, Alt is Option, and a
    few shortcuts that differ (Alt+F4, F5, Ctrl+Shift+I, ...) are translated.
    Combos already written with cmd are left as they are."""
    keys = _parts(combo)
    canon = _canon(keys)
    if canon in _WIN_TO_MAC:
        return _WIN_TO_MAC[canon]
    if "cmd" in keys:  # already a Mac shortcut
        return canon
    return _canon(["cmd" if k in ("ctrl", "win") else k for k in keys])


def _risky_combo(combo: str) -> bool:
    """Is this a key combo that needs the user's yes? Checked both as written and as
    the Mac keys it becomes: 'ctrl+q' is pressed as Cmd+Q (quit)."""
    return _canon(_parts(combo)) in _RISKY_KEYS or mac_combo(combo) in _RISKY_KEYS


# macOS virtual key codes (Carbon kVK_*), US layout
_KC = {
    "a": 0x00, "s": 0x01, "d": 0x02, "f": 0x03, "h": 0x04, "g": 0x05, "z": 0x06,
    "x": 0x07, "c": 0x08, "v": 0x09, "b": 0x0B, "q": 0x0C, "w": 0x0D, "e": 0x0E,
    "r": 0x0F, "y": 0x10, "t": 0x11, "1": 0x12, "2": 0x13, "3": 0x14, "4": 0x15,
    "6": 0x16, "5": 0x17, "=": 0x18, "9": 0x19, "7": 0x1A, "-": 0x1B, "8": 0x1C,
    "0": 0x1D, "]": 0x1E, "o": 0x1F, "u": 0x20, "[": 0x21, "i": 0x22, "p": 0x23,
    "l": 0x25, "j": 0x26, "'": 0x27, "k": 0x28, ";": 0x29, "\\": 0x2A, ",": 0x2B,
    "/": 0x2C, "n": 0x2D, "m": 0x2E, ".": 0x2F, "`": 0x32,
    "enter": 0x24, "tab": 0x30, "space": 0x31, "backspace": 0x33, "esc": 0x35,
    "cmd": 0x37, "shift": 0x38, "capslock": 0x39, "alt": 0x3A, "ctrl": 0x3B,
    "f1": 0x7A, "f2": 0x78, "f3": 0x63, "f4": 0x76, "f5": 0x60, "f6": 0x61,
    "f7": 0x62, "f8": 0x64, "f9": 0x65, "f10": 0x6D, "f11": 0x67, "f12": 0x6F,
    "insert": 0x72, "help": 0x72, "home": 0x73, "pageup": 0x74, "delete": 0x75,
    "end": 0x77, "pagedown": 0x79, "left": 0x7B, "right": 0x7C, "down": 0x7D,
    "up": 0x7E,
}  # fmt: skip
_FLAG = {
    "shift": Q.kCGEventFlagMaskShift,
    "ctrl": Q.kCGEventFlagMaskControl,
    "alt": Q.kCGEventFlagMaskAlternate,
    "cmd": Q.kCGEventFlagMaskCommand,
}


# -- real input --------------------------------------------------------------------


def _post(ev: Any) -> None:
    Q.CGEventPost(Q.kCGHIDEventTap, ev)


def _cursor_pos() -> tuple[float, float]:
    p = Q.CGEventGetLocation(Q.CGEventCreate(None))
    return p.x, p.y


def cursor_pos() -> tuple[int, int]:
    """Where the mouse pointer is (screen points, top-left origin)."""
    x, y = _cursor_pos()
    return int(x), int(y)


def key_down(keycode: int) -> bool:
    """Is this key held down right now? (Pilot's "Esc twice" stop switch.)"""
    return bool(
        Q.CGEventSourceKeyState(Q.kCGEventSourceStateCombinedSessionState, keycode)
    )


ESC_KEYCODE = _KC["esc"]


def focus(hwnd: int) -> bool:
    """Bring the app (pid) and its chosen window to the front."""
    pid = int(hwnd)
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app is None:
        return False
    if _focused_pid() == pid:
        _raise_window(pid)
        return True
    app.unhide()
    app.activateWithOptions_(1 << 1)  # NSApplicationActivateIgnoringOtherApps
    el = AS.AXUIElementCreateApplication(pid)
    AS.AXUIElementSetAttributeValue(el, "AXFrontmost", True)
    _raise_window(pid)
    for _ in range(6):
        time.sleep(0.05)
        if _focused_pid() == pid:
            return True
    return _focused_pid() == pid


def _raise_window(pid: int) -> None:
    win = _pick_window(pid)
    if win is None:
        return
    if _attr(win, "AXMinimized"):
        AS.AXUIElementSetAttributeValue(win, "AXMinimized", False)
    AS.AXUIElementPerformAction(win, "AXRaise")
    AS.AXUIElementSetAttributeValue(win, "AXMain", True)


def press(combo: str) -> None:
    """Press e.g. 'f12', 'cmd+shift+i' (or Windows' 'ctrl+shift+i') with real key events."""
    keys = mac_combo(combo).split("+")
    codes = []
    for k in keys:
        if k in _KC:
            codes.append(_KC[k])
        else:
            raise ValueError(f"Unknown key: {k}")
    flags = 0
    for k in keys:
        flags |= _FLAG.get(k, 0)
    mods = [k for k in keys if k in _FLAG]
    main = [k for k in keys if k not in _FLAG] or mods[-1:]
    # Modifiers go down first (as real keys), then the key with their flags set.
    held = 0
    for k in mods:
        held |= _FLAG[k]
        ev = Q.CGEventCreateKeyboardEvent(None, _KC[k], True)
        Q.CGEventSetFlags(ev, held)
        _post(ev)
    for k in main:
        for down in (True, False):
            ev = Q.CGEventCreateKeyboardEvent(None, _KC[k], down)
            Q.CGEventSetFlags(ev, flags)
            _post(ev)
            time.sleep(0.01)
    for k in reversed(mods):
        held &= ~_FLAG[k]
        ev = Q.CGEventCreateKeyboardEvent(None, _KC[k], False)
        Q.CGEventSetFlags(ev, held)
        _post(ev)


GLIDE = (
    False  # Pilot mode: the pointer flies to its target so the user sees where it acts
)


# Pilot's floating cursor (drawn by pilot_cursor): where it is and what it shows.
CURSOR: dict[str, Any] = {
    "x": 0.0,
    "y": 0.0,
    "state": "idle",
    "verb": "",
    "label": "",
    "step": 0,
    "typed": "",
    "target": None,
    "target_t": 0.0,
    "click_t": 0.0,
    "hidden": False,
    "linger": 0.0,
}


def aim(el: Any) -> None:
    """Pilot: lock the cursor's brackets onto a control before acting on it."""
    if GLIDE and el.w and el.h:
        CURSOR.update(
            target=(el.x - el.w / 2, el.y - el.h / 2, el.x + el.w / 2, el.y + el.h / 2),
            target_t=time.time(),
        )


def _move(x: float, y: float) -> None:
    _post(
        Q.CGEventCreateMouseEvent(
            None, Q.kCGEventMouseMoved, (x, y), Q.kCGMouseButtonLeft
        )
    )


def _glide(x: int, y: int) -> None:
    """Fly the pointer and Pilot's cursor to (x, y) on a short arc: 250-450 ms."""
    from ultron.cursor_render import flight

    p0 = _cursor_pos()
    ms = 250 + min(200, math.dist(p0, (x, y)) / 5)
    CURSOR["state"] = "flying"
    steps = 30
    for i in range(1, steps + 1):
        px, py = flight(p0, (x, y), i / steps)
        CURSOR.update(x=px, y=py)
        _move(px, py)
        time.sleep(ms / 1000 / steps)


def click_at(x: int, y: int, *, double: bool = False, right: bool = False) -> None:
    """Move the real mouse to screen point (x, y) and click."""
    if right:
        down, up, button = (
            Q.kCGEventRightMouseDown,
            Q.kCGEventRightMouseUp,
            Q.kCGMouseButtonRight,
        )
    else:
        down, up, button = (
            Q.kCGEventLeftMouseDown,
            Q.kCGEventLeftMouseUp,
            Q.kCGMouseButtonLeft,
        )
    if GLIDE:
        _glide(int(x), int(y))
        CURSOR.update(x=x, y=y, state="click", click_t=time.time())
    _move(x, y)
    time.sleep(0.05)
    for n in range(1, (2 if double else 1) + 1):
        for kind in (down, up):
            ev = Q.CGEventCreateMouseEvent(None, kind, (x, y), button)
            # macOS tells a double-click by the click count, not by timing alone
            Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, n)
            _post(ev)
        time.sleep(0.05)


def type_text(text: str, newline: str = "enter") -> None:
    """Type any Unicode text with real key events (no clipboard involved).
    *newline* is the key a line break becomes: shift+enter where Enter would send."""
    for ch in text:
        if GLIDE:  # Pilot's chip shows the text as it goes in
            CURSOR.update(state="typing", typed=CURSOR["typed"] + ch)
        if ch == "\n":
            press(newline)
            continue
        units = len(ch.encode("utf-16-le")) // 2  # an emoji is two UTF-16 units
        for down in (True, False):
            ev = Q.CGEventCreateKeyboardEvent(None, 0, down)
            Q.CGEventSetFlags(ev, 0)  # a held Shift must not change what's typed
            Q.CGEventKeyboardSetUnicodeString(ev, units, ch)
            _post(ev)
        time.sleep(0.005)


# -- Accessibility API -------------------------------------------------------------

_AXV = getattr(AS, "AXValueRef", None)


def _val(v: Any) -> Any:
    """An AX attribute value as plain Python: points and sizes as tuples, a missing
    attribute (an AXError value) as None."""
    if v is None or _AXV is None or not isinstance(v, _AXV):
        return v
    t = AS.AXValueGetType(v)
    if t == AS.kAXValueCGPointType:
        ok, p = AS.AXValueGetValue(v, t, None)
        return (p.x, p.y) if ok else None
    if t == AS.kAXValueCGSizeType:
        ok, s = AS.AXValueGetValue(v, t, None)
        return (s.width, s.height) if ok else None
    return None  # kAXValueAXErrorType and the rest


def _attr(el: Any, name: str) -> Any:
    err, v = AS.AXUIElementCopyAttributeValue(el, name, None)
    return _val(v) if err == 0 else None


def _attrs(el: Any, names: list[str]) -> dict[str, Any]:
    """Several attributes in one call (one round trip to the app, not one each)."""
    err, vals = AS.AXUIElementCopyMultipleAttributeValues(el, names, 0, None)
    if err != 0 or vals is None:
        return {}
    return {n: _val(v) for n, v in zip(names, vals, strict=False)}


def _pid_of(el: Any) -> int:
    err, pid = AS.AXUIElementGetPid(el, None)
    return int(pid) if err == 0 else 0


_SYSTEM = None


def _system() -> Any:
    global _SYSTEM
    if _SYSTEM is None:
        _SYSTEM = AS.AXUIElementCreateSystemWide()
        AS.AXUIElementSetMessagingTimeout(_SYSTEM, 1.0)
    return _SYSTEM


def _focused_pid() -> int:
    app = _attr(_system(), "AXFocusedApplication")
    return _pid_of(app) if app is not None else 0


def _focused_element() -> Any:
    return _attr(_system(), "AXFocusedUIElement")


def trusted(prompt: bool = False) -> bool:
    """Has macOS given this app Accessibility access? *prompt* opens the system
    dialog that sends the user to System Settings."""
    if prompt:
        return bool(
            AS.AXIsProcessTrustedWithOptions({AS.kAXTrustedCheckOptionPrompt: True})
        )
    return bool(AS.AXIsProcessTrusted())


_NO_ACCESS = (
    "macOS hasn't given me Accessibility access yet, so I can't see or click other apps. "
    "Open System Settings > Privacy & Security > Accessibility, turn on the app that runs "
    "Ultron (for example Terminal), then try again."
)


# -- windows -----------------------------------------------------------------------


class _Rect(NamedTuple):
    left: int
    top: int
    right: int
    bottom: int


class _Win:
    """A window of an app: what UI Automation's window control was on Windows."""

    def __init__(self, pid: int, element: Any, title: str, browser: bool) -> None:
        self.pid = pid
        self.NativeWindowHandle = pid  # the "hwnd" the rest of Ultron passes around
        self.Element = element
        self.Name = title or _app_name(pid)
        self.browser = browser
        a = _attrs(element, ["AXPosition", "AXSize"])
        (x, y), (w, h) = a.get("AXPosition") or (0, 0), a.get("AXSize") or (0, 0)
        self.BoundingRectangle = _Rect(int(x), int(y), int(x + w), int(y + h))

    @property
    def key(self) -> tuple[int, str]:  # one app, several windows: cache per window
        return self.pid, self.Name


@functools.lru_cache(maxsize=256)
def _app_name(pid: int) -> str:
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    name = app.localizedName() if app is not None else None
    if name:
        return str(name)
    try:
        return psutil.Process(pid).name()
    except psutil.Error:
        return ""


_BROWSERS = {
    "microsoft edge",
    "google chrome",
    "chrome",
    "chromium",
    "brave browser",
    "brave",
    "arc",
    "safari",
    "firefox",
    "opera",
    "vivaldi",
    "orion",
}
_NATIVE_WEB = {"safari", "orion"}  # WebKit shows its page to the Accessibility API itself


def _is_browser(pid: int) -> bool:
    return _app_name(pid).lower() in _BROWSERS


_WEB_ON: set[int] = set()


def _web_accessibility(pid: int) -> None:
    """Chrome, Edge, Brave, Arc and Electron apps only build their page's
    accessibility tree once asked to (a screen reader asks the same way)."""
    if pid in _WEB_ON:
        return
    _WEB_ON.add(pid)
    app = AS.AXUIElementCreateApplication(pid)
    if AS.AXUIElementSetAttributeValue(app, "AXManualAccessibility", True) != 0:
        AS.AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface", True)
    time.sleep(0.3)  # the tree is built on the app's next turn


# Which window of an app the last search picked (by title), so "_window(app)"
# reads the window that matched, not just the app's focused one.
_PICK: dict[int, str] = {}


def _ax_windows(pid: int) -> list[Any]:
    app = AS.AXUIElementCreateApplication(pid)
    AS.AXUIElementSetMessagingTimeout(app, 1.0)
    return list(_attr(app, "AXWindows") or [])


def _title(win: Any) -> str:
    return str(_attr(win, "AXTitle") or "")


def _pick_window(pid: int) -> Any:
    app = AS.AXUIElementCreateApplication(pid)
    AS.AXUIElementSetMessagingTimeout(app, 1.0)
    want = _PICK.get(pid, "")
    if want:
        for w in _attr(app, "AXWindows") or []:
            if want in _title(w).lower():
                return w
    for name in ("AXFocusedWindow", "AXMainWindow"):
        w = _attr(app, name)
        if w is not None:
            return w
    wins = _attr(app, "AXWindows") or []
    return wins[0] if wins else None


def _make_win(pid: int) -> _Win | None:
    if _is_browser(pid) and _app_name(pid).lower() not in _NATIVE_WEB:
        _web_accessibility(pid)
    el = _pick_window(pid)
    if el is None:
        return None
    return _Win(pid, el, _title(el), _is_browser(pid))


def _screen_windows() -> list[dict[str, Any]]:
    """The visible app windows, front to back (owner pid, owner name, layer 0 only).
    Quartz's list is live; NSWorkspace's app list goes stale without a run loop."""
    opts = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
    out = []
    for w in Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID) or []:
        if w.get("kCGWindowLayer", 1) != 0:
            continue  # the menu bar, the Dock, overlays
        b = w.get("kCGWindowBounds") or {}
        if b.get("Width", 0) < 40 or b.get("Height", 0) < 40:
            continue
        out.append(
            {
                "pid": int(w.get("kCGWindowOwnerPID", 0)),
                "owner": str(w.get("kCGWindowOwnerName", "") or ""),
            }
        )
    return out


def _ours(pid: int) -> bool:
    """Ultron's own window: this process (the orb, pill and cursor), or a window
    titled "Ultron" (the HUD) in front of the app."""
    if pid == os.getpid():
        return True
    app = AS.AXUIElementCreateApplication(pid)
    w = _attr(app, "AXFocusedWindow")
    return w is not None and _title(w) == "Ultron"


def _front() -> int:
    """The app in front, skipping Ultron's own: the user just typed into the HUD,
    but means the app behind it."""
    fg = _focused_pid()
    if fg and not _ours(fg):
        return fg
    for w in _screen_windows():
        if w["pid"] != fg and w["pid"] != os.getpid():
            return w["pid"]
    return fg


def _edge_or_stand_in() -> str:
    """The prompts and instant commands say "Edge"; on a Mac that is whichever
    browser the user has open (Edge first, else Chrome, Brave, Arc, Safari)."""
    running = {w["owner"].lower() for w in _screen_windows()}
    for name in ("microsoft edge", "google chrome", "brave browser", "arc", "safari"):
        if name in running:
            return name
    return "safari"


def _window(app: str) -> _Win | None:
    """Window for *app* (app name or window title match), or the active one."""
    want = (app or "").lower().strip().removesuffix(".app")
    if not want or want in {"active", "current", "this"}:
        pid = _front()
        _PICK.pop(pid, None)
        return _make_win(pid) if pid else None
    if want in {"edge", "microsoft edge", "browser", "the browser"}:
        want = _edge_or_stand_in()
    pid = _find_hwnd(want, _APPS.get(want, want))
    return _make_win(pid) if pid else None


def app_window(app: str) -> int | None:
    """The app's own window if it is already open (never a browser tab that only
    mentions it), so "open Calculator" can reuse it instead of starting another."""
    want = app.lower().strip().removesuffix(".app")
    return _find_hwnd(want, _APPS.get(want, want), min_rank=2) if want else None


def switch_to_tab(site: str) -> bool:
    """Bring forward a browser tab already showing *site* ("github.com" -> a tab named
    "... GitHub"); False if none. ponytail: matches the tab title, not its URL."""
    name = site.lower().removeprefix("www.").split(".")[0]
    if len(name) < 3:
        return False
    for pid in _windows(_BROWSERS):
        for el in _ax_windows(pid):
            win = _Win(pid, el, _title(el), True)
            for e in _snapshot(win, fresh=True):
                if e.type == "TabItem" and name in e.name.lower():
                    _PICK[pid] = win.Name.lower()
                    focus(pid)
                    click_at(e.x, e.y)
                    return True
    return False


_APPS = {
    "edge": "microsoft edge",
    "microsoft edge": "microsoft edge",
    "chrome": "google chrome",
    "google chrome": "google chrome",
    "brave": "brave browser",
    "file explorer": "finder",
    "explorer": "finder",
    "files": "finder",
    "finder": "finder",
    "settings": "system settings",
    "system preferences": "system settings",
    "control panel": "system settings",
    "vs code": "code",
    "vscode": "code",
    "visual studio code": "code",
    "calculator": "calculator",
    "notepad": "textedit",
    "terminal": "terminal",
    "command prompt": "terminal",
    "powershell": "terminal",
    "task manager": "activity monitor",
    "outlook": "microsoft outlook",
    "word": "microsoft word",
    "excel": "microsoft excel",
}


# Matches remembered per app name.
_HWNDS: dict[str, int] = {}


@functools.lru_cache(maxsize=64)
def _automated(pid: int) -> bool:
    """A browser Ultron drives itself (Playwright starts it with a debugging pipe)."""
    try:
        return "--remote-debugging-pipe" in " ".join(psutil.Process(pid).cmdline())
    except psutil.Error:
        return False


def _windows(exes: set[str]) -> list[int]:
    """The user's apps of these names with a visible window (not Ultron's own)."""
    out: list[int] = []
    for w in _screen_windows():
        pid = w["pid"]
        if (
            pid not in out
            and w["owner"].lower() in exes
            and pid != os.getpid()
            and not _automated(pid)
        ):
            out.append(pid)
    return out


def _alive(pid: int) -> bool:
    return any(w["pid"] == pid for w in _screen_windows())


def _find_hwnd(want: str, alias: str, min_rank: int = 1) -> int | None:
    """The pid of the app best matching *want*, ranked as on Windows: 4 the app and
    a window title, 3 an exact window title, 2 the app only, 1 a title mentions it."""
    cached = _HWNDS.get(want) if min_rank == 1 else None
    if cached and _alive(cached):
        return cached
    fg = _focused_pid()
    best: tuple[int, int, str] | None = None  # (rank, pid, title)
    seen: set[int] = set()
    for w in _screen_windows():
        pid = w["pid"]
        if pid in seen or pid == os.getpid() or _automated(pid):
            continue
        seen.add(pid)
        exe = w["owner"].lower()
        try:
            proc = psutil.Process(pid).name().lower()
        except psutil.Error:
            proc = ""
        exe_hit = alias in (exe, proc) or bool(alias and (alias in exe or alias in proc))
        for el in _ax_windows(pid) or [None]:
            title = _title(el).lower() if el is not None else ""
            if title == "ultron":
                continue  # Ultron's own HUD, never "the user's browser"
            rank = (
                4
                if exe_hit and title and want in title
                else 3
                if title == want
                else 2
                if exe_hit
                else 1
                if title and want in title
                else 0
            )
            if rank >= min_rank and (
                best is None or rank > best[0] or (rank == best[0] and pid == fg)
            ):
                best = (rank, pid, title)
    if best is None:
        return None
    rank, pid, title = best
    if rank in (1, 3, 4) and title:
        _PICK[pid] = title
    else:
        _PICK.pop(pid, None)
    if min_rank == 1:
        _HWNDS[want] = pid
    return pid


# AX role -> the Windows control type names the rest of Ultron uses
_ROLES = {
    "AXButton": "Button",
    "AXPopUpButton": "Button",
    "AXMenuButton": "Button",
    "AXLink": "Hyperlink",
    "AXMenuItem": "MenuItem",
    "AXMenuBarItem": "MenuItem",
    "AXCheckBox": "CheckBox",
    "AXRadioButton": "RadioButton",
    "AXRow": "ListItem",
    "AXDisclosureTriangle": "TreeItem",
    "AXTextField": "Edit",
    "AXTextArea": "Edit",
    "AXSearchField": "Edit",
    "AXSecureTextField": "Edit",
    "AXComboBox": "ComboBox",
    "AXWebArea": "Document",
    "AXHeading": "Heading",
    "AXStaticText": "Text",
}
_CLICKABLE = {
    "Button",
    "Hyperlink",
    "MenuItem",
    "TabItem",
    "ListItem",
    "CheckBox",
    "RadioButton",
    "TreeItem",
    "Edit",
    "ComboBox",
    "Document",
}


class _El(NamedTuple):
    name: str
    type: str
    x: int  # screen point to click (centre of the control)
    y: int
    password: bool
    w: int = 0  # size, for the numbered tag drawn in its corner
    h: int = 0


# A window's items, reused for 15 s.
# ponytail: positions can go stale if the window moves within those 15 s; a name
# that isn't found, or a numbered item that moved, triggers a fresh read.
_CACHE: dict[tuple[int, str], tuple[float, list[_El]]] = {}
_TTL_S = 15
_READ = [
    "AXRole",
    "AXSubrole",
    "AXTitle",
    "AXDescription",
    "AXValue",
    "AXPlaceholderValue",
    "AXRoleDescription",
    "AXPosition",
    "AXSize",
    "AXChildren",
]
_MAX_NODES = 4000  # each node is one round trip to the app: stop before it drags


def _text(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def _snapshot(win: Any, fresh: bool = False, unnamed: bool = False) -> list[_El]:
    """The window's items, page first. *unnamed* also keeps clickable controls with no
    name (icon buttons) for the marks drawn on a screenshot; that read isn't cached."""
    key, now = win.key, time.monotonic()
    hit = _CACHE.get(key)
    if hit and not fresh and not unnamed and now - hit[0] < _TTL_S:
        return hit[1]
    box = win.BoundingRectangle
    # A browser's page itself isn't a target: clicking its middle hits whatever is there.
    browser = win.browser
    # [name, type, x, y, password, w, h, heading]: a link's name often sits in the
    # text inside it, so a record is filled in by the first text found under it.
    els: list[list[Any]] = []
    web: list[list[Any]] = []  # a browser's web page: its links come before tabs and toolbars
    visited = 0
    try:  # an app quitting mid-read returns errors: keep what was read
        stack: list[tuple[Any, bool, list[Any] | None]] = [(win.Element, False, None)]
        while stack and len(els) + len(web) < 400 and visited < _MAX_NODES:
            e, in_page, owner = stack.pop()
            visited += 1
            a = _attrs(e, _READ)
            if not a:
                continue
            role, sub = a.get("AXRole") or "", a.get("AXSubrole") or ""
            kind = _ROLES.get(role, "")
            if role == "AXRadioButton" and sub == "AXTabButton":
                kind = "TabItem"
            pos, size = a.get("AXPosition"), a.get("AXSize")
            x0, y0 = pos or (0, 0)
            w, h = size or (0, 0)
            sized = pos is not None and size is not None and w > 0 and h > 0
            cx, cy = int(x0 + w / 2), int(y0 + h / 2)
            on_screen = (
                sized
                and box.left <= cx <= box.right
                and box.top <= cy <= box.bottom
            )
            # A group wholly outside the window has nothing on screen under it.
            if sized and (
                x0 > box.right or y0 > box.bottom or x0 + w < box.left or y0 + h < box.top
            ):
                continue
            in_page = in_page or (kind == "Document" and on_screen)
            local = _text(a.get("AXRoleDescription"))
            title, desc = _text(a.get("AXTitle")), _text(a.get("AXDescription"))
            if kind == "Text":
                text = _text(a.get("AXValue")) or title or desc
                if owner is not None and not owner[0] and text:
                    owner[0] = text[:200]
                continue  # text is not a target itself (only via what holds it)
            name = title or desc
            if kind == "Edit" and not name:
                name = _text(a.get("AXPlaceholderValue"))
            if not name and role == "AXGroup" and re.search(r"video|audio", local, re.I):
                # A video has no name; clicking it plays or pauses.
                name = local[:1].upper() + local[1:]
                kind = "Group"
            heading = kind == "Heading"
            into = web if in_page else els
            rec = None
            if (
                kind
                and on_screen
                and (kind in _CLICKABLE or heading or kind == "Group")
                and not (browser and kind == "Document")
            ):
                rec = [
                    name,
                    kind,
                    cx,
                    cy,
                    kind == "Edit"
                    and (role == "AXSecureTextField" or sub == "AXSecureTextField"),
                    int(w),
                    int(h),
                    heading,
                ]
                into.append(rec)
            kids = a.get("AXChildren") or []
            if kids:  # reversed onto the stack, so children come out in page order
                child_owner = rec if rec is not None and not rec[0] else owner
                if rec is not None and rec[0]:
                    child_owner = None  # named already: its text adds nothing
                stack += [(k, in_page, child_owner) for k in reversed(list(kids))]
    except Exception:  # noqa: BLE001, S110 - partial is better than nothing
        pass
    out: list[_El] = []
    for part in (web, els):
        kept: list[list[Any]] = []
        for r in part:
            if not r[0] and not (unnamed and r[1] in _CLICKABLE):
                continue
            if not r[0] or not (kept and kept[-1][0] == r[0]):
                kept.append(r)
            elif not r[7]:  # a list item or heading, then its own link: keep the link
                kept[-1] = r
        out += [_El(*r[:7]) for r in kept]
    if not unnamed:
        _CACHE[key] = (now, out)
    return out


def _texts(win: Any, limit: int = 15) -> list[str]:
    """Short text the window shows (Calculator's "42", a dialog's message): the
    controls list only has things to click, so results would be invisible."""
    if win.browser:  # a browser page: the browser tools read it
        return []
    out: list[str] = []
    stack, n = [win.Element], 0
    while stack and n < 400 and len(out) < limit:
        e = stack.pop()
        n += 1
        a = _attrs(e, ["AXRole", "AXValue", "AXTitle", "AXDescription", "AXChildren"])
        if a.get("AXRole") == "AXStaticText":
            name = (
                _text(a.get("AXValue")) or _text(a.get("AXTitle")) or _text(a.get("AXDescription"))
            )
            if len(name) <= 120 and any(ch.isalnum() for ch in name) and name not in out:
                out.append(name)
        stack += list(reversed(list(a.get("AXChildren") or [])))
    return out


def _elements(win: Any, limit: int = 120) -> list[_El]:
    return _snapshot(win, fresh=True)[:limit]


# What desktop_elements last showed the model per window: "#12" means this list.
_SHOWN: dict[Any, list[_El]] = {}


def _numbered(win: Any, n: Any) -> tuple[_El | None, str]:
    """Item #n as last shown, re-read now: refused (stale) if it moved or went away."""
    shown = _SHOWN.get(win.key) or []
    if not isinstance(n, int) or not 1 <= n <= len(shown):
        return (
            None,
            f"There is no item #{n}. Call desktop_elements to see the numbered list.",
        )
    was = shown[n - 1]
    now = next(
        (
            e
            for e in _snapshot(win, fresh=True)
            if (e.name, e.type) == (was.name, was.type)
            and abs(e.x - was.x) <= 12
            and abs(e.y - was.y) <= 12
        ),
        None,
    )
    if now is None:
        return None, (
            f"#{n} “{was.name}” is no longer there: the page changed. "
            "Call desktop_elements again and use the new numbers."
        )
    return now, ""


_POINT = (
    "Small numbered red tags mark the clickable things in this screenshot of a window. "
    'Which tag number is on: "{t}"? Reply with only the number, or NONE if it isn\'t there.'
)


def _screens() -> _Rect:
    """All displays together, in points (one desktop spans several screens)."""
    err, ids, count = Q.CGGetActiveDisplayList(16, None, None)
    rects = [Q.CGDisplayBounds(i) for i in (ids or [])[: count or 0]] or [
        Q.CGDisplayBounds(Q.CGMainDisplayID())
    ]
    return _Rect(
        int(min(r.origin.x for r in rects)),
        int(min(r.origin.y for r in rects)),
        int(max(r.origin.x + r.size.width for r in rects)),
        int(max(r.origin.y + r.size.height for r in rects)),
    )


def _locate(win: Any, target: str) -> tuple[int, int] | None:
    """Screen point of a described target, by sight: every clickable control the
    Accessibility API knows, named or not, gets a numbered tag on a screenshot of the
    window ("set of marks") and a vision model names the tag. Only this window's
    picture is sent, never logged. Needs Screen Recording permission."""
    import base64
    import io

    from PIL import ImageDraw, ImageFont, ImageGrab

    from ultron.server import vision_mode

    r, s = win.BoundingRectangle, _screens()
    box = (
        max(r.left, s.left),
        max(r.top, s.top),
        min(r.right, s.right),
        min(r.bottom, s.bottom),
    )
    marks = [
        e for e in _snapshot(win, fresh=True, unnamed=True) if e.type != "Heading"
    ][:150]
    focus(win.pid)  # the picture is of the screen: another app may cover it
    CURSOR["hidden"] = True  # Pilot's cursor must not be in the picture
    time.sleep(0.3)
    try:
        # Pillow's macOS grab takes the box in points and returns the picture at that
        # size, so the controls' point positions line up with it.
        img = ImageGrab.grab(bbox=box).convert("RGB")
    finally:
        CURSOR["hidden"] = False
    # On a Retina screen an older Pillow returns 2x pixels: scale the tags to fit.
    k_img = img.width / max(1, box[2] - box[0])
    draw, font = ImageDraw.Draw(img), ImageFont.load_default(size=round(15 * k_img))
    for n, e in enumerate(marks, 1):
        x = (e.x - e.w // 2 - box[0]) * k_img
        y = (e.y - e.h // 2 - box[1]) * k_img
        tw = draw.textlength(str(n), font=font)
        draw.rectangle((x, y, x + tw + 4, y + 16 * k_img), fill=(220, 0, 0))
        draw.text((x + 2, y), str(n), fill="white", font=font)
    k = min(1.0, 1600 / img.width)  # ponytail: 1600 px keeps the tags readable
    if k < 1:
        img = img.resize((round(img.width * k), round(img.height * k)))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    said = vision_mode.look(
        base64.b64encode(buf.getvalue()).decode(),
        target,
        prompt=_POINT.format(t=target),
        local=False,
        prefer="nano-omni",
    )
    m = re.search(r"\d+", said or "")
    if not m or not 1 <= int(m[0]) <= len(marks):
        return None
    hit = marks[int(m[0]) - 1]
    return hit.x, hit.y


def _point(win: Any, app: str, args: dict[str, Any]) -> Any:
    """Find a described target by sight and click it."""
    target = str(args.get("target", "")).strip()[:200]
    if not target:
        return "Say what to click."
    if any(e.password for e in _snapshot(win, fresh=True)):
        return "A password field is on screen, so I won't send a picture of it. Click it yourself."
    if not Q.CGPreflightScreenCaptureAccess():
        Q.CGRequestScreenCaptureAccess()
        return (
            "To find things by sight I need Screen Recording access: System Settings > "
            "Privacy & Security > Screen Recording, turn on the app that runs Ultron."
        )
    at = _locate(win, target)
    if at is None:
        return f"I looked but couldn't see “{target}” in {win.Name}."
    payload = {
        "name": target,
        "app": app,
        "at": list(at),
        "double": bool(args.get("double")),
        "right": bool(args.get("right")),
    }
    if _RISKY.search(target):
        return {
            "confirm": f"I'm about to click “{target}” in {win.Name}. That may delete, send, buy, "
            "install or change something. Say yes to click it, or cancel.",
            "action": "click",
            "args": payload,
        }
    return execute("click", payload)


def _dialogs(win: Any) -> set[str]:
    """Names of the windows and sheets open over *win* (a file picker, a prompt)."""
    try:
        out = {
            _title(w) or "dialog"
            for w in _ax_windows(win.pid)
            if _attr(w, "AXSubrole") in ("AXDialog", "AXSystemDialog", "AXFloatingWindow")
        }
        for c in _attr(win.Element, "AXChildren") or []:
            if _attr(c, "AXRole") == "AXSheet":
                out.add(_title(c) or "sheet")
        return out
    except Exception:  # noqa: BLE001 - the window is closing
        return set()


def shown_name(app: str, n: Any) -> str:
    """The name of item #n as last listed for *app* (for logs and tests)."""
    win = _window(app)
    shown = _SHOWN.get(win.key, []) if win else []
    return shown[n - 1].name if isinstance(n, int) and 1 <= n <= len(shown) else ""


def _find(win: Any, name: str) -> _El | None:
    want = name.lower().strip()
    for fresh in (False, True):
        exact = partial = None
        for el in _snapshot(win, fresh=fresh):
            label = el.name.lower().strip()
            if label == want:
                exact = el
                break
            if want in label and (partial is None or len(label) < len(partial.name)):
                partial = el  # the tightest match: a link, not the list holding it
        # A partial match only from a fresh read: a saved list from before the last
        # click still says "Unmute" when the user now wants "Mute".
        if exact or (partial and fresh):
            return exact or partial
    return None


# -- tools -------------------------------------------------------------------------


def _focused_info() -> tuple[str, str, bool, tuple[int, int, int, int] | None]:
    """The focused control: (type, name, is_password, rect)."""
    f = _focused_element()
    if f is None:
        return "", "", False, None
    a = _attrs(
        f, ["AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXPosition", "AXSize"]
    )
    role, sub = a.get("AXRole") or "", a.get("AXSubrole") or ""
    kind = _ROLES.get(role, "")
    name = _text(a.get("AXTitle")) or _text(a.get("AXDescription"))
    pw = "AXSecureTextField" in (role, sub)
    pos, size = a.get("AXPosition"), a.get("AXSize")
    rect = (
        (int(pos[0]), int(pos[1]), int(pos[0] + size[0]), int(pos[1] + size[1]))
        if pos and size
        else None
    )
    return kind, name, pw, rect


def _enter_sends(win: Any) -> str:
    """What pressing Enter here could send or submit: the reason, else "".

    Enter in a text box (not a search or address box) sends, posts or submits on a
    web page, and in an app that shows a Send/Post-style button (Messages, Mail).
    It doesn't in Calculator, a list, a search box or TextEdit."""
    kind, name, _pw, _rect = _focused_info()
    if kind not in ("Edit", "Document"):
        return ""
    if _SEARCH_BOX.search(name):
        return ""
    if win.browser:
        # The page itself has focus (its web area is named after the page title).
        if kind == "Document" and name and name in (win.Name or ""):
            return ""
        return f"the text box “{name[:40]}”" if name else "this text box"
    send = next(
        (
            e.name
            for e in _snapshot(win)
            if e.type not in _TEXT_BOXES and _OUTBOUND.search(e.name)
        ),
        "",
    )
    return f"the “{send[:40]}” button" if send else ""


def run(name: str, args: dict[str, Any], said: str) -> Any:
    if not trusted():
        trusted(prompt=True)
        return _NO_ACCESS
    app = str(args.get("app", "") or "")
    if name == "desktop_keys":
        combo = str(args.get("keys", "")).strip().lower().replace(" ", "")
        if _risky_combo(combo):
            return {
                "confirm": f"I'm about to press {mac_combo(combo)} in {app or 'the active window'}. "
                "That can close, quit or delete things. Say yes to press it, or cancel.",
                "action": "keys",
                "args": {"keys": combo, "app": app},
            }
        if _canon(_parts(combo)) in _SUBMIT_KEYS:
            win = _window(app)
            why = _enter_sends(win) if win is not None else ""
            if why:
                return {
                    "confirm": f"I'm about to press {combo} in {win.Name}. With {why} "
                    "there, that may send, post or submit what's typed. Say yes to "
                    "press it, or cancel.",
                    "action": "keys",
                    "args": {"keys": combo, "app": app},
                }
        return execute("keys", {"keys": combo, "app": app})

    win = _window(app)
    if win is None:
        return f"I can't see a window for {app}. Is it open?"

    if name == "desktop_elements":
        shown = _SHOWN[win.key] = _elements(win)
        items = [f"#{i} {e.type} {e.name[:60]}" for i, e in enumerate(shown, 1)]
        page: dict[str, Any] = {"window": win.Name, "elements": items}
        if texts := _texts(win):
            page["text"] = texts
        return {"page": page}  # untrusted, like a web page

    if name == "desktop_click":
        if args.get("id") is not None:
            ctrl, why = _numbered(win, args["id"])
            if ctrl is None:
                return why
            target = ctrl.name
        else:
            target = str(args.get("name", "")).strip()[:100]
            ctrl = _find(win, target) if target else None
        if ctrl is None:
            return (
                f"I couldn't find “{target}” in {win.Name}. Try desktop_elements to see "
                "what's there, or desktop_point to find it by sight."
            )
        payload = {
            "name": ctrl.name,
            "app": app,
            "double": bool(args.get("double")),
            "right": bool(args.get("right")),
        }
        # A text box named "Post body" only takes typing; buttons and links act.
        if ctrl.type not in _TEXT_BOXES and _RISKY.search(ctrl.name or target):
            return {
                "confirm": f"I'm about to click “{ctrl.name}” in {win.Name}. That may delete, send, buy, install "
                "or change something. Say yes to click it, or cancel.",
                "action": "click",
                "args": payload,
            }
        aim(ctrl)
        return execute("click", {**payload, "at": [ctrl.x, ctrl.y]})  # this one

    if name == "desktop_point":
        return _point(win, app, args)

    if name == "desktop_type":
        text, field = (
            str(args.get("text", ""))[:2000],
            str(args.get("field", "") or "").strip(),
        )
        if re.search(r"pass(word|code)|\bpin\b|otp|cvv|card number", field, re.I):
            return "I don't type passwords, PINs, codes or card numbers. Please type that yourself."
        ctrl = None
        if args.get("id") is not None:
            ctrl, why = _numbered(win, args["id"])
            if ctrl is None:
                return why
            field = ctrl.name
        elif field:
            ctrl = _find(win, field)
        if field:
            if ctrl is None:
                return f"I couldn't find a field called {field} in {win.Name}."
            if ctrl.password:
                return "That's a password field, so I won't type into it. Please type it yourself."
            focus(win.pid)
            aim(ctrl)
            click_at(ctrl.x, ctrl.y)
        elif not focus(win.pid):
            return f"macOS wouldn't let me bring {win.Name} to the front."
        _kind, _name, pw, rect = _focused_info()
        if pw:
            return "The focused field is a password field, so I won't type into it."
        if GLIDE and not field and rect and rect[2] > rect[0]:  # Pilot: fly to the field
            el = _El(
                "",
                "",
                (rect[0] + rect[2]) // 2,
                (rect[1] + rect[3]) // 2,
                False,
                rect[2] - rect[0],
                rect[3] - rect[1],
            )
            aim(el)
            _glide(el.x, el.y)
        # A line break must not send a half-typed message: where Enter sends,
        # break lines with Shift+Enter.
        newline = "shift+enter" if "\n" in text and _enter_sends(win) else "enter"
        type_text(text, newline=newline)
        return f"Typed into {field or win.Name}."

    return f"Unknown desktop tool {name}"


def execute(action: str, args: dict[str, Any]) -> str:
    if not trusted():
        return _NO_ACCESS
    win = _window(args.get("app", ""))
    if action == "keys":
        if win is not None and not focus(win.pid):
            return f"macOS wouldn't let me bring {win.Name} to the front."
        press(args["keys"])
        return f"Pressed {mac_combo(args['keys'])}" + (
            f" in {win.Name}." if win is not None else "."
        )
    if action == "click":
        if win is None:
            return "That window is gone."
        if args.get("at"):  # just checked: the very item asked for, not a namesake
            ctrl = _El(args["name"], "", *args["at"], False)
        else:  # after a "yes": find it again, it may have moved
            ctrl = _find(win, args["name"])
        if ctrl is None:
            return f"“{args['name']}” is no longer there."
        # Pilot mode (GLIDE) reads the screen again itself: no checking here.
        before = [] if GLIDE else [e.name for e in _snapshot(win)]
        dialogs = _dialogs(win)
        focus(win.pid)
        click_at(
            ctrl.x,
            ctrl.y,
            double=args.get("double", False),
            right=args.get("right", False),
        )
        # Say whether it worked, so the brain doesn't report "done" on a click
        # that did nothing. ponytail: a page slower than 2.5 s reads as unchanged.
        changed = False
        for _ in range(0 if GLIDE else 5):
            time.sleep(0.5)
            changed = [e.name for e in _snapshot(win, fresh=True)] != before
            if changed:
                break
        new = _dialogs(win) - dialogs
        if new:
            return (
                f"Clicked “{ctrl.name}”; a window “{sorted(new)[0]}” opened over it. If "
                "the user didn't ask for that, close it with desktop_keys esc."
            )
        if GLIDE:
            return f"Clicked “{ctrl.name}” in {win.Name}."
        return f"Clicked “{ctrl.name}” in {win.Name}" + (
            "; the page changed. If that was all the user asked, stop and say so."
            if changed
            else ", but nothing on the page changed."
        )
    return f"Unknown desktop action {action}"


if __name__ == "__main__":  # read-only self-check: what's in the active window?
    print("accessibility access:", trusted(prompt=True))
    win = _window("")
    print("active window:", win.Name if win else None)
    print([f"{e.type} {e.name}" for e in _elements(win, 25)] if win else [])
    for c in ("ctrl+s", "alt+f4", "ctrl+tab", "cmd+q", "f5"):
        print(f"{c:>10} -> {mac_combo(c):<14} risky={_risky_combo(c)}")
