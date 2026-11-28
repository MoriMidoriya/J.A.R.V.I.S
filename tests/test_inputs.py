"""Keyboard and mouse control, the parts that need no screen: choosing the thing that was meant, choosing the window,
the approval step, and the guards against clicking when nobody asked. (The real typing and clicking is
tests/input_check.py.)

    uv run python tests/test_inputs.py        or, with the dev extra:   uv run --extra dev pytest
"""

import asyncio
import itertools
import sys

import _isolate  # noqa: F401  (first: keeps the test away from the real settings files)

from jarvis.llm import agent, context
from jarvis.tools import _ocr, _uia, inputs, windows
from jarvis.tools.registry import ToolError, ToolRegistry, build_spec

E = _uia.Element
# a browser-like window: its own toolbar, then a page
SCREEN = [
    E("Minimize", "button", (2600, 0, 2680, 50)), E("Close", "button", (2760, 0, 2840, 50)), E("Search tabs", "button", (40, 10, 90, 60)),
    E("Address and search bar", "edit", (400, 70, 2000, 120)), E("Inbox (3) - Mail", "tabitem", (100, 10, 500, 60)),
    E("Example Shop", "document", (0, 130, 2880, 1800)), E("Search box", "edit", (300, 200, 900, 250)), E("Search", "button", (910, 200, 1010, 250)),
    E("Sign in", "link", (2500, 200, 2600, 250)), E("Subscribe", "button", (600, 500, 800, 560)), E("Subscribe to our newsletter and never miss an offer again, ever", "text", (200, 900, 1500, 940)),
    E("Add to cart", "button", (600, 700, 800, 760)), E("Add to cart", "button", (600, 1000, 800, 1060)), E("Remember me", "checkbox", (300, 600, 600, 640)),
    E("Country", "combobox", (300, 660, 600, 700)), E("Send message", "button", (900, 700, 1100, 760)), E("File", "menuitem", (0, 60, 60, 100)),
]
# (asked for, the element's name, its kind, how many fit) — None = nothing on screen is called that
PICK = [
    ("the Subscribe button", "Subscribe", "button", 1), ("subscribe", "Subscribe", "button", 1), ("sign in", "Sign in", "link", 1), ("the sign in link", "Sign in", "link", 1),
    ("the sign in button", "Sign in", "link", 1),  # people call a link a button
    ("search box", "Search box", "edit", 1), ("the search field", "Search box", "edit", 1),  # a field — not the "Search tabs" button, not the "Search" button
    ("the search button", "Search", "button", 1), ("address bar", "Address and search bar", "edit", 1), ("add to cart", "Add to cart", "button", 2),
    ("remember me", "Remember me", "checkbox", 1), ("the remember me checkbox", "Remember me", "checkbox", 1), ("the country dropdown", "Country", "combobox", 1),
    ("send", "Send message", "button", 1), ("the send message button", "Send message", "button", 1), ("file menu", "File", "menuitem", 1), ("subscrib", "Subscribe", "button", 1),
    ("the inbox tab", "Inbox (3) - Mail", "tabitem", 1), ("close", "Close", "button", 1), ("the text box", "Address and search bar", "edit", 3),  # no name given: the first field of three
    ("the purple elephant", None, None, 0), ("cancel", None, None, 0), ("the", None, None, 0),
]

W = _ocr.Word


def line(y: int, *words: tuple[str, int]) -> list[_ocr.Word]:
    return [W(t, (x, y, x + 14 * len(t), y + 30)) for t, x in words]


LINES = [
    line(40, ("Example", 100), ("Shop", 230), ("-", 310), ("Opera", 340)),
    line(300, ("Search", 200), ("box", 300)),
    line(300, ("Send", 520), ("it", 590)),
    line(420, ("Learn", 200), ("more", 290)),
    line(600, ("Subscribe", 600)),
    line(900, ("Subscribe", 200), ("to", 340), ("our", 380), ("newsletter", 440), ("and", 600), ("never", 660), ("miss", 750), ("an", 820), ("offer", 860)),
    line(700, ("Add", 600), ("to", 660), ("cart", 700)),
    line(1000, ("Add", 600), ("to", 660), ("cart", 700)),
    line(1001, ("Add", 601), ("to", 661), ("cart", 701)),  # the same place again, read in the overlap of two tiles
    line(1200, ("Subscrlbe", 1500)),  # misread: l for i
]
# (asked for, what is written there, its top, how many places)
READ = [
    ("the Subscribe button", "Subscribe", 600, 1), ("subscribe to our newsletter", "Subscribe to our newsletter", 900, 1), ("search box", "Search box", 300, 1), ("Send it button", "Send it", 300, 1), ("learn more link", "Learn more", 420, 1),
    ("add to cart", "Add to cart", 700, 2), ("newsletter", "newsletter", 900, 1), ("the purple elephant", None, 0, 0),
]


