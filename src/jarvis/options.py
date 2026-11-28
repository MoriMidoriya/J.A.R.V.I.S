"""Everything about Jarvis that can be switched on or off, set to a value, or simply done — declared once, here.

One entry in OPTIONS (for a HUD switch not even that — see `_auto`) and a setting is

  * switched or changed by voice and by typed text without the language model: "turn off the particles",
    "scanlines on", "hide the clock and the globe", "panel mode", "is auto-hide on?", "follow-up window 15 seconds",
    "speak faster" — `parse()`, which the voice pipeline asks before it bothers the model, so it is instant and also
    works while the model is still loading;
  * reachable through the `hud_settings` tool when the wording is loose and the model has to work out what was meant:
    what its `turn_on` / `turn_off` may name (`catalogue()`, read back by `resolve()`) and one typed argument per
    value (`tool_params()`, read back by `from_arg()`) are generated from this list;
  * part of "what are your settings?" (`report()`) and answerable on its own ("is the screen frame on?");
  * remembered: HUD preferences in data/ui.json — the path the settings drawer uses — and everything else in
    data/settings.json (config.save_runtime_override).

Adding a feature later
    A HUD effect or instrument: add its key to config.FX / config.TILES and it is switchable by that name at once; an
    entry here only adds the other things people call it. Any other on/off preference in UICfg: the same.
    Something outside the HUD: one `Option` with the `path` of its value in the settings ("tts.speed") and, for a
    value, the `param` the tool gets for it. If a running object keeps its own copy of the value, the app says how to
    apply it with `on_change(key, fn)`.
    Something that is not stored at all (a mode of the window, a one-off action): an `Option` without a path; whoever
    carries it out registers with `on_change`.
    Then its phrases go into tests/test_options.py.

How a phrase is understood
    Strictly, because a wrong guess here acts at once and without the model's second thoughts. After the verb and the
    filler words are taken away, what is left must be *exactly* something an option is called — "turn off the wifi",
    "hide the window" and "set the volume to 30" leave words that no option answers to, so they are not ours and go
    to the model as before. On top of that the looser the verb, the less it may be about (see the verbs below), and
    an option's names come in three strengths:
      names    mean nothing else: "particles", "screen frame", "auto hide"
      careful  everyday words — "details", "energy", "chat": only with an unmistakable switch ("turn off the
               details"), never with "show me …" or "give me …"
      weak     could as well be the PC — "audio", "system", "status", "temperature": only with their noun ("the audio
               instrument"), or once the model has decided the request is about Jarvis' own settings (`lenient`)
    The table of phrases this was built against — what must be taken, what must be left alone — is
    tests/test_options.py; run it after adding a name.
"""

from __future__ import annotations

import asyncio
import inspect
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import Field, ValidationError

from jarvis import config
from jarvis.config import FX, TILES, UI_PREF_KEYS, Settings, UICfg, get_settings

TOOL = "hud_settings"  # the tool these changes travel through (tools/hud.py)
Kind = Literal["switch", "number", "choice", "group", "action"]
Op = Literal["on", "off", "toggle", "set", "up", "down", "ask", "do"]


class OptionError(Exception):
    """A change that cannot be made. The message is said to the user."""


@dataclass(frozen=True)
class Option:
    key: str
    label: str  # in lists: "clock and globe off", "speaking speed 1.2"
    names: tuple[str, ...]  # what it is called — whole phrases
    path: str = ""  # where the value lives in the settings: "ui.fx.depth", "tts.speed" ("" = `get` / `put` below)
    kind: Kind = "switch"
    group: str = ""  # "effect" | "instrument": its noun — "the energy effect", "the clock instrument"
    careful: tuple[str, ...] = ()  # everyday words ("details", "energy"): only with an explicit switch — "turn off the
    #                                details", "details off", "disable …" — never with "show me …" / "give me …"
    weak: tuple[str, ...] = ()  # names that only count with that noun, or when the model routed the request here
    inverse: tuple[str, ...] = ()  # names of its opposite: "voice" for text-only mode
    subject: str = ""  # in sentences: "The clock is on." (default: "The <label>" for grouped options, else the label)
    plural: bool = False
    on: Any = True  # stored values of "on" and "off": a switch that is not a boolean, a number that can be switched off
    off: Any = False
    requires: str = ""  # a switch that has to be on for this one to show: switching this on switches that on too
    said: tuple[tuple[Any, str], ...] = ()  # (stored value, how the change is reported) where the default reads badly
    worded: tuple[tuple[Any, str], ...] = ()  # (stored value, how that value is said): a speed of 1.0 is "normal"
    # numbers — lo / hi / step are in spoken units; stored = spoken × scale, or flip − spoken × scale
    lo: float = 0.0
    hi: float = 0.0
    step: float = 0.0
    unit: str = ""  # seconds | percent | pixels | "" (a plain number)
    scale: float = 1.0
    flip: float | None = None
    integer: bool = False
    up: tuple[str, ...] = ()  # comparatives that raise it ("faster", "more sensitive") …
    down: tuple[str, ...] = ()  # … and lower it
    # choices: (stored value, spoken label, names)
    choices: tuple[tuple[Any, str, tuple[str, ...]], ...] = ()
    patterns: tuple[str, ...] = ()  # whole-utterance regexes with a `val` group: other ways of saying "set it to val"
    say: tuple[tuple[str, Op, Any], ...] = ()  # whole utterances that mean one thing: ("speak faster", "up", None)
    hint: str = ""  # a few words for the model on what it is: "particles, arcs" — it cannot see the HUD
    members: tuple[str, ...] = ()  # group: the options it stands for
    also_on: tuple[str, ...] = ()  # "all the … on" additionally switches these on (every instrument, not only the master)
    get: Callable[[Settings], Any] | None = None  # values that are not in the settings (autostart: a shortcut file)
    put: Callable[[Any], Any] | None = None
    needs: Callable[[Settings], str | None] | None = None  # why it cannot be changed right now, or None
    dedicated: bool = False  # hud_settings has an argument of its own for it (so it is not advertised twice)
    seen: bool = False  # something drawn on the HUD: "show …" / "hide …" apply (effects and instruments always are)
    via: tuple[str, str] = ()  # asked for on its own, it is another tool's job: ("hud_display", "action") → hud_display(action=value)
    arg: str = ""  # its name in turn_on / turn_off (default: the first of `names`)
    param: str = ""  # the settings tool's argument that carries its value: one of the tool's own (`dedicated`), or one
    #                  generated from this entry (`tool_params`)

    @property
    def name(self) -> str:
        return self.arg or self.names[0]

    @property
    def ui(self) -> bool:
        return self.path.startswith("ui.")

    @property
    def decor(self) -> bool:
        """Decoration — an effect, an instrument, or a whole set of them: the loosest verbs apply ("lose the frame")."""
        return bool(self.group) or self.kind == "group" or bool(self.also_on)

    @property
    def visible(self) -> bool:
        return self.seen or self.decor

    @property
    def switchable(self) -> bool:
        return self.kind in ("switch", "group") or (self.kind == "number" and self.on is not True)

    @property
    def stateless(self) -> bool:
        """Nothing to read back: the window owns its mode and whether it is hidden, an action just happens. Such an
        option is carried out by whoever registered for it (`on_change`), cannot be asked about and is never "already so"."""
        return self.kind != "group" and not self.path and self.get is None

    def ops(self) -> set[str]:
        if self.kind == "action":
            return {"do"}
        if self.kind in ("switch", "group"):
            ops = {"on", "off", "toggle", "ask"}
        elif self.kind == "number":
            ops = {"set", "up", "down", "ask"} | ({"on", "off", "toggle"} if self.switchable else set())
        else:
            ops = {"set", "ask"}
        return ops - {"ask", "toggle"} if self.stateless else ops


def _secs(v: float) -> str:
    return f"{v:g} second{'' if v == 1 else 's'}"


