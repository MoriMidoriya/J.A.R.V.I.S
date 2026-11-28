"""The backend process: builds every subsystem and runs the voice loop and the HUD server.

Boot order matters for perceived latency:
  1. Audio stack (TTS, STT, wake word, VAD) loads in parallel threads (~10-20 s warm, ~60 s on first run).
  2. Jarvis says "Systems online" and starts listening. Fast-path intents ("daddy's home") work immediately.
  3. The LLM warms in the background: Ollama is started if it is not running (the server only, no window), then the
     model is loaded (a cold load after a reboot can take 60-90 s). If you ask something before it's ready, Jarvis
     says so and answers as soon as the model is up.
  4. A keep-alive pings Ollama every few minutes so the model never unloads while Jarvis is running.
"""

from __future__ import annotations

import asyncio
import socket
import sys
import time

from loguru import logger

from jarvis import options
from jarvis.audio.input import MicInput
from jarvis.audio.vad import SileroVAD
from jarvis.audio.wakeword import WakeWord
from jarvis.config import Settings, get_settings
from jarvis.events import EventBus, Notice, State, StateChanged, UiCommand
from jarvis.llm import ollama
from jarvis.llm.agent import Agent
from jarvis.llm.context import day_part
from jarvis.llm.router import LLMRouter
from jarvis.logging_setup import setup_logging
from jarvis.memory.scheduler import ReminderService
from jarvis.server.api import build_app
from jarvis.server.api import serve as serve_api
from jarvis.server.hub import Hub
from jarvis.stt import make_stt
from jarvis.tasks import spawn
from jarvis.tools import hud as hud_tools
from jarvis.tools import screen
from jarvis.tools.all import registry
from jarvis.tts import make_tts
from jarvis.tts.speaker import Speaker
from jarvis.ui.launcher import EXIT_PORT_BUSY
from jarvis.voice import VoicePipeline

LLM_WARMUP_TIMEOUT_S = 300
KEEPALIVE_EVERY_S = 600


