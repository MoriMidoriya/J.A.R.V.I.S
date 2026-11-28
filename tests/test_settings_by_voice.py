"""Typed text through the real voice pipeline, hub, agent and settings tool — no audio devices, no language model.

Everything a setting has to do on the way from "turn off the particles" to the HUD: the fast path takes it, the tool
runs, the preference changes and is broadcast, the reply is spoken, it is remembered for the next start — and what is
not a setting still goes to the model. The speaker, microphone, wake word and end-pointer are stand-ins; the rest is
the real code.

    uv run python tests/test_settings_by_voice.py [-v]        or, with the dev extra:   uv run --extra dev pytest
"""

import asyncio
import json
import sys

from _isolate import TMP  # noqa: F401  (first: keeps the test away from the real settings files)

from jarvis import config, options
from jarvis.config import AssistantCfg, AudioCfg, LLMCfg, TTSCfg, UICfg, get_settings
from jarvis.events import EventBus, State
from jarvis.llm.agent import Agent
from jarvis.llm.router import LLMRouter
from jarvis.server.hub import Hub
from jarvis.tools import hud as hud_tools
from jarvis.tools.all import registry
from jarvis.ui import autostart
from jarvis.voice import VoicePipeline

V = "-v" in sys.argv
S = get_settings()
S.ui, S.assistant, S.tts, S.audio, S.llm = UICfg(), AssistantCfg(), TTSCfg(), AudioCfg(), LLMCfg()


class FakeUtterance:
    def __init__(self, sp):
        self.sp, self.text, self.cancelled = sp, "", False

    def feed(self, delta):
        self.text += delta

    async def finish(self):
        self.sp.spoken.append((self.text, self.sp.tts.speed, self.sp.tts.voice))


class FakeTTS:
    speed, voice = 1.0, "bm_george"

    def use_voice(self, voice):
        if voice == "bf_lily":
            raise OSError("no network")
        self.voice = voice


class FakeSpeaker:
    def __init__(self):
        self.muted, self.spoken, self.first_audio_ms, self.tts = False, [], 5, FakeTTS()

    def begin(self):
        return FakeUtterance(self)

    async def say(self, text):
        self.spoken.append((text, self.tts.speed, self.tts.voice))

    def cancel(self):
        pass


class FakeMic:
    sr, frame = 16000, 1280
    queue: asyncio.Queue = None  # type: ignore[assignment]

    def preroll(self):
        import numpy as np

        return np.zeros(0, dtype=np.int16)


class FakeWake:
    threshold = 0.5

    def reset(self):
        pass


class FakeVAD:
    silence_ms, speaking = 600, False

    def reset(self, preroll=None):
        pass