# ---- the list -------------------------------------------------------------------------------------------------------
_TILE = {  # label, names, careful names, weak names
    "wave": ("audio", ("waveform", "oscilloscope", "audio wave", "audio io", "audio in and out"), (), ("wave", "audio", "sound")),
    "spectrum": ("spectrum", ("spectrum", "spectrum analyzer", "spectrum analyser", "analyzer", "analyser", "frequencies"), (), ("frequency",)),
    "system": ("system gauges", ("system gauges", "gauges", "cpu gauge", "cpu gauges"), ("system stats",), ("system", "gauge", "cpu", "memory", "vram", "gpu", "stats")),
    "radar": ("telemetry", ("telemetry", "radar", "telemetry radar", "radar sweep"), (), ("sweep",)),
    "clock": ("clock", ("clock", "chrono"), (), ("time", "date")),
    "globe": ("globe", ("globe", "uplink globe", "uplink", "earth", "planet"), (), ("world", "map")),
    "load": ("load history", ("load history", "load graph", "load graphs", "core bars", "cores", "cpu history"), (), ("load", "history", "core", "graph", "graphs")),
    "hardware": (
        "hardware",
        ("hardware temperatures", "hardware readout"),
        ("hardware",),
        ("temperature", "temperatures", "temps", "thermal", "thermals", "drives", "drive", "disk", "disks", "storage"),
    ),
    "pipeline": ("pipeline", ("pipeline", "latencies", "latency", "pipeline latencies", "timings"), (), ("timing",)),
}
_FX = {  # label, subject, plural, names, careful names, weak names
    "depth": (
        "3D reactor", "The 3D reactor", False,
        ("3d reactor", "3d", "3d rings", "3d depth", "3d tilt", "3d look", "reactor depth", "tilting rings", "tilted rings", "ring tilt"),
        ("depth", "tilt", "tilting", "perspective", "parallax"),
        ("rings",),
    ),
    "energy": (
        "energy effects", "The energy effects", True,
        ("particles", "particle", "particle swarm", "energy particles", "sparks", "arcs", "lightning", "bolts", "ripples", "vortex"),
        ("energy",),
        (),
    ),
    "frame": (
        "screen frame", "The screen frame", False,
        ("screen frame", "frame", "bezel", "hex grid", "hexagons", "hexagon grid", "wiring", "wires", "rulers", "screen border"),
        (),
        ("grid", "border"),
    ),
    "landing": (
        "landing effect", "The landing effect", False,
        ("landing", "shockwave", "shock wave", "landing shockwave", "trace lines", "traced lines", "instrument tracing"),
        ("tracing", "trace"),
        (),
    ),
    "details": (
        "details", "The details", True,
        ("decoding text", "text decoding", "sheen", "glint", "shimmer", "finishing touches"),
        ("details", "detail", "fine details", "decode", "chips", "touches"),
        (),
    ),
}
_FX_ARG = {"depth": "3d reactor", "energy": "energy", "frame": "screen frame", "landing": "landing", "details": "details"}  # what the tool is passed
_FX_HINT = {
    "depth": "the rings tilting in 3D", "energy": "particles, sparks, arcs, ripples", "frame": "bezel, hexagon grid, wiring", "landing": "shockwave, instruments traced in by lines",
    "details": "decoding text, glints",
}
_TILE_ARG = {"wave": "audio", "hardware": "hardware"}
_TILE_HINT = {"wave": "waveform", "system": "CPU, memory, GPU, VRAM", "radar": "radar", "load": "per-core bars", "hardware": "temperatures, drives", "pipeline": "latencies"}
_KOKORO_VOICES = (
    ("bm_george", "George", ("george",)), ("bm_lewis", "Lewis", ("lewis", "louis")), ("bm_daniel", "Daniel", ("daniel",)), ("bm_fable", "Fable", ("fable",)),
    ("bf_emma", "Emma", ("emma",)), ("bf_isabella", "Isabella", ("isabella",)), ("bf_alice", "Alice", ("alice",)), ("bf_lily", "Lily", ("lily", "lilly")),
)
_CORNERS = tuple(
    (f"{v}-{h}", f"the {v} {h}", (f"{v} {h}", f"{h} {v}", *((f"{alt} {h}", f"{h} {alt}") if alt else ())))
    for v, alt in (("top", "upper"), ("bottom", "lower"))
    for h in ("left", "right")
)
_MOVE = r"(?:move|go|dock|sit|shift|jump|slide|relocate|park)(?: (?:yourself|over|back|the reactor|your reactor|the hud|your hud))?"


def _autostart_state(_s: Settings) -> bool:
    from jarvis.ui import autostart  # light: the shortcut helpers, no Qt

    return autostart.shortcut_path().exists()


def _autostart_set(on: bool) -> None:
    from jarvis.ui import autostart

    if on:
        autostart.enable()
    else:
        autostart.disable()


def _kokoro_only(s: Settings) -> str | None:
    return None if s.tts.engine == "kokoro" else f"these are Kokoro's voices and the voice engine in use is {s.tts.engine}"


def _has_speed(s: Settings) -> str | None:
    return None if s.tts.engine in ("kokoro", "openai") else f"the {s.tts.engine} voice has no speed setting"


