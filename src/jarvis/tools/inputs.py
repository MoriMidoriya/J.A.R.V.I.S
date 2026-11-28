"""Clipboard, keyboard and mouse — lets Jarvis operate the app in front, or one you name.

    "type hello world"                         → type_text
    "type cute cats in the browser"            → type_text(window="browser")
    "press control S" / "press enter"          → press_keys
    "click the Subscribe button"               → mouse_click(target="Subscribe button")
    "double-click …" / "right-click …"         → mouse_click(kind=…)
    "scroll down" / "scroll up a lot"          → mouse_scroll

**With your approval.** Typing, key presses and clicks are on the `confirm` tier (config/permissions.yaml): before he
touches the keyboard or the mouse he says exactly what he is about to do and where — "Type 'hello world' into
Notepad?", "Click 'Subscribe' in Opera?" — and waits for your yes (voice, or the card on the HUD). The question is
built from what he actually found (the window that will get the keys, the button as it is labelled), and if he cannot
find the thing he says so instead of asking. Scrolling and hovering change nothing and are not asked about. Take the
three names out of the `confirm:` list and he acts at once.

Where it goes: the window you name ("in the browser", "in Notepad"), otherwise the one in front — never Jarvis' own HUD:
a command typed into his text box is meant for the window behind it. A named window is brought to the front first, and
nothing is typed or clicked unless that really happened.

What a click can find: first anything the window names through Windows UI Automation (tools/_uia.py) — buttons, links,
tabs, fields, menu and list items; that is exact and covers ordinary programs. Where a window names nothing (web
pages in most browsers, games, canvas-drawn apps) he reads the text that is visibly written in it (tools/_ocr.py) and
clicks that. An icon with no label and no name cannot be found either way — then he says what he *can* see.
"""

from __future__ import annotations

import ctypes
import time
from dataclasses import dataclass
from typing import Annotated, Literal

import pyperclip
import win32con
import win32gui
import win32process
from loguru import logger
from pydantic import Field

from jarvis.tools import _ocr, _uia, windows
from jarvis.tools.registry import ToolError, registry, tool

_KEY_ALIASES = {
    "ctrl": "ctrl", "control": "ctrl", "alt": "alt", "shift": "shift", "win": "cmd", "windows": "cmd", "super": "cmd", "cmd": "cmd",
    "enter": "enter", "return": "enter", "esc": "esc", "escape": "esc", "tab": "tab", "space": "space", "backspace": "backspace",
    "delete": "delete", "del": "delete", "home": "home", "end": "end", "pageup": "page_up", "pagedown": "page_down",
    "up": "up", "down": "down", "left": "left", "right": "right", "insert": "insert", "printscreen": "print_screen",
    "capslock": "caps_lock", "menu": "menu", "f1": "f1", "f2": "f2", "f3": "f3", "f4": "f4", "f5": "f5", "f6": "f6",
    "f7": "f7", "f8": "f8", "f9": "f9", "f10": "f10", "f11": "f11", "f12": "f12",
}
_KEY_SPOKEN = {"ctrl": "Control", "cmd": "Windows", "esc": "Escape", "del": "Delete", "page_up": "Page Up", "page_down": "Page Down", "print_screen": "Print Screen", "caps_lock": "Caps Lock"}

WINDOW = Annotated[
    str | None,
    Field(description="Which window: an app or window title ('browser', 'notepad', 'discord'). Leave out for the window that is in front."),
]


# ---- clipboard -------------------------------------------------------------------------------------------------------
@tool(summary="Read clipboard")
def get_clipboard() -> str:
    """Read the current clipboard text."""
    text = pyperclip.paste() or ""
    if not text.strip():
        return "The clipboard is empty (or holds non-text content)."
    return text if len(text) <= 2000 else text[:2000] + f"… [{len(text)} chars total]"


@tool(summary="Copy to clipboard")
def set_clipboard(text: Annotated[str, Field(description="Text to place on the clipboard")]) -> str:
    """Put text on the clipboard."""
    pyperclip.copy(text)
    return f"Copied {len(text)} characters to the clipboard."


