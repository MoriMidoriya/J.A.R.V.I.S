"""What may be said to switch or change one of Jarvis' own settings — and what must be left alone.

jarvis/options.py recognises these requests without the language model, so a wrong guess acts at once. This table is
what its strictness was built against: phrases it has to take (and what they must turn into), questions it has to
answer, and — the longer list — things that sound similar but belong to the PC, to another tool or to conversation.
When an option gets a new name, a phrase in LEAVES starting to match is the warning.

    uv run python tests/test_options.py [-v]        or, with the dev extra:   uv run --extra dev pytest
"""

import sys

import _isolate  # noqa: F401  (first: keeps the test away from the real settings files)

from jarvis import options as O
from jarvis.config import AssistantCfg, AudioCfg, LLMCfg, Settings, TTSCfg, UICfg

S = Settings()  # stock settings, whatever this machine has saved
S.ui, S.assistant, S.tts, S.audio, S.llm = UICfg(), AssistantCfg(), TTSCfg(), AudioCfg(), LLMCfg()
ON, OFF = "turn_on", "turn_off"

# (what is said, what the fast path makes of it): arguments for hud_settings, or (tool, arguments) for another tool
TAKES = [
    # ---- effects ------------------------------------------------------------------------------------------------
    ("Turn off the particles.", {OFF: ["energy"]}),
    ("turn the particles off", {OFF: ["energy"]}),
    ("Hey Jarvis, turn off the 3D effect", {OFF: ["3d reactor"]}),
    ("disable the 3-D reactor", {OFF: ["3d reactor"]}),
    ("turn off three D", {OFF: ["3d reactor"]}),
    ("switch off the screen frame", {OFF: ["screen frame"]}),
    ("lose the frame", {OFF: ["screen frame"]}),
    ("hide the bezel", {OFF: ["screen frame"]}),
    ("no more shockwave", {OFF: ["landing"]}),
    ("turn off the landing effect", {OFF: ["landing"]}),
    ("disable the landing animation please", {OFF: ["landing"]}),
    ("turn the details off", {OFF: ["details"]}),
    ("kill the sparks", {OFF: ["energy"]}),
    ("stop the particles", {OFF: ["energy"]}),
    ("stop the energy effect", {OFF: ["energy"]}),
    ("start the particles again", {ON: ["energy"]}),
    ("enable the energy effects", {ON: ["energy"]}),
    ("bring back the particles and the arcs", {ON: ["energy"]}),
    ("turn on the hex grid", {ON: ["screen frame"]}),
    ("can you turn the 3D rings back on", {ON: ["3d reactor"]}),
    ("Could you please switch the tilt off, Jarvis?", {OFF: ["3d reactor"]}),
    ("energy effect off", {OFF: ["energy"]}),
    ("particles on", {ON: ["energy"]}),
    ("turn off the particles and the screen frame", {OFF: ["energy", "screen frame"]}),
    ("turn off the 3D reactor, the particles and the details", {OFF: ["3d reactor", "energy", "details"]}),
    ("turn off the effects", {OFF: ["effects"]}),
    ("Turn off all the effects.", {OFF: ["effects"]}),
    ("turn all effects off", {OFF: ["effects"]}),
    ("effects off", {OFF: ["effects"]}),
    ("no effects", {OFF: ["effects"]}),
    ("disable all visual effects", {OFF: ["effects"]}),
    ("turn the animations back on", {ON: ["effects"]}),
    ("effects on", {ON: ["effects"]}),
    ("enable every effect", {ON: ["effects"]}),
    ("stop the animations", {OFF: ["effects"]}),
    ("classic look", {OFF: ["effects"]}),
    ("toggle the scanlines", {OFF: ["scanlines"]}),
    ("toggle the particles", {OFF: ["energy"]}),
    ("I don't want the particles", {OFF: ["energy"]}),
    ("I want the particles off", {OFF: ["energy"]}),
    ("keep the frame on", {ON: ["screen frame"]}),
    ("turn on the clock and turn off the globe", {ON: ["clock"], OFF: ["globe"]}),
    # ---- instruments -----------------------------------------------------------------------------------------------
    ("hide the clock", {OFF: ["clock"]}),
    ("Hide the clock and the globe.", {OFF: ["clock", "globe"]}),
    ("show the globe", {ON: ["globe"]}),
    ("show me the spectrum analyzer", {ON: ["spectrum"]}),
    ("turn off the system gauges", {OFF: ["system gauges"]}),
    ("remove the radar", {OFF: ["telemetry"]}),
    ("turn off the audio instrument", {OFF: ["audio"]}),
    ("hide the temperature gauge", {OFF: ["hardware"]}),
    ("turn on the cpu gauge", {ON: ["system gauges"]}),
    ("show the load history", {ON: ["load history"]}),
    ("hide the pipeline tile", {OFF: ["pipeline"]}),
    ("hide the latencies", {OFF: ["pipeline"]}),
    ("turn off the instruments", {OFF: ["instruments"]}),
    ("instruments off", {OFF: ["instruments"]}),
    ("show the instruments", {ON: ["instruments"]}),
    ("turn on all the instruments", {ON: ["all instruments"]}),
    ("hide the widgets", {OFF: ["instruments"]}),
    # ---- HUD switches ----------------------------------------------------------------------------------------------
    ("turn on auto-hide", {ON: ["auto hide"]}),
    ("auto hide off", {OFF: ["auto hide"]}),
    ("disable autohide", {OFF: ["auto hide"]}),
    ("scanlines off", {OFF: ["scanlines"]}),
    ("turn off the scan lines", {OFF: ["scanlines"]}),
    ("hide the conversation", {OFF: ["conversation"]}),
    ("show the transcript", {ON: ["conversation"]}),
    ("hide the status word", {OFF: ["status word"]}),
    ("text mode", ("text_mode", {"enabled": True})),
    ("Text mode, please.", ("text_mode", {"enabled": True})),
    ("stop talking", ("text_mode", {"enabled": True})),
    ("speak again", ("text_mode", {"enabled": False})),
    ("Speak again, please.", ("text_mode", {"enabled": False})),
    ("turn off text mode", ("text_mode", {"enabled": False})),
    ("turn your voice off", ("text_mode", {"enabled": True})),
    ("turn your voice back on", ("text_mode", {"enabled": False})),
    ("voice on", ("text_mode", {"enabled": False})),
    ("set scanlines to off", {OFF: ["scanlines"]}),
    ("turn off the desktop dim", {OFF: ["desktop dim"]}),
    # ---- HUD values ------------------------------------------------------------------------------------------------
    ("move to the top left", {"corner": "top-left"}),
    ("Move to the bottom right corner.", {"corner": "bottom-right"}),
    ("move yourself to the upper right", {"corner": "top-right"}),
    ("set the corner to bottom left", {"corner": "bottom-left"}),
    ("set the reactor size to 350", {"reactor_size": 350}),
    ("reactor size 250 pixels", {"reactor_size": 250}),
    ("make the reactor bigger", {"reactor_size": 360}),
    ("make the reactor a bit smaller", {"reactor_size": 240}),
    ("set the idle brightness to 40 percent", {"idle_brightness": 40}),
    ("make the reactor brightness dimmer", {"idle_brightness": 40}),
    ("set the linger time to ten seconds", {"linger_s": 10}),
    ("desktop dim 30 percent", {"desktop_dim": 30}),
    ("set the desktop dim to zero", {OFF: ["desktop dim"]}),
    ("make the desktop dim darker", {"desktop_dim": 60}),
    # ---- behaviour ---------------------------------------------------------------------------------------------------
    ("turn off follow-ups", {OFF: ["follow-up window"]}),
    ("stop listening for follow-ups", {OFF: ["follow-up window"]}),
    ("enable follow-up listening", {ON: ["follow-up window"]}),
    ("set the follow-up window to 15 seconds", {"follow_up_seconds": 15}),
    ("follow up window fifteen seconds", {"follow_up_seconds": 15}),
    ("make the follow-up window longer", {"follow_up_seconds": "up"}),
    ("set the follow up window to half a minute", {"follow_up_seconds": 30}),
    ("make the wake word more sensitive", {"wake_word_sensitivity": "up"}),
    ("make the wake word a bit less sensitive", {"wake_word_sensitivity": "down"}),
    ("wake word sensitivity up", {"wake_word_sensitivity": "up"}),
    ("set the wake word sensitivity to 70 percent", {"wake_word_sensitivity": 70}),
    ("speak faster", {"speech_speed": "up"}),
    ("Speak a bit slower, please.", {"speech_speed": "down"}),
    ("talk slower", {"speech_speed": "down"}),
    ("speak normally", {"speech_speed": 1}),
    ("set your speaking speed to 1.2", {"speech_speed": 1.2}),
    ("speech speed one point two", {"speech_speed": 1.2}),
    ("increase the speech speed", {"speech_speed": "up"}),
    ("turn the speaking speed down a little", {"speech_speed": "down"}),
    ("wait longer before answering", {"answer_pause_seconds": "up"}),
    ("you keep cutting me off", {"answer_pause_seconds": "up"}),
    ("respond faster", {"answer_pause_seconds": "down"}),
    ("set the pause before answering to one second", {"answer_pause_seconds": 1}),
    ("set the pause to 800 milliseconds", {"answer_pause_seconds": 0.8}),
    ("increase the pause", {"answer_pause_seconds": "up"}),
    ("make the pause longer", {"answer_pause_seconds": "up"}),
    ("no more scanlines", {OFF: ["scanlines"]}),
    ("I don't want the globe", {OFF: ["globe"]}),
    ("bigger reactor", {"reactor_size": 360}),
    ("hide the conversation and the status word", {OFF: ["conversation", "status word"]}),
    ("a longer pause", {"answer_pause_seconds": "up"}),
    ("change your voice to Lewis", {"voice": "lewis"}),
    ("use the Emma voice", {"voice": "emma"}),
    ("switch to the Daniel voice", {"voice": "daniel"}),
    ("sound like George", {"voice": "george"}),
    ("set your voice to the default", {"voice": "george"}),
    ("turn off casual mode", {OFF: ["casual conversation"]}),
    ("casual conversation on", {ON: ["casual conversation"]}),
    ("turn off small talk", {OFF: ["casual conversation"]}),
    ("disable the banter", {OFF: ["casual conversation"]}),
    ("turn off the details", {OFF: ["details"]}),
    ("details off", {OFF: ["details"]}),
    ("disable the energy", {OFF: ["energy"]}),
    ("turn off the hardware", {OFF: ["hardware"]}),
    ("hide the hardware instrument", {OFF: ["hardware"]}),
    ("turn off the chat", {OFF: ["conversation"]}),
    ("commands only", {OFF: ["casual conversation"]}),
    ("start with Windows", {ON: ["autostart"]}),
    ("turn off autostart", {OFF: ["autostart"]}),
    ("don't start with Windows", {OFF: ["autostart"]}),
    ("enable autostart", {ON: ["autostart"]}),
    ("what are your settings?", {}),
    # ---- the window: modes, hidden / shown, the settings drawer; a new conversation ---------------------------------
    ("show the full interface", ("hud_display", {"action": "cinematic"})),
    ("Show me the full interface.", ("hud_display", {"action": "cinematic"})),
    ("cinematic mode", ("hud_display", {"action": "cinematic"})),
    ("switch to the full interface", ("hud_display", {"action": "cinematic"})),
    ("back to the corner", ("hud_display", {"action": "compact"})),
    ("Go back to the corner, please.", ("hud_display", {"action": "compact"})),
    ("compact mode", ("hud_display", {"action": "compact"})),
    ("switch to compact mode", ("hud_display", {"action": "compact"})),
    ("open your panel", ("hud_display", {"action": "panel"})),
    ("switch to panel mode", ("hud_display", {"action": "panel"})),
    ("set the mode to panel", ("hud_display", {"action": "panel"})),
    ("hide yourself", ("hud_display", {"action": "hide"})),
    ("Hide yourself, Jarvis.", ("hud_display", {"action": "hide"})),
    ("hide the HUD", ("hud_display", {"action": "hide"})),
    ("turn off the hud", ("hud_display", {"action": "hide"})),
    ("show yourself", ("hud_display", {"action": "show"})),
    ("come back", ("hud_display", {"action": "show"})),
    ("turn off the hud and the particles", {OFF: ["hud", "energy"]}),
    ("open your settings", {ON: ["settings drawer"]}),
    ("show me your settings", {ON: ["settings drawer"]}),
    ("close your settings", {OFF: ["settings drawer"]}),
    ("new conversation", {"new_conversation": True}),
    ("Forget this conversation.", {"new_conversation": True}),
    ("clear the chat", {"new_conversation": True}),
    ("Let's wipe the slate clean and start our chat from scratch.", {"new_conversation": True}),
    ("start a new chat", {"new_conversation": True}),
    ("set the reactor size to 900", {"reactor_size": 400}),
    ("Jarvis, what are your current settings", {}),
]
ASKS = [
    ("is auto-hide on?", "Auto-hide is off, sir."),
    ("are the effects on", "The effects are all on, sir."),
    ("is the screen frame on right now?", "The screen frame is on, sir."),
    ("are the particles enabled", "The energy effects are on, sir."),
    ("is the clock showing", "The clock is on, sir."),
    ("what's the speech speed", "My speaking speed is normal, sir."),
    ("what is your voice", "My voice is George, sir."),
    ("is your voice on", "Text-only mode is off, sir."),
    ("how long is the follow up window", "Follow-up listening is 8 seconds, sir."),
    ("what is the wake word sensitivity", "The wake word sensitivity is 50 percent, sir."),
    ("is casual mode on", "Casual conversation is on, sir."),
    ("are the scanlines on", "The scanlines are on, sir."),
]
# Not ours: PC control, other tools, conversation, questions about how — these must reach the model untouched.
LEAVES = [
    "turn off the wifi", "turn on bluetooth", "turn off the PC", "turn off the computer", "turn off the lights", "turn off the screen", "turn off the display",
    "turn off the monitor", "turn the volume up", "volume up", "volume 30", "set the volume to 30", "set brightness to 50", "brightness up", "make it brighter",
    "mute", "unmute", "turn off the sound", "turn off the audio", "turn off the music", "stop the music", "pause the music", "play some music", "pause", "play",
    "turn off the system", "shut down the system", "hide the window", "hide this window", "show the desktop", "show me the weather", "show me the time",
    "what's the time", "what is the temperature", "show me the temperature", "what's the weather like", "show me the status", "what's your status", "system status",
    "open settings", "open the clock app", "close the clock", "set a timer for 10 minutes", "set an alarm for 7", "remind me to turn off the oven",
    "turn on dark mode", "turn off notifications", "turn on night light", "turn on airplane mode", "enable focus assist", "disable the touchpad",
    "go full screen", "full screen", "full screen mode", "switch to full screen", "close settings", "show me the settings", "start over", "clear the history",
    "switch to chrome", "go to bed", "change to dark mode", "kill yourself", "what mode are you in", "is the hud visible", "minimize", "turn off the reactor", "hide",
    "open the panel", "show me everything", "wait longer", "wait a bit longer", "start automatically",
    "switch to the next song", "go back to work", "open the control panel", "forget it", "forget that", "clear the screen", "new tab", "new window",
    "bigger", "smaller", "a bit bigger", "dimmer", "brighter", "make it bigger", "speed up", "slow down", "faster", "louder", "quieter",
    "how do I turn off the particles", "why are the effects off", "what does the energy effect do", "did you turn off the particles", "should I turn off the effects",
    "don't turn off the particles", "never turn off the effects", "turn off the effects in five minutes", "turn off the effects if they slow things down",
    "what's your wake word", "what is your name", "what is your favourite film", "is it on", "is this on", "are you there", "are you ok",
    "tell me a joke", "tell me the weather", "stop the conversation", "start the conversation", "start a conversation", "end the conversation", "let's chat",
    "call me later", "move the window to the left", "move it to the top left", "move this to the right", "go to sleep", "go to the top", "talk like a pirate",
    "use chrome", "use the female voice", "change the voice", "what voices do you have", "turn everything off", "turn it off", "turn that off", "switch it on",
    "show me the map", "what's the date", "show me the load", "kill chrome", "stop", "start spotify", "play the frame", "remove the file",
    "be more sensitive", "more sensitive", "sensitivity up", "set the speed to 2", "speed 1.5", "energy saver on", "turn on energy saver", "turn on the grid",
    "no more small talk", "no more chat", "i want a chat", "show me the energy", "show me the system stats", "give me the particles", "what is the screen frame",
    "what are the effects", "is the hardware ok", "use the scanlines", "add the clock to my calendar",
    "pause 5 seconds", "no more conversation", "no conversation", "drop the conversation", "kill the conversation", "no talking", "turn on subtitles", "captions on",
    "what is your position", "sensitivity higher", "show the widgets board", "no more follow ups please", "lose the auto hide", "hide text mode",
    "particles", "the clock", "effects", "", "thanks", "good night", "how fast do you speak", "give me the details", "show me the details of the file",
    "what are the details", "details please", "show me the hardware", "hide the taskbar", "what's the frame rate", "increase the font size", "increase the brightness",
    "lower the volume", "reduce the screen brightness", "status", "voice", "the pause", "pause for a second", "wait", "wait a second", "follow up on that",
    "follow up with him tomorrow", "the latency is bad", "start automatically downloading", "play the trace", "run the pipeline", "start the pipeline",
]