OPTIONS: tuple[Option, ...] = (
    # ---- the look: effects (switch them all with "effects") --------------------------------------------------------
    *(
        Option(f"fx.{k}", label, names, path=f"ui.fx.{k}", group="effect", careful=careful, weak=weak, subject=subject, plural=plural, arg=_FX_ARG[k], hint=_FX_HINT[k])
        for k, (label, subject, plural, names, careful, weak) in _FX.items()
    ),
    Option(
        "fx", "effects", ("effects", "visual effects", "animations", "eye candy", "fx", "special effects"), kind="group", plural=True, subject="The effects",
        members=tuple(f"fx.{k}" for k in FX), say=(("classic look", "off", None), ("plain look", "off", None)),
    ),
    # ---- instruments (panel / full interface) ----------------------------------------------------------------------
    *(
        Option(f"tile.{k}", label, names, path=f"ui.tiles.{k}", group="instrument", careful=careful, weak=weak, requires="widgets", arg=_TILE_ARG.get(k, ""), hint=_TILE_HINT.get(k, ""))
        for k, (label, names, careful, weak) in _TILE.items()
    ),
    Option(
        "widgets", "instruments", ("instruments", "side instruments", "widgets", "tiles", "instrument panel"), path="ui.widgets", plural=True, subject="The instruments",
        also_on=tuple(f"tile.{k}" for k in TILES), dedicated=True,
    ),
    # ---- the HUD -----------------------------------------------------------------------------------------------------
    Option(
        "show_convo", "conversation", ("conversation", "transcript", "conversation text", "conversation lines", "chat lines"),
        path="ui.show_convo", careful=("chat",), weak=("subtitles", "captions"), subject="The conversation beside the reactor", dedicated=True, seen=True,
    ),
    Option("show_status", "status word", ("status word", "status text", "status label", "status line", "state word"), path="ui.show_status", weak=("status",), subject="The status word", dedicated=True, seen=True),
    Option(
        "auto_hide", "auto-hide", ("auto hide", "autohide", "automatic hiding", "hide while idle", "hide when idle", "hiding while idle", "hiding when idle"),
        path="ui.auto_hide", subject="Auto-hide", dedicated=True,
    ),
    Option("scanlines", "scanlines", ("scanlines", "scan lines", "scanline", "scan line", "scanline overlay"), path="ui.scanlines", plural=True, subject="The scanlines", dedicated=True, group="effect"),
    Option(
        "text_only", "text-only mode", ("text mode", "text only", "text only mode", "silent mode", "quiet mode"), path="ui.text_only", subject="Text-only mode",
        inverse=("voice", "voice mode", "voice output", "speech", "speaking", "talking", "spoken replies"), via=("text_mode", "enabled"),
        said=((True, "text-only mode on — my replies stay on screen"), (False, "voice back on")),
        say=(
            *((p, "on", None) for p in ("text mode", "text only", "text only mode", "go silent", "mute yourself", "switch to text", "switch to text mode", "stop talking", "stop speaking")),
            *((p, "off", None) for p in ("speak again", "talk again", "voice mode", "unmute yourself", "talk to me again", "speak to me again", "use your voice", "switch to voice", "switch to voice mode")),
        ),
        dedicated=True,
    ),
    Option(
        "corner", "reactor in", ("corner", "reactor corner", "reactor position"), path="ui.corner", kind="choice", choices=_CORNERS, subject="The reactor", weak=("position", "dock"),
        patterns=(rf"{_MOVE} (?:to|in|into|at|on) (?:the )?(?P<val>[a-z]+ [a-z]+)(?: corner| side)?",), dedicated=True, param="corner",
    ),
    Option(
        "reactor_size", "reactor at", ("reactor size", "size of the reactor", "hud size"), path="ui.reactor_size", kind="number", lo=200, hi=400, step=60, unit="pixels",
        integer=True, weak=("size", "reactor"), up=("bigger", "larger"), down=("smaller",), subject="The reactor size", dedicated=True, param="reactor_size",
    ),
    Option(
        "idle_opacity", "idle brightness", ("idle brightness", "reactor brightness", "resting brightness", "standby brightness", "hud brightness", "brightness while idle", "brightness of the reactor"),
        path="ui.idle_opacity", kind="number", lo=10, hi=100, step=15, unit="percent", scale=0.01, up=("brighter",), down=("dimmer", "darker"), subject="The idle brightness", dedicated=True,
        param="idle_brightness",
    ),
    Option(
        "linger_s", "conversation lingers", ("linger", "linger time", "lingering", "conversation linger"), path="ui.linger_s", kind="number", lo=0, hi=120, step=4, unit="seconds",
        up=("longer",), down=("shorter",), subject="The linger time", dedicated=True, param="linger_s",
    ),
    Option(
        "cinematic_dim", "desktop dim", ("desktop dim", "desktop dimming", "background dim", "background dimming", "cinematic dim"), path="ui.cinematic_dim", kind="number",
        lo=0, hi=90, step=15, unit="percent", scale=0.01, on=0.45, off=0.0, up=("darker", "stronger"), down=("lighter", "weaker"), subject="The desktop dim", dedicated=True,
        param="desktop_dim",
    ),
    # ---- the window itself: which mode, hidden or shown, the settings drawer (the window keeps these; nothing is stored) --
    Option(
        "mode", "mode", ("mode", "display mode", "hud mode", "layout"), kind="choice", subject="The mode", via=("hud_display", "action"), dedicated=True,
        choices=(
            ("compact", "the corner", ("compact", "corner", "mini", "small", "reactor only")),
            ("panel", "the panel", ("panel", "console")),
            ("cinematic", "the full interface", ("cinematic", "full interface", "everything")),
        ),
        said=(("compact", "back in the corner"), ("panel", "panel open"), ("cinematic", "full interface up")),
        patterns=(r"(?:switch|go|change|move|return|get|shrink|expand) (?:back )?(?:to|into) (?:the |your )?(?P<val>.+?)(?: mode| view| layout)?",),
        say=(
            *((p, "set", "cinematic") for p in (
                "full interface", "show the full interface", "show me the full interface", "open the full interface", "bring up the full interface", "full interface mode",
                "cinematic mode",
            )),
            *((p, "set", "panel") for p in ("panel mode", "open your panel", "show your panel", "console mode")),
            *((p, "set", "compact") for p in (
                "back to the corner", "go back to the corner", "compact mode", "corner mode", "go compact", "minimise yourself", "minimize yourself", "shrink yourself",
            )),
        ),
    ),
    Option(
        "hud", "HUD", ("hud", "overlay", "interface", "yourself"), on="show", off="hide", subject="The HUD", via=("hud_display", "action"), seen=True, dedicated=True,
        said=(("show", "the HUD is back"), ("hide", "the HUD is hidden — I am still listening")),
        say=(
            *((p, "off", None) for p in ("hide yourself", "go away", "disappear", "get out of the way")),
            *((p, "on", None) for p in ("show yourself", "come back", "reappear", "unhide yourself")),
        ),
    ),
    Option(
        "drawer", "settings drawer", ("settings drawer", "settings panel", "settings menu"), on="settings", off="close_settings", subject="The settings drawer", seen=True,
        said=(("settings", "settings open"), ("close_settings", "settings closed")),
        say=(
            *((p, "on", None) for p in (
                "open your settings", "open the settings drawer", "open your settings panel", "open your settings drawer", "show me your settings", "show your settings",
                "open jarvis settings", "open hud settings",
            )),
            *((p, "off", None) for p in ("close your settings", "close the settings drawer", "close your settings drawer", "close your settings panel")),
        ),
    ),
    # ---- how he behaves ----------------------------------------------------------------------------------------------
    Option(
        "follow_ups", "follow-up listening",
        ("follow ups", "follow up", "followups", "followup", "follow up listening", "follow up window", "follow up questions", "follow up mode", "hot window", "listening window"),
        arg="follow-up window",
        path="assistant.hot_window_seconds", kind="number", lo=0, hi=60, step=4, unit="seconds", on=8.0, off=0.0, up=("longer",), down=("shorter",),
        subject="Follow-up listening", param="follow_up_seconds", hint="how long he keeps listening after a reply without the wake word",
        say=(
            *((p, "off", None) for p in ("stop listening for follow ups", "stop listening after you answer", "dont listen for follow ups", "dont listen after you answer")),
            *((p, "on", None) for p in ("listen for follow ups", "keep listening after you answer", "keep listening after you reply")),
        ),
    ),
    Option(
        "wake_sensitivity", "wake word sensitivity", ("wake word sensitivity", "wake sensitivity", "wake up sensitivity", "hey jarvis sensitivity", "sensitivity of the wake word"),
        path="assistant.wake_threshold", kind="number", lo=10, hi=80, step=10, unit="percent", scale=0.01, flip=1.0, weak=("sensitivity", "wake word"),
        up=("more sensitive",), down=("less sensitive",), subject="The wake word sensitivity", param="wake_word_sensitivity", hint="how easily 'Hey Jarvis' wakes him",
    ),
    Option(
        "pause", "pause before answering",
        ("pause before answering", "pause before you answer", "answer delay", "response delay", "end of speech pause", "silence timeout", "listening pause"),
        path="audio.vad_silence_ms", kind="number", lo=0.3, hi=2.5, step=0.3, unit="seconds", scale=1000, integer=True, up=("longer",), down=("shorter",), careful=("pause",),
        subject="The pause before I answer", param="answer_pause_seconds", hint="how long he waits for the user to finish speaking before he answers",
        say=(
            *((p, "up", None) for p in (
                "wait longer before answering", "wait longer before you answer", "wait a bit longer before answering", "wait a bit longer before you answer", "give me more time to speak",
                "give me more time to finish", "stop cutting me off", "you keep cutting me off", "youre cutting me off", "dont cut me off", "stop interrupting me",
            )),
            *((p, "down", None) for p in ("answer faster", "answer quicker", "respond faster", "respond quicker", "reply faster", "reply quicker", "dont wait so long", "stop waiting so long")),
        ),
    ),
    Option(
        "speech_speed", "speaking speed", ("speech speed", "speaking speed", "speech rate", "speaking rate", "voice speed", "talking speed", "speed of your voice", "speed of your speech"),
        path="tts.speed", kind="number", lo=0.7, hi=1.5, step=0.1, weak=("speed",), up=("faster", "quicker"), down=("slower",), subject="My speaking speed", worded=((1.0, "normal"),),
        param="speech_speed", hint="how fast he talks (1 = normal)", needs=_has_speed,
        say=(
            *((p, "up", None) for p in (
                "speak faster", "talk faster", "speak quicker", "talk quicker", "speak a bit faster", "talk a bit faster", "speak a little faster", "talk a little faster",
                "speed up your voice", "speed up your speech",
            )),
            *((p, "down", None) for p in (
                "speak slower", "talk slower", "speak more slowly", "talk more slowly", "speak a bit slower", "talk a bit slower", "speak a little slower", "talk a little slower",
                "speak slowly", "slow down your voice", "slow down your speech",
            )),
            *((p, "set", 1.0) for p in ("speak normally", "talk normally", "speak at normal speed", "talk at normal speed", "normal speaking speed")),
        ),
    ),
    Option(
        "voice", "voice", ("voice", "speaking voice", "voice pack"), path="tts.voice", kind="choice", choices=_KOKORO_VOICES, subject="My voice", needs=_kokoro_only, param="voice", hint="which voice he speaks with",
        patterns=(
            r"(?:use|switch to|change to|go with|try|put on|take|give me|i want) (?:the |a |your )?(?P<val>[a-z]+)(?:s)? voice",
            r"(?:change|switch|set|make) (?:your |the )?voice (?:to|into) (?:the )?(?P<val>[a-z]+)(?:(?:s)? voice)?",
            r"(?:speak|talk|sound) (?:like|as|in|with) (?:the )?(?P<val>[a-z]+)(?:(?:s)? voice)?",
        ),
    ),
    Option(
        "casual", "casual conversation",
        ("casual conversation", "casual mode", "casual chat", "casual talk", "conversation mode", "chat mode", "conversation lane"),
        path="llm.chat_lane", on="auto", off="off", careful=("small talk", "chit chat", "banter", "chatting"), subject="Casual conversation", hint="chatting, not only commands",
        say=(("commands only", "off", None), ("commands only mode", "off", None), ("just commands", "off", None)),
    ),
    Option(
        "autostart", "autostart",
        (
            "autostart", "auto start", "automatic start", "start with windows", "starting with windows", "start at sign in", "start at login", "start on login", "start at startup",
            "start on startup", "launch at startup", "run at startup", "start on boot", "startup launch",
        ),
        subject="Starting with Windows", get=_autostart_state, put=_autostart_set, hint="launching by himself when Windows starts",
        say=(
            *((p, "on", None) for p in (
                "start with windows", "start when windows starts", "start automatically with windows", "start when i sign in", "start when i log in",
                "start yourself with windows", "launch at startup", "run at startup",
            )),
            *((p, "off", None) for p in ("dont start with windows", "stop starting with windows", "dont start automatically", "dont start when windows starts")),
        ),
    ),
)
OPTIONS += (
    # ---- things that just happen ------------------------------------------------------------------------------------
    Option(
        "new_conversation", "new conversation", (), kind="action", arg="new conversation", param="new_conversation", hint="forget the conversation so far and start afresh",
        said=((None, "a clean slate — the conversation so far is forgotten"),),
        say=tuple((p, "do", None) for p in (
            "new conversation", "start a new conversation", "lets start a new conversation", "begin a new conversation", "forget this conversation", "forget our conversation",
            "forget the conversation", "forget what we talked about", "forget everything we said", "clear the conversation", "clear our conversation", "clear this conversation",
            "clear the chat", "clear the chat history", "clear the conversation history", "clear the transcript", "reset the conversation", "reset our conversation",
            "reset the chat", "wipe the conversation", "erase the conversation", "delete the conversation", "delete this conversation", "clean slate",
            "wipe the slate clean", "lets wipe the slate clean", "start from scratch", "lets start from scratch", "start our chat from scratch",
            "start our conversation from scratch", "start afresh", "lets start afresh", "new chat", "start a new chat", "lets start a new chat",
            "start a fresh conversation", "forget our chat", "forget this chat",
        )),
    ),
)
# "What are your settings?" — the tool with no arguments reads them out.
REPORT_PHRASES = (
    "what are your settings", "what are your current settings", "what are my settings", "tell me your settings", "read me your settings", "read out your settings",
    "list your settings", "settings report", "whats your current setup", "what can i switch on and off", "what can i turn on and off", "what can you switch on and off",
)


