"""Keyboard and mouse control, for real: the actual tools type, press, click and scroll — in a small window of their
own (_sandbox_window.py), which reports everything that happens to it. Nothing is typed or clicked anywhere else:
every action names that window, and the tools refuse to act unless it really is in front.

Not collected by pytest — it takes the keyboard and the pointer for about fifteen seconds, so run it when you are not
typing:

    uv run python tests/input_check.py [--browser]

    --browser   also open a local test page in your default browser (only if a browser window is already open), type
                into it and click its button through the same tools, then close that tab again

It also shows the approval step: each action goes through the tool registry exactly as in the assistant, the question
he would ask is printed, and one action is declined to prove that "no" means nothing happens.
"""

from __future__ import annotations

import asyncio
import ctypes
import http.server
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from _isolate import TMP  # (first: scratch settings, as for every test)

for _s in (sys.stdout, sys.stderr):
    _s.reconfigure(encoding="utf-8", errors="replace")

import win32gui
from loguru import logger

logger.remove()

from jarvis.tools import windows
from jarvis.tools.all import registry

HERE = Path(__file__).parent
TITLE = "Jarvis input test"
EVENTS = TMP / "events.jsonl"
asked: list[str] = []
answer = [True]
allowed = [TITLE]  # he gets a yes only for a question that names one of these: nothing of yours is typed into or clicked
wander: list[tuple[int, int]] = []  # where the pointer goes while he waits for the answer — as when you reach for Confirm
went: list[tuple[int, int]] = []  # … and where it then really was
bad = 0


async def confirm(_id: str, prompt: str) -> bool:
    asked.append(prompt)
    yes = answer[0] and any(name in prompt for name in allowed)
    print(f"      he asks: {prompt}   → {'yes' if yes else 'no'}")
    if wander:
        ctypes.windll.user32.SetCursorPos(*wander.pop())
        went.append(win32gui.GetCursorPos())
    return yes


registry.confirm_handler = confirm


def events() -> list[dict]:
    return [json.loads(x) for x in EVENTS.read_text(encoding="utf-8").splitlines()] if EVENTS.exists() else []


def last(kind: str, **match) -> dict | None:
    xs = [e for e in events() if e["kind"] == kind and all(e.get(k) == v for k, v in match.items())]
    return xs[-1] if xs else None


def check(label: str, cond: bool, detail: object = "") -> None:
    global bad
    bad += not cond
    print(f"{'ok ' if cond else 'BAD'} {label}" + (f"   {detail}" if detail != "" and not cond else ""), flush=True)


async def do(tool: str, **args) -> tuple[bool, str]:
    out = await registry.run(tool, args)
    await asyncio.sleep(0.35)  # let the window react and write its log
    return out.ok, out.content


