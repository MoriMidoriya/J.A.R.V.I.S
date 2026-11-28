"""Finding something on screen by what it is called — for "click the Subscribe button" (tools/inputs.py).

Windows UI Automation: every button, link, tab, field and menu item of a window with its name, kind and place on
screen, read in one cross-process call. That is the same information a screen reader uses: exact, and it knows a
button from a label. Ordinary Windows programs give it freely. Browsers do not — a Chromium browser describes its page
only while it believes an assistive tool is running (see tools/_ocr.py, the fallback) — and games, video and
canvas-drawn apps have nothing but pixels.

`pick()` — choosing the element that was meant — is separate from the COM part and pure, so it can be tested without
a screen.
"""

from __future__ import annotations

import contextlib
import ctypes
import re
import time
from dataclasses import dataclass

from loguru import logger
from rapidfuzz import fuzz

# UIA control type id → what people call it
_KINDS = {
    50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link", 50006: "image", 50007: "listitem", 50008: "list", 50009: "menu",
    50010: "menubar", 50011: "menuitem", 50013: "radiobutton", 50018: "tab", 50019: "tabitem", 50020: "text", 50021: "toolbar", 50023: "tree", 50024: "treeitem",
    50025: "custom", 50026: "group", 50028: "datagrid", 50029: "dataitem", 50030: "document", 50031: "splitbutton", 50032: "window", 50033: "pane", 50034: "header",
    50035: "headeritem", 50036: "table", 50037: "titlebar",
}
CLICKABLE = frozenset({"button", "checkbox", "combobox", "edit", "link", "listitem", "menuitem", "radiobutton", "tabitem", "treeitem", "splitbutton", "dataitem", "headeritem"})
_CONTAINERS = frozenset({"window", "pane", "document", "list", "menu", "menubar", "toolbar", "tab", "tree", "table", "titlebar", "header", "datagrid", "group"})
# a word in the request that says what kind of thing is meant → the kinds it may be
_HINTS = {
    "button": {"button", "splitbutton"}, "link": {"link"}, "tab": {"tabitem"}, "menu": {"menuitem"}, "option": {"menuitem", "listitem", "radiobutton"},
    "checkbox": {"checkbox"}, "box": {"edit", "combobox", "checkbox"}, "field": {"edit", "combobox"}, "bar": {"edit", "combobox"}, "input": {"edit", "combobox"},
    "icon": {"button", "image"}, "item": {"listitem", "treeitem", "menuitem", "dataitem"}, "dropdown": {"combobox"}, "entry": {"listitem", "treeitem", "dataitem"},
}
_FILLER = frozenset(["the", "a", "an", "on", "in", "at", "of", "to", "that", "this", "which", "one", "says", "saying", "labelled", "labeled", "called", "named", "marked", "with", "for", "my"])
# With these, the kind is the point: "the search box" is a field, not a button that happens to be called "Search tabs".
_STRICT = frozenset({"box", "field", "bar", "input", "dropdown", "checkbox"})
MATCH_MIN = 75.0


@dataclass(frozen=True)
class Element:
    name: str
    kind: str
    rect: tuple[int, int, int, int]  # left, top, right, bottom — screen pixels

    @property
    def centre(self) -> tuple[int, int]:
        return (self.rect[0] + self.rect[2]) // 2, (self.rect[1] + self.rect[3]) // 2


# "text box" is a field, not something called "text": two-word kinds, folded into one hint word before matching
_PHRASES = (("text box", "field"), ("text field", "field"), ("input box", "field"), ("edit box", "field"), ("check box", "checkbox"), ("drop down", "dropdown"), ("combo box", "dropdown"))


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s.lower()).split())


def _name_score(name: str, words: list[str]) -> float:
    n, t = _norm(name), " ".join(words)
    if not n or not t:
        return 0.0
    if n == t:
        return 100.0
    nw = n.split()
    if n.startswith(t + " ") or n.endswith(" " + t):
        return 93.0 - min(8, len(nw) - len(words))
    if all(w in nw for w in words):
        return 88.0 - min(10, len(nw) - len(words))
    if len(t) >= 4 and t in n:
        return 82.0 - min(8, (len(n) - len(t)) // 8)
    whole = fuzz.ratio(n, t)
    if whole >= 85:
        return whole - 3
    if all(len(w) >= 4 and max((fuzz.ratio(w, x) for x in nw), default=0) >= 85 for w in words):
        return 80.0 - min(8, len(nw) - len(words))
    return 0.0


def pick(elements: list[Element], target: str) -> tuple[Element, int] | None:
    """The element a spoken target means ("the Subscribe button", "search box", "sign in") and how many others fit as
    well — or None if nothing on screen is called that."""
    said = _norm(target)
    for phrase, hint in _PHRASES:
        said = said.replace(phrase, hint)
    words = [w for w in said.split() if w not in _FILLER]
    if not words:
        return None
    hinted: set[str] = set().union(*(_HINTS[w] for w in words if w in _HINTS)) if any(w in _HINTS for w in words) else set()
    plain = [w for w in words if w not in _HINTS]  # "the subscribe button" → subscribe
    strict = any(w in _STRICT for w in words)
    scored: list[tuple[float, int, Element]] = []
    for i, e in enumerate(elements):
        if e.kind in _CONTAINERS and e.kind not in hinted:
            continue
        s = max(_name_score(e.name, words), _name_score(e.name, plain) if plain and (e.kind in hinted or not strict) else 0.0)
        if s <= 0 and hinted and not plain and e.kind in hinted:
            s = 78.0  # "the text box", "the dropdown": named by its kind alone — the first one there is
        if s <= 0:
            continue
        s += 6 if e.kind in hinted else 4 if e.kind in CLICKABLE else 0
        if len(e.name) > 60:
            s -= 15  # a paragraph that happens to contain the words
        scored.append((s, i, e))
    if not scored:
        return None
    best = max(s for s, _i, _e in scored)
    if best < MATCH_MIN:
        return None
    top = sorted((x for x in scored if x[0] >= best - 2), key=lambda x: x[1])  # equally good: the first on the page
    return top[0][2], len(top)


def clickable_names(elements: list[Element], limit: int = 14) -> str:
    """A few things that could be clicked, for the message when the one asked for was not found."""
    seen: list[str] = []
    for e in elements:
        name = " ".join(e.name.split())
        if e.kind in CLICKABLE and 1 < len(name) <= 40 and name not in seen:
            seen.append(name)
        if len(seen) >= limit:
            break
    return ", ".join(seen)


_gen = None


def _uia_module():
    global _gen
    if _gen is None:
        import comtypes.client

        comtypes.client.GetModule("UIAutomationCore.dll")  # generated once, then imported from comtypes' cache
        from comtypes.gen import UIAutomationClient

        _gen = UIAutomationClient
    return _gen


def per_monitor_dpi() -> None:
    """Screen coordinates in real pixels for this thread — UI Automation rectangles and the pointer then agree,
    whatever the display scaling (this laptop runs at 175 %)."""
    with contextlib.suppress(Exception):
        ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))