def _auto() -> tuple[Option, ...]:
    """Effects, instruments and on/off HUD preferences that exist in the config but have no entry above still get a
    switch, named after their key — so a feature added to the HUD is controllable by voice the moment it exists."""
    have = {o.path for o in OPTIONS}
    out: list[Option] = []
    for kind, keys, group in (("fx", FX, "effect"), ("tiles", TILES, "instrument")):
        for k in keys:
            if f"ui.{kind}.{k}" not in have:
                out.append(Option(f"{'fx' if kind == 'fx' else 'tile'}.{k}", k.replace("_", " "), (k.replace("_", " "),), path=f"ui.{kind}.{k}", group=group, requires="" if kind == "fx" else "widgets"))
    for k in UI_PREF_KEYS:
        f = UICfg.model_fields.get(k)
        if f is not None and f.annotation is bool and f"ui.{k}" not in have:
            out.append(Option(k, k.replace("_", " "), (k.replace("_", " "),), path=f"ui.{k}"))
    return tuple(out)


OPTIONS = OPTIONS + _auto()
BY_KEY: dict[str, Option] = {o.key: o for o in OPTIONS}
BY_KEY["fx"] = Option(**{**BY_KEY["fx"].__dict__, "members": tuple(o.key for o in OPTIONS if o.key.startswith("fx."))})  # incl. effects added later
BY_KEY["widgets"] = Option(**{**BY_KEY["widgets"].__dict__, "also_on": tuple(o.key for o in OPTIONS if o.group == "instrument")})
OPTIONS = tuple(BY_KEY.values())
BY_PARAM: dict[str, Option] = {o.param: o for o in OPTIONS if o.param}

# ---- words ----------------------------------------------------------------------------------------------------------
_FILLER = frozenset(["the", "a", "an", "your", "my", "that", "this", "those", "these", "all", "of", "every", "each", "both", "some", "any", "whole", "entire", "our", "own", "little", "small", "fancy", "new", "cool", "extra", "visual"])
_QUANT = frozenset({"all", "every", "each", "both"})
_GROUP_NOUNS = {
    "effect": frozenset({"effect", "effects", "animation", "animations", "fx"}),
    "instrument": frozenset({"instrument", "instruments", "tile", "tiles", "widget", "widgets", "readout", "readouts", "gauge", "gauges", "dial", "dials"}),
}
_GROUP_ALL = {"effect": "fx", "instrument": "widgets"}  # the bare noun: "the effects", "all the instruments"
_NOUNS = frozenset(["feature", "features", "setting", "settings", "option", "options", "mode", "function", "thing", "things", "stuff", "switch", "toggle", "bit", "part", "overlay", "display", "indicator", "view"])
_ON_WORDS = frozenset({"on", "enabled", "active", "true"})
_OFF_WORDS = frozenset({"off", "disabled", "inactive", "false"})


def norm(text: str) -> str:
    """Lower case, no punctuation or apostrophes ("don't" → "dont"), decimal points kept, "3-D" / "three D" → "3d"."""
    t = text.lower().replace("’", "'").replace("‘", "'").replace("%", " percent ")
    t = re.sub(r"(?<=\d)\.(?=\d)", "\x00", t).replace("'", "")
    if re.search(r",.*\band\b", t):
        t = t.replace(",", " and ")  # "the clock, the globe and the radar"
    t = re.sub(r"[^a-z0-9\x00]+", " ", t).replace("\x00", ".")
    t = re.sub(r"\b(?:three|3) ?(?:d|dee|dimensional)\b", "3d", t)
    return re.sub(r"\band(?: and)+\b", "and", " ".join(t.split()))


def _core(phrase: str) -> str:
    return " ".join(w for w in phrase.split() if w not in _FILLER)


Cand = tuple[Option, bool]  # (option, named by its opposite)
_STRONG: dict[str, list[Cand]] = {}
_CAREFUL: dict[str, list[Cand]] = {}
_WEAK: dict[str, dict[str, list[Cand]]] = {"": {}}
_WORDS: dict[str, set[str]] = {}  # per option: every word of its names — the last resort when the model paraphrases
_SAY: dict[str, tuple[Option, Op, Any]] = {}
_PATTERNS: list[tuple[re.Pattern[str], Option]] = []


def _index() -> None:
    for o in OPTIONS:
        for names, inverse, table in ((o.names, False, _STRONG), (o.inverse, True, _STRONG), (o.careful, False, _CAREFUL), (o.weak, False, _WEAK.setdefault(o.group, {}))):
            for name in names:
                key = _core(norm(name))
                assert key, f"{o.key}: the name {name!r} is all filler words"
                cands = table.setdefault(key, [])
                if (o, inverse) not in cands:
                    for other, _ in cands:  # two options may share a name only if no request could mean both
                        assert not (other.ops() & o.ops() - {"ask"}), f"{name!r} names both {other.key} and {o.key}"
                    cands.append((o, inverse))
        _WORDS[o.key] = {w for n in (*o.names, *o.careful, *o.weak) for w in _core(norm(n)).split()} - _NOUNS
        for phrase, op, value in o.say:
            p = norm(phrase)
            assert p not in _SAY, f"{phrase!r} is claimed twice"
            _SAY[p] = (o, op, value)
        for rx in o.patterns:
            _PATTERNS.append((re.compile(rx), o))


_index()


# ---- reading values out of the settings -----------------------------------------------------------------------------
def stored(o: Option, s: Settings | None = None) -> Any:
    s = s or get_settings()
    if o.get is not None:
        return o.get(s)
    if not o.path:
        return None  # stateless: the window knows, we do not
    obj: Any = s
    for part in o.path.split("."):
        obj = obj.get(part, True) if isinstance(obj, dict) else getattr(obj, part)
    return obj


def is_on(o: Option, s: Settings | None = None) -> bool:
    if o.kind == "group":
        return all(is_on(BY_KEY[m], s) for m in o.members)
    v = stored(o, s)
    return bool(v) if isinstance(o.off, bool) else v != o.off


def _spoken(o: Option, value: float) -> float:
    v = (o.flip - value) / o.scale if o.flip is not None else value / o.scale
    return round(v, 2)


def _to_stored(o: Option, spoken: float) -> float | int:
    v = o.flip - spoken * o.scale if o.flip is not None else spoken * o.scale
    return round(v) if o.integer else round(v, 4)


def show(o: Option, value: Any) -> str:
    """A stored value the way it is said: "on", "15 seconds", "40 percent", "the top left", "Lewis"."""
    for v, text in o.worded:
        if v == value:
            return text
    if o.kind == "choice":
        return next((label for v, label, _ in o.choices if v == value), str(value))
    if o.kind == "number":
        if o.switchable and value == o.off:
            return "off"
        v = _spoken(o, value)
        return _secs(v) if o.unit == "seconds" else f"{v:g} {o.unit}" if o.unit else f"{v:g}"
    return "on" if (bool(value) if isinstance(o.off, bool) else value != o.off) else "off"