async def sandbox() -> None:
    hwnd = last("ready")["hwnd"]
    n = len(asked)
    ok, text = await do("type_text", text="hello world 123", window=TITLE)
    check("type_text: approval asked, naming the text and the window", len(asked) == n + 1 and asked[-1] == f"Type “hello world 123” into {TITLE}?", asked[-1:])
    check("type_text: brought the window to the front and typed", ok and win32gui.GetForegroundWindow() == hwnd and (last("line") or {}).get("text") == "hello world 123", (text, last("line")))
    ok, text = await do("press_keys", combo="ctrl+a", window=TITLE)
    check("press_keys: asked in words that can be spoken", asked[-1] == f"Press Control A in {TITLE}?", asked[-1])
    ok, text = await do("type_text", text="Typed by Jarvis: ümlaut, ₹ and ‘quotes’!", press_enter=True, window=TITLE)
    check("type_text: symbols and Enter", ok and (last("enter") or {}).get("text") == "Typed by Jarvis: ümlaut, ₹ and ‘quotes’!", (text, last("enter")))
    ok, text = await do("press_keys", combo="ctrl+shift+k", window=TITLE)
    check("press_keys: a three-key shortcut", ok and (last("shortcut") or {}).get("combo") == "Ctrl+Shift+K", (text, last("shortcut")))

    answer[0] = False
    before = len(events())
    ok, text = await do("type_text", text="THIS MUST NOT APPEAR", window=TITLE)
    check("declined: nothing is typed, and the tool says so", not ok and text.startswith("NOT DONE") and not any("MUST NOT" in json.dumps(e) for e in events()[before:]), text)
    ok, text = await do("mouse_click", target="Subscribe button", window=TITLE)
    check("declined: nothing is clicked", not ok and last("click", on="Subscribe") is None, text)
    answer[0] = True

    ok, text = await do("mouse_click", target="Subscribe button", window=TITLE)
    check("mouse_click: asked, naming the button as it is labelled", asked[-1] == f"Click “Subscribe” in {TITLE}?", asked[-1])
    check("mouse_click: clicked it", ok and last("click", on="Subscribe") is not None, text)
    ok, text = await do("mouse_click", target="sign in", window=TITLE)
    check("mouse_click: by its words alone", ok and last("click", on="Sign in") is not None, text)
    ok, text = await do("mouse_click", target="the remember me checkbox", window=TITLE)
    check("mouse_click: a checkbox", ok and (last("check") or {}).get("value") is True, text)
    ok, text = await do("mouse_click", target="search box", window=TITLE)
    ok2, text2 = await do("type_text", text="typed after a click", window=TITLE)
    check("click a field, then type into it", ok and ok2 and (last("line") or {}).get("text", "").endswith("typed after a click"), (text, text2, last("line")))
    ok, text = await do("mouse_click", target="row 3", kind="double click", window=TITLE)
    check("mouse_click: double click", ok and last("dblclick") is not None, text)
    ok, text = await do("mouse_click", target="row 2", kind="right click", window=TITLE)
    check("mouse_click: right click", ok and last("rightclick") is not None, text)
    n = len(asked)
    ok, text = await do("mouse_click", target="the purple elephant", window=TITLE)
    check("mouse_click: nothing by that name → no question, and he says what he can see", not ok and len(asked) == n and "Subscribe" in text and "can't find" in text, text)
    clicks = len([e for e in events() if e["kind"] == "click"])
    ok, text = await do("mouse_click", target="alpha", kind="hover", window=TITLE)
    check("mouse_click: hover moves the pointer without clicking, and without asking", ok and len([e for e in events() if e["kind"] == "click"]) == clicks and len(asked) == n, text)
    ok, text = await do("mouse_click", window=TITLE)
    check("mouse_click: no target = where the pointer is (now on Alpha)", ok and len([e for e in events() if e["kind"] == "click" and e["on"] == "Alpha"]) >= 1, text)
    on_alpha = len([e for e in events() if e["kind"] == "click" and e["on"] == "Alpha"])
    ok, text = await do("mouse_click", target="Click", window=TITLE)  # how the model words a bare "Click."
    check("mouse_click: a target that only says 'click' is no target either", ok and asked[-1].startswith("Click where the pointer is") and len([e for e in events() if e["kind"] == "click" and e["on"] == "Alpha"]) == on_alpha + 1, (text, asked[-1]))
    left, top, _right, _bottom = win32gui.GetWindowRect(hwnd)
    wander.append((left + 90, top + 14))  # onto the title bar while he waits for the yes
    was = win32gui.GetCursorPos()
    ok, text = await do("mouse_click", window=TITLE)
    check("mouse_click: the pointer wandered off while he asked — he clicks where it was", ok and bool(went) and went[-1] != was and len([e for e in events() if e["kind"] == "click" and e["on"] == "Alpha"]) == on_alpha + 2, (text, was, went))

    n = len(asked)
    ok, text = await do("mouse_scroll", direction="down", amount="normal", window=TITLE)
    down = (last("scroll") or {}).get("value", 0)
    check("mouse_scroll: down — and without asking", ok and len(asked) == n and down > 0, (text, last("scroll")))
    ok, text = await do("mouse_scroll", direction="down", amount="all the way", window=TITLE)
    bottom = (last("scroll") or {}).get("value", 0)
    check("mouse_scroll: all the way down", ok and bottom > down, (text, bottom, down))
    ok, text = await do("mouse_scroll", direction="up", amount="a little", window=TITLE)
    check("mouse_scroll: up a little", ok and 0 < (last("scroll") or {}).get("value", 0) < bottom, (text, last("scroll")))
    ok, text = await do("mouse_scroll", direction="up", amount="all the way", window=TITLE)
    check("mouse_scroll: back to the top", ok and (last("scroll") or {}).get("value", 1) == 0, (text, last("scroll")))

    ok, text = await do("window_action", action="minimize", name=TITLE)
    ok2, text2 = await do("mouse_click", target="Send message", window=TITLE)
    check("a minimised window is brought up first, then clicked", ok and ok2 and last("click", on="Send message") is not None and "minimised" in asked[-1], (text2, asked[-1]))