@contextlib.contextmanager
def _automation():
    """UI Automation for the calling thread (tools run in worker threads; each needs COM of its own)."""
    import comtypes
    import comtypes.client

    initialised = False
    with contextlib.suppress(OSError):  # already initialised in this thread (another model): fine, use it
        comtypes.CoInitializeEx()
        initialised = True
    try:
        mod = _uia_module()
        yield mod, comtypes.client.CreateObject(mod.CUIAutomation, interface=mod.IUIAutomation)
    finally:
        if initialised:
            comtypes.CoUninitialize()


def _read(hwnd: int, limit: int) -> list[Element]:
    with _automation() as (mod, uia):
        root = uia.ElementFromHandle(hwnd)
        cache = uia.CreateCacheRequest()
        for prop in (mod.UIA_NamePropertyId, mod.UIA_ControlTypePropertyId, mod.UIA_BoundingRectanglePropertyId, mod.UIA_IsOffscreenPropertyId, mod.UIA_IsEnabledPropertyId):
            cache.AddProperty(prop)
        named = uia.CreateNotCondition(uia.CreatePropertyCondition(mod.UIA_NamePropertyId, ""))
        found = root.FindAllBuildCache(mod.TreeScope_Descendants, uia.CreateAndCondition(uia.ControlViewCondition, named), cache)
        out: list[Element] = []
        for i in range(min(found.Length, limit)):
            e = found.GetElement(i)
            try:
                if e.CachedIsOffscreen or not e.CachedIsEnabled:
                    continue
                r = e.CachedBoundingRectangle
                if r.right - r.left < 3 or r.bottom - r.top < 3:
                    continue
                out.append(Element(str(e.CachedName), _KINDS.get(int(e.CachedControlType), "custom"), (int(r.left), int(r.top), int(r.right), int(r.bottom))))
            except Exception:  # noqa: BLE001, S112 — one odd element must not lose the rest
                continue
        return out


def scroll_area(hwnd: int, horizontal: bool = False) -> tuple[int, int, int, int] | None:
    """The largest part of a window that scrolls (the page, the list, the document) — where the wheel has to be.
    None if the window names none (then the middle of the window is the best guess)."""
    per_monitor_dpi()
    try:
        with _automation() as (mod, uia):
            way = mod.UIA_ScrollHorizontallyScrollablePropertyId if horizontal else mod.UIA_ScrollVerticallyScrollablePropertyId
            cache = uia.CreateCacheRequest()
            for prop in (mod.UIA_BoundingRectanglePropertyId, mod.UIA_IsOffscreenPropertyId, way):
                cache.AddProperty(prop)
            found = uia.ElementFromHandle(hwnd).FindAllBuildCache(mod.TreeScope_Subtree, uia.CreatePropertyCondition(mod.UIA_IsScrollPatternAvailablePropertyId, True), cache)
            best: tuple[int, tuple[int, int, int, int]] | None = None
            for i in range(min(found.Length, 400)):
                e = found.GetElement(i)
                try:
                    if e.CachedIsOffscreen or not e.GetCachedPropertyValue(way):
                        continue
                    r = e.CachedBoundingRectangle
                    area = (int(r.right) - int(r.left)) * (int(r.bottom) - int(r.top))
                    if area > 400 and (best is None or area > best[0]):
                        best = (area, (int(r.left), int(r.top), int(r.right), int(r.bottom)))
                except Exception:  # noqa: BLE001, S112
                    continue
            return best[1] if best else None
    except Exception as e:  # noqa: BLE001 — a window that will not be read is not a reason to fail a scroll
        logger.debug("no scroll area from ui automation: {}", e)
        return None


def elements(hwnd: int, limit: int = 6000) -> list[Element]:
    """Everything with a name that is visible in this window, in page order. May be next to nothing: a browser describes
    its page only when it believes an assistive tool is running — which is why tools/_ocr.py exists."""
    per_monitor_dpi()
    t0 = time.perf_counter()
    try:
        out = _read(hwnd, limit)
    except Exception as e:  # noqa: BLE001 — a window that will not be read: let the caller try another way
        logger.debug("ui automation failed: {}", e)
        out = []
    logger.debug("ui automation: {} named elements in {:.0f} ms", len(out), (time.perf_counter() - t0) * 1000)
    return out
