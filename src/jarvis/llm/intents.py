"""Fast-path intents that skip the LLM entirely (sub-second replies, deterministic).

Greetings ("daddy's home"), stop/cancel, thanks, good night/bye, a bare verb with nothing to act on ("Open." → "Open what, sir?"),
"power down" (→ the quit_jarvis tool, without giving the model the chance to refuse it), and yes/no classification
for confirmations.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import psutil

from jarvis.config import Settings
from jarvis.llm.context import day_part

Kind = Literal["greeting", "stop", "thanks", "farewell", "wake_only", "incomplete", "quit", "settings"]  # "settings": see jarvis/options.py


@dataclass
class Intent:
    kind: Kind
    reply: str | None = None


# Whisper often renders the tail of "…Jarvis" as a short fragment ("It's", "Is", "His") or hears "service" for
# "Jarvis". Tolerate up to two such fragments before a greeting.
_LEAD_FRAGMENT = r"(?:(?:it'?s|is|his|hey|so|oh|um|uh|and|jarvis|service|this|yes)\W+){0,2}"

GREETING_RX = re.compile(
    r"^\W*" + _LEAD_FRAGMENT + r"(?:"
    r"(?:daddy|papa|dad|boss|master|your (?:master|creator))(?:'?s| is)? (?:home|back|here)|"
    r"i(?:'?m| am) (?:home|back)|"
    r"(?:good |g')?(?:morning|afternoon|evening)(?: to you)?(?:,? jarvis)?|"  # ("good night" is a farewell: FAREWELL_RX)
    r"(?:hello|hi|hey|yo|greetings|wake up|you there|are you there|you up|status report)(?:,? (?:jarvis|there|buddy|mate))?"
    r")\W*$",
    re.IGNORECASE,
)
STOP_RX = re.compile(r"^\W*(?:stop|cancel|never ?mind|nevermind|forget it|shut up|quiet|silence|enough|that'?s enough|abort|be quiet|hush)(?:,? jarvis)?[\s.!]*$", re.IGNORECASE)
THANKS_RX = re.compile(r"^\W*(?:thanks|thank you|cheers|ta|nice one|good job|well done|brilliant|perfect|great)(?:,? jarvis)?(?: (?:very |so )?much)?[\s.!]*$", re.IGNORECASE)
# "Good night" used to match the greeting ("Welcome back, sir. What do you need?"). It ends the exchange instead.
FAREWELL_RX = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|alright|right|well),?\s+)?(?:good\s?night|night\s?night|nighty\s?night|sleep\s+well|sweet\s+dreams|"
    r"i(?:'?m| am)\s+(?:going|off|heading)\s+to\s+(?:bed|sleep)|(?:good\s?)?bye(?:\s+bye)?|see\s+you(?:\s+(?:later|tomorrow|soon))?|"
    r"talk\s+to\s+you\s+later|catch\s+you\s+later)(?:,?\s+(?:jarvis|buddy|mate))?\W*$",
    re.IGNORECASE,
)
# A bare verb with nothing to act on — usually a sentence the microphone cut off. Asking back beats letting the model
# invent a target: a lone "Open." once made it launch a second copy of Jarvis. ("Play." is left to the model: it means
# "resume playback". "Stop." is STOP_RX.)
INCOMPLETE_RX = re.compile(
    r"^\W*(?:please\s+)?(open|close|search|find|launch|start|show|set|switch|turn|type|press|delete|remove)(?:\s+(?:the|a|an|my|up|on|off|for|to))?\W*$",
    re.IGNORECASE,
)
# "Shut yourself down", "power down", "turn yourself off", "go offline", "quit Jarvis": the assistant itself, never the
# PC — "shut down the PC" / "power down the laptop" must reach the model, which picks shutdown_pc. Handled here because
# the local model sometimes *refuses* the request ("I cannot assist with that") when it comes with a remark such as
# "you've done enough today". The quit_jarvis tool still asks for confirmation, so a false match costs one "no".
QUIT_RX = re.compile(
    r"\b(?:"
    r"(?:shut|power|switch|turn)\s+(?:yourself|your\s?self|jarvis)\s+(?:down|off)|"
    r"(?:shut|power|switch|turn)\s+(?:down|off)\s+(?:yourself|your\s?self|jarvis)|"
    r"(?:quit|exit|close)\s+(?:yourself|jarvis)|"
    r"go\s+offline|"
    r"power\s+down(?!\s+(?:the\s+|my\s+|this\s+)?(?:pc|computer|laptop|machine|system|windows))"
    r")\b",
    re.IGNORECASE,
)
_QUIT_NOT = re.compile(r"\b(?:don'?t|do\s+not|never|not\s+to|no\s+need\s+to)\b[^.!?]{0,30}$", re.IGNORECASE)
_ASKING_ABOUT = re.compile(r"^\W*(?:what|why|how|when|where|who|would|should|could|did|does|is|are|if|suppose|imagine)\b", re.IGNORECASE)

AFFIRM_RX = re.compile(r"^\W*(?:yes|yeah|yep|yup|sure|ok|okay|do it|go ahead|affirmative|confirm|confirmed|please do|absolutely|proceed|correct|right|aye)(?:,? (?:please|jarvis|sir))?[\s.!]*$", re.IGNORECASE)
DENY_RX = re.compile(r"^\W*(?:no|nope|nah|negative|don'?t|do not|cancel|stop|abort|never ?mind|leave it|not now|hold on|wait)(?:,? (?:jarvis|thanks|thank you))?[\s.!]*$", re.IGNORECASE)

# {title} = "sir", {part} = morning/afternoon/evening, {extra} = optional context sentence
GREETINGS = {
    "morning": [
        "Good morning, {title}. {extra}What can I do for you?",
        "Good morning, {title}. Welcome back. {extra}How may I be of service?",
        "Morning, {title}. Systems are online and I am at your disposal. {extra}",
        "Good morning, {title}. I trust you slept well. {extra}What shall we tackle first?",
    ],
    "afternoon": [
        "Good afternoon, {title}. Welcome home. {extra}What can I do for you?",
        "Good afternoon, {title}. {extra}How may I assist?",
        "Welcome back, {title}. It is a fine afternoon for getting things done. {extra}What do you need?",
        "Good afternoon, {title}. All systems nominal. {extra}At your service.",
    ],
    "evening": [
        "Good evening, {title}. Welcome home. {extra}What can I do for you?",
        "Good evening, {title}. {extra}How may I be of service tonight?",
        "Welcome back, {title}. I hope the day treated you well. {extra}What do you need?",
        "Good evening, {title}. The house is in order and so am I. {extra}What shall it be?",
    ],
    "night": [
        "Good evening, {title}. Rather late, isn't it? {extra}What can I do for you?",
        "Welcome home, {title}. Burning the midnight oil again, I see. {extra}How can I help?",
        "Good evening, {title}. {extra}I am here if you need anything before you turn in.",
    ],
}

STOP_REPLIES = ["Very well, {title}.", "Of course, {title}.", "As you wish.", "Understood."]
THANKS_REPLIES = ["You're welcome, {title}.", "Always a pleasure, {title}.", "At your service, {title}.", "Anytime, {title}."]
WAKE_ONLY_REPLIES = ["Yes, {title}?", "{title_cap}?", "At your service, {title}.", "I'm listening, {title}."]
NIGHT_REPLIES = ["Good night, {title}.", "Sleep well, {title}. I shall keep watch.", "Good night, {title}. I will be here in the morning."]
BYE_REPLIES = ["Until later, {title}.", "Goodbye for now, {title}.", "I shall be here when you need me, {title}."]


def _extra_context() -> str:
    bits: list[str] = []
    b = psutil.sensors_battery()
    if b and not b.power_plugged and b.percent <= 25:
        bits.append(f"Battery is at {int(b.percent)} percent; you may want the charger.")
    return (" ".join(bits) + " ") if bits else ""


def _fill(template: str, s: Settings, extra: str = "") -> str:
    title = s.assistant.user_title
    out = template.format(title=title, title_cap=title.capitalize(), part=day_part(), extra=extra)
    return re.sub(r"\s{2,}", " ", out).strip()


def is_quit(text: str) -> bool:
    """True for a request to switch Jarvis himself off (see QUIT_RX) — a short command, not a question about it."""
    t = text.strip()
    m = QUIT_RX.search(t)
    if not m or len(t.split()) > 14 or _ASKING_ABOUT.match(t):
        return False
    return not _QUIT_NOT.search(t[: m.start()])


def match(text: str, s: Settings) -> Intent | None:
    t = text.strip()
    if not t:
        return Intent("wake_only", _fill(random.choice(WAKE_ONLY_REPLIES), s))
    if GREETING_RX.match(t):
        part = day_part(datetime.now())
        return Intent("greeting", _fill(random.choice(GREETINGS[part]), s, _extra_context()))
    if STOP_RX.match(t):
        return Intent("stop", _fill(random.choice(STOP_REPLIES), s))
    if THANKS_RX.match(t):
        return Intent("thanks", _fill(random.choice(THANKS_REPLIES), s))
    if FAREWELL_RX.match(t):
        night = re.search(r"night|bed|sleep|dreams", t, re.IGNORECASE)
        return Intent("farewell", _fill(random.choice(NIGHT_REPLIES if night else BYE_REPLIES), s))
    if m := INCOMPLETE_RX.match(t):
        return Intent("incomplete", f"{m.group(1).capitalize()} what, {s.assistant.user_title}?")
    if is_quit(t):
        return Intent("quit")  # no canned reply: the pipeline runs the quit_jarvis tool (which confirms first)
    return None


def classify_yes_no(text: str) -> bool | None:
    t = text.strip()
    if AFFIRM_RX.match(t):
        return True
    if DENY_RX.match(t):
        return False
    low = t.lower()
    if any(w in low for w in ("yes", "yeah", "go ahead", "do it", "confirm", "sure")) and not any(w in low for w in ("no", "don't", "not")):
        return True
    if any(w in low for w in ("no", "don't", "do not", "cancel", "stop", "never")):
        return False
    return None