def _got(text: str):
    cmd = O.parse(text, S)
    return None if cmd is None else cmd.reply if cmd.reply is not None else cmd.args if cmd.tool == O.TOOL else (cmd.tool, cmd.args)


def _does_what_was_asked(text: str, args: dict) -> bool:
    """The arguments the fast path hands the tool, read back the way the tool reads them, must amount to exactly the
    changes the phrase asks for."""
    again: list = []
    for key, op in ((ON, "on"), (OFF, "off")):
        for item in args.get(key, []):
            again += O.resolve(O.norm(item), op, lenient=True, explicit=True) or [None]
    again += [O.from_arg(O.BY_PARAM[k], v) for k, v in args.items() if k in O.BY_PARAM]
    if None in again:
        return False
    asked, done = O.plan(O.read(text) or [], S), O.plan(again, S)
    return (asked.ui, [(o.key, v) for o, v in asked.writes]) == (done.ui, [(o.key, v) for o, v in done.writes])


def failures() -> list[str]:
    out = []
    for text, want in TAKES:
        got = _got(text)
        if got != want:
            out.append(f"{text!r} -> {got}   (wanted {want})")
        elif want and isinstance(want, dict) and not _does_what_was_asked(text, want):
            out.append(f"{text!r}: {want} does not do what was asked")
    out += [f"{text!r} -> {_got(text)!r}   (wanted {want!r})" for text, want in ASKS if _got(text) != want]
    out += [f"{text!r} -> {_got(text)}   (must be left to the model)" for text in LEAVES if O.parse(text, S) is not None]
    return out


def test_phrases() -> None:
    assert not failures()


def test_every_switch_in_the_config_has_an_option() -> None:
    """A HUD effect, instrument or on/off preference that exists in config.py is switchable — declared or not."""
    from jarvis.config import FX, TILES, UI_PREF_KEYS

    paths = {o.path for o in O.OPTIONS}
    missing = [f"ui.fx.{k}" for k in FX if f"ui.fx.{k}" not in paths] + [f"ui.tiles.{k}" for k in TILES if f"ui.tiles.{k}" not in paths]
    missing += [f"ui.{k}" for k in UI_PREF_KEYS if UICfg.model_fields[k].annotation is bool and f"ui.{k}" not in paths]
    assert not missing, missing


if __name__ == "__main__":
    bad = failures()
    total = len(TAKES) + len(ASKS) + len(LEAVES)
    if "-v" in sys.argv:
        for text, _want in TAKES:
            print(f"takes   {text!r:64} -> {_got(text)}")
        for text, _want in ASKS:
            print(f"answers {text!r:64} -> {_got(text)!r}")
    print("\n".join(bad))
    print(f"{total - len(bad)}/{total} phrases as expected")
    sys.exit(1 if bad else 0)
