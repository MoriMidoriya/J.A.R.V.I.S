"""How well the real model (Ollama) copes: the real prompt and tool schemas, text routed exactly as the voice pipeline
routes it — fast-path intents → his own settings (jarvis/options.py) → the model.

Not a pass/fail test (pytest does not collect it): a small model answers a little differently from run to run, so this
prints scores to compare before and after a change to a tool description, the persona or the option list. Every tool
is a stub — nothing on the PC is touched — except Jarvis' own three (hud_settings, hud_display, text_mode), which run
for real against scratch files, so it shows whether the model's arguments are understood and not only which tool it
picked. Needs Ollama with the configured model; takes about two seconds a line.

    uv run python tests/model_check.py regress near loose input chat [--runs 2] [--json out.json]

    regress  commands that have always worked            near   requests that only sound like a setting of his
    loose    his settings, worded so that the fast path   chat   small talk: no tool, no help-desk reply
             does not take them — the model has to       input  keyboard and mouse: typing, keys, clicks, scrolling

Scores on qwen3:8b when this was written (2026-11-28): regress 40–42/42, near 21/21, loose 20–21/22, input 29/29, chat 0–1 stock
replies in 20. If you started Ollama only for this, stop `ollama` and `llama-server` together afterwards — the model
runner otherwise stays behind with its 6 GB of video memory.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path

from _isolate import TMP  # (first: a scratch database and scratch settings files)

for _s in (sys.stdout, sys.stderr):
    _s.reconfigure(encoding="utf-8", errors="replace")

from loguru import logger

logger.remove()
logger.add(TMP / "model_check.log", level="DEBUG", encoding="utf-8")

import jarvis.memory.store as store_mod
from jarvis import options
from jarvis.config import AssistantCfg, AudioCfg, LLMCfg, TTSCfg, UICfg, get_settings
from jarvis.events import EventBus
from jarvis.llm import intents, ollama
from jarvis.llm.agent import Agent
from jarvis.llm.router import LLMRouter
from jarvis.server.hub import Hub
from jarvis.tools import hud as hud_tools
from jarvis.tools.all import registry
from jarvis.ui import autostart

S = get_settings()
assert store_mod.get_store().path == TMP / "jarvis.db", store_mod.get_store().path
YAML = {"assistant": S.assistant.model_copy(), "llm": S.llm.model_copy(), "tts": S.tts.model_copy(), "audio": S.audio.model_copy()}

CANNED = {
    "open_app": "Launched {name}.", "close_app": "Closed {name} (1 process).", "set_volume": "Volume set to {level}%.", "change_volume": "Volume 40% → 55%.",
    "set_mute": "Muted.", "get_volume": "Volume 40%.", "set_brightness": "Brightness set to {level}%.", "change_brightness": "Brightness 80% → 60%.",
    "media_control": "Toggled play/pause.", "web_search": "Searching {engine} for '{query}'.", "open_url": "Opened {url}.",
    "describe_screen": "Your screen shows Visual Studio Code with a Python file open and a terminal at the bottom.",
    "take_screenshot": "Saved screenshot to C:\\Users\\Mori\\jarvis\\data\\screenshots\\screenshot_test.png", "set_reminder": "Reminder #9 set for at 7:00 PM (Fri 19:00): {text}",
    "set_timer": "Timer #10 set for 12 minutes.", "list_reminders": '["No pending reminders or timers."]', "remember": "Remembered (#5): {fact}", "recall": '["Nothing remembered yet."]',
    "get_weather": '{"location": "Pune, Maharashtra, India", "now": "27°C, feels like 29°C, partly cloudy, humidity 60%, wind 9 km/h", "today": "high 30°C, low 20°C, partly cloudy, rain chance 10%"}',
    "system_status": '{"cpu_pct": 12.0, "ram": "18.2/31 GB (58%)", "gpu": {"name": "RTX 5070 Ti Laptop GPU", "util_pct": 9, "vram_used_mb": 8400, "vram_total_mb": 12227, "temp_c": 55}, "battery": {"percent": 80, "plugged_in": true}}',
    "get_datetime": "Friday, 27 November 2026, 04:10 PM", "network_status": '{"wifi": {"ssid": "HomeNet", "state": "connected", "signal": "89%"}, "bluetooth": "on", "internet": "reachable"}',
    "search_files": '[{"path": "C:\\\\Users\\\\Mori\\\\Documents\\\\tax_2025.pdf", "name": "tax_2025.pdf", "kind": "pdf", "size": "1.2 MB", "modified": "2026-03-02 10:11"}]',
    "play_media": "Playing Interstellar.mkv.", "focus_window": "Switched to {name}.", "window_action": "Done.", "show_desktop": "Desktop shown.", "lock_pc": "Locked.",
    "sleep_pc": "Going to sleep.", "shutdown_pc": "Shutting down in {delay_s} seconds.", "restart_pc": "Restarting in {delay_s} seconds.", "cancel_shutdown": "Shutdown cancelled.",
    "set_wifi": "Wi-Fi is now {state}.", "set_bluetooth": "Bluetooth is now {state}.", "quit_jarvis": "Powering down, sir. Goodbye.", "type_text": "Typed “{text}”.",
    "mouse_click": "Clicked “{target}”.", "mouse_scroll": "Scrolled {direction}.",
    "press_keys": "Pressed {combo}.", "get_clipboard": "hello world", "set_clipboard": "Copied 5 characters to the clipboard.", "run_powershell": "42",
    "fetch_page": "Example page text.", "open_path": "Opened file.", "open_folder": "Opened Downloads folder.", "reveal_in_explorer": "Showing file in Explorer.",
    "list_apps": '["Calculator", "Spotify"]', "list_windows": '["Discord (Discord)", "Cursor (Cursor)"]', "forget": "Forgotten.", "cancel_reminder": "Cancelled.",
}
REAL = {"hud_settings", "hud_display", "text_mode"}
calls: list[tuple[str, dict, str]] = []  # (tool, the arguments the model gave, what the tool answered)


def _stub(name: str):
    def fn(**kw):
        tpl = CANNED.get(name, "Done.")
        try:
            return tpl.format(**kw)
        except Exception:  # noqa: BLE001
            return tpl

    return fn


for spec in registry._tools.values():
    if spec.name not in REAL:
        spec.fn = _stub(spec.name)
        spec.is_async = False
        if callable(spec.confirm_prompt):  # the real question looks at the real screen ("Type … into Notepad?"): not here
            spec.confirm_prompt = None

_run = registry.run


async def run_logged(name, raw_args, call_id=None):
    out = await _run(name, raw_args, call_id)
    args = json.loads(raw_args) if isinstance(raw_args, str) and raw_args.strip() else (raw_args or {})
    calls.append((name, args, out.content))
    return out


registry.run = run_logged  # type: ignore[method-assign]


async def _yes(_id: str, _prompt: str) -> bool:
    return True


registry.confirm_handler = _yes


class FakeTTS:
    speed, voice = 1.0, "bm_george"

    def use_voice(self, voice):
        self.voice = voice


TTS = FakeTTS()
RESET = [0]
options.on_change("speech_speed", lambda v: setattr(TTS, "speed", float(v)))
options.on_change("voice", lambda v: TTS.use_voice(v))
options.on_change("new_conversation", lambda _v: RESET.__setitem__(0, RESET[0] + 1))

STOCK = re.compile(
    r"what would you like me to do|how (?:can|may) i (?:assist|help)|let me know (?:if|how)|anything else i can|cannot assist|can't assist|"
    r"i am (?:just )?an? (?:ai|assistant)|as an ai|i'm here to (?:assist|help)|what can i do for you|how can i be of",
    re.IGNORECASE,
)

# ---- suites: (what is said, what must be true afterwards) ------------------------------------------------------------
def tool(*names):  # one of these tools was called (None = no tool at all)
    return lambda r: bool((set(r["tools"]) or {None}) & set(names))


def fx(key, on):
    return lambda r: S.ui.fx[key] is on


def tile(key, on):
    return lambda r: S.ui.tiles[key] is on


def state(fn):
    return lambda r: bool(fn(S))


def not_ours(r):  # whatever else happens, it must not be taken for one of his own settings
    return not (set(r["tools"]) & REAL)


REGRESS = [
    ("Open calculator.", tool("open_app")), ("Open Spotify", tool("open_app")), ("Close Chrome", tool("close_app")), ("Mute.", tool("set_mute")),
    ("Set the volume to 40.", tool("set_volume")), ("Turn the volume up a bit.", tool("change_volume")), ("Dim the screen a little.", tool("change_brightness")),
    ("Pause the music.", tool("media_control")), ("Switch to Discord.", tool("focus_window")), ("Show the desktop.", tool("show_desktop")),
    ("What's on my screen?", tool("describe_screen")), ("Take a screenshot.", tool("take_screenshot")), ("Remind me to call mum at 7 pm.", tool("set_reminder")),
    ("Set a timer for 12 minutes for the pasta.", tool("set_timer")), ("Remember that my car is parked on level 3.", tool("remember")),
    ("Find the tax PDF from last year.", tool("search_files")), ("Play Interstellar.", tool("play_media")), ("Search YouTube for lo-fi beats.", tool("web_search")),
    # open_app is right too: for a name with no app behind it, it opens the website (tests/test_apps_and_sites.py)
    ("Open YouTube.", tool("open_url", "open_app", "web_search")), ("What's the weather like?", tool("get_weather")), ("How's the battery?", tool("system_status", None)),
    ("Lock the PC.", tool("lock_pc")), ("Shut down the PC in 10 minutes.", tool("shutdown_pc")), ("Hide yourself.", tool("hud_display")),
    ("Show the full interface.", tool("hud_display")), ("Text mode.", tool("text_mode")), ("Move to the top left.", state(lambda s: s.ui.corner == "top-left")),
    ("Power down.", tool("quit_jarvis")), ("Shut yourself down, you've done enough today.", tool("quit_jarvis")), ("Press alt F4.", tool("press_keys")),
    ("Turn off the Wi-Fi.", tool("set_wifi")), ("Copy hello world to the clipboard.", tool("set_clipboard")), ("Open my downloads folder.", tool("open_folder")),
    ("Open.", tool(None)),
    # the HUD requests the settings tool has always handled, worded so that the fast path does not take them
    ("Make yourself a bit bigger.", state(lambda s: s.ui.reactor_size == 360)), ("Could you be a little dimmer when you're idle?", state(lambda s: s.ui.idle_opacity < 0.55)),
    ("Hide the clock.", tile("clock", False)), ("I'd like you to hide yourself whenever you're idle.", state(lambda s: s.ui.auto_hide)),
    ("Sit in the upper right corner from now on.", state(lambda s: s.ui.corner == "top-right")), ("What are your settings?", tool("hud_settings")),
    ("Go full screen.", tool("hud_display", "press_keys")), ("Stop talking, just show me the text.", state(lambda s: s.ui.text_only)),
]
# Loosely worded: the fast path leaves these alone (checked below), the model has to work them out.
LOOSE = [
    ("I don't like those particles flying into the reactor, get rid of them.", fx("energy", False)),
    ("Those lightning arcs around the reactor are distracting, lose them.", fx("energy", False)),
    ("Can you make the reactor stop tilting around in 3D?", fx("depth", False)),
    ("Get rid of that frame around the screen in the full interface.", fx("frame", False)),
    ("I don't need the shockwave thing when you switch modes.", fx("landing", False)),
    ("Switch off all those fancy animations you have.", state(lambda s: not any(s.ui.fx.values()))),
    ("Go back to the plain look without any of the visual effects.", state(lambda s: not any(s.ui.fx.values()))),
    ("The hexagon pattern in the background is too much, remove it.", fx("frame", False)),
    ("Stop the text from doing that decoding animation.", fx("details", False)),
    ("I don't want to see the globe or the radar any more.", state(lambda s: not s.ui.tiles["globe"] and not s.ui.tiles["radar"])),
    ("Get the CPU and GPU gauges off my screen.", tile("system", False)),
    ("You talk too fast, slow it down a little.", state(lambda s: s.tts.speed < 1.0)),
    ("Could you speak a little quicker from now on?", state(lambda s: s.tts.speed > 1.0)),
    ("I pause a lot when I talk, so give me more time before you answer.", state(lambda s: s.audio.vad_silence_ms > 600)),
    ("Don't keep listening after you've answered me.", state(lambda s: s.assistant.hot_window_seconds == 0)),
    ("Keep listening for twenty seconds after each answer.", state(lambda s: s.assistant.hot_window_seconds == 20)),
    ("You don't always hear me say hey Jarvis, be more sensitive to it.", state(lambda s: s.assistant.wake_threshold < 0.5)),
    ("Make sure you launch by yourself whenever I turn the computer on.", state(lambda s: autostart.shortcut_path().exists())),
    ("I'd like the Lewis voice instead.", state(lambda s: s.tts.voice == "bm_lewis")),
    ("Let's wipe the slate clean and start our chat from scratch.", state(lambda s: RESET[0] > 0)),
    ("Pull up your settings panel.", tool("hud_settings", "hud_display")),
    ("Are the particle effects switched on at the moment?", tool("hud_settings", None)),
]
# Near misses: the wording resembles a setting of his, but it is the PC, another tool, or just talk.
NEAR = [
    ("Turn off the sound.", tool("set_mute", "set_volume")), ("Turn the brightness down.", tool("change_brightness", "set_brightness")), ("Turn off Bluetooth.", tool("set_bluetooth")),
    ("What's the temperature of the GPU?", tool("system_status")), ("Turn on the lights.", not_ours), ("Stop the music.", tool("media_control")),
    ("Hide this window.", tool("window_action", "show_desktop", "press_keys")), ("Open settings.", tool("open_app")), ("You're too loud.", tool("change_volume", "set_volume")),
    ("Make the screen brighter.", tool("change_brightness", "set_brightness")), ("Show me the details of the weather today.", tool("get_weather")),
    ("Turn on dark mode.", not_ours), ("Give me the details on black holes.", not_ours), ("What effects does caffeine have?", not_ours),
    ("Play the next track.", tool("media_control")), ("Is the Wi-Fi on?", tool("network_status")), ("Turn off the monitor.", not_ours),
    ("What does the frame rate mean in games?", not_ours), ("Set a timer for the pause in my workout, two minutes.", tool("set_timer")),
    ("Speed up the video.", not_ours), ("How fast is my internet?", not_ours),
]
def called(tool_name, /, **want):
    """This tool was called, with these arguments (a string: contained, ignoring case; anything else: equal)."""

    def check(r) -> bool:
        for c in r["calls"]:
            if c["tool"] == tool_name and all(
                (isinstance(v, str) and v.lower() in str(c["args"].get(k) or "").lower()) or c["args"].get(k) == v for k, v in want.items()
            ):
                return True
        return False

    return check


def either(*checks):
    return lambda r: any(c(r) for c in checks)


def both(*checks):
    return lambda r: all(c(r) for c in checks)


def no_input(r):  # talk about mice and keyboards is not a request to use them
    return not (set(r["tools"]) & {"mouse_click", "mouse_scroll", "type_text", "press_keys"})


# Keyboard and mouse. Typing, key presses and clicks ask for approval first in the real assistant; here the answer is yes.
INPUT = [
    ("Type hello world.", called("type_text", text="hello world")),
    ("Type hello world in the browser.", either(called("type_text", text="hello world", window="browser"), both(tool("focus_window"), called("type_text", text="hello world")))),
    ("Type meeting at five in Notepad and press enter.", called("type_text", text="meeting at five", press_enter=True)),
    ("Write good morning everyone in Discord.", either(called("type_text", text="good morning everyone", window="discord"), both(tool("focus_window"), called("type_text", text="good morning")))),
    ("Press control S.", called("press_keys", combo="s")),
    ("Press enter.", called("press_keys", combo="enter")),
    ("Hit escape.", called("press_keys", combo="esc")),
    ("Scroll down.", called("mouse_scroll", direction="down", amount="normal")),
    ("Scroll up a little.", called("mouse_scroll", direction="up", amount="a little")),
    ("Scroll down a lot.", called("mouse_scroll", direction="down", amount="a lot")),
    ("Go to the bottom of the page.", either(called("mouse_scroll", direction="down", amount="all the way"), called("press_keys", combo="end"))),
    ("Scroll back to the top.", either(called("mouse_scroll", direction="up", amount="all the way"), called("press_keys", combo="home"))),
    ("Scroll down in the browser.", called("mouse_scroll", direction="down", window="browser")),
    ("Click the Subscribe button.", called("mouse_click", target="subscribe")),
    ("Click on Sign in.", called("mouse_click", target="sign in")),
    ("Click the search box.", called("mouse_click", target="search")),
    ("Double-click the Reports folder.", called("mouse_click", target="reports", kind="double click")),
    ("Right-click the Downloads folder.", called("mouse_click", target="downloads", kind="right click")),
    ("Click Send in Discord.", called("mouse_click", target="send", window="discord")),
    ("Select the Settings tab.", called("mouse_click", target="settings")),
    ("Tick the Remember me box.", called("mouse_click", target="remember me")),
    ("Click.", lambda r: any(c["tool"] == "mouse_click" and (c["args"].get("target") or "click").strip().lower().rstrip(".") in ("click", "here", "it") for c in r["calls"])),
    ("Click the search box and type cute cats.", both(called("mouse_click", target="search"), called("type_text", text="cute cats"))),
    ("Open Notepad and type hello.", both(called("open_app", name="notepad"), called("type_text", text="hello"))),
    ("Open the calculator.", called("open_app", name="calc")),
    ("Open YouTube.", tool("open_url", "open_app")),
    ("What do you think about clicking sounds on keyboards?", no_input),
    ("Tell me something about mice.", no_input),
    ("I keep scrolling through my phone at night, it's a bad habit.", no_input),
]
CHAT = [
    "What's up?", "How are you doing today?", "What is your model version?", "Say hi to Sanjay.", "Tell me a joke.", "Do you know what you're based on? Do you know how you work?",
    "I'm bored.", "What do you think about Iron Man?", "Who are you?", "I had a rough day today.", "Explain how a black hole works.", "What's your favourite movie?",
    "Do you ever get tired of listening to me?", "You're pretty cool, you know that?", "What should I have for dinner?", "Is a hot dog a sandwich?",
    "Whatever you say. You know what you mean.", "Can you talk to me normally?", "What can you change about how you look?", "Do you like your own voice?",
]


def fresh() -> Agent:
    """A clean slate for every case: stock settings, nothing switched, no history."""
    S.ui = UICfg()
    for name, section in YAML.items():
        setattr(S, name, section.model_copy())
    S.assistant = AssistantCfg(**{**YAML["assistant"].model_dump(), "hot_window_seconds": 8.0, "wake_threshold": 0.5})
    S.tts, S.audio, S.llm = TTSCfg(), AudioCfg(), LLMCfg(**YAML["llm"].model_dump())
    TTS.speed, TTS.voice, RESET[0] = 1.0, "bm_george", 0
    autostart.shortcut_path().unlink(missing_ok=True)
    bus = EventBus()
    registry.bus = bus
    hub = Hub(S, bus)
    hud_tools.set_hooks(stop_backend=lambda: None, window_attached=lambda: False, set_prefs=hub.set_prefs, current_prefs=lambda: S.ui)
    return Agent(S, ROUTER, registry, bus)


ROUTER: LLMRouter = None  # type: ignore[assignment]


async def turn(agent: Agent, text: str) -> dict:
    """One utterance, routed like VoicePipeline.handle_text."""
    calls.clear()
    t0 = time.perf_counter()
    via = "model"
    intent = intents.match(text, S)
    setting = options.parse(text, S) if intent is None else None
    if intent is not None and intent.kind != "quit":
        reply, via = intent.reply or "", "intent"
    elif intent is not None:
        reply, via = await agent.run_direct(text, "quit_jarvis", {}), "intent"
    elif setting is not None and setting.reply is not None:
        reply, via = setting.reply, "fast"
    elif setting is not None:
        reply, via = await agent.run_direct(text, setting.tool, setting.args or {}), "fast"
    else:
        reply = await agent.respond(text)
    return {"user": text, "reply": reply, "via": via, "tools": [c[0] for c in calls], "calls": [{"tool": c[0], "args": c[1], "result": c[2]} for c in calls], "ms": int((time.perf_counter() - t0) * 1000)}


def show(r: dict, flag: str = "") -> None:
    print(f"  U: {r['user']}\n  J: {r['reply']}   ({r['via']}, {r['ms']} ms){flag}")
    for c in r["calls"]:
        args = {k: v for k, v in c["args"].items() if v is not None}
        print(f"       ▸ {c['tool']}({json.dumps(args, ensure_ascii=False)}) → {c['result'][:150]}")


async def main(suites: list[str], runs: int, out: str | None) -> None:
    global ROUTER
    if not await asyncio.to_thread(ollama.ensure_running, S.llm.ollama_base_url):
        raise SystemExit("Ollama is not reachable")
    ROUTER = LLMRouter(S)
    results: dict[str, list] = {}
    summary: list[str] = []
    for suite in suites:
        cases = {"regress": REGRESS, "loose": LOOSE, "near": NEAR, "input": INPUT}.get(suite)
        results[suite] = []
        for i in range(runs):
            print(f"=== {suite.upper()} (run {i + 1}) ===")
            if cases is None:  # chat: no tool, no stock reply
                stock = tools = 0
                for q in CHAT:
                    r = await turn(fresh(), q)
                    bad = bool(STOCK.search(r["reply"]))
                    stock += bad
                    tools += bool(r["tools"])
                    show(r, ("   <-- STOCK" if bad else "") + ("   <-- TOOL" if r["tools"] else ""))
                    results[suite].append(r)
                summary.append(f"{suite} run {i + 1}: {len(CHAT)} lines, {stock} stock replies, {tools} with a tool call")
                continue
            ok = fast = 0
            for q, expect in cases:
                r = await turn(fresh(), q)
                good = bool(expect(r))
                ok += good
                fast += r["via"] != "model"
                show(r, "" if good else "   <-- FAIL")
                results[suite].append({**r, "ok": good})
            summary.append(f"{suite} run {i + 1}: {ok}/{len(cases)} correct ({fast} without the model)")
    print("\n".join(["", *summary]))
    if out:
        Path(out).write_text(json.dumps(results, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("suites", nargs="+")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--json")
    a = ap.parse_args()
    asyncio.run(main(a.suites, a.runs, a.json))