# ---- keyboard --------------------------------------------------------------------------------------------------------
def _keys(combo: str) -> tuple[list[str], list[object]]:
    """'ctrl+shift+s' → (names, pynput keys)."""
    from pynput.keyboard import Key

    parts = [p.strip().lower() for p in combo.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ToolError("No keys given.")
    names: list[str] = []
    keys: list[object] = []
    for p in parts:
        name = _KEY_ALIASES.get(p, p)
        if len(name) == 1:
            keys.append(name)
        elif hasattr(Key, name):
            keys.append(getattr(Key, name))
        else:
            raise ToolError(f"Unknown key '{p}'.")
        names.append(name)
    return names, keys


def _say_combo(combo: str) -> str:
    """'ctrl+s' as it should be spoken: Control S."""
    names, _ = _keys(combo)
    return " ".join(_KEY_SPOKEN.get(n, n.upper() if len(n) <= 3 else n.replace("_", " ").title()) for n in names)


# What the question names is what gets the keys or the click. The window is settled when he asks ("Type … into
# Notepad?") and kept for the action: by the time the answer is in, something else may be in front — his own Confirm
# card was clicked, a notification came up.
_FRESH = 60.0  # seconds a question stays good for (the answer has to come within tools.confirm_timeout_s)
_asked_window: list[tuple[str, str | None, int, float]] = []  # (tool, the window as the call named it, the one meant, when)


def _resolve(tool_name: str, window: str | None, *, asking: bool = False) -> windows.Win:
    """The window an action is for: the one its approval question named, else the one named in the call, else the
    active one."""
    if not asking and _asked_window:
        asked_by, said, hwnd, when = _asked_window.pop()
        if (asked_by, said) == (tool_name, window) and time.monotonic() - when < _FRESH:
            w = next((x for x in windows.list_open_windows() if x.hwnd == hwnd), None)
            if w is None:
                raise ToolError("That window has gone in the meantime, so I have not touched anything.")
            return w
    w = windows.target_window(window)
    if asking:
        _asked_window[:] = [(tool_name, window, w.hwnd, time.monotonic())]
    return w


def _for_windows_itself(names: list[str]) -> bool:
    """win+d, alt+tab and the like are for Windows, whatever is in front."""
    return names[0] == "cmd" or names[:2] == ["alt", "tab"]


def _keyboard_window(tool_name: str, window: str | None) -> windows.Win:
    """The window the keys are for, in front and ready — or a ToolError, and then nothing is typed anywhere."""
    w = _resolve(tool_name, window)
    windows.bring_to_front(w)
    return w


def _type_prompt(text: str, press_enter: bool = False, window: str | None = None) -> str:
    shown = " ".join(text.split())
    shown = shown if len(shown) <= 70 else shown[:67].rstrip() + "…"
    return f"Type “{shown}” into {windows.spoken_name(_resolve('type_text', window, asking=True))}{' and press Enter' if press_enter else ''}?"


def _keys_prompt(combo: str, window: str | None = None) -> str:
    if _for_windows_itself(_keys(combo)[0]):
        return f"Press {_say_combo(combo)}?"
    return f"Press {_say_combo(combo)} in {windows.spoken_name(_resolve('press_keys', window, asking=True))}?"


@tool(summary="Type text", confirm_prompt=_type_prompt)
def type_text(
    text: Annotated[str, Field(description="Exact text to type")],
    press_enter: Annotated[bool, Field(description="Press Enter afterwards")] = False,
    window: WINDOW = None,
) -> str:
    """Type text as if on the keyboard, into the window in front or the one named ("type hello in the browser" →
    window=browser); it goes wherever the cursor is in that window. Only when explicitly asked to type, write or enter
    something ("type hello world", "write that into the box") — never as a way of saying something."""
    from pynput.keyboard import Controller, Key

    w = _keyboard_window("type_text", window)
    kb = Controller()
    time.sleep(0.15)  # let the focus change settle
    kb.type(text)
    if press_enter:
        kb.press(Key.enter)
        kb.release(Key.enter)
    return f"Typed {len(text)} characters into {windows.spoken_name(w)}" + (" and pressed Enter." if press_enter else ".")


@tool(summary="Press {combo}", confirm_prompt=_keys_prompt)
def press_keys(
    combo: Annotated[str, Field(description="Key or shortcut, e.g. 'ctrl+s', 'alt+tab', 'win+d', 'enter', 'f5', 'ctrl+shift+esc'")],
    window: WINDOW = None,
) -> str:
    """Press a key or a keyboard shortcut in the window in front, or in the one named."""
    from pynput.keyboard import Controller

    names, keys = _keys(combo)
    w = None if _for_windows_itself(names) else _keyboard_window("press_keys", window)
    kb = Controller()
    time.sleep(0.1)
    for k in keys:
        kb.press(k)
    for k in reversed(keys):
        kb.release(k)
    logger.debug("pressed {}", combo)
    return f"Pressed {'+'.join(names).replace('cmd', 'win')}" + (f" in {windows.spoken_name(w)}." if w else ".")


# ---- mouse -----------------------------------------------------------------------------------------------------------
Click = Literal["click", "double click", "right click", "hover"]
_VERB = {"click": "Click", "double click": "Double-click", "right click": "Right-click", "hover": "Point at"}
_DONE = {"click": "Clicked", "double click": "Double-clicked", "right click": "Right-clicked", "hover": "Pointing at"}
_NOTCHES = {"a little": 3, "normal": 8, "a lot": 25, "all the way": 400}
# "Click." arrives as a target called "click" / "here" / "it": that is no target — click where the pointer is.
# (Not "mouse" or "pointer" on their own: Settings has entries called just that — those are looked for.)
_NO_TARGET = frozenset({"", "click", "here", "there", "it", "this", "that", "the pointer", "the cursor", "the mouse pointer", "where the pointer is", "current position", "the current position", "none", "null"})


def _target(target: str | None) -> str | None:
    return None if target is None or target.strip().lower().rstrip(".!") in _NO_TARGET else target.strip()


def _pointer() -> tuple[int, int]:
    _uia.per_monitor_dpi()
    return win32gui.GetCursorPos()


# "Click" with nothing named means where the pointer was when he asked. By the time the answer is in, it may be
# somewhere else — on the Confirm button, for one — so the spot is kept: (point, the window there, when).
_asked_here: list[tuple[tuple[int, int], int, float]] = []


def _here() -> tuple[tuple[int, int], int]:
    """Where the pointer is, and whose window that is. His own display is not for clicking: its buttons are yours."""
    point = _pointer()
    owner = _owner(point)
    if windows.is_own_hud(owner):
        raise ToolError("The pointer is on my own display, and that I leave alone. Point at what you mean, or tell me what to click.")
    return point, owner


def _owner(point: tuple[int, int]) -> int:
    """The top-level window under a point (0 if none)."""
    h = win32gui.WindowFromPoint(point)
    return win32gui.GetAncestor(h, win32con.GA_ROOT) if h else 0


def _same_app(a: int, b: int) -> bool:
    if not a or not b:
        return False
    return a == b or win32process.GetWindowThreadProcessId(a)[1] == win32process.GetWindowThreadProcessId(b)[1]  # menus and drop-downs are windows of their own


def _uncover(point: tuple[int, int], hwnd: int) -> None:
    """Make sure the click will land in the window it is meant for. If Jarvis' own panel or full interface is in the
    way, it folds back into the corner first; anything else in the way is a reason not to click."""
    if _same_app(_owner(point), hwnd):
        return
    if windows.is_own_hud(_owner(point)) and registry.bus is not None:
        from jarvis.events import UiCommand

        registry.bus.emit_nowait(UiCommand(action="mode", mode="compact"))
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and not _same_app(_owner(point), hwnd):
            time.sleep(0.1)
    if not _same_app(_owner(point), hwnd):
        raise ToolError("Something else is covering that spot, so I have left it alone.")


@dataclass(frozen=True)
class Spot:
    label: str  # what it is called, or what is written there
    point: tuple[int, int]  # where to click — screen pixels
    count: int  # how many things fit equally well (this is the first)


def _find(target: str, w: windows.Win) -> Spot:
    """Where the thing asked for is: by its name (UI Automation), else by the text written in the window."""
    els = _uia.elements(w.hwnd)
    named = _uia.pick(els, target)
    if named is not None:
        return Spot(" ".join(named[0].name.split())[:60], named[0].centre, named[1])
    lines = _ocr.read(w.hwnd)
    written = _ocr.find(lines, target)
    if written is not None:
        return Spot(written.text[:60], written.centre, written.count)
    seen = _uia.clickable_names(els) or ", ".join(" ".join(x.text for x in line) for line in lines if len(line) <= 3)[:300]
    raise ToolError(
        f"I can't find anything called '{target}' in {windows.spoken_name(w)}. "
        + (f"What I can see there: {seen}." if seen else "That window gives me nothing to go by — a game or a video, perhaps.")
    )


def _click_prompt(target: str | None = None, kind: Click = "click", window: str | None = None) -> str | None:
    """What he asks before clicking — after finding the thing, so the question names it as it is labelled. Pointing
    at something changes nothing: no question (None)."""
    if kind == "hover":
        return None
    target = _target(target)
    if not target:
        point, owner = _here()
        _asked_here[:] = [(point, owner, time.monotonic())]
        where = next((windows.spoken_name(x) for x in windows.list_open_windows() if x.hwnd == owner), "the window under it")
        return f"{_VERB[kind]} where the pointer is, in {where}?"
    w = _resolve("mouse_click", window, asking=True)
    if w.minimized:
        return f"{_VERB[kind]} “{target}” in {windows.spoken_name(w)}? It is minimised — I'll bring it up first."
    spot = _find(target, w)
    return f"{_VERB[kind]} “{spot.label}” in {windows.spoken_name(w)}?" + (f" There are {spot.count} of them — I'd take the first." if spot.count > 1 else "")


@tool(summary="Mouse: {kind}", confirm_prompt=_click_prompt)
def mouse_click(
    target: Annotated[
        str | None,
        Field(description="What to click, as it is labelled on screen: 'Subscribe button', 'Sign in', 'search box', 'File menu'. Leave out to click where the pointer already is."),
    ] = None,
    kind: Annotated[Click, Field(description="click (default), double click, right click, or hover = only move the pointer there")] = "click",
    window: WINDOW = None,
) -> str:
    """Click with the mouse: on a button, link, tab, field or menu item named on screen, or where the pointer is.
    For 'click …', 'double-click …', 'right-click …', 'select the … tab', 'tick the … box', 'point at …'."""
    from pynput.mouse import Button, Controller

    _uia.per_monitor_dpi()
    mouse = Controller()
    label = ""
    target = _target(target)
    if not target and kind != "hover":
        # where it was when he asked (if he asked: within the last two minutes), and only if that window is still there
        asked = _asked_here[0] if _asked_here and time.monotonic() - _asked_here[0][2] < 120 else None
        _asked_here.clear()
        point, owner = asked[:2] if asked else _here()
        _uncover(point, owner)
        if _pointer() != point:
            ctypes.windll.user32.SetCursorPos(*point)
            time.sleep(0.08)
    if target:
        w = _resolve("mouse_click", window)
        windows.bring_to_front(w)
        time.sleep(0.25)  # a window just restored or raised lays itself out
        spot = _find(target, w)
        _uncover(spot.point, w.hwnd)
        ctypes.windll.user32.SetCursorPos(*spot.point)
        time.sleep(0.08)  # hover state
        label = f" “{spot.label}” in {windows.spoken_name(w)}" + (f" (the first of {spot.count})" if spot.count > 1 else "")
    if kind == "hover":
        if not target:
            raise ToolError("Point at what? Give me something to hover over.")
        return f"{_DONE[kind]}{label}."
    button = Button.right if kind == "right click" else Button.left
    mouse.click(button, 1)
    if kind == "double click":
        time.sleep(0.06)  # two clicks sent in the same instant arrive as two single clicks
        mouse.click(button, 1)
    return f"{_DONE[kind]}{label or ' where the pointer was'}."


@tool(summary="Scroll {direction}")
def mouse_scroll(
    direction: Annotated[Literal["down", "up", "left", "right"], Field(description="Which way to scroll")] = "down",
    amount: Annotated[
        Literal["normal", "a little", "a lot", "all the way"],
        Field(description="How far. normal unless the user says how much; 'all the way' only for 'to the top', 'to the bottom', 'to the end'"),
    ] = "normal",
    window: WINDOW = None,
) -> str:
    """Scroll with the mouse wheel in the window in front (or the one named): 'scroll down', 'scroll up a bit',
    'go to the bottom of the page' (down, all the way), 'back to the top'."""
    from pynput.mouse import Controller

    _uia.per_monitor_dpi()
    w = windows.target_window(window)
    if window:
        windows.bring_to_front(w)
        time.sleep(0.2)
    if win32gui.IsIconic(w.hwnd):
        raise ToolError(f"{windows.spoken_name(w)} is minimised, so there is nothing to scroll.")
    # The wheel goes to whatever the pointer is over, so the pointer has to be over the part that scrolls: the page,
    # the list — not the toolbar it may have been left on. If it already is, it stays where it is.
    area = _uia.scroll_area(w.hwnd, horizontal=direction in ("left", "right"))
    if area is None:  # the window does not say what scrolls: its middle, clear of title bar, toolbars and side panels
        wl, wt, wr, wb = win32gui.GetWindowRect(w.hwnd)
        area = (wl + (wr - wl) // 5, wt + (wb - wt) // 4, wr - (wr - wl) // 5, wb - (wb - wt) // 10)
    left, top, right, bottom = area
    px, py = win32gui.GetCursorPos()
    if not (left <= px < right and top <= py < bottom and _same_app(_owner((px, py)), w.hwnd)):
        centre = ((left + right) // 2, (top + bottom) // 2)
        _uncover(centre, w.hwnd)
        ctypes.windll.user32.SetCursorPos(*centre)
        time.sleep(0.08)
    mouse = Controller()
    notches = _NOTCHES[amount]
    dx, dy = {"down": (0, -1), "up": (0, 1), "left": (-1, 0), "right": (1, 0)}[direction]
    while notches > 0:  # a few notches at a time: one huge wheel event is ignored or capped by many programs
        step = min(5, notches)
        mouse.scroll(dx * step, dy * step)
        notches -= step
        time.sleep(0.004)
    how = "all the way " if amount == "all the way" else "a little " if amount == "a little" else "well " if amount == "a lot" else ""
    return f"Scrolled {how}{direction} in {windows.spoken_name(w)}."
