"""The agent loop: persona + context → LLM (streaming) → tools → LLM … → final spoken reply.

Two lanes
---------
A small local model cannot do both of its jobs from one prompt. Measured on qwen3:8b (2026-11-27; 20 casual lines,
34 commands): with the tool-calling prompt it answers 15 of 20 casual lines with some form of "I'm here, sir. How can
I assist you?" — and the prompt that makes it chat well drops correct tool calls from 33/34 to 11/34 (it "opens
Spotify" with a witty remark and no tool). So:

  ACTION lane        every turn starts here: the model sees the tools and decides. A tool call makes the turn a
                     command and it proceeds as it always has.
  CONVERSATION lane  if the model starts *talking* instead, nothing needs doing: that reply is cut off after its first
                     words and the same request is asked again with one cue line on the user message that switches the
                     register from "help desk" to "talk like yourself".

Both lanes send the identical prefix (persona, tool schemas, examples, history), so Ollama's prompt cache still hits
and the ~5,800 tokens of tool schemas are not re-evaluated: the detour costs roughly a quarter of a second. Cloud
models manage both in one pass, so `llm.chat_lane: auto` only uses the second lane for local models.

Around the lanes sit a few guards, each added because a measurement showed the need (see the comments at each):
  _SignOffFilter   drops "How can I assist you?"-style sentences from replies
  ACTION_OPENERS   a reply that claims an action although no tool ran ("Opening X, sir.")
  CANT_OPENERS     a reply that disclaims an ability he may well have a tool for ("I'm afraid I can't…")
  pick_tool        instead of arguing with the model about either, ask it one multiple-choice question — which tool
                   does this, or none? — and then tell it to use exactly that tool (FORCE_CUE)
  _LOOKUP_TOOLS    the same question as a second opinion when it simply starts talking, for lookup tools only
  _NEEDS_CUE       web_search / type_text / mouse_click / mouse_scroll only run when the request actually asks for them
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from loguru import logger

from jarvis.config import Settings, load_examples, load_persona
from jarvis.events import AssistantFinal, AssistantToken, EventBus, Metrics
from jarvis.llm.context import build_context, build_stable_context
from jarvis.llm.router import STOP, LLMRouter
from jarvis.tools.registry import ToolRegistry

TextCB = Callable[[str], Awaitable[None] | None]

# Replies that *claim* an action when no tool was called are bluffs. Four shapes, each optionally after a short
# preamble ("Apologies, sir. …", "Of course, sir — …"):
#   "Opening X…"                       present participle
#   "I'll move / let me check …"       announcement in the future tense
#   "I've switched / I have set …"     claimed completion in the perfect tense
#   "Done, sir: …", "Are you certain…" claimed completion / a hand-rolled confirmation (the tool tier does that)
_PREAMBLE = (
    r"(?:(?:my\s+)?(?:apologies|of course|certainly|right away|straight away|very well|at once|understood|indeed|yes|"
    r"absolutely|as you wish|immediately|one moment)\b[^.!?\n]{0,30}(?:[.!?,:;—–-]+\s*|\s+))?"
)
_ING = (
    r"opening|launching|starting|closing|quitting|playing|searching|looking|finding|locating|setting|muting|unmuting|turning|"
    r"locking|shutting|restarting|sleeping|taking|showing|switching|adjusting|increasing|decreasing|lowering|raising|powering|"
    r"going\s+(?:offline|silent|quiet|dark)|hiding|dimming|folding|moving|enabling|disabling|activating|deactivating|entering|"
    r"engaging|resizing|enlarging|shrinking|returning|putting|changing|updating|configuring|sending|creating|adding|removing|"
    r"deleting|scheduling|running|checking|scanning|bringing|docking|repositioning|relocating|brightening|stopping|pausing|"
    r"resuming|minimi[sz]ing|maximi[sz]ing|focusing|typing|pressing|capturing|clicking|double-?clicking|right-?clicking|scrolling|hovering|tapping|selecting"
)
_BASE = (
    r"open|launch|start|close|quit|play|search|look|find|locate|set|mute|unmute|turn|lock|shut|restart|sleep|take|show|switch|"
    r"adjust|increase|decrease|lower|raise|power|go\s+(?:offline|silent|quiet|dark)|hide|dim|fold|move|enable|disable|activate|"
    r"deactivate|enter|engage|resize|enlarge|shrink|return|put|change|update|configure|send|create|add|remove|delete|schedule|"
    r"run|check|scan|bring|dock|reposition|relocate|brighten|stop|pause|resume|minimi[sz]e|maximi[sz]e|focus|type|press|capture|"
    r"make|get|do\s+that|handle|take\s+care|speak|talk|silence|stay\s+(?:quiet|silent)|keep\s+(?:quiet|silent)|"
    r"try|retry|be\s+(?:offline|quiet|silent)|sign\s+off|log\s+off|click|double-?click|right-?click|scroll|hover|tap|select"
)
# Claimed state changes ("Text mode off, sir", "Voice back on", "Muted") — these are what a tool would have said.
_STATE_CLAIMS = (
    r"text(?:-only|\s+only)?\s+mode|voice\s+mode|voice\s+(?:back\s+)?(?:on|off)|muted|unmuted|silenced|silent\s+mode|quiet\s+mode|"
    r"auto-?hide\s+(?:on|off)|full\s+interface\s+(?:up|on)|hud\s+(?:hidden|shown)"
)
# "I've switched to text mode", "I have set the volume" — the perfect tense of the same verbs.
_DONE = (
    r"opened|launched|started|closed|quit|played|searched|found|located|set|muted|unmuted|turned|locked|shut|restarted|taken|"
    r"shown|switched|adjusted|increased|decreased|lowered|raised|powered|hidden|dimmed|folded|moved|enabled|disabled|activated|"
    r"deactivated|resized|enlarged|shrunk|returned|put|changed|updated|configured|sent|created|added|removed|deleted|scheduled|"
    r"run|checked|scanned|brought|docked|repositioned|relocated|brightened|stopped|paused|resumed|minimi[sz]ed|maximi[sz]ed|"
    r"focused|typed|pressed|captured|copied|saved|noted|remembered|reminded|clicked|double-?clicked|right-?clicked|scrolled|hovered|tapped|selected"
)
# "YouTube's open, sir." / "Spotify is up." — the confirmation he gives after open_app (and the shape of the example
# in config/examples.yaml), said without having opened anything. Kept narrow, because much ordinary talk begins
# "<something> is up / running": it must be the whole clause (punctuation follows), and not about "it", "what",
# "everything", "all systems" and the like.
_NOW_OPEN = (
    r"(?!(?:it|that|this|what|who|there|here|everything|something|anything|nothing|all|time|life|he|she|we|you|i|things|systems?|not|no|none|nobody|much|"
    r"my|your|our|his|her|their)\b)"
    r"(?:the\s+)?[\w.&+-]+(?:\s+[\w.&+-]+){0,3}?(?:'s|\s+is|\s+are)\s+(?:now\s+)?(?:open|up|running|launched|closed|playing)(?:\s+now)?\s*[,.!]"
)
ACTION_OPENERS = re.compile(
    rf"^\W*{_PREAMBLE}(?:(?:{_ING})\b|(?:i(?:'ll|\s+will|\s+shall|\s+am\s+going\s+to|'m\s+going\s+to)|let\s+me|allow\s+me\s+to)\s+(?:{_BASE})\b|"
    rf"i(?:'ve|\s+have)\s+(?:just\s+|now\s+|already\s+)?(?:{_DONE})\b|"
    rf"(?:{_STATE_CLAIMS})\b|{_NOW_OPEN}|"
    r"done\b|completed\b|finished\b|all\s+set\b|consider\s+it\s+done|are\s+you\s+(?:certain|sure)|shall\s+i\s+(?:proceed|go\s+ahead))",
    re.IGNORECASE,
)
_PREAMBLE_RE = re.compile(rf"^\W*{_PREAMBLE}", re.IGNORECASE)
NUDGE = (
    "SYSTEM CHECK: you announced an action but called no tool, so nothing has happened. If an action was asked for, call "
    "the right tool now with the right arguments. If no tool applies, say so in one short sentence."
)
# The opposite mistake: disclaiming an ability he has. Deep into a conversation the small model answers "what's the
# weather like?" with "I'm afraid I don't have access to real-time weather data" although get_weather is right there,
# and it once met "shut yourself down" with "I cannot assist with that request". Arguing with it in words does not
# help (a "check your tools" nudge got 0 tool calls out of 8). What does: when a reply *opens* by saying he cannot,
# it is cut off and the model is asked one multiple-choice question — which tool does this, or none? (LLMRouter.
# pick_tool: right 44 times out of 48) — and if it names a tool, the request is put again with FORCE_CUE (8/8).
CANT_OPENERS = re.compile(
    r"^\W*(?:[\w']+,\s+)?"  # "Sir, …"
    r"(?:(?:i(?:'m|\s+am)\s+)?(?:so\s+)?(?:sorry|afraid)\b[^.!?\n]{0,12}[,.!—–-]*\s*|(?:my\s+)?apologies\b[^.!?\n]{0,12}[,.!—–-]*\s*|unfortunately,?\s+)*"
    r"(?:i(?:'m|\s+am)\s+afraid\s+(?:that\s+)?)?"
    r"(?:i\s+(?:\w+ly\s+)?(?:can'?t|cannot|can\s+not|(?:don'?t|do\s+not)\s+(?:\w+ly\s+)?have)\b|"
    r"i(?:'m|\s+am)\s+(?:\w+ly\s+)?(?:unable|not\s+(?:\w+ly\s+)?(?:able|equipped|capable|permitted|allowed))\b|"
    r"that(?:'s|\s+is)\s+(?:not\s+something|beyond)\b)",
    re.IGNORECASE,
)
FORCE_CUE = "(Use your {tool} tool for this now.)"  # appended to the user's message for one request, like CHAT_CUE
# When the model simply starts *talking* (no claim, no refusal), the which-tool question is only allowed to send the turn
# to a tool that looks something up. That is where the misses are — deep in a chat it answers "what's on my screen?" or
# "what's the weather like?" from imagination — whereas for tools that change something the question has false alarms
# that hurt: it named text_mode for "can you talk to me normally?" and switched his voice *off*.
_LOOKUP_TOOLS = frozenset({
    "get_weather", "describe_screen", "system_status", "network_status", "get_volume", "get_datetime", "get_clipboard",
    "list_reminders", "list_windows", "list_apps", "recall", "search_files", "fetch_page",
})
# The conversation lane's cue, appended to the user's message for that one request (never stored in the history).
CHAT_CUE = (
    "(No tool is needed for this — {title} is talking to you. Stay in character and talk back like the witty, loyal friend "
    "you are: answer what was actually said, in plain spoken sentences without markdown or emojis. Do not offer help and "
    "do not ask what is needed. If the question is about you, answer truthfully from the 'About yourself' facts. You have "
    "done nothing on the PC in this reply, so never say or imply that you did.)"
)
CHAT_CUE_STRICT = " (Do not announce, promise or describe any action whatsoever — only conversation.)"

# Two tools have a side effect you can see, and the small model also reaches for them on plain conversation: "tell me
# something interesting" opened a Google tab (4 runs out of 4) and "say hi to Sanjay" typed "Hi Sanjay!" into whatever
# window had the focus. They run only when the request itself asks for that kind of thing; otherwise the call is
# ignored and the turn is answered as conversation.
_NEEDS_CUE = {
    "web_search": re.compile(
        r"\b(?:search|google|bing|duckduckgo|youtube|wikipedia|amazon|github|maps?|directions|online|web|internet|browse|browser|"
        r"look\s+(?:\w+\s+)?up|look\s+for|find|show\s+me|pull\s+up|videos?|news|latest|newest|price|score|near\s+me|buy)\b",
        re.IGNORECASE,
    ),
    "type_text": re.compile(
        r"\b(?:type|typing|write|enter|input|dictate|spell|fill|paste|jot|note\s+down|reply|respond|answer|send|message|text|put)\b",
        re.IGNORECASE,
    ),
    # The mouse, likewise: a click nobody asked for is the last thing wanted (it is asked about first anyway — the
    # `confirm` tier — but he should not even ask).
    "mouse_click": re.compile(
        r"\b(?:click|double.?click|right.?click|tap|press|push|hit|select|choose|pick|open|close|mouse|pointer|cursor|hover|point|check|uncheck|tick|untick|toggle|"
        r"go\s+to|switch\s+to|button|link|tab|menu|icon|field|box|option)\b",
        re.IGNORECASE,
    ),
    "mouse_scroll": re.compile(
        r"\b(?:scroll\w*|wheel|mouse|page\s+(?:up|down)|(?:go|move|further|keep\s+going)\s+(?:up|down)|(?:to\s+)?the\s+(?:very\s+)?(?:top|bottom|end|start|beginning))\b",
        re.IGNORECASE,
    ),
}


def _uncalled_for(tool_names: list[str], request: str) -> bool:
    """True if every tool the model wants is one of `_NEEDS_CUE` and nothing in the request asks for it."""
    return bool(tool_names) and all(n in _NEEDS_CUE and not _NEEDS_CUE[n].search(request) for n in tool_names)

# Help-desk sign-offs the small model loves to append ("How can I assist you today, sir?"). The persona forbids them and
# the conversation lane mostly avoids them; `_SignOffFilter` drops the stragglers sentence by sentence as a reply streams.
_SIGNOFF_LEAD = r"^\W*(?:(?:so|now|and|but|well|anyway|otherwise|meanwhile)\b[, ]*)?"
_SIGNOFF_START = re.compile(
    _SIGNOFF_LEAD + r"(?:how\s+(?:else\s+)?(?:can|may|might)\s+i\b|what\s+(?:else\s+)?(?:can|may)\s+i\s+do\b|"
    r"what\s+would\s+you\s+like\s+me\s+to\b|(?:please\s+|just\s+)?let\s+me\s+know\b|is\s+there\s+(?:anything|something)\b|"
    r"i(?:'m|\s+am)\s+(?:always\s+)?(?:here|ready|happy|glad)\s+to\b|(?:please\s+)?(?:feel\s+free|don'?t\s+hesitate)\b|"
    r"(?:shall|can|may)\s+i\s+(?:do|help|assist)\b|if\s+(?:you\s+need|there(?:'s|\s+is))\s+anything\b|anything\s+else\b)",
    re.IGNORECASE,
)
_SIGNOFF_FULL = re.compile(
    _SIGNOFF_LEAD + r"(?:"
    r"how\s+(?:else\s+)?(?:can|may|might)\s+i\s+(?:assist|help|serve|be\s+of\s+(?:service|assistance|help)|make\s+your\s+day)\b.*|"
    r"what\s+(?:else\s+)?(?:can|may)\s+i\s+do\s+for\s+you\b.*|"
    r"what\s+would\s+you\s+like\s+me\s+to\s+(?:do|help|assist)\b.*|"
    r"(?:please\s+|just\s+)?let\s+me\s+know\s+(?:if|when|how|what|should)\b.*|"
    r"is\s+there\s+(?:anything|something)\s+(?:else\s+)?(?:i\s+can|you(?:'d|\s+would)\s+like|you\s+need|more)\b.*|"
    r"i(?:'m|\s+am)\s+(?:always\s+)?(?:here|ready|happy|glad)\s+to\s+(?:help|assist)\b.*|"
    r"(?:please\s+)?(?:feel\s+free|don'?t\s+hesitate)\s+to\s+(?:ask|reach\s+out|let\s+me\s+know|call)\b.*|"
    r"(?:shall|can|may)\s+i\s+(?:do|help(?:\s+you)?(?:\s+with)?|assist(?:\s+you)?(?:\s+with)?)\s+(?:anything|something)\b.*|"
    r"if\s+(?:you\s+need|there(?:'s|\s+is))\s+anything\b.*|"
    r"anything\s+else(?:\s+i\s+can\s+(?:do|help\s+with))?(?:,?\s+\w+)?"
    r")\W*$",
    re.IGNORECASE | re.DOTALL,
)
_SENTENCE_END = re.compile(r"[.!?…]+[\"')\]]*(?:\s+|$)")


def _plain(s: str) -> str:
    """The model types “I’m” as often as "I'm"; the patterns above are written with straight quotes."""
    return s.replace("’", "'").replace("‘", "'")


class _Gate:
    """Watches the first words of a streamed reply and decides what happens to it.

    pass    stream it through to the user (the default once decided)
    hold    it opens like an action claim ("Opening X…", "Done, sir") and no tool has succeeded — or, with `cant`, like a
            disclaimer ("I'm afraid I can't…"): buffer everything so the agent can see whether a tool call follows —
            or, with `stop_on_claim`, stop the stream at once
    switch  (`switch=True`: the action lane before any tool has run) it is plain talk, i.e. conversation: stop the
            stream without emitting anything; the agent asks again in the conversation lane
    """

    def __init__(self, emit: Callable[[str], Awaitable[None]], *, guard: bool, switch: bool = False, stop_on_claim: bool = False, cant: bool = False) -> None:
        self._emit = emit
        self._buf = ""
        self._guard = guard
        self._switch = switch
        self._stop_on_claim = stop_on_claim
        self._cant = cant
        self._decided = not (guard or switch or cant)
        self.held = False
        self.disclaimed = False  # held because it opened with "I can't…" rather than with a claimed action
        self.switched = False

    async def feed(self, delta: str) -> Any:
        """Returns `STOP` when the rest of this stream is not wanted (lane switch, or a claim with stop_on_claim)."""
        if self.switched or (self.held and self._stop_on_claim):
            return STOP
        if self._decided and not self.held:
            await self._emit(delta)
            return None
        self._buf += delta
        if self._decided:
            return None  # held: keep buffering until the stream ends
        buf = _plain(self._buf)
        if len(buf) < 28 and buf.count(" ") < 4 and not buf.rstrip().endswith((".", "!", "?")):
            return None
        m = _PREAMBLE_RE.match(buf)
        if m and re.search(r"[a-z]", buf[: m.end()], re.IGNORECASE) and len(buf) - m.end() < 16 and len(buf) < 90:
            return None  # "Apologies, sir. I'll" so far — wait for what follows before deciding
        return await self._decide()

    async def _decide(self) -> Any:
        self._decided = True
        opening = _plain(self._buf)
        self.held = self._guard and bool(ACTION_OPENERS.match(opening))
        if not self.held and self._cant and CANT_OPENERS.match(opening):
            self.held = self.disclaimed = True
            return STOP  # nothing more to learn from the rest of a refusal
        if self.held:
            return STOP if self._stop_on_claim else None
        if self._switch:
            self.switched = True
            self._buf = ""
            return STOP
        await self._emit(self._buf)
        self._buf = ""
        return None

    async def settle(self) -> None:
        """The stream ended: decide on whatever was buffered (a short reply may never have crossed the threshold)."""
        if not self._decided and self._buf:
            await self._decide()

    async def flush(self) -> None:
        if self._buf:
            await self._emit(self._buf)
            self._buf = ""

    def discard(self) -> None:
        self._buf = ""


class _SignOffFilter:
    """Forwards streamed reply text to `emit`, minus help-desk sign-off sentences.

    Only the first few words of each sentence are held back (to see whether it *opens* like a sign-off); an ordinary
    sentence then streams through as it arrives. `text` is what was actually let through — that, not the raw model
    output, is what goes into the history, so later turns have no sign-offs to imitate."""

    def __init__(self, emit: Callable[[str], Awaitable[None]]) -> None:
        self._emit = emit
        self._pending = ""  # the part of the current sentence not released yet
        self._passing = False  # the current sentence was judged harmless: let the rest of it through as it comes
        self._dropped = ""  # swallowed sign-offs (said after all if they turn out to be the whole reply)
        self.text = ""

    async def _out(self, piece: str) -> None:
        if piece:
            self.text += piece
            await self._emit(piece)

    async def feed(self, delta: str) -> None:
        self._pending += delta
        while self._pending:
            end = _SENTENCE_END.search(self._pending)
            if self._passing:
                if end is None:
                    await self._out(self._pending)
                    self._pending = ""
                    return
                await self._out(self._pending[: end.end()])
                self._pending = self._pending[end.end() :]
                self._passing = False
                continue
            if end is not None:  # a whole sentence is in: keep it or drop it
                sentence, self._pending = self._pending[: end.end()], self._pending[end.end() :]
                if _SIGNOFF_FULL.match(_plain(sentence.strip())):
                    self._dropped += sentence
                else:
                    await self._out(sentence)
                continue
            head = _plain(self._pending.lstrip())
            if (len(head) < 24 and head.count(" ") < 4) or _SIGNOFF_START.match(head):
                return  # too early to tell, or it opens like a sign-off: wait for the end of the sentence
            self._passing = True

    async def finish(self) -> None:
        """End of the reply: release what is left. If *everything* was a sign-off, say it rather than say nothing."""
        rest, self._pending = self._pending, ""
        if rest.strip():
            if _SIGNOFF_FULL.match(_plain(rest.strip())):
                self._dropped += rest
            else:
                await self._out(rest)
        if not self.text.strip() and self._dropped.strip():
            await self._out(self._dropped)
        self._dropped = ""


class Agent:
    def __init__(self, settings: Settings, router: LLMRouter, registry: ToolRegistry, bus: EventBus) -> None:
        self.s = settings
        self.router = router
        self.registry = registry
        self.bus = bus
        self.history: list[dict[str, Any]] = []
        self.model_override: str | None = None
        self._prompt_tokens = 0  # size of the last full prompt, as counted by Ollama (0 = unknown / cloud model)
        try:
            self.examples = load_examples(settings)  # tone-setting exchanges, part of the (cached) prompt prefix
        except ValueError as e:
            logger.warning("ignoring config/examples.yaml: {}", e)
            self.examples = []
        self._restore_history()

    def _two_lane(self, model: str) -> bool:
        mode = self.s.llm.chat_lane
        return mode == "on" or (mode == "auto" and self.router.is_local(model))

    # ---- history -------------------------------------------------------------------------------
    def _trim(self) -> None:
        """Keep roughly the last N exchanges — and keep the prompt inside the local model's context window.

        Cuts always land on a user message so no tool exchange is left headless (an orphaned `tool` message confuses
        the model and some APIs reject it)."""
        keep = self.s.memory.history_turns * 2
        if len(self.history) > keep:
            # Drop the oldest third in one go rather than one exchange per turn: every cut changes the start of the
            # history, so Ollama must re-read everything after it (~0.5 s). This way that happens once every few turns.
            self._cut(len(self.history) - keep * 2 // 3)
        # The persona, 53 tool schemas and the examples already take ~7,200 of Ollama's `num_ctx` tokens, so a long chat
        # or a few bulky tool results can fill the rest before N exchanges are reached. If the prompt overflows, Ollama
        # silently drops the oldest messages on every single turn, which also defeats its prompt cache. So when the last
        # prompt (Ollama's own count) leaves no room for another exchange, drop the older half of the history at once.
        room = self.s.llm.ollama_num_ctx - self.s.llm.max_tokens - 450
        if self._prompt_tokens > room and len(self.history) > 2:
            before = len(self.history)
            self._cut(before // 2)
            logger.info("context nearly full ({} of {} tokens): dropped the {} oldest history messages", self._prompt_tokens, self.s.llm.ollama_num_ctx, before - len(self.history))
            self._prompt_tokens = 0  # unknown again until the next request reports it

    def _cut(self, n: int) -> None:
        """Drop the first `n` history messages, or a few more so that what remains starts with a user message."""
        while n < len(self.history) and self.history[n].get("role") != "user":
            n += 1
        self.history = self.history[n:]

    def reset(self) -> None:
        """Forget the current conversation — also across restarts (a `system` marker row stops the resume there)."""
        self.history.clear()
        try:
            from jarvis.memory.store import get_store

            get_store().log_message("system", "[conversation reset]")
        except Exception as e:  # noqa: BLE001
            logger.debug("could not persist reset marker: {}", e)

    def _restore_history(self) -> None:
        """Continue where we left off: reload the recent conversation from SQLite if it is fresh enough.

        Each turn is stored as user text, (optionally) the tool exchange as one JSON `tool` row — the assistant's
        tool_calls message plus the tool results — and the final assistant text. Restoring the tool exchange matters:
        a history of "move the reactor" → "Done, sir" pairs *without* the tool calls between them teaches a small model
        to answer settings/action requests with text and skip the tool. A `system` row (written by `reset()`) is a hard
        boundary: nothing before it is restored.
        """
        hours = self.s.memory.resume_hours
        if hours <= 0:
            return
        try:
            from jarvis.memory.store import get_store

            rows = get_store().recent_messages(limit=self.s.memory.history_turns * 3)
        except Exception as e:  # noqa: BLE001
            logger.debug("history restore skipped: {}", e)
            return
        for i in range(len(rows) - 1, -1, -1):  # keep only what came after the last reset marker
            if rows[i]["role"] == "system":
                rows = rows[i + 1 :]
                break
        if not rows:
            return
        last = datetime.fromisoformat(rows[-1]["ts"])
        age_h = (datetime.now() - last).total_seconds() / 3600
        if age_h > hours:
            logger.debug("previous conversation is {:.1f} h old; starting fresh", age_h)
            return
        history: list[dict[str, Any]] = []
        for r in rows:
            if r["role"] in ("user", "assistant"):
                history.append({"role": r["role"], "content": r["text"]})
            elif r["role"] == "tool":
                try:
                    msgs = json.loads(r["text"])
                except ValueError:
                    continue
                if isinstance(msgs, list):
                    history.extend(m for m in msgs if isinstance(m, dict) and m.get("role") in ("assistant", "tool"))
        while history and history[0].get("role") != "user":  # the window may have cut into a turn
            history.pop(0)
        self.history = history
        self._trim()
        logger.info("resumed conversation: {} messages, last one {:.0f} min ago", len(self.history), age_h * 60)

    def _persist(self, user_text: str, assistant_text: str, model: str, tool_exchange: list[dict[str, Any]] | None = None) -> None:
        try:
            from jarvis.memory.store import get_store

            store = get_store()
            store.log_message("user", user_text)
            if tool_exchange:
                store.log_message("tool", json.dumps(tool_exchange, ensure_ascii=False, default=str), meta=model)
            store.log_message("assistant", assistant_text, meta=model)
        except Exception as e:  # noqa: BLE001
            logger.debug("could not persist turn: {}", e)

    def _emitter(self, on_text: TextCB | None) -> Callable[[str], Awaitable[None]]:
        """Reply text goes two ways at once: the event bus (HUD) and the caller's callback (the speaker)."""

        async def emit_text(delta: str) -> None:
            await self.bus.emit(AssistantToken(text=delta))
            if on_text:
                r = on_text(delta)
                if r is not None and hasattr(r, "__await__"):
                    await r

        return emit_text

    async def _finish_turn(self, user_text: str, turn_messages: list[dict[str, Any]], final_text: str, model: str, first_token_ms: int | None, t_start: float) -> None:
        """Keep the turn in context and on disk alike — user, any tool exchange, final assistant text — and report it."""
        self.history.extend(turn_messages)
        self.history.append({"role": "assistant", "content": final_text})
        self._trim()
        self._persist(user_text, final_text, model, tool_exchange=turn_messages[1:])
        total_ms = int((time.perf_counter() - t_start) * 1000)
        await self.bus.emit(AssistantFinal(text=final_text))
        await self.bus.emit(Metrics(model=model, llm_first_token_ms=first_token_ms, total_ms=total_ms))
        logger.info("turn done in {} ms (first token {} ms) via {}", total_ms, first_token_ms, model)

    async def prime(self) -> None:
        """Have the local model evaluate the fixed part of the prompt once (persona, tool schemas, examples, restored
        history) so the first real turn after boot finds it in Ollama's prompt cache instead of paying ~2 s for it."""
        model = self.model_override or self.s.llm.primary
        if not self.router.is_local(model):
            return  # a cloud model would bill the whole prompt for nothing
        system = {"role": "system", "content": load_persona(self.s, build_stable_context(), model)}
        warm_up = {"role": "user", "content": f"[{build_context(window=False)}]\n(warm-up)"}
        t0 = time.perf_counter()
        r = await self.router.stream([system, *self.examples, *self.history, warm_up], tools=self.registry.schemas(), model=model, max_tokens=1)
        logger.debug("prompt cache primed: {} tokens in {:.1f}s", r.stats.prompt_tokens if r.stats else "?", time.perf_counter() - t0)

    # ---- main entry ----------------------------------------------------------------------------
    async def respond(
        self,
        text: str,
        *,
        image_b64: str | None = None,
        image_mime: str = "image/png",
        on_text: TextCB | None = None,
        model: str | None = None,
    ) -> str:
        """Run one user turn to completion. Streams reply text via `on_text` and the event bus."""
        t_start = time.perf_counter()
        emit_text = self._emitter(on_text)

        if image_b64 and not model and not self.model_override:
            return await self._vision_turn(text, image_b64, image_mime, emit_text, t_start)

        chosen = model or self.model_override or self.s.llm.primary
        title = self.s.assistant.user_title
        system = {"role": "system", "content": load_persona(self.s, build_stable_context(), chosen)}
        user_msg = self._user_message(f"[{build_context()}]\n{text}", image_b64, image_mime)
        messages: list[dict[str, Any]] = [system, *self.examples, *self.history, user_msg]
        two_lane = self._two_lane(chosen) and not image_b64
        # What the conversation lane and the history see: the same message without the active-window title.
        plain_user = f"[{build_context(window=False)}]\n{text}"

        final_text = ""
        first_token_ms: int | None = None
        turn_messages: list[dict[str, Any]] = [user_msg if image_b64 else {"role": "user", "content": plain_user}]
        tools_called = 0  # tool calls attempted this turn (once > 0 the turn is a command for good)
        tools_ok = 0  # …of which succeeded or were declined by the user (until then nothing may be claimed as done)
        tool_rounds = 0  # LLM rounds that ended in tool calls (capped by llm.max_tool_rounds)
        nudged = False  # the one bluff nudge of this turn has been spent
        nudge_at: int | None = None  # where the nudge exchange starts in `messages` (so it can be taken out again)
        asked = False  # the one "which tool does this?" question of this turn has been spent (see CANT_OPENERS)
        force: str | None = None  # its answer: the tool the next action-lane request is told to use
        lane = "action"
        chat_tries = 0  # passes made in the conversation lane (at most two)
        strict = False  # the first conversational reply claimed an action: the second pass is told not to
        vetoes = 0  # uncalled-for tool calls ignored this turn (see _NEEDS_CUE)

        for step in range(self.s.llm.max_tool_rounds + 7):  # tool rounds + the few lane switches / retries a turn can take
            # After two ignored calls the model does not get the tools at all for its next try, so it has to talk.
            tools = self.registry.schemas() if tool_rounds < self.s.llm.max_tool_rounds and vetoes < 2 else None
            out = _SignOffFilter(emit_text)
            may_switch = two_lane and tools_called == 0 and chat_tries < 2
            # "I can't…" is only questioned where there is a conversation lane to fall back on, once, before any tool ran.
            may_ask = two_lane and not asked and not nudged and tools is not None and tools_called == 0
            if lane == "chat":
                cue = CHAT_CUE.format(title=title) + (CHAT_CUE_STRICT if strict else "")
                request = [*messages[:-1], {"role": "user", "content": f"{plain_user}\n{cue}"}]
                # First pass only: stop if the reply opens like an action claim (→ one stricter second pass) or like
                # "I can't…" (→ which tool does this? → back to the action lane to use it). The second pass is final.
                gate = _Gate(out.feed, guard=chat_tries == 1, stop_on_claim=True, cant=chat_tries == 1 and may_ask)
            else:
                # (`force`: the model named the tool for this a moment ago — tell it to use it, on the user's own message.)
                request = messages if force is None else [*messages[:-1], {"role": "user", "content": f"{user_msg['content']}\n{FORCE_CUE.format(tool=force)}"}]
                force = None
                # Until a tool has succeeded: hold back replies that *sound* like actions so we can verify one happened.
                # Before any tool was even tried: hand plain talk over to the conversation lane — unless it opens with
                # "I can't…", which is questioned first.
                gate = _Gate(out.feed, guard=tools_ok == 0, switch=may_switch, cant=may_ask)
            t_round = time.perf_counter()
            result = await self.router.stream_with_fallback(request, tools=tools, model=chosen, on_text=gate.feed)
            if result.stats and result.stats.prompt_tokens:  # (a reply cut short reports no count)
                self._prompt_tokens = result.stats.prompt_tokens
            logger.debug(
                "llm step {} lane={} model={} first_token={} ms total={} ms text={!r} tool_calls={}{}",
                step, lane, result.model, result.first_token_ms, result.total_ms, result.text[:80], [tc.name for tc in result.tool_calls],
                " [cut short]" if result.stopped else "",
            )

            if result.tool_calls and two_lane and tools_called == 0 and _uncalled_for([tc.name for tc in result.tool_calls], text):
                logger.info("ignoring {} — nothing in {!r} asks for it; answering as conversation", [tc.name for tc in result.tool_calls], text[:80])
                gate.discard()
                if nudge_at is not None:  # the conversation lane re-asks the user's own message, without the nudge
                    del messages[nudge_at:]
                    nudge_at = None
                vetoes += 1
                lane, chat_tries = "chat", max(chat_tries, 1)
                continue

            if result.tool_calls:
                # A command, whichever lane it came from. From here on the turn stays in the action lane.
                gate.discard()  # any preamble text before a tool call is not spoken
                if first_token_ms is None and result.first_token_ms is not None:
                    first_token_ms = int((t_round - t_start) * 1000) + result.first_token_ms
                if nudge_at is not None:
                    del messages[nudge_at:]  # the nudge did its job; keep it out of the rest of the turn
                    nudge_at = None
                lane = "action"
                tools_called += len(result.tool_calls)
                tool_rounds += 1
                assistant_msg = result.as_assistant_message()
                messages.append(assistant_msg)
                turn_messages.append(assistant_msg)
                direct_reply: str | None = None
                for tc in result.tool_calls:
                    outcome = await self.registry.run(tc.name, tc.arguments, call_id=tc.id)
                    # A call that failed (bad arguments, an error) leaves the request open: "I'll try again" with no new
                    # call is then a bluff like any other. A declined confirmation settles it — never re-ask.
                    tools_ok += outcome.ok or outcome.content.startswith("NOT DONE")
                    tool_msg = {"role": "tool", "tool_call_id": tc.id, "name": tc.name, "content": outcome.content}
                    messages.append(tool_msg)
                    turn_messages.append(tool_msg)
                    spec = self.registry.get(tc.name)
                    if spec and spec.speak_result and outcome.ok and len(result.tool_calls) == 1:
                        direct_reply = outcome.content
                if direct_reply:
                    # The tool's output is already the answer (e.g. describe_screen): speak it, skip another LLM round.
                    await emit_text(direct_reply)
                    final_text = direct_reply
                    break
                continue

            await gate.settle()
            if lane == "action":
                if gate.switched or (may_switch and not gate.held and not result.text.strip()):
                    # The model started talking instead of calling a tool: conversation — almost always. Deep in a chat
                    # it also talks its way past questions a tool should answer ("what's on my screen?" → a made-up
                    # answer), so get a second opinion first: which tool does this, or none? (~0.2 s.) If it names a
                    # tool that looks something up, put the request again and have that tool used (see _LOOKUP_TOOLS).
                    if nudge_at is not None:  # (a nudge was answered with plain talk: it was conversation after all)
                        del messages[nudge_at:]
                        nudge_at = None
                    if may_ask:
                        asked = True
                        named = await self.router.pick_tool(messages, tools, chosen)
                        if named in _LOOKUP_TOOLS:
                            force = named
                            logger.info("he started talking ({!r}) but names {} for this request — using it", result.text[:40], force)
                            continue
                        if named:
                            logger.debug("second opinion named {} — not a lookup, so it stays conversation", named)
                    lane, chat_tries = "chat", chat_tries + 1
                    logger.debug("no tool needed → conversation lane")
                    continue
                if gate.held and tools is not None:
                    gate.discard()
                    if may_ask:
                        # He announced an action without calling a tool ("Opening X, sir.") or began to say he cannot.
                        # Don't argue — ask which tool does it. A name: use it. None: it was conversation ("say hi to
                        # Sanjay" → "I'll send him a greeting"), and the conversation lane will answer it as such.
                        asked = True
                        force = await self.router.pick_tool(messages, tools, chosen)
                        logger.info("reply opened like {} ({!r}); the model names {} for this", "a refusal" if gate.disclaimed else "an action claim", result.text[:50], force or "no tool")
                        if force is None:
                            lane, chat_tries = "chat", chat_tries + 1
                        continue
                    if not nudged:
                        # Cloud models (no second lane), a request whose first tool call failed ("I'll try again" with no
                        # new call), or a claim made even after the question above: say it in words, once.
                        logger.warning("model announced an action without a tool call; nudging: {!r}", result.text[:80])
                        nudged, nudge_at = True, len(messages)
                        messages.append({"role": "assistant", "content": result.text})
                        messages.append({"role": "user", "content": NUDGE})
                        continue
                    # Still only talk after the nudge: don't speak a promise nothing will keep (and don't teach it to
                    # the next turns via the history) — admit it instead.
                    logger.warning("model kept announcing without a tool call: {!r}", result.text[:80])
                    final_text = f"I'm afraid that didn't go through, {title} — could you put it another way?"
                    await emit_text(final_text)
                    break
            elif gate.held and chat_tries == 1:
                # Even as conversation he opens with "I'm afraid I can't…" (the screen, the weather) or with a claimed
                # action ("I'll be offline then"): the action lane may have walked past a tool that does it. Ask — a
                # name sends the turn back to the action lane to use it; "none" gets the second, final pass (told not
                # to claim anything, if that is what the first one did).
                if may_ask:
                    asked = True
                    force = await self.router.pick_tool(messages, tools, chosen)
                    logger.info("conversation reply opened like {} ({!r}); the model names {} for this", "a refusal" if gate.disclaimed else "an action claim", result.text[:50], force or "no tool")
                    if force is not None:
                        lane = "action"
                        continue
                strict, chat_tries = not gate.disclaimed, 2
                continue
            await gate.flush()
            await out.finish()
            final_text = out.text.strip()
            if first_token_ms is None and result.first_token_ms is not None:
                first_token_ms = int((t_round - t_start) * 1000) + result.first_token_ms
            break
        else:
            final_text = f"I've done what I can, {title}."
            await emit_text(final_text)

        if not final_text.strip():
            final_text = f"Done, {title}." if tools_ok else f"I'm afraid I have nothing useful to say to that, {title}."
            await emit_text(final_text)

        await self._finish_turn(text, turn_messages, final_text, chosen, first_token_ms, t_start)
        return final_text

    async def run_direct(self, text: str, tool: str, args: dict[str, Any] | None = None, *, on_text: TextCB | None = None) -> str:
        """A fast-path command: run one tool without asking the model ("power down" → quit_jarvis) and record the turn
        exactly as if the model had called it — so the history keeps showing such requests answered by a tool call."""
        t_start = time.perf_counter()
        title = self.s.assistant.user_title
        args = args or {}
        call_id = f"direct_{time.time_ns() % 1_000_000}"
        call_msg = {"role": "assistant", "content": None, "tool_calls": [{"id": call_id, "type": "function", "function": {"name": tool, "arguments": json.dumps(args)}}]}
        outcome = await self.registry.run(tool, args, call_id=call_id)
        spec = self.registry.get(tool)
        if outcome.ok:
            reply = outcome.content if spec and spec.speak_result else f"Done, {title}."
        elif outcome.content.startswith("NOT DONE"):
            reply = f"Very well, {title}, cancelled."
        else:
            reply = f"I'm afraid that failed, {title}: {outcome.content.removeprefix('Failed: ')}"
        await self._emitter(on_text)(reply)
        turn_messages = [
            {"role": "user", "content": f"[{build_context(window=False)}]\n{text}"},
            call_msg,
            {"role": "tool", "tool_call_id": call_id, "name": tool, "content": outcome.content},
        ]
        await self._finish_turn(text, turn_messages, reply, "fast-path", 0, t_start)
        return reply

    async def _vision_turn(self, text: str, image_b64: str, image_mime: str, emit_text: Callable[[str], Awaitable[None]], t_start: float) -> str:
        """An image was attached (HUD drop/paste): one tool-free round on the vision model, with the VRAM swap.

        The 7B vision model is slow with a long tool schema and poor at calling tools, so it only gets a short persona
        and the image. The exchange is still recorded in history (as text) so the chat model knows what was discussed.
        """
        question = text.strip() or "What do you see in this image?"
        system = {
            "role": "system",
            "content": (
                f"You are J.A.R.V.I.S., Tony Stark's AI, speaking to the user whom you address as '{self.s.assistant.user_title}'. "
                "Describe or answer questions about the attached image concisely and concretely, reading any important text verbatim. "
                "At most four sentences; this will be read aloud."
            ),
        }
        messages = [system, self._user_message(question, image_b64, image_mime)]
        try:
            async with self.router.vision_swap() as vision_model:
                result = await self.router.stream(messages, model=vision_model, on_text=emit_text, max_tokens=300, temperature=0.2, timeout=180)
        except Exception as e:  # noqa: BLE001
            logger.exception("vision turn failed")
            final_text = f"I'm afraid I couldn't analyse the image, {self.s.assistant.user_title}: {e}"
            await emit_text(final_text)
            vision_model = self.s.llm.vision or "?"
            first_token_ms = None
        else:
            final_text = result.text.strip()
            first_token_ms = result.first_token_ms
            if not final_text:
                final_text = f"I could not make anything out, {self.s.assistant.user_title}."
                await emit_text(final_text)
        user_text = f"[sent an image] {question}"
        await self._finish_turn(user_text, [{"role": "user", "content": user_text}], final_text, vision_model, first_token_ms, t_start)
        return final_text

    @staticmethod
    def _user_message(text: str, image_b64: str | None, mime: str) -> dict[str, Any]:
        if not image_b64:
            return {"role": "user", "content": text}
        return {
            "role": "user",
            "content": [
                {"type": "text", "text": text or "What do you see?"},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{image_b64}"}},
            ],
        }