def _subject(o: Option) -> str:
    return o.subject or (f"The {o.label}" if o.group else o.label[0].upper() + o.label[1:])


def state_sentence(o: Option, s: Settings | None = None) -> str:
    """"The screen frame is on." / "Follow-up listening is 8 seconds." / "The effects are on except the details." """
    verb = "are" if o.plural else "is"
    if o.kind == "group":
        members = [BY_KEY[m] for m in o.members]
        off = [m.label for m in members if not is_on(m, s)]
        if not off or len(off) == len(members):
            return f"{_subject(o)} are all {'off' if off else 'on'}."
        return f"{_subject(o)} are on except {_join(off)}."
    if o.kind == "choice" and o.key == "corner":
        return f"{_subject(o)} sits in {show(o, stored(o, s))}."
    return f"{_subject(o)} {verb} {show(o, stored(o, s))}."


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def listing(group: str) -> str:
    """What there is in a group, for a message: "audio, spectrum, system gauges, …"."""
    return ", ".join(o.label for o in OPTIONS if o.group == group)


# ---- what a request asks for ----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Change:
    opt: Option
    op: Op
    value: Any = None  # op "set": the stored value
    every: bool = False  # "all the instruments on": each one, not only the master switch
    clamped: bool = False  # the number asked for was out of range …
    asked: float | None = None  # … and this is what it was (in spoken units), so the tool can say so


def _named(key: str, lenient: bool, explicit: bool, groups: list[str]) -> list[Cand]:
    """Who answers to this name, the surest first: plain names, then everyday words (only for an explicit switch, with
    their noun, or leniently), then names that need their noun."""
    out = list(_STRONG.get(key, ()))
    if key in _CAREFUL and (explicit or lenient or any(c[0].group in groups for c in _CAREFUL[key])):
        out += _CAREFUL[key]
    for g in _WEAK if lenient else groups:
        out += _WEAK.get(g, {}).get(key, ())
    return out


def _resolve_one(part: str, lenient: bool, explicit: bool) -> tuple[list[Cand], bool] | None:
    """One thing named in a request → the option(s) that answer to that name, and whether "all" / "every" was said.
    `explicit`: the request is an unmistakable switch ("turn … off", "… on", "disable …"), so everyday words count."""
    words = part.split()
    every = any(w in _QUANT for w in words)
    core = [w for w in words if w not in _FILLER]
    if not core:
        return None
    if found := _named(" ".join(core), lenient, explicit, []):
        return found, every
    groups = [g for g, nouns in _GROUP_NOUNS.items() if any(w in nouns for w in core)]
    rest = [w for w in core if not any(w in nouns for nouns in _GROUP_NOUNS.values())]
    bare = [w for w in rest if w not in _NOUNS]
    for cand in (rest, bare):  # "the clock instrument", "the energy effect", "the auto-hide feature"
        if cand and (found := _named(" ".join(cand), lenient, explicit, groups)):
            return found, every
    if not bare and len(groups) == 1:
        return [(BY_KEY[_GROUP_ALL[groups[0]]], False)], every  # the noun alone: "the effects", "all the instruments"
    if lenient:  # the model paraphrases ("the cpu and gpu gauges", "that spinning globe thing"): one word of a name will do
        w = set(core) - _NOUNS
        hits = [o for o in OPTIONS if o.group and w & _WORDS[o.key]]
        if hits and (len(hits) == 1 or all(h.group == "instrument" for h in hits)):
            return [(h, False) for h in hits], every
    return None


def resolve(obj: str, op: str, lenient: bool = False, prefer: tuple[str, ...] = (), explicit: bool = False) -> list[Change] | None:
    """"the clock and the globe" + "off" → the changes — or None unless every part of it names something of ours that
    this kind of request applies to. A name two options share ("voice": text-only mode's opposite, and which voice)
    goes to the one the request fits; for a question, to the kind listed first in `prefer`."""
    out: list[Change] = []
    for part in re.split(r"\s*(?:,|\band\b|\bplus\b|\bas well as\b)\s*", obj):
        if not part:
            continue
        found = _resolve_one(part, lenient, explicit)
        if found is None:
            return None
        cands, every = found
        hits = [c for c in cands if op in c[0].ops()]
        if len(hits) > 1 and not all(c[0].group == "instrument" for c in hits):
            # a name two options share: the surest reading — or, for a question, the kind of thing it asks about
            hits = sorted((c for c in hits if c[0].kind in prefer), key=lambda c: prefer.index(c[0].kind))[:1] if prefer else hits[:1]
        if not hits:
            return None
        for o, inverse in hits:
            real = {"on": "off", "off": "on"}.get(op, op) if inverse else op
            if not any(c.opt is o for c in out):
                out.append(Change(o, real, every=every and bool(o.also_on)))  # type: ignore[arg-type]
    return out or None


_NUM_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
}
_UNITS = {
    **dict.fromkeys(("second", "seconds", "sec", "secs", "s"), ("seconds", 1.0)),
    **dict.fromkeys(("millisecond", "milliseconds", "ms"), ("seconds", 0.001)),
    **dict.fromkeys(("minute", "minutes", "min", "mins"), ("seconds", 60.0)),
    "percent": ("percent", 1.0),
    **dict.fromkeys(("pixel", "pixels", "px"), ("pixels", 1.0)),
    **dict.fromkeys(("x", "times"), ("", 1.0)),
}
_VALUE_LEAD = frozenset({"about", "around", "roughly", "exactly", "just", "to", "at", "only", "be"})
_DEFAULT_WORDS = frozenset({"default", "normal", "usual", "standard", "original", "regular"})


def _number(words: list[str]) -> tuple[float, list[str]] | None:
    """The number a word list starts with — "15", "1.5", "fifteen", "twenty five", "one point two", "one and a half",
    "half a", "a" (before a unit) — and the words after it."""
    if not words:
        return None
    w = words[0]
    if re.fullmatch(r"\d+(?:\.\d+)?", w):
        n, rest = float(w), words[1:]
    elif w in _NUM_WORDS:
        n, rest = float(_NUM_WORDS[w]), words[1:]
        if 20 <= n < 100 and rest and _NUM_WORDS.get(rest[0], 99) < 10:
            n, rest = n + _NUM_WORDS[rest[0]], rest[1:]
        if rest[:1] == ["point"] and len(rest) > 1 and (rest[1] in _NUM_WORDS or rest[1].isdigit()):
            n, rest = n + float(f"0.{_NUM_WORDS.get(rest[1], rest[1])}"), rest[2:]
    elif w == "half":
        return 0.5, words[2:] if words[1:2] in (["a"], ["an"]) else words[1:]
    elif w in ("a", "an") and len(words) > 1 and words[1] in _UNITS:
        n, rest = 1.0, words[1:]
    else:
        return None
    if rest[:3] == ["and", "a", "half"]:
        n, rest = n + 0.5, rest[3:]
    return n, rest


def _default(o: Option) -> Any:
    """The value it has out of the box (the settings class's default)."""
    section, name = o.path.split(".")[0], o.path.split(".")[-1]
    return Settings.model_fields[section].annotation.model_fields[name].default  # type: ignore[union-attr]


def _value(o: Option, text: str) -> tuple[Any, bool, float | None] | None:
    """A spoken value for this option → (stored value, whether it had to be brought into range, the number asked for),
    or None."""
    words = text.split()
    while words and words[0] in _VALUE_LEAD:
        words = words[1:]
    if not words:
        return None
    phrase = " ".join(words)
    if phrase.removeprefix("the ") in _DEFAULT_WORDS and o.path.count(".") == 1:
        return _default(o), False, None
    if o.kind == "choice":
        own = {w for name in o.names for w in _core(norm(name)).split()} | _NOUNS | {"one"}
        core = " ".join(w for w in _core(phrase).split() if w not in own)
        for value, _label, names in o.choices:
            if core in names or core.removesuffix("s") in names:
                return value, False, None
        return None
    if o.kind != "number":
        return None
    special = {"max": o.hi, "maximum": o.hi, "full": o.hi, "highest": o.hi, "min": o.lo, "minimum": o.lo, "lowest": o.lo, "none": 0.0, "nothing": 0.0}
    if (word := phrase.removeprefix("the ")) in special:
        n, rest = special[word], []
    elif (num := _number(words)) is not None:
        n, rest = num
    else:
        return None
    if rest and rest[0] in _UNITS:
        unit, factor = _UNITS[rest[0]]
        if unit != o.unit:
            return None  # "40 percent" for something measured in seconds: not meant for this
        n, rest = n * factor, rest[1:]
    elif o.unit == "percent" and 0 < n <= 1:
        n *= 100  # "0.5" for a percentage
    if rest and " ".join(rest) not in ("long", "or so", "each", "wide", "big", "across"):
        return None
    clamped = min(o.hi, max(o.lo, n))
    return _to_stored(o, clamped), clamped != n, round(n, 3)


