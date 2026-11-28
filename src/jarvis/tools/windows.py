"""Window management: list, focus, minimise, maximise, snap, show desktop.

Uses Win32 directly (pywin32). Matching is fuzzy on the window title AND the owning process name, so "switch to
chrome" works even though Chrome's title is the page title.
"""

from __future__ import annotations

import ctypes
import time
from dataclasses import dataclass
from typing import Annotated, Literal

import psutil
import win32con
import win32gui
import win32process
from loguru import logger
from pydantic import Field

from jarvis.tools import apps
from jarvis.tools.registry import ToolError, tool

# Windows we never want to list/focus by accident.
_IGNORED_TITLES = {"Program Manager", "Windows Input Experience", "Settings", "Click to Do"}
_IGNORED_CLASSES = {"Progman", "Shell_TrayWnd", "Windows.UI.Core.CoreWindow", "ApplicationFrameWindow_hidden"}
OWN_TITLE = "J.A.R.V.I.S."  # the HUD window (ui/window.py)
# "the browser" is whichever of these has a window open — the one used last
BROWSERS = frozenset({"chrome", "msedge", "firefox", "opera", "opera_gx", "brave", "vivaldi", "arc", "chromium", "iexplore", "librewolf", "waterfox", "zen", "thorium"})
_KINDS = {"browser": BROWSERS, "web browser": BROWSERS, "internet": BROWSERS}
_APP_NAMES = {
    "msedge": "Edge", "chrome": "Chrome", "firefox": "Firefox", "opera": "Opera", "opera_gx": "Opera", "brave": "Brave", "code": "VS Code", "explorer": "File Explorer",
    "windowsterminal": "Terminal", "applicationframehost": "", "python": "", "pythonw": "", "javaw": "",
}
_CURRENT = {"current", "this", "this one", "active", "focused", "here", "the current window", "this window", "the active window", ""}


@dataclass
class Win:
    hwnd: int
    title: str
    process: str
    minimized: bool

    def label(self) -> str:
        return f"{self.title} ({self.process})"


def _is_cloaked(hwnd: int) -> bool:
    """UWP windows that are suspended/not on this virtual desktop report as visible but are 'cloaked'."""
    DWMWA_CLOAKED = 14
    val = ctypes.c_int(0)
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:  # noqa: BLE001
        return False
    return val.value != 0


def list_open_windows() -> list[Win]:
    out: list[Win] = []

    def cb(hwnd: int, _: object) -> bool:
        if not win32gui.IsWindowVisible(hwnd) or win32gui.GetParent(hwnd):
            return True
        title = win32gui.GetWindowText(hwnd).strip()
        if not title or title in _IGNORED_TITLES or win32gui.GetClassName(hwnd) in _IGNORED_CLASSES:
            return True
        if _is_cloaked(hwnd):
            return True
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            proc = psutil.Process(pid).name().removesuffix(".exe")
        except Exception:  # noqa: BLE001
            proc = "?"
        out.append(Win(hwnd, title, proc, bool(win32gui.IsIconic(hwnd))))
        return True

    win32gui.EnumWindows(cb, None)
    return out


def is_own_hud(hwnd: int) -> bool:
    """Jarvis' own overlay window — never the target of typing or clicking."""
    try:
        return bool(hwnd) and win32gui.GetWindowText(hwnd) == OWN_TITLE and win32gui.GetClassName(hwnd).startswith("Qt")
    except Exception:  # noqa: BLE001
        return False


def _kept_on_top(hwnd: int) -> bool:
    try:
        return bool(win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOPMOST)
    except Exception:  # noqa: BLE001
        return False


def active_window() -> Win:
    """The window the user is working in: the one in front — or, if that is Jarvis' own HUD (a command typed into his
    text box, a Confirm button just clicked), the one that was in front before it."""
    wins = [w for w in list_open_windows() if not is_own_hud(w.hwnd)]  # top of the z-order first
    if not wins:
        raise ToolError("There is no window to work in.")
    fg = win32gui.GetForegroundWindow()
    hit = next((w for w in wins if w.hwnd == fg), None)
    if hit is not None:
        return hit
    # His HUD is in front. The window used before it is the first ordinary one in the z-order: windows that are kept
    # on top of everything (a mini player, a sticky note) come before it without having been used.
    return next((w for w in wins if not w.minimized and not _kept_on_top(w.hwnd)), wins[0])


def _is_its_title(said: str, w: Win) -> bool:
    """Is this simply that window, by its title? The model likes to fill in "which window" with the active-window title
    it was given as context — whole, or cut short where the context cut it."""
    title = " ".join(w.title.lower().split())
    said = " ".join(said.split()).rstrip(".… ")
    return bool(said) and (said == title.rstrip(".… ") or (len(said) >= 12 and title.startswith(said)))


def target_window(name: str | None) -> Win:
    """The window a keyboard or mouse action is for: the one named, else the active one. Named as Jarvis himself it
    is the active one too — his own HUD is never worked in."""
    said = (name or "").strip().lower()
    if said in _CURRENT or said.replace(".", "").replace(" ", "") == "jarvis":
        return active_window()
    active = active_window()
    return active if _is_its_title(said, active) else find_window(name)