def failures() -> list[str]:
    out = []
    for target, name, kind, n in PICK:
        got = _uia.pick(SCREEN, target)
        want = (name, kind, n) if name else None
        if (got and (got[0].name, got[0].kind, got[1])) != want:
            out.append(f"pick({target!r}) -> {got and (got[0].name, got[0].kind, got[1])}   (wanted {want})")
    for target, text, top, n in READ:
        got = _ocr.find(LINES, target)
        want = (text, top, n) if text else None
        if (got and (got.text, got.rect[1], got.count)) != want:
            out.append(f"find({target!r}) -> {got and (got.text, got.rect[1], got.count)}   (wanted {want})")
    return out


def test_choosing_what_was_meant() -> None:
    assert not failures()


def test_the_picture_is_covered_by_its_tiles() -> None:
    for size in ((2904, 1824), (1004, 974), (800, 500), (3840, 2160), (1500, 620), (1501, 621)):
        boxes = _ocr._tiles(size)
        assert min(b[0] for b in boxes) == 0 and min(b[1] for b in boxes) == 0 and max(b[2] for b in boxes) == size[0] and max(b[3] for b in boxes) == size[1], (size, boxes)
        xs, ys = sorted({(b[0], b[2]) for b in boxes}), sorted({(b[1], b[3]) for b in boxes})
        assert all(a[1] - b[0] >= 100 for a, b in itertools.pairwise(xs)), (size, xs)  # neighbours share enough for a label to be whole in one of them
        assert all(a[1] - b[0] >= 100 for a, b in itertools.pairwise(ys)), (size, ys)


def test_keys_are_asked_about_in_words() -> None:
    assert inputs._say_combo("ctrl+s") == "Control S"
    assert inputs._say_combo("ctrl+shift+esc") == "Control SHIFT Escape" or inputs._say_combo("ctrl+shift+esc") == "Control Shift Escape"
    assert inputs._say_combo("win+d") == "Windows D"
    assert inputs._say_combo("alt+f4") == "ALT F4" or inputs._say_combo("alt+f4") == "Alt F4"
    try:
        inputs._say_combo("ctrl+banana")
    except ToolError:
        pass
    else:
        raise AssertionError("an unknown key was accepted")


LONG_TITLE = "Interstellar (2014) Extended Cut with the Director's Commentary and Behind the Scenes Footage, Part One of Three.mkv - mpv"