def _section(s: Settings, path: str) -> Any:
    obj: Any = s
    for part in path.split(".")[:-1]:
        obj = getattr(obj, part)
    return obj


# ---- sentence shapes ------------------------------------------------------------------------------------------------
_LEAD = re.compile(
    r"^(?:(?:hey |ok |okay )?jarvis|please|ok|okay|alright|right|now|and|also|then|so|well|um+|uh+|hey|can you|could you|would you|will you|can we|could we|"
    r"i want you to|i need you to|i would like you to|id like you to|go ahead and|just|kindly|quickly|lets|let us|you can|you may|you should)\b ?"
)
_TRAIL = re.compile(
    r" ?\b(?:please|jarvis|sir|for me|for now|now|right now|thanks|thank you|will you|would you|could you|can you|if you would|if you can|again|too|as well|"
    r"altogether|completely|entirely|at once|immediately|from now on|for good|permanently|then|a (?:little |tiny |wee )?bit|a little|a touch|a tad|slightly|somewhat)$"
)
_BITS = r"(?:just )?(?:a (?:little |tiny |wee )?bit|a little|a touch|a tad|slightly|somewhat|much|a lot|way|even|quite a bit|bit)"
_BITS_END = re.compile(rf"(?:^| ){_BITS}$")


def _alt(*phrases: str) -> str:
    return "(?:" + "|".join(sorted(phrases, key=len, reverse=True)) + ")"


# Four kinds of verb, from unmistakable to loose — the looser the verb, the less it may be about:
#   explicit  "turn … off", "… on", "enable", "disable", "toggle": a switch and nothing else, so anything can be meant,
#             and even an everyday word names an option ("disable the details")
#   seeing    "show", "hide", "remove", "bring back": things drawn on the HUD ("hide the conversation")
#   loose     "lose", "kill", "no more", "I don't want": decoration only — effects and instruments ("no more shockwave";
#             but "no more conversation" is not a request to hide three lines of text)
#   running   "start", "stop": effects only ("stop the particles"; "stop the conversation" is conversation)
# Everyday words (an option's `careful` names) count with the explicit kind only: "show me the details" is not ours.
_ON_EXPLICIT = _alt("enable", "activate", "reactivate", "re enable", "reenable", "engage")
_OFF_EXPLICIT = _alt("disable", "deactivate", "shut off", "turn of")
_ON_SEEING = _alt("bring back", "restore", "unhide", "show me", "show", "display", "put back", "bring up", "start showing")
_OFF_SEEING = _alt("hide", "remove", "get rid of", "take away", "stop showing", "dont show me", "dont show", "do not show")
_ON_LOOSE = _alt("start using", "switch back to", "go back to")
_OFF_LOOSE = _alt("kill", "lose", "drop", "no more", "no", "stop using", "ditch", "cut out", "cut", "i dont want", "i do not want", "dont use", "do not use", "do away with", "scrap", "skip")
_ON_RUNNING = _alt("start", "resume", "fire up")
_OFF_RUNNING = _alt("stop", "end", "freeze", "halt")
_MAY = {  # which options a kind of verb may be about
    "x": lambda o: True,
    "see": lambda o: o.visible,
    "loose": lambda o: o.decor,
    "run": lambda o: o.group == "effect" or o.key == "fx",
}
_UP_VERBS = _alt("increase", "raise", "boost", "bump up", "turn up", "push up", "extend", "lengthen", "crank up")
_DOWN_VERBS = _alt("decrease", "lower", "reduce", "turn down", "bring down", "shorten", "drop", "cut down")
_SWITCH = r"(?:turn|switch|put|flick|flip)"
_HAVE = r"(?:turn|switch|put|flick|flip|set|get|keep|leave|have|make|i want|id like|i would like)"
_SET = r"(?:set|change|make|put|adjust|bring|take|dial|move|switch|turn|i want|id like)"
_STATE = r"(?:on|off|enabled|disabled|active|activated|showing|visible|running|working|switched on|switched off|turned on|turned off|hidden)"
_GENERIC = {"up": ("higher", "up", "more", "longer"), "down": ("lower", "down", "less", "shorter")}
_ASK_STATE = ("switch", "group", "number")  # "is the voice on?" is about the switch …
_ASK_VALUE = ("choice", "number")  # … "what is your voice?" about the choice ("what is the screen frame?" wants an explanation)

SHAPES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(rx), kind)
    for rx, kind in (
        (rf"^(?:is|are) (?P<obj>.+?) {_STATE}(?: (?:right )?now| at the moment| currently)?$", "ask_state"),
        (r"^(?:whats|what is|what are|tell me|which is|how (?:long|fast|big|bright|high|sensitive|quick|dim|dark|strong) (?:is|are)) (?P<obj>.+?)(?: (?:set to|at|now|currently))*$", "ask_value"),
        (r"^toggle (?P<obj>.+)$", "toggle"),
        (rf"^{_SWITCH} (?:back )?(?P<op>on|off) (?P<obj>.+)$", "onoff"),
        (rf"^{_HAVE} (?P<obj>.+?) (?:back |turned |switched )?(?P<op>on|off)$", "onoff"),
        (r"^(?P<obj>.+?) (?:back |turned |switched )?(?P<op>on|off)$", "onoff"),
        (rf"^{_ON_EXPLICIT} (?P<obj>.+)$", "on_x"),
        (rf"^{_OFF_EXPLICIT} (?P<obj>.+)$", "off_x"),
        (rf"^{_ON_SEEING} (?P<obj>.+)$", "on_see"),
        (rf"^{_OFF_SEEING} (?P<obj>.+)$", "off_see"),
        (rf"^{_ON_LOOSE} (?P<obj>.+)$", "on_loose"),
        (rf"^{_OFF_LOOSE} (?P<obj>.+)$", "off_loose"),
        (rf"^{_ON_RUNNING} (?P<obj>.+)$", "on_run"),
        (rf"^{_OFF_RUNNING} (?P<obj>.+)$", "off_run"),
        (rf"^{_SET} (?P<obj>.+?) (?:to|at|as) (?P<val>.+)$", "set_x"),
        (r"^(?P<obj>.+?) (?:to|at|should be|is now) (?P<val>.+)$", "set"),
        (rf"^{_UP_VERBS} (?P<obj>.+?)(?: {_BITS})?$", "up"),
        (rf"^{_DOWN_VERBS} (?P<obj>.+?)(?: {_BITS})?$", "down"),
        (rf"^(?:turn|bring|push|put|take|move|dial|crank|nudge) (?P<obj>.+?) (?:{_BITS} )?(?P<op>up|down)$", "dir"),
    )
)
_COMP_LEAD = re.compile(rf"^(?:{_SET}|give me|use|have|with) ")


def _single(changes: list[Change] | None, kinds: tuple[str, ...]) -> Change | None:
    return changes[0] if changes and len(changes) == 1 and changes[0].opt.kind in kinds else None


def _set(o: Option, v: tuple[Any, bool, float | None]) -> Change:
    """A value for it — which, for a number that can be switched off, may simply mean "off" ("desktop dim to zero")."""
    if o.kind == "number" and o.switchable and v[0] == o.off:
        return Change(o, "off")
    return Change(o, "set", v[0], clamped=v[1], asked=v[2] if v[1] else None)


def _comparative(t: str, lenient: bool) -> list[Change] | None:
    """"make the reactor bigger", "wake word more sensitive", "speech speed up", "a longer pause": a number and a
    direction. A name that needs its noun elsewhere ("the reactor", "the wake word") is enough here as long as the
    comparative is one of that option's own — "bigger" belongs to the reactor's size and to nothing else."""
    words = _COMP_LEAD.sub("", t).split()
    front = words[1:] if words[:1] in (["a"], ["an"]) else words  # "a longer pause"
    for n in (2, 1):
        for tail, head in ((words[-n:], words[:-n]), (front[:n], front[n:])):  # "… pause longer" / "longer pause"
            if not head or not tail:
                continue
            comp = " ".join(tail)
            name = _BITS_END.sub("", " ".join(head))
            for loose in (False, True):
                c = _single(resolve(name, "up", lenient or loose), ("number",)) if name else None
                if c is None:
                    continue
                for op in ("up", "down"):
                    own = c.opt.up if op == "up" else c.opt.down
                    if comp in own or (not loose and n == 1 and comp in _GENERIC[op]):
                        return [Change(c.opt, op)]  # type: ignore[arg-type]
    return None