def spoken_name(w: Win) -> str:
    """What to call a window in a sentence: the app ("Notepad", "Opera"), or its title where the app says nothing."""
    app = _APP_NAMES.get(w.process.lower(), w.process.replace("_", " ").title() if w.process != "?" else "")
    return app or w.title[:40]


def bring_to_front(w: Win) -> None:
    """Make this the window that receives the keyboard — and be sure of it before anything is typed."""
    if win32gui.GetForegroundWindow() == w.hwnd and not win32gui.IsIconic(w.hwnd):
        return
    _force_foreground(w.hwnd)
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        if win32gui.GetForegroundWindow() == w.hwnd:
            return
        time.sleep(0.05)
    raise ToolError(f"I could not bring {spoken_name(w)} to the front, so I have not touched anything.")


def find_window(name: str) -> Win:
    wins = [w for w in list_open_windows() if not is_own_hud(w.hwnd)]
    if not wins:
        raise ToolError("There are no open windows.")
    q = name.lower().strip().removeprefix("the ").removeprefix("my ").removesuffix(" window").strip()
    if q in _KINDS:  # "the browser": no window is called that
        hit = next((w for w in wins if w.process.lower() in _KINDS[q]), None)
        if hit is None:
            raise ToolError(f"No {q} window is open.")
        return hit
    # The same strict rule as for apps (apps.match_score): the words said must be in the window's title or be its
    # program — a few shared letters are not a match ("zebra" used to land on whatever window scored 60 on a partial
    # comparison). "vs code" and the like go through the app aliases.
    names = {q, apps.ALIASES.get(q, q).lower()}
    best: tuple[float, Win] | None = None
    for w in wins:  # top of the z-order first: of equally good windows, the one used last
        score = max(max(apps.match_score(n, w.title), apps.match_score(n, w.process) + 3) for n in names)  # the program itself is the stronger sign
        if best is None or score > best[0]:
            best = (score, w)
    assert best is not None
    if best[0] < apps.MATCH_MIN:
        raise ToolError(f"No window matches '{name}'. Open windows: " + "; ".join(w.label() for w in wins[:10]))
    return best[1]


def _force_foreground(hwnd: int) -> None:
    """SetForegroundWindow is refused unless our thread is the foreground one; attach to it briefly."""
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    fg = win32gui.GetForegroundWindow()
    cur_thread = ctypes.windll.kernel32.GetCurrentThreadId()
    fg_thread = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
    attached = False
    if fg_thread and fg_thread != cur_thread:
        attached = bool(ctypes.windll.user32.AttachThreadInput(cur_thread, fg_thread, True))
    try:
        # The ALT-tap trick releases the foreground lock reliably.
        ctypes.windll.user32.keybd_event(win32con.VK_MENU, 0, 0, 0)
        ctypes.windll.user32.keybd_event(win32con.VK_MENU, 0, 2, 0)
        win32gui.SetForegroundWindow(hwnd)
        win32gui.BringWindowToTop(hwnd)
    finally:
        if attached:
            ctypes.windll.user32.AttachThreadInput(cur_thread, fg_thread, False)


@tool(summary="List windows")
def list_windows() -> list[str]:
    """List the currently open windows (title and app). Use to pick a target for focus_window."""
    wins = list_open_windows()
    return [w.label() + (" [minimised]" if w.minimized else "") for w in wins]


@tool(summary="Focus {name}")
def focus_window(name: Annotated[str, Field(description="App or window title to bring to the front, e.g. 'chrome', 'spotify', 'the PDF'")]) -> str:
    """Switch to (bring to front) an already-open window. Use open_app if the app isn't running."""
    w = find_window(name)
    _force_foreground(w.hwnd)
    logger.debug("focused {}", w.label())
    return f"Switched to {w.label()}."


@tool(summary="{action} {name}")
def window_action(
    action: Annotated[Literal["minimize", "maximize", "restore", "close", "snap_left", "snap_right"], Field(description="What to do with the window")],
    name: Annotated[str, Field(description="App or window title; 'current' or 'this' = the active window")] = "current",
) -> str:
    """Minimise, maximise, restore, snap (left/right half) or close a window."""
    w = target_window(name)  # 'current' = the one in front — but never Jarvis' own HUD
    hwnd, label = w.hwnd, w.label()

    if action == "minimize":
        win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
    elif action == "maximize":
        win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
    elif action == "restore":
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    elif action == "close":
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    else:
        # Snap to half of the work area of the monitor the window is on.
        import win32api

        mon = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
        left, top, right, bottom = win32api.GetMonitorInfo(mon)["Work"]
        half = (right - left) // 2
        x = left if action == "snap_left" else left + half
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.MoveWindow(hwnd, x, top, half, bottom - top, True)
        _force_foreground(hwnd)
    verb = {"minimize": "Minimised", "maximize": "Maximised", "restore": "Restored", "close": "Closed", "snap_left": "Snapped left", "snap_right": "Snapped right"}[action]
    return f"{verb} {label}."


@tool(summary="Show desktop")
def show_desktop() -> str:
    """Minimise all windows and show the desktop."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    win32com.client.Dispatch("Shell.Application").MinimizeAll()
    return "Desktop shown."