def test_which_window() -> None:
    wins = [
        windows.Win(1, "J.A.R.V.I.S.", "python", False), windows.Win(2, "Budget.xlsx - Excel", "EXCEL", False), windows.Win(3, "Example Shop - Opera", "opera", False),
        windows.Win(4, "notes.txt - Notepad", "Notepad", True), windows.Win(5, "#general | Discord", "Discord", False), windows.Win(6, LONG_TITLE, "mpv", False),
    ]
    real = (windows.list_open_windows, windows.is_own_hud, windows.win32gui.GetForegroundWindow, windows.win32gui.GetWindowText, windows._kept_on_top)
    windows.list_open_windows = lambda: wins
    windows.is_own_hud = lambda hwnd: hwnd == 1
    windows._kept_on_top = lambda hwnd: hwnd == 7
    windows.win32gui.GetWindowText = lambda hwnd: next((w.title for w in wins if w.hwnd == hwnd), "")
    try:
        for fg, name, want in (
            (2, None, 2), (2, "this", 2), (1, None, 2),  # in front; and never Jarvis' own HUD: the window behind it
            (2, "browser", 3), (2, "the browser", 3), (2, "notepad", 4), (2, "discord", 5), (2, "excel", 2), (2, "budget", 2),
            # the model fills in the active window's title as its context gave it: whole, cut at 100 characters, …
            (2, "Budget.xlsx - Excel", 2), (3, "example shop - opera", 3), (6, LONG_TITLE[:100], 6), (6, LONG_TITLE[:100] + "...", 6), (5, "#general | Discord", 5),
            (1, "J.A.R.V.I.S.", 2), (1, "Jarvis", 2), (3, "j.a.r.v.i.s", 3),  # … or names Jarvis himself: the window behind him
        ):
            windows.win32gui.GetForegroundWindow = lambda fg=fg: fg
            got = windows.target_window(name).hwnd
            assert got == want, (fg, name, got, want)
        for fg, want in ((2, "Budget.xlsx - Excel"), (1, "Budget.xlsx - Excel"), (6, LONG_TITLE), (0, None)):  # what the model is told is in front
            windows.win32gui.GetForegroundWindow = lambda fg=fg: fg
            assert context.active_window_title() == want, (fg, context.active_window_title())
        # his HUD in front, and a mini player that is kept on top of everything: the ordinary window used last
        wins.insert(1, windows.Win(7, "Picture in picture", "opera", False))
        windows.win32gui.GetForegroundWindow = lambda: 1
        assert windows.active_window().hwnd == 2 and context.active_window_title() == "Budget.xlsx - Excel"
        windows.win32gui.GetForegroundWindow = lambda: 7  # … unless it is the one in front
        assert windows.active_window().hwnd == 7
        del wins[1]
        # the window is settled by the question and kept for the action, whatever is in front by then
        inputs._asked_window.clear()
        windows.win32gui.GetForegroundWindow = lambda: 2
        assert inputs._type_prompt("hello") == "Type “hello” into Excel?" and inputs._keys_prompt("ctrl+s") == "Press Control S in Excel?"
        windows.win32gui.GetForegroundWindow = lambda: 3
        assert inputs._resolve("press_keys", None).hwnd == 2  # asked about Excel: Excel
        assert inputs._resolve("press_keys", None).hwnd == 3  # no question pending: what is in front now
        inputs._type_prompt("hello", window="notepad")
        assert inputs._resolve("mouse_click", "notepad").hwnd == 4 and not inputs._asked_window  # another tool's question is not this one's
        inputs._type_prompt("hello")
        wins[:] = [w for w in wins if w.hwnd != 3]
        try:
            inputs._resolve("type_text", None)
        except ToolError as e:
            assert "has gone" in str(e), e
        else:
            raise AssertionError("typed although the window asked about has gone")
        wins.insert(2, windows.Win(3, "Example Shop - Opera", "opera", False))
        assert inputs._keys_prompt("win+d") == "Press Windows D?" and inputs._keys_prompt("alt+tab") in ("Press ALT TAB?", "Press Alt Tab?")
        inputs._asked_window.clear()
        windows.win32gui.GetForegroundWindow = lambda: 2
        for name in ("photoshop", "the zebra window"):
            try:
                windows.target_window(name)
            except ToolError:
                continue
            raise AssertionError(f"{name!r} matched a window")
        wins[:] = [w for w in wins if w.hwnd != 3]
        try:
            windows.target_window("browser")
        except ToolError as e:
            assert "No browser window is open" in str(e)
        else:
            raise AssertionError("a browser was found although none is open")
        assert [windows.spoken_name(w) for w in wins[1:]] == ["Excel", "Notepad", "Discord", "Mpv"]
    finally:
        windows.list_open_windows, windows.is_own_hud, windows.win32gui.GetForegroundWindow, windows.win32gui.GetWindowText, windows._kept_on_top = real
        inputs._asked_window.clear()


def test_approval() -> None:
    """The question is worked out before it is asked: nothing to ask about → no question; None → no approval needed;
    "no" → the tool does not run."""

    async def scenario() -> None:
        ran: list[str] = []
        asked: list[str] = []
        answer = [True]

        def prompt(what: str, quietly: bool = False) -> str | None:
            if what == "missing":
                raise ToolError("there is no such thing")
            return None if quietly else f"Do {what}?"

        def act(what: str, quietly: bool = False) -> str:
            ran.append(what)
            return f"did {what}"

        async def confirm(_id: str, question: str) -> bool:
            asked.append(question)
            return answer[0]

        reg = ToolRegistry()
        reg.settings = reg.settings.model_copy(deep=True)
        reg.settings.permissions.tiers = {"confirm": ["act"]}
        reg.confirm_handler = confirm
        reg.register(build_spec(act, summary="act", confirm_prompt=prompt))
        out = await reg.run("act", {"what": "this"})
        assert out.ok and asked == ["Do this?"] and ran == ["this"], (out, asked, ran)
        out = await reg.run("act", {"what": "missing"})
        assert not out.ok and "no such thing" in out.content and len(asked) == 1 and ran == ["this"], (out, asked, ran)
        out = await reg.run("act", {"what": "that", "quietly": True})
        assert out.ok and len(asked) == 1 and ran == ["this", "that"], (out, asked, ran)
        answer[0] = False
        out = await reg.run("act", {"what": "more"})
        assert not out.ok and out.content.startswith("NOT DONE") and asked[-1] == "Do more?" and ran == ["this", "that"], (out, asked, ran)

    asyncio.run(scenario())


