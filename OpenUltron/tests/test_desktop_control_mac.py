"""macOS desktop control: key translation, risky combos and reading a window.

Runs on any OS: pyobjc (ApplicationServices, Quartz, AppKit) is replaced by fakes,
and the Accessibility tree by a dict, so the logic is checked without a Mac.
What only a real Mac can show (focus, real clicks, Chrome's tree) is not covered.
"""

import importlib.util
import sys
import types
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "ultron"
    / "server"
    / "desktop_control_mac.py"
)


@pytest.fixture
def mac(monkeypatch: pytest.MonkeyPatch) -> Any:
    """desktop_control_mac loaded privately, with fake pyobjc modules."""
    quartz = MagicMock()
    quartz.kCGEventFlagMaskShift = 1 << 17
    quartz.kCGEventFlagMaskControl = 1 << 18
    quartz.kCGEventFlagMaskAlternate = 1 << 19
    quartz.kCGEventFlagMaskCommand = 1 << 20
    appkit = types.ModuleType("AppKit")
    appkit.NSRunningApplication = MagicMock()
    services = MagicMock()
    services.AXValueRef = type("AXValueRef", (), {})
    for name, mod in (
        ("Quartz", quartz),
        ("AppKit", appkit),
        ("ApplicationServices", services),
    ):
        monkeypatch.setitem(sys.modules, name, mod)
    spec = importlib.util.spec_from_file_location("_desktop_control_mac", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("combo", "want"),
    [
        ("ctrl+s", "cmd+s"),
        ("ctrl+shift+t", "cmd+shift+t"),
        ("control+c", "cmd+c"),
        ("alt+tab", "cmd+tab"),
        ("alt+f4", "cmd+w"),
        ("ctrl+tab", "ctrl+tab"),  # Control, not Command, switches browser tabs
        ("ctrl+shift+i", "cmd+alt+i"),
        ("f5", "cmd+r"),
        ("cmd+l", "cmd+l"),
        ("command+option+i", "cmd+alt+i"),
        ("enter", "enter"),
        ("return", "enter"),
        ("pagedown", "pagedown"),
    ],
)
def test_windows_shortcuts_become_mac_ones(mac: Any, combo: str, want: str) -> None:
    assert mac.mac_combo(combo) == want


@pytest.mark.parametrize(
    "combo",
    [
        "cmd+q",
        "command+q",
        "ctrl+q",  # pressed as Cmd+Q
        "q+cmd",
        "cmd+w",
        "alt+f4",
        "cmd+backspace",  # Finder: move to Trash
        "ctrl+backspace",
        "cmd+shift+backspace",  # Finder: empty Trash
        "cmd+option+esc",  # Force Quit
        "ctrl+alt+delete",
        "ctrl+cmd+q",  # lock screen
        "win+l",
    ],
)
def test_risky_combos_need_a_yes(mac: Any, combo: str) -> None:
    assert mac._risky_combo(combo)


@pytest.mark.parametrize("combo", ["cmd+s", "ctrl+t", "enter", "cmd+tab", "pagedown"])
def test_everyday_combos_run_at_once(mac: Any, combo: str) -> None:
    assert not mac._risky_combo(combo)


def test_every_translated_key_can_be_pressed(mac: Any) -> None:
    for combo in list(mac._WIN_TO_MAC.values()) + ["f12", "ctrl+shift+i", "a", "9"]:
        for k in mac.mac_combo(combo).split("+"):
            assert k in mac._KC, (combo, k)


def _tree(mac: Any, monkeypatch: pytest.MonkeyPatch, nodes: dict[str, dict]) -> Any:
    """A fake window: node id -> AX attributes ('AXChildren' lists node ids)."""

    def attrs(el: str, names: list[str]) -> dict[str, Any]:
        return {n: nodes[el].get(n) for n in names}

    monkeypatch.setattr(mac, "_attrs", attrs)
    win = types.SimpleNamespace(
        key=(1, "Test"),
        Element="win",
        Name="Test",
        browser=False,
        BoundingRectangle=mac._Rect(0, 0, 1000, 800),
    )
    return win