async def behind_his_panel() -> None:
    """A request typed into Jarvis' own panel is about the window behind it. A stand-in for his HUD (a window with his
    title) takes the keyboard; the keys and the click must go to the test window — an ordinary one this time."""
    from jarvis.llm import context

    log_b, log_hud = TMP / "behind.jsonl", TMP / "hud.jsonl"
    b = subprocess.Popen([sys.executable, str(HERE / "_sandbox_window.py"), str(log_b), "200", "160", "40", TITLE, "plain"])  # noqa: ASYNC220
    hud = None
    try:
        hwnd_b = await _ready(log_b)
        windows._force_foreground(hwnd_b)
        hud = subprocess.Popen([sys.executable, str(HERE / "_sandbox_window.py"), str(log_hud), "900", "160", "40", windows.OWN_TITLE])  # noqa: ASYNC220
        hwnd_hud = await _ready(log_hud)
        windows._force_foreground(hwnd_hud)
        await asyncio.sleep(0.4)
        in_front = win32gui.GetForegroundWindow() == hwnd_hud and windows.is_own_hud(hwnd_hud)
        check("his panel (a stand-in) has the keyboard", in_front, win32gui.GetWindowText(win32gui.GetForegroundWindow()))
        if not in_front:
            return
        check("the model is told about the window behind his panel", context.active_window_title() == TITLE, context.active_window_title())
        ok, text = await do("type_text", text="typed past his own panel")
        lines_b = [e.get("text") for e in _read(log_b) if e["kind"] == "line"]
        check("type_text with his panel in front: asked about, and typed into, the window behind it", ok and asked[-1] == f"Type “typed past his own panel” into {TITLE}?" and lines_b[-1:] == ["typed past his own panel"], (text, asked[-1], lines_b[-1:]))
        windows._force_foreground(hwnd_hud)
        await asyncio.sleep(0.3)
        ok, text = await do("mouse_click", target="Subscribe button", window=windows.OWN_TITLE)  # the model names him when his title is all it has
        check("mouse_click naming Jarvis himself: the window behind him", ok and any(e["kind"] == "click" and e["on"] == "Subscribe" for e in _read(log_b)), (text, asked[-1]))
        check("nothing reached his own panel", not any(e["kind"] in ("line", "click", "area") for e in _read(log_hud)), [e for e in _read(log_hud) if e["kind"] != "ready"][:3])
    finally:
        for p in (b, hud):
            if p is not None and p.poll() is None:
                p.terminate()