def _read_clause(t: str, lenient: bool) -> list[Change] | None:
    if t in _SAY:
        o, op, value = _SAY[t]
        return [Change(o, op, value)]
    for rx, o in _PATTERNS:
        if (m := rx.fullmatch(t)) and (v := _value(o, m["val"])) is not None:
            return [_set(o, v)]
    for rx, kind in SHAPES:
        m = rx.match(t)
        if m is None:
            continue
        obj = m["obj"]
        if kind.startswith("ask"):
            kinds = _ASK_STATE if kind == "ask_state" else _ASK_VALUE
            found = resolve(obj, "ask", lenient, prefer=kinds, explicit=kind == "ask_state")
            if found and all(c.opt.kind in kinds for c in found):
                return found
        elif kind in ("onoff", "toggle") or kind.startswith(("on_", "off_")):
            op, _, verb = (m["op"], "", "x") if kind == "onoff" else ("toggle", "", "x") if kind == "toggle" else kind.partition("_")
            found = resolve(obj, op, lenient, explicit=verb == "x")
            if found and all(_MAY[verb](c.opt) for c in found):
                return found
        elif kind.startswith("set"):
            val = " ".join(w for w in m["val"].split() if w not in _VALUE_LEAD)
            if val in _ON_WORDS | _OFF_WORDS:  # "set scanlines to off"
                if found := resolve(obj, "on" if val in _ON_WORDS else "off", lenient, explicit=True):
                    return found
            elif (c := _single(resolve(obj, "set", lenient, explicit=kind == "set_x"), ("number", "choice"))) and (v := _value(c.opt, val)) is not None:
                return [_set(c.opt, v)]
        elif c := _single(resolve(obj, m["op"] if kind == "dir" else kind, lenient, explicit=True), ("number",)):  # up / down
            return [Change(c.opt, m["op"] if kind == "dir" else kind)]  # type: ignore[arg-type]
    if found := _comparative(t, lenient):
        return found
    # "speech speed 1.2", "follow ups 15 seconds", "voice lewis", "corner top left": a name, then a value
    words = t.split()
    for i in range(len(words) - 1, 0, -1):
        c = _single(resolve(" ".join(words[:i]), "set", lenient), ("number", "choice"))
        if c and (v := _value(c.opt, " ".join(words[i:]))) is not None:
            return [_set(c.opt, v)]
    return None


def _variants(t: str) -> list[str]:
    """The request with its politeness peeled off, a layer at a time ("jarvis could you … again please") — least
    stripped first, because a whole phrase may itself be the command ("speak again", "just commands")."""
    leads = [t]
    while (new := _LEAD.sub("", leads[-1]).strip()) != leads[-1]:
        leads.append(new)
    out: list[str] = []
    for lead in leads:
        cur = lead
        while True:
            if cur and cur not in out:
                out.append(cur)
            if (new := _TRAIL.sub("", cur).strip()) == cur:
                break
            cur = new
    return out


def read(text: str, lenient: bool = False) -> list[Change] | None:
    """One request in words → the changes it asks for, or None if it is not (entirely) about these options."""
    t = norm(text)
    if not t or len(t.split()) > 16:
        return None
    variants = _variants(t)
    for v in variants:
        if out := _read_clause(v, lenient):
            return out
    last = variants[-1]
    if " and " in last:  # "turn on the clock and turn off the globe"
        parts = [next((r for v in _variants(p) if (r := _read_clause(v, lenient))), None) for p in re.split(r" and (?:then |also )?", last)]
        if all(parts):
            return [c for part in parts for c in part]  # type: ignore[union-attr]
    return None


# ---- the fast path ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Command:
    args: dict[str, Any] | None = None  # arguments for the tool …
    reply: str | None = None  # … or, for a question ("is auto-hide on?"), the answer itself
    tool: str = TOOL


def _arg(c: Change) -> str:
    return ("all " if c.every else "") + c.opt.name


def _plain(o: Option, spoken: float) -> float | int:
    """A spoken figure as an argument value: 350, 40, 15 — and 0.8 or 1.2 where the unit has fractions."""
    return round(spoken) if o.unit in ("percent", "pixels") or float(spoken).is_integer() else spoken


def to_args(changes: list[Change], s: Settings | None = None) -> dict[str, Any] | None:
    """The changes as the settings tool's own arguments — what the model is meant to pass for the same request, so the
    turn is recorded like any tool call of his (and he sees his own handwriting in the history). None if something in
    them has no argument there."""
    s = s or get_settings()
    args: dict[str, Any] = {}
    for c in changes:
        o, op = c.opt, c.op
        if op == "toggle":
            op = "off" if is_on(o, s) else "on"
        if op in ("on", "off"):
            args.setdefault(f"turn_{op}", []).append(_arg(c))
        elif not o.param:
            return None
        elif op == "do":
            args[o.param] = True
        elif o.kind == "choice":
            args[o.param] = c.value if o.dedicated else next((names[0] for v, _l, names in o.choices if v == c.value), str(c.value))
        elif o.dedicated:  # a HUD value with an argument of its own in the tool: that argument takes the figure itself
            if op == "set":
                spoken = _spoken(o, c.value)
            else:
                cur = stored(o, s)
                base = _spoken(o, cur if not (o.switchable and cur == o.off) else _to_stored(o, o.lo))
                spoken = min(o.hi, max(o.lo, round(base + (o.step if op == "up" else -o.step), 2)))
            args[o.param] = _plain(o, spoken)
        else:
            args[o.param] = op if op in ("up", "down") else _plain(o, c.asked if c.asked is not None else _spoken(o, c.value))
    return args


def from_arg(o: Option, value: Any) -> Change | None:
    """What was put in an option's own argument — by the fast path above or by the model, which is free with the type
    (1.2, "1.2", "up", "slower", "20 seconds", "off") — as a change. OptionError if it cannot be read."""
    if value is None:
        return None
    if o.kind == "action":
        return Change(o, "do") if value not in (False, 0, "false", "no", "") else None
    text = norm(f"{value:g}" if isinstance(value, (int, float)) and not isinstance(value, bool) else str(value))
    if o.kind == "number":
        for op in ("up", "down"):
            if text in (op, *(o.up if op == "up" else o.down), *_GENERIC[op]):
                return Change(o, op)  # type: ignore[arg-type]
        if o.switchable and text in _ON_WORDS | _OFF_WORDS:
            return Change(o, "on" if text in _ON_WORDS else "off")
    v = _value(o, text)
    if v is None:
        allowed = ", ".join(names[0] for _v, _l, names in o.choices) if o.kind == "choice" else f"a number from {o.lo:g} to {o.hi:g}, 'up' or 'down'"
        raise OptionError(f"I can't set the {o.label} to '{value}' — it takes {allowed}")
    return _set(o, v)


def parse(text: str, s: Settings | None = None) -> Command | None:
    """What the voice pipeline asks first: is this a plain request to switch or change one of our own settings?
    Then it needs no language model — the answer is the tool call itself (or, for a question, the reply)."""
    if any(v in REPORT_PHRASES for v in _variants(norm(text))):
        return Command(args={})
    changes = read(text)
    if not changes:
        return None
    s = s or get_settings()
    asks = [c for c in changes if c.op == "ask"]
    if asks:
        if len(asks) != len(changes):
            return None
        sentences = [state_sentence(c.opt, s) for c in asks]
        title = s.assistant.user_title
        return Command(reply=f"{sentences[0][:-1]}, {title}." + "".join(f" {x}" for x in sentences[1:]))
    only = changes[0]
    if len(changes) == 1 and only.opt.via and only.op in ("on", "off", "set"):  # "hide yourself" is hud_display(hide), as the model would call it
        tool, arg = only.opt.via
        return Command(tool=tool, args={arg: only.value if only.op == "set" else only.opt.on if only.op == "on" else only.opt.off})
    args = to_args(changes, s)
    return Command(args=args) if args is not None else None


# ---- carrying a change out -------------------------------------------------------------------------------------------
@dataclass
class Plan:
    ui: dict[str, Any] = field(default_factory=dict)  # one preferences patch for the hub (validated, saved, sent to every HUD)
    writes: list[tuple[Option, Any]] = field(default_factory=list)  # everything that is not a HUD preference
    said: list[str] = field(default_factory=list)  # what changed
    already: list[str] = field(default_factory=list)  # what was asked for and is already so