def test_keyboard_and_mouse_ask_first() -> None:
    from jarvis.config import get_settings
    from jarvis.tools.all import registry

    tiers = {n: get_settings().permissions.tier_of(n) for n in ("type_text", "press_keys", "mouse_click", "mouse_scroll")}
    assert tiers == {"type_text": "confirm", "press_keys": "confirm", "mouse_click": "confirm", "mouse_scroll": "safe"}, tiers
    assert all(callable(registry.get(n).confirm_prompt) for n in ("type_text", "press_keys", "mouse_click"))
    assert inputs._click_prompt("anything", kind="hover") is None  # pointing changes nothing: no question
    assert [inputs._target(t) for t in (None, "", "Click", "here", "it.", "the pointer", "Subscribe button", "Mouse")] == [None, None, None, None, None, None, "Subscribe button", "Mouse"]


def test_click_with_nothing_named() -> None:
    """Where the pointer was when he asked — and never on his own display."""
    wins = [windows.Win(1, "J.A.R.V.I.S.", "python", False), windows.Win(2, "Budget.xlsx - Excel", "EXCEL", False)]
    real = (windows.list_open_windows, windows.is_own_hud, inputs._pointer, inputs._owner)
    windows.list_open_windows = lambda: wins
    windows.is_own_hud = lambda hwnd: hwnd == 1
    under = [2]
    inputs._pointer = lambda: (640, 480)
    inputs._owner = lambda point: under[0]
    try:
        inputs._asked_here.clear()
        assert inputs._click_prompt() == "Click where the pointer is, in Excel?"
        assert inputs._click_prompt("Click", kind="right click") == "Right-click where the pointer is, in Excel?"
        assert inputs._asked_here and inputs._asked_here[0][:2] == ((640, 480), 2), inputs._asked_here
        under[0] = 1  # the pointer rests on his own panel: no question, and nothing to click
        for call in (inputs._click_prompt, inputs._here):
            try:
                call()
            except ToolError as e:
                assert "my own display" in str(e), e
            else:
                raise AssertionError("he would click on his own display")
    finally:
        windows.list_open_windows, windows.is_own_hud, inputs._pointer, inputs._owner = real
        inputs._asked_here.clear()


def test_not_unless_asked() -> None:
    """The model reaches for these on plain talk now and then; such a call is dropped, not even asked about."""
    for tool, request, wanted in (
        ("mouse_click", "click the subscribe button", True), ("mouse_click", "double-click the file", True), ("mouse_click", "open the File menu", True),
        ("mouse_click", "tick the remember me box", True), ("mouse_click", "what do you think about mice?", False), ("mouse_click", "tell me a joke", False),
        ("mouse_scroll", "scroll down a bit", True), ("mouse_scroll", "go to the bottom of the page", True), ("mouse_scroll", "page down", True),
        ("mouse_scroll", "what's up?", False), ("mouse_scroll", "I'm feeling down today", False),
        ("type_text", "type hello world", True), ("type_text", "say hi to Sanjay", False),
    ):
        assert agent._uncalled_for([tool], request) is (not wanted), (tool, request)


def test_claims_without_a_tool() -> None:
    """Replies that say something was done: held back unless a tool really ran."""
    for reply in ("YouTube's open, sir.", "Spotify is up.", "Of course, sir. Gmail is open.", "Clicking it now, sir.", "I've clicked the button, sir.", "Scrolling down, sir.", "I'll click that for you."):
        assert agent.ACTION_OPENERS.match(reply), reply
    for reply in ("What's up, sir?", "All systems are running smoothly, sir.", "Not much is up, sir.", "It's up to you, sir.", "My guard is up, sir.", "Life's up and down, sir.",
                  "That's open to debate, sir.", "Click bait, I'd say, sir."):
        assert not agent.ACTION_OPENERS.match(reply), reply


if __name__ == "__main__":
    bad = failures()
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and name != "test_choosing_what_was_meant":
            try:
                fn()
            except AssertionError as e:
                bad.append(f"{name}: {e}")
    print("\n".join(bad))
    print("ALL GOOD" if not bad else f"{len(bad)} FAILED")
    sys.exit(1 if bad else 0)