def _read(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


async def _ready(path: Path) -> int:
    t0 = time.time()
    while not any(e["kind"] == "ready" for e in _read(path)) and time.time() - t0 < 20:
        await asyncio.sleep(0.1)
    return next(e["hwnd"] for e in _read(path) if e["kind"] == "ready")


PAGE = """<!doctype html><meta charset=utf-8><title>Jarvis input test page</title>
<body style="font:20px sans-serif;margin:3em;background:#0b1620;color:#bfefff">
<h1>Jarvis input test page</h1><p>This tab closes by itself.</p>
<input id=q aria-label="Search box" placeholder="Search box" style="font:inherit;width:24em"> <button id=b>Send it</button>
<p><a href="#" id=l>Learn more</a></p><div style="height:3000px"></div>
<script>
const say = (kind, extra) => fetch('/event', {method: 'POST', body: JSON.stringify({kind, ...extra})});
q.addEventListener('input', () => say('input', {text: q.value}));
b.addEventListener('click', () => say('click', {on: 'Send it'}));
l.addEventListener('click', (e) => { e.preventDefault(); say('click', {on: 'Learn more'}); });
addEventListener('scroll', () => say('scroll', {y: Math.round(scrollY)}));
say('loaded', {});
</script>"""


async def browser() -> None:
    """The same tools against a real browser: a local page that reports what is typed and clicked."""
    seen: list[dict] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(PAGE.encode())

        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *a):
            pass

    try:
        windows.find_window("browser")
    except Exception:  # noqa: BLE001
        print("-- no browser window is open: skipping the browser part (it would have to start your browser)")
        return
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ok, text = await do("open_url", url=f"http://127.0.0.1:{server.server_address[1]}/")
    t0 = time.time()
    while not any(e["kind"] == "loaded" for e in seen) and time.time() - t0 < 15:
        await asyncio.sleep(0.2)
    check("browser: open_url opened the page", ok and any(e["kind"] == "loaded" for e in seen), text)
    await asyncio.sleep(0.8)
    try:
        w = windows.find_window("browser")
        check("browser: 'the browser' is the window showing the page", "Jarvis input test page" in w.title, windows.spoken_name(w))
        if "Jarvis input test page" not in w.title:
            return  # another tab or window is in front: touch nothing
        allowed.append(windows.spoken_name(w))
        ok, text = await do("mouse_click", target="search box", window="browser")
        check("browser: click a field on a web page", ok, text)
        ok, text = await do("type_text", text="hello from Jarvis", window="browser")
        await asyncio.sleep(0.5)
        check("browser: type into it", ok and any(e["kind"] == "input" and e["text"] == "hello from Jarvis" for e in seen), (text, [e for e in seen if e["kind"] == "input"][-1:]))
        ok, text = await do("mouse_click", target="Send it button", window="browser")
        await asyncio.sleep(0.5)
        check("browser: click a button on a web page", ok and any(e["kind"] == "click" and e["on"] == "Send it" for e in seen), text)
        ok, text = await do("mouse_click", target="learn more link", window="browser")
        await asyncio.sleep(0.5)
        check("browser: click a link", ok and any(e["kind"] == "click" and e["on"] == "Learn more" for e in seen), text)
        ok, text = await do("mouse_scroll", direction="down", amount="a lot", window="browser")
        await asyncio.sleep(0.8)
        check("browser: scroll the page", ok and any(e["kind"] == "scroll" and e["y"] > 200 for e in seen), (text, [e for e in seen if e["kind"] == "scroll"][-1:]))
    finally:
        w = windows.find_window("browser")
        if "Jarvis input test page" in w.title and win32gui.GetForegroundWindow() == w.hwnd:
            await do("press_keys", combo="ctrl+w", window="browser")  # close our tab — only if it is the one in front
        server.shutdown()


async def main() -> None:
    before = win32gui.GetForegroundWindow()
    proc = subprocess.Popen([sys.executable, str(HERE / "_sandbox_window.py"), str(EVENTS), "200", "160", "90"])  # noqa: ASYNC220
    try:
        t0 = time.time()
        while not last("ready") and time.time() - t0 < 20:
            await asyncio.sleep(0.1)
        await sandbox()
        proc.terminate()  # it stays on top of everything: out of the way before the next part
        await asyncio.sleep(0.5)
        await behind_his_panel()
        await asyncio.sleep(0.5)
        if "--browser" in sys.argv:
            await browser()
    finally:
        if proc.poll() is None:
            proc.terminate()
        if before and win32gui.IsWindow(before):
            try:
                windows._force_foreground(before)  # hand the user their window back
            except Exception:  # noqa: BLE001, S110
                pass
    print("ALL GOOD" if not bad else f"{bad} FAILED")


asyncio.run(main())
sys.exit(1 if bad else 0)