def _node(role: str, x: int, y: int, w: int = 40, h: int = 20, **kw: Any) -> dict:
    return {"AXRole": role, "AXPosition": (x, y), "AXSize": (w, h), **kw}


def test_snapshot_reads_buttons_links_and_their_text(
    mac: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    nodes = {
        "win": _node("AXWindow", 0, 0, 1000, 800, AXChildren=["save", "link", "off", "pw", "txt"]),
        "save": _node("AXButton", 10, 10, AXDescription="Save"),
        # a link whose name is only in the text inside it (Chrome, Safari)
        "link": _node("AXLink", 10, 50, AXChildren=["linktext"]),
        "linktext": _node("AXStaticText", 12, 52, AXValue="Open repo"),
        "off": _node("AXButton", 2000, 10, AXDescription="Offscreen"),
        "pw": _node("AXTextField", 10, 90, AXSubrole="AXSecureTextField", AXTitle="Password"),
        "txt": _node("AXStaticText", 10, 130, AXValue="Display is 42"),
    }
    win = _tree(mac, monkeypatch, nodes)
    els = mac._snapshot(win, fresh=True)
    assert [(e.name, e.type) for e in els] == [
        ("Save", "Button"),
        ("Open repo", "Hyperlink"),
        ("Password", "Edit"),
    ]
    assert els[0].x == 30 and els[0].y == 20  # the centre of the button
    assert els[2].password and not els[0].password
    assert mac._find(win, "open") == els[1]


def test_snapshot_puts_the_web_page_first_and_tabs_are_tab_items(
    mac: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    nodes = {
        "win": _node("AXWindow", 0, 0, 1000, 800, AXChildren=["tab", "page"]),
        "tab": _node("AXRadioButton", 10, 5, AXSubrole="AXTabButton", AXTitle="GitHub"),
        "page": _node("AXWebArea", 0, 100, 1000, 700, AXTitle="GitHub", AXChildren=["h", "a"]),
        "h": _node("AXHeading", 10, 120, AXChildren=["ht"]),
        "ht": _node("AXStaticText", 10, 120, AXValue="Results"),
        "a": _node("AXLink", 10, 160, AXTitle="First result"),
    }
    win = _tree(mac, monkeypatch, nodes)
    win.browser = True
    els = mac._snapshot(win, fresh=True)
    assert [(e.name, e.type) for e in els] == [
        ("Results", "Heading"),
        ("First result", "Hyperlink"),
        ("GitHub", "TabItem"),
    ]


def test_password_field_is_never_typed_into(
    mac: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mac, "trusted", lambda prompt=False: True)
    nodes = {
        "win": _node("AXWindow", 0, 0, 1000, 800, AXChildren=["pw"]),
        "pw": _node("AXTextField", 10, 90, AXSubrole="AXSecureTextField", AXTitle="Account key"),
    }
    win = _tree(mac, monkeypatch, nodes)
    monkeypatch.setattr(mac, "_window", lambda app: win)
    typed = MagicMock()
    monkeypatch.setattr(mac, "type_text", typed)
    said = mac.run("desktop_type", {"text": "hunter2", "field": "Account key"}, "")
    assert "password" in said.lower()
    typed.assert_not_called()


def test_risky_click_waits_for_a_yes(mac: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac, "trusted", lambda prompt=False: True)
    nodes = {
        "win": _node("AXWindow", 0, 0, 1000, 800, AXChildren=["b"]),
        "b": _node("AXButton", 10, 10, AXTitle="Move to Trash"),
    }
    win = _tree(mac, monkeypatch, nodes)
    monkeypatch.setattr(mac, "_window", lambda app: win)
    clicked = MagicMock()
    monkeypatch.setattr(mac, "click_at", clicked)
    out = mac.run("desktop_click", {"name": "Move to Trash"}, "")
    assert isinstance(out, dict) and "confirm" in out
    clicked.assert_not_called()


def test_no_accessibility_access_says_how_to_fix_it(
    mac: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mac, "trusted", lambda prompt=False: False)
    out = mac.run("desktop_elements", {}, "")
    assert "Accessibility" in out