class JarvisApp:
    """The backend: voice pipeline + HUD server. Always runs in its own process (`jarvis run --no-ui` is exactly
    this; `jarvis run` is the window process, which starts it as its child — see `ui.launcher`)."""

    def __init__(self, settings: Settings) -> None:
        self.s = settings
        self.bus = EventBus()
        self.router = LLMRouter(settings)
        registry.bus = self.bus
        screen.set_router(self.router)  # describe_screen shares the warm Ollama connection
        self.agent = Agent(settings, self.router, registry, self.bus)
        self.pipeline: VoicePipeline | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.hub = Hub(settings, self.bus)
        hud_tools.set_hooks(  # "power down", "text mode", "move to the top left"… by voice
            stop_backend=self.request_stop,
            window_attached=lambda: self.hub.window_attached,
            set_prefs=self.hub.set_prefs,
            current_prefs=lambda: self.s.ui,
        )
        options.on_change("new_conversation", self._new_conversation)  # "forget this conversation" (jarvis/options.py)
        self.reminders = ReminderService(self.bus)
        self.llm_ready = asyncio.Event()

    async def start(self) -> None:
        t0 = time.perf_counter()
        await self.bus.emit(StateChanged(state=State.BOOTING))
        loop = asyncio.get_running_loop()
        self.loop = loop

        # HUD server first, so the window can connect and show the boot sequence while models load.
        spawn(serve_api(build_app(self.s, self.hub, self.agent), self.s.ui.host, self.s.ui.port), "hud-server")
        # Kick the LLM warmup off first; it overlaps with the audio model loads.
        spawn(self._warm_llm(), "llm-warmup")
        # Pre-build the Start Menu app index so the first "open X" doesn't pay the ~1 s scan mid-turn.
        loop.run_in_executor(None, self._warm_apps_index)

        tts_f = loop.run_in_executor(None, self._load_tts)
        stt_f = loop.run_in_executor(None, self._load_stt)
        wake_f = loop.run_in_executor(None, lambda: WakeWord(self.s.assistant.wake_word, self.s.assistant.wake_threshold))
        vad_f = loop.run_in_executor(None, lambda: SileroVAD(self.s.audio.vad_threshold, self.s.audio.vad_silence_ms, max_utterance_s=self.s.audio.max_utterance_s))
        tts, stt, wake, vad = await asyncio.gather(tts_f, stt_f, wake_f, vad_f)

        # "speak slower", "change your voice to Lewis" (jarvis/options.py): the engine keeps its own copy of both.
        options.on_change("speech_speed", lambda v: setattr(tts, "speed", float(v)))
        options.on_change("voice", lambda v: asyncio.to_thread(self._use_voice, tts, v))
        speaker = Speaker(tts, self.bus, loop, output_device=self.s.audio.output_device)
        mic = MicInput(loop, sample_rate=self.s.audio.sample_rate, frame_ms=self.s.audio.frame_ms, device=self.s.audio.input_device)
        self.pipeline = VoicePipeline(self.s, self.bus, self.agent, stt, speaker, mic, wake, vad, llm_ready=self.llm_ready)
        registry.confirm_handler = self.pipeline.confirm
        self.hub.pipeline = self.pipeline
        self.reminders.start()  # after the pipeline exists so due reminders have someone to announce them
        spawn(self._system_stats(), "system-stats")

        logger.info("audio stack ready in {:.1f}s", time.perf_counter() - t0)
        await self.bus.emit(Notice(text="J.A.R.V.I.S. online"))
        greeting_part = day_part() if day_part() != "night" else "evening"
        tail = "" if self.llm_ready.is_set() else " Language model is still loading."
        await speaker.say(f"Systems online. Good {greeting_part}, {self.s.assistant.user_title}.{tail}")
        await self.pipeline.run()

    def _load_tts(self):
        tts = make_tts(self.s)
        tts.warmup()
        return tts

    async def _new_conversation(self, _value: object = None) -> None:
        """A clean slate: he forgets the conversation so far (not what he was asked to remember) and every HUD empties
        its transcript — also for one that connects later."""
        self.agent.reset()
        self.hub.history.clear()
        await self.bus.emit(UiCommand(action="clear"))

    @staticmethod
    def _use_voice(tts, voice: str) -> None:
        use = getattr(tts, "use_voice", None)
        if use is None:
            raise options.OptionError("this voice engine has no other voices to switch to")
        try:
            use(voice)
        except Exception as e:  # noqa: BLE001 — not downloaded and no network, a bad file …
            logger.warning("could not load voice {}: {}", voice, e)
            raise options.OptionError("I couldn't load that voice — a new one has to be downloaded once, and that needs the internet") from None

    def _load_stt(self):
        stt = make_stt(self.s)
        stt.warmup()
        return stt

    @staticmethod
    def _warm_apps_index() -> None:
        """Background: build the Start Menu index and make sure Everything's search instance is up."""
        try:
            from jarvis.tools import apps, everything

            t0 = time.perf_counter()
            n = len(apps._load_index())
            logger.debug("apps index ready: {} apps in {:.0f} ms", n, (time.perf_counter() - t0) * 1000)
            everything.ensure_running()
        except Exception as e:  # noqa: BLE001
            logger.warning("tool warmup failed: {}", e)

    async def _warm_llm(self) -> None:
        """Ensure Ollama is up (start it if needed), load the primary model into VRAM, then keep it alive."""
        t0 = time.perf_counter()
        if self.router.is_local(self.s.llm.primary):
            ok = await asyncio.to_thread(ollama.ensure_running, self.s.llm.ollama_base_url)
            if not ok:
                await self.bus.emit(Notice(level="error", text="Ollama is not reachable; local models unavailable"))
                self.llm_ready.set()  # don't gate forever; turns will surface the error
                return
        try:
            await self.router.complete([{"role": "user", "content": "Reply with the single word: ready"}], max_tokens=5, timeout=LLM_WARMUP_TIMEOUT_S)
            logger.info("llm {} warm in {:.1f}s", self.s.llm.primary, time.perf_counter() - t0)
        except Exception as e:  # noqa: BLE001
            logger.warning("llm warmup failed: {}", e)
        self.llm_ready.set()
        try:  # not worth delaying "ready" for: it only makes the *first* turn ~2 s quicker
            await self.agent.prime()
        except Exception as e:  # noqa: BLE001
            logger.debug("prompt priming skipped: {}", e)
        if self.router.is_local(self.s.llm.primary):
            spawn(self._keepalive(), "ollama-keepalive")

    def request_stop(self) -> None:
        """Thread-safe: cancel every task in the backend loop so `asyncio.run(start())` unwinds (mic/TTS close)."""
        if self.loop is None or self.loop.is_closed():
            return

        def _cancel_all() -> None:
            for t in asyncio.all_tasks(self.loop):
                t.cancel()

        self.loop.call_soon_threadsafe(_cancel_all)

    async def _system_stats(self) -> None:
        """Every 2 s while a HUD is connected: CPU / memory / GPU / temperatures / network / drives for the instrument
        tiles (jarvis.sysstats: all in-process, no subprocess per sample)."""
        from jarvis.sysstats import Collector

        col = await asyncio.to_thread(Collector)
        while True:
            await asyncio.sleep(col.interval_s)
            try:
                if not self.hub.clients:
                    col.reset()  # nobody is watching: keep the rate baselines fresh, read nothing
                    continue
                await self.bus.emit(await asyncio.to_thread(col.collect))
            except Exception as e:  # noqa: BLE001
                logger.debug("system stats failed: {}", e)

    async def _keepalive(self) -> None:
        """Re-arm Ollama's keep_alive timer so the model stays in VRAM while Jarvis runs (cheap no-op request)."""
        name = self.s.llm.primary.split("/", 1)[1]
        while True:
            await asyncio.sleep(KEEPALIVE_EVERY_S)
            try:
                # Same client + same num_ctx as chat requests, so this never triggers a reload.
                await self.router.ollama.warm(name, timeout=60)
                logger.debug("ollama keep-alive sent for {}", name)
            except Exception as e:  # noqa: BLE001
                logger.debug("keep-alive failed: {}", e)


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex((host, port)) == 0


def main(debug: bool = False) -> None:
    """`jarvis run --no-ui`: the backend proper — voice pipeline + HUD server, one asyncio loop on the main thread.
    (`jarvis run` is the HUD window, `ui.launcher.main`, which starts this as its child process.)"""
    s = get_settings()
    setup_logging(s, console_level="DEBUG" if debug else s.logging.level)
    if _port_in_use(s.ui.host, s.ui.port):
        # A second backend would load every model again, open the same microphone and answer everything twice — with
        # no HUD server of its own. (That happened once: two copies ran until Whisper failed for lack of memory.)
        logger.error("port {} is already in use — is J.A.R.V.I.S. already running? Not starting a second backend.", s.ui.port)
        sys.exit(EXIT_PORT_BUSY)
    app = JarvisApp(s)
    app.hub.on_shutdown = app.request_stop  # `POST /shutdown` from the HUD launcher
    try:
        asyncio.run(app.start())
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("shutting down")
    sys.exit(0)