async def scenario() -> list[str]:
    bus = EventBus()
    registry.bus = bus
    hub = Hub(S, bus)
    agent = Agent(S, LLMRouter(S), registry, bus)
    sent_to_model: list[str] = []

    async def respond(text, **kw):  # anything the fast path leaves alone would go to the model: record it instead
        sent_to_model.append(text)
        return ""

    agent.respond = respond  # type: ignore[method-assign]
    hud_tools.set_hooks(stop_backend=lambda: None, window_attached=lambda: False, set_prefs=hub.set_prefs, current_prefs=lambda: S.ui)
    speaker, mic, vad = FakeSpeaker(), FakeMic(), FakeVAD()
    mic.queue = asyncio.Queue()
    options.on_change("speech_speed", lambda v: setattr(speaker.tts, "speed", float(v)))
    from jarvis.app import JarvisApp

    options.on_change("voice", lambda v: asyncio.to_thread(JarvisApp._use_voice, speaker.tts, v))

    async def new_conversation(_v=None):  # what JarvisApp._new_conversation does
        from jarvis.events import UiCommand

        agent.reset()
        hub.history.clear()
        await bus.emit(UiCommand(action="clear"))

    options.on_change("new_conversation", new_conversation)
    pipe = VoicePipeline(S, bus, agent, None, speaker, mic, FakeWake(), vad)  # type: ignore[arg-type]
    hub.pipeline = pipe
    events: list[dict] = []
    bus.on(None, lambda ev: events.append(ev.to_json()))
    failed: list[str] = []

    async def say(text: str) -> dict:
        """Type a line the way the HUD's text box does; returns what happened."""
        events.clear()
        sent_to_model.clear()
        await hub.handle({"type": "text", "text": text})
        if pipe._turn is not None:
            await pipe._turn
        calls = [e for e in events if e["type"] == "tool.call"]
        finals = [e["text"] for e in events if e["type"] == "assistant.final"]
        return {
            "ui": [(e["action"], e["mode"]) for e in events if e["type"] == "ui.command"],
            "tool": (calls[0]["name"], calls[0]["args"]) if calls else None,
            "reply": finals[-1] if finals else None,
            "prefs": [e["prefs"] for e in events if e["type"] == "ui.prefs"],
            "model": list(sent_to_model),
            "state": pipe.state,
        }

    def check(label: str, cond: bool, detail: object = "") -> None:
        if not cond:
            failed.append(f"{label}   {detail}")
        if V:
            print(f"{'ok ' if cond else 'BAD'} {label}" + (f"   {detail}" if detail != "" else ""))

    # ---- effects ---------------------------------------------------------------------------------------------------
    r = await say("Turn off the particles.")
    check("particles off → tool called directly", r["tool"] is not None and r["tool"][0] == "hud_settings" and r["tool"][1].get("turn_off") == ["energy"], r["tool"])
    check("particles off → pref changed and broadcast", S.ui.fx["energy"] is False and r["prefs"] and r["prefs"][-1]["fx"]["energy"] is False, r["prefs"])
    check("particles off → spoken reply", r["reply"] == "Done, sir: energy effects off.", r["reply"])
    check("particles off → not sent to the model", not r["model"])
    check("particles off → listening for a follow-up", r["state"] == State.LISTENING, r["state"])
    check("ui.json written to scratch", json.loads(config.UI_PREFS_PATH.read_text())["fx"]["energy"] is False)
    r = await say("turn off the particles")
    check("again → already so", r["reply"] == "Already so, sir: energy effects off.", r["reply"])
    r = await say("turn off all the effects")
    check("all effects off", not any(S.ui.fx.values()) and r["reply"] == "Done, sir: all effects off.", (r["reply"], S.ui.fx))
    r = await say("are the effects on?")
    check("question answered without tool or model", r["tool"] is None and not r["model"] and r["reply"] == "The effects are all off, sir.", r)
    r = await say("turn the 3D reactor and the screen frame back on")
    check("two effects on", S.ui.fx["depth"] and S.ui.fx["frame"] and not S.ui.fx["energy"] and r["reply"] == "Done, sir: 3D reactor and screen frame on.", r["reply"])
    r = await say("are the effects on")
    check("mixed state reported", r["reply"] == "The effects are on except energy effects, landing effect and details, sir.", r["reply"])
    r = await say("effects on")
    check("effects on", all(S.ui.fx.values()) and r["reply"] == "Done, sir: all effects on.", r["reply"])
    r = await say("toggle the scanlines")
    check("toggle scanlines", S.ui.scanlines is False and r["reply"] == "Done, sir: scanlines off.", r["reply"])
    await say("scanlines on")

    # ---- instruments ------------------------------------------------------------------------------------------------
    r = await say("hide the clock and the globe")
    check("two instruments off", not S.ui.tiles["clock"] and not S.ui.tiles["globe"] and r["reply"] == "Done, sir: clock and globe off.", r["reply"])
    await say("turn off the instruments")
    r = await say("show the clock")
    check("one instrument on while all are hidden → master on too", S.ui.widgets and S.ui.tiles["clock"] and "instruments" in (r["reply"] or ""), r["reply"])
    r = await say("turn on all the instruments")
    check("all instruments on", S.ui.widgets and all(S.ui.tiles.values()) and r["reply"] == "Done, sir: all instruments on.", (r["reply"], S.ui.tiles))

    # ---- HUD values ---------------------------------------------------------------------------------------------------
    r = await say("move to the top left")
    check("corner", S.ui.corner == "top-left" and r["reply"] == "Done, sir: reactor in the top left.", r["reply"])
    r = await say("make the reactor bigger")
    check("reactor bigger", S.ui.reactor_size == 360, (S.ui.reactor_size, r["reply"]))
    r = await say("set the reactor size to 900")
    check("out of range → brought into range", S.ui.reactor_size == 400 and r["reply"] == "Done, sir: reactor at 400 pixels.", r["reply"])
    r = await say("set the follow-up window to 500 seconds")
    check("out of range (his own argument) → clamped and said", S.assistant.hot_window_seconds == 60 and r["reply"] == "Done, sir: follow-up listening 60 seconds — as high as it goes.", r["reply"])
    await say("set the follow-up window to 8 seconds")
    r = await say("turn on auto-hide")
    check("auto-hide", S.ui.auto_hide is True, r["reply"])
    await say("auto hide off")
    r = await say("text mode")
    check("text mode on (its own tool, as the model would call it)", S.ui.text_only is True and speaker.muted is True and r["tool"][0] == "text_mode" and r["reply"].startswith("Text-only mode, sir"), r)
    r = await say("speak again")
    check("voice back", S.ui.text_only is False and speaker.muted is False and r["reply"] == "Voice back on, sir.", r["reply"])

    # ---- the window: modes, hidden / shown, the drawer; a new conversation ----------------------------------------
    r = await say("show the full interface")
    check("full interface → hud_display, command to the window", r["tool"][0] == "hud_display" and r["ui"] == [("mode", "cinematic")] and not r["model"], r)
    r = await say("back to the corner")
    check("back to the corner", r["ui"] == [("mode", "compact")] and r["tool"][1] == {"action": "compact"}, r)
    r = await say("switch to panel mode")
    check("panel mode", r["ui"] == [("mode", "panel")], r)
    r = await say("hide yourself")
    check("hide", r["ui"] == [("hide", None)] and r["reply"] == "Hidden, sir — I am still listening.", r)
    r = await say("show yourself")
    check("show", r["ui"] == [("show", None)], r)
    r = await say("turn off the HUD and the particles")
    check("a window command together with a switch", r["ui"] == [("hide", None)] and S.ui.fx["energy"] is False and r["tool"][0] == "hud_settings", r)
    await say("particles on")
    r = await say("open your settings")
    check("settings drawer", r["ui"] == [("settings", None)] and r["reply"] == "Done, sir: settings open.", r)
    r = await say("close your settings")
    check("settings drawer closed", r["ui"] == [("close_settings", None)], r)
    n_before = len(agent.history)
    r = await say("forget this conversation")
    check(
        "new conversation → history gone, HUD told to clear, the turn itself is the new beginning",
        n_before > 6 and len(agent.history) == 4 and r["ui"] == [("clear", None)] and r["reply"] == "Done, sir: a clean slate — the conversation so far is forgotten."
        and sorted(h["type"] for h in hub.history) == ["assistant.final", "tool.result"],
        (n_before, len(agent.history), r, [h["type"] for h in hub.history]),
    )

    # ---- behaviour ---------------------------------------------------------------------------------------------------
    r = await say("speak faster")
    check("speak faster → engine and settings", speaker.tts.speed == 1.1 and S.tts.speed == 1.1 and r["reply"] == "Done, sir: speaking speed 1.1.", (speaker.tts.speed, r["reply"]))
    check("… and the reply itself is spoken at the new speed", speaker.spoken[-1][1] == 1.1, speaker.spoken[-1])
    check("… remembered in settings.json", json.loads(config.RUNTIME_PATH.read_text()).get("tts.speed") == 1.1)
    r = await say("speak normally")
    check("speak normally", S.tts.speed == 1.0 and r["reply"] == "Done, sir: speaking speed normal.", r["reply"])
    r = await say("set the follow-up window to 15 seconds")
    check("follow-up window", S.assistant.hot_window_seconds == 15 and r["reply"] == "Done, sir: follow-up listening 15 seconds.", r["reply"])
    r = await say("stop listening for follow-ups")
    check("follow-ups off → goes idle after the reply", S.assistant.hot_window_seconds == 0 and r["state"] == State.IDLE and r["reply"] == "Done, sir: follow-up listening off.", (r["state"], r["reply"]))
    r = await say("turn follow-ups back on")
    check("follow-ups on again → default window, listening", S.assistant.hot_window_seconds == 8 and r["state"] == State.LISTENING, (S.assistant.hot_window_seconds, r["state"]))
    r = await say("make the wake word more sensitive")
    check("wake sensitivity → threshold read live", abs(S.assistant.wake_threshold - 0.4) < 1e-9 and abs(pipe._wake_threshold - 0.4) < 1e-9 and abs(pipe._wake_threshold_speaking - 0.6) < 1e-9, (S.assistant.wake_threshold, r["reply"]))
    r = await say("you keep cutting me off")
    check("pause longer → applied at the next listen", S.audio.vad_silence_ms == 900 and vad.silence_ms == 900 and r["reply"] == "Done, sir: pause before answering 0.9 seconds.", (vad.silence_ms, r["reply"]))
    r = await say("change your voice to Lewis")
    check("voice", speaker.tts.voice == "bm_lewis" and S.tts.voice == "bm_lewis" and r["reply"] == "Done, sir: voice Lewis.", r["reply"])
    r = await say("use the Lily voice")
    check("voice that cannot be loaded → refused, nothing changed", S.tts.voice == "bm_lewis" and "couldn't load that voice" in (r["reply"] or ""), r["reply"])
    r = await say("turn off casual mode")
    check("casual off", S.llm.chat_lane == "off" and agent._two_lane("ollama/qwen3:8b") is False, r["reply"])
    r = await say("casual mode on")
    check("casual on", S.llm.chat_lane == "auto" and agent._two_lane("ollama/qwen3:8b") is True, r["reply"])
    r = await say("start with Windows")
    check("autostart on → shortcut created", autostart.shortcut_path().exists() and r["reply"] == "Done, sir: autostart on.", r["reply"])
    r = await say("is autostart on?")
    check("autostart question", r["reply"] == "Starting with Windows is on, sir.", r["reply"])
    r = await say("turn off autostart")
    check("autostart off → shortcut removed", not autostart.shortcut_path().exists() and r["reply"] == "Done, sir: autostart off.", r["reply"])
    r = await say("what are your settings?")
    check("settings report", r["tool"] == ("hud_settings", {k: None for k in r["tool"][1]}) and "Effects all on" in (r["reply"] or "") and "voice Lewis" in (r["reply"] or ""), r["reply"])
    if V:
        print("   report:", r["reply"])

    # ---- the model's own calls (loose wording in the arguments) ----------------------------------------------------
    async def call(**args):
        out = await registry.run("hud_settings", args)
        return out.ok, out.content

    ok, text = await call(turn_off=["the particle effect", "that spinning globe thing"])
    check("model: loose names", ok and not S.ui.fx["energy"] and not S.ui.tiles["globe"], text)
    ok, text = await call(tiles_on="globe")  # the argument's old name, as a restored conversation may still show it
    check("model: old argument name still accepted", ok and S.ui.tiles["globe"], text)
    ok, text = await call(turn_on="effects")
    check("model: effects as a string", ok and all(S.ui.fx.values()), text)
    ok, text = await call(turn_off=["cpu and gpu gauges"])
    check("model: paraphrased instrument", ok and not S.ui.tiles["system"], text)
    ok, text = await call(turn_off=["telemetry", "radar", "clock"])
    check("model: the same thing named twice is reported once", ok and text == "Done, sir: telemetry and clock off.", text)
    ok, text = await call(turn_off=["wifi"])
    check("model: something that is not his → clean refusal", not ok and "nothing called 'wifi'" in text, text)
    ok, text = await call(speech_speed="slower")
    check("model: a direction in a value argument, in its own words", ok and S.tts.speed == 0.9, text)
    ok, text = await call(speech_speed=1.3, follow_up_seconds="20 seconds")
    check("model: a number, and a number with its unit as a string", ok and S.tts.speed == 1.3 and S.assistant.hot_window_seconds == 20, text)
    ok, text = await call(answer_pause_seconds="up", wake_word_sensitivity="70")
    check("model: up, and a number as a string", ok and S.audio.vad_silence_ms == 1200 and abs(S.assistant.wake_threshold - 0.3) < 1e-9, (text, S.audio.vad_silence_ms, S.assistant.wake_threshold))
    ok, text = await call(follow_up_seconds=0)
    check("model: 0 = off", ok and S.assistant.hot_window_seconds == 0 and text == "Done, sir: follow-up listening off.", text)
    ok, text = await call(follow_up_seconds=20)
    ok2, text2 = await call(voice="sandwich")
    check("model: a voice that is not on the list → refused by the schema", ok and not ok2 and "voice" in text2, text2)
    before = S.ui.idle_opacity
    ok, text = await call(idle_brightness="dimmer", auto_hide=False)
    check("model: a word where a figure belongs", ok and S.ui.idle_opacity < before and S.ui.auto_hide is False, text)
    ok, text = await call(linger_s="20 seconds", desktop_dim="40%", reactor_size="smaller")
    check("model: figures written as text", ok and S.ui.linger_s == 20 and abs(S.ui.cinematic_dim - 0.4) < 1e-9 and S.ui.reactor_size == 340, (text, S.ui.linger_s, S.ui.cinematic_dim, S.ui.reactor_size))
    ok, text = await call(reactor_size=900)
    check("model: a figure out of range is still refused by the schema", not ok and "reactor_size" in text, text)
    ok, text = await call(speech_speed="purple")
    check("model: nonsense in a value argument → clean refusal", not ok and "speaking speed" in text, text)
    ok, text = await call(auto_hide=True, turn_off=["scanlines"], corner="bottom right")
    check("model: old arguments together with new ones", ok and S.ui.auto_hide and not S.ui.scanlines and S.ui.corner == "bottom-right", text)
    ok, text = await call()
    check("model: no arguments → report", ok and text.startswith("Reactor in the bottom right"), text)

    # ---- left alone ---------------------------------------------------------------------------------------------------
    for text in ("turn off the wifi", "set the volume to 30", "hide the window", "show me the details", "what's the weather like", "tell me a joke", "bigger"):
        r = await say(text)
        check(f"left to the model: {text!r}", r["model"] == [text] and r["tool"] is None, r)

    # ---- across a restart ---------------------------------------------------------------------------------------------
    get_settings.cache_clear()
    fresh = get_settings()
    check(
        "restart: runtime settings come back from settings.json",
        fresh.tts.speed == 1.3 and fresh.assistant.hot_window_seconds == 20 and fresh.tts.voice == "bm_lewis" and fresh.audio.vad_silence_ms == 1200
        and abs(fresh.assistant.wake_threshold - 0.3) < 1e-9 and fresh.llm.chat_lane == "auto",
        (fresh.tts, fresh.assistant.hot_window_seconds, fresh.audio.vad_silence_ms, fresh.assistant.wake_threshold),
    )
    check("restart: HUD prefs come back from ui.json", fresh.ui.fx["energy"] is True and fresh.ui.tiles["system"] is False and fresh.ui.corner == "bottom-right" and fresh.ui.scanlines is False, fresh.ui)
    config.RUNTIME_PATH.write_text(json.dumps({"tools.allow_shell": True, "llm.primary": "evil/model", "tts.speed": 1.2, "ui.port": 1}), encoding="utf-8")
    get_settings.cache_clear()
    odd = get_settings()
    check("settings.json only sets what is switchable", odd.tts.speed == 1.2 and odd.llm.primary != "evil/model" and odd.ui.port != 1, (odd.llm.primary, odd.ui.port))

    return failed


def test_settings_by_voice() -> None:
    assert not asyncio.run(scenario())


if __name__ == "__main__":
    from loguru import logger

    logger.remove()
    problems = asyncio.run(scenario())
    print("\n".join(f"BAD {p}" for p in problems) if problems and not V else "", end="\n" if problems and not V else "")
    print("ALL GOOD" if not problems else f"{len(problems)} FAILED")
    sys.exit(1 if problems else 0)