def plan(changes: list[Change], s: Settings | None = None) -> Plan:
    """Work out what has to be written and how to report it. No side effects; raises OptionError for the impossible."""
    s = s or get_settings()
    p = Plan()
    changes = [c for i, c in enumerate(changes) if not any(d.opt is c.opt and d.op == c.op and d.value == c.value for d in changes[:i])]  # "telemetry" and "radar" are one thing
    target: dict[str, Any] = {}  # key → stored value wanted
    notes: list[tuple[Option, Any, bool, str]] = []  # (option, value, changed, extra remark)
    groups_done: list[tuple[Option, bool, bool]] = []  # (group, state, anything changed)

    def want(o: Option, value: Any, note: str = "", report: bool = True) -> None:
        if o.needs is not None and (why := o.needs(s)):
            raise OptionError(f"I can't change the {o.label} — {why}")
        cur = target.get(o.key, stored(o, s))
        if o.stateless:
            changed = True
        elif o.kind == "switch" and not isinstance(o.off, bool):
            changed = (value != o.off) != (cur != o.off)  # "on" may be stored as more than one value (llm.chat_lane: auto | on)
        else:
            changed = value != cur
        if changed:
            target[o.key] = value
        if report:
            notes.append((o, value, changed, note))
        if changed and value != o.off and o.requires and not is_on(BY_KEY[o.requires], s) and o.requires not in target:
            want(BY_KEY[o.requires], BY_KEY[o.requires].on)  # one instrument on while they are all hidden would show nothing

    for c in changes:
        o = c.opt
        op = c.op
        if op == "toggle":
            op = "off" if is_on(o, s) else "on"
        if op == "do":
            target[o.key] = None
            p.said.append(next((text for v, text in o.said if v is None), o.label))
        elif o.kind == "group" or (c.every and op == "on" and o.also_on):  # "the effects", "all the instruments": one line
            state = op == "on"
            before = dict(target)
            for m in (*o.members, *((o.key, *o.also_on) if o.kind != "group" else ())):
                want(BY_KEY[m], BY_KEY[m].on if state else BY_KEY[m].off, report=False)
            groups_done.append((o, state, target != before))
        elif op in ("on", "off"):
            want(o, o.on if op == "on" else o.off)
        elif op == "set":
            want(o, c.value, f"as {'high' if _spoken(o, c.value) >= o.hi else 'low'} as it goes" if c.clamped else "")
        elif op in ("up", "down"):
            cur = stored(o, s)
            base = _spoken(o, cur if not (o.switchable and cur == o.off) else _to_stored(o, o.lo))
            new = min(o.hi, max(o.lo, round(base + (o.step if op == "up" else -o.step), 2)))
            if new == base:
                p.already.append(f"{o.label} as {'high' if op == 'up' else 'low'} as it goes, {show(o, cur)}")
            else:
                want(o, _to_stored(o, new))

    for key, value in target.items():
        o = BY_KEY[key]
        if o.ui:
            parts = o.path.split(".")[1:]
            if len(parts) == 2:
                p.ui.setdefault(parts[0], {})[parts[1]] = value
            else:
                p.ui[parts[0]] = value
        else:
            p.writes.append((o, value))

    for g, state, changed in groups_done:
        (p.said if changed else p.already).append(f"all {g.label} {'on' if state else 'off'}")
    # "clock and globe off" rather than "clock off; globe off"
    runs: dict[tuple[bool, str], list[str]] = {}
    for o, value, changed, note in notes:
        custom = next((text for v, text in o.said if v == value), None)
        if custom or o.kind != "switch" or note:
            text = custom or f"{o.label} {show(o, value)}" + (f" — {note}" if note else "")
            (p.said if changed else p.already).append(text)
        else:
            runs.setdefault((changed, show(o, value)), []).append(o.label)
    for (changed, state), labels in runs.items():
        (p.said if changed else p.already).append(f"{_join(labels)} {state}")
    return p


_listeners: dict[str, list[Callable[[Any], Any]]] = {}


def on_change(key: str, fn: Callable[[Any], Awaitable[None] | None]) -> None:
    """How a running object takes a new value (the speech engine its speed, …). Called *before* the value is stored;
    raising OptionError refuses the change and its message is spoken."""
    assert key in BY_KEY, key
    _listeners.setdefault(key, []).append(fn)


async def commit(o: Option, value: Any, s: Settings | None = None) -> None:
    """Apply, store and remember one value that is not a HUD preference."""
    s = s or get_settings()
    for fn in _listeners.get(o.key, ()):
        r = fn(value)
        if inspect.isawaitable(r):
            await r
    if o.stateless and not _listeners.get(o.key):
        raise OptionError(f"I can't do that right now — nothing here handles the {o.label}")
    if o.put is not None:
        await asyncio.to_thread(o.put, value)
        return
    if not o.path:
        return  # carried out by its listeners alone (the HUD's mode, a new conversation)
    section, name = _section(s, o.path), o.path.split(".")[-1]
    try:
        type(section).model_validate({**section.model_dump(), name: value})
    except ValidationError as e:
        raise OptionError(f"I can't set the {o.label} to that: {e.errors()[0].get('msg', 'invalid value')}") from None
    setattr(section, name, value)
    try:
        config.save_runtime_override(o.path, value)
    except OSError:
        pass  # it still applies until the next start


def persisted_paths() -> frozenset[str]:
    """The settings outside `ui:` that may be changed at runtime — the only keys data/settings.json is read for."""
    return frozenset(o.path for o in OPTIONS if o.path and not o.ui)


# ---- telling the model and the user what there is -------------------------------------------------------------------
def catalogue() -> dict[str, str]:
    """What the settings tool's turn_on / turn_off arguments may name, generated from the list — a new option is
    advertised to the model without anyone editing the tool. A few words say what each thing is: the model cannot see
    the HUD, so "the hexagon pattern" means nothing to it unless it is told the screen frame has one."""

    def told(o: Option) -> str:
        return f"{o.name} ({o.hint})" if o.hint else o.name

    def named(pred: Callable[[Option], bool]) -> str:
        return ", ".join(told(o) for o in OPTIONS if pred(o))

    instruments = named(lambda o: o.group == "instrument")
    effects = named(lambda o: o.key.startswith("fx."))
    others = named(lambda o: o.switchable and not o.group and o.kind not in ("group", "action") and not o.dedicated)
    return {
        "turn_on": (
            f"Things of Jarvis' own to switch ON, by name. Instruments: {instruments}. Effects: {effects} — or 'effects' for all of them. "
            f"Also: {others}."
        ),
        "turn_off": "Things of Jarvis' own to switch OFF (same names as turn_on).",
    }


def tool_params() -> dict[str, tuple[Any, Any]]:
    """The settings tool's other arguments, generated from the list: one typed field per value or action that has no
    argument of its own there (`param` without `dedicated`). Typed fields rather than one free phrase, because that is
    what a small model fills in reliably — asked for "<name> up / down / <value>" phrases, qwen3:8b produced "pause
    before answering up 2.5", ["voice up", "lewis"] and "autostart up", and copied any example value verbatim."""
    out: dict[str, tuple[Any, Any]] = {}
    for o in OPTIONS:
        if not o.param or o.dedicated:
            continue
        what = (o.hint or o.label)[0].upper() + (o.hint or o.label)[1:]
        if o.kind == "action":
            out[o.param] = (bool | None, Field(None, description=f"true = {o.hint or o.label}"))
        elif o.kind == "choice":
            out[o.param] = (Literal[tuple(names[0] for _v, _l, names in o.choices)] | None, Field(None, description=what))  # type: ignore[valid-type]
        elif o.kind == "number":
            unit = f" {o.unit}" if o.unit else ""
            off = ", 0 = not at all" if o.switchable else ""
            up, down = (o.up[0] if o.up else "more"), (o.down[0] if o.down else "less")
            out[o.param] = (float | str | None, Field(None, description=f"{what}: {o.lo:g}-{o.hi:g}{unit}{off} — or 'up' ({up}) / 'down' ({down})"))
    return out


def report(s: Settings | None = None) -> str:
    """The part of "what are your settings?" that this list knows and the HUD sentence does not cover."""
    s = s or get_settings()
    fx = state_sentence(BY_KEY["fx"], s).rstrip(".")
    fx = fx.replace("The effects are all ", "effects all ").replace("The effects are ", "effects ")
    bits = [fx]
    for o in OPTIONS:
        if o.ui or o.stateless or o.kind == "group" or (o.needs is not None and o.needs(s)):
            continue
        bits.append(f"{o.label} {show(o, stored(o, s))}")
    return "; ".join(bits) + "."
