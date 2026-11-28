"""Typed configuration loaded from config/settings.yaml, overridable via env (JARVIS__SECTION__KEY).

Priority, highest first: environment variables (incl. the project's `.env`) → what was changed while running, by voice,
by typed text or in the HUD's settings drawer (`data/ui.json` for the HUD preferences, `data/settings.json` for the
rest — see jarvis/options.py) → `config/settings.yaml` + `config/permissions.yaml` → the defaults below.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"
MODELS_DIR = ROOT / "models"
DATA_DIR = ROOT / "data"
LOGS_DIR = ROOT / "logs"

load_dotenv(ROOT / ".env")


class AssistantCfg(BaseModel):
    user_title: str = "sir"
    user_name: str = "sir"
    wake_word: str = "hey_jarvis"
    wake_threshold: float = 0.5
    hot_window_seconds: float = 8.0
    # Follow-ups heard *without* the wake word (the hot window) are ignored when the speech recogniser is this unsure
    # of what it heard: that is nearly always someone else talking, the TV, or half a sentence (0 = accept everything).
    hot_window_min_confidence: float = Field(0.5, ge=0.0, le=1.0)
    language: str = "en"
    home_city: str | None = None  # for weather when no city is named; null = locate by IP


class ModelOpts(BaseModel):
    """Per-model overrides (keyed by the model string in `llm.model_opts`).

    think:  off     = ask Ollama to disable chain-of-thought (Qwen3 & co. honour `think: false`)
            on      = let the model think; Ollama separates it into the `thinking` field, which Jarvis ignores
                      (models that always reason, e.g. LFM2.5-8B-A1B — `think: false` would leak `<think>` text)
            prefill = start the assistant turn with an empty `<think></think>` block so the model skips reasoning
                      (LFM2.5-2.6B: same quality on tool calls, ~4x fewer tokens per turn)
    """

    think: Literal["off", "on", "prefill"] = "off"
    temperature: float | None = None  # overrides llm.temperature for this model (e.g. LFM2.5 recommends 0.1-0.2)


class LLMCfg(BaseModel):
    primary: str = "ollama/qwen3:8b"
    vision: str | None = "ollama/qwen2.5vl:7b"
    fallback: str | None = None
    temperature: float = 0.6
    max_tokens: int = 400
    request_timeout_s: float = 60
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_num_ctx: int = 12288  # ~7,200 tokens are persona + tool schemas + examples; see settings.yaml for the VRAM cost
    ollama_keep_alive: str = "30m"
    max_tool_rounds: int = 6
    # Conversation lane (see llm/agent.py): a small local model cannot both call 50 tools reliably and chat like a
    # person from one prompt, so a turn that needs no tool is answered by a second, conversational pass.
    #   auto = on for local (ollama/…) models, off for cloud models (they manage both in one pass) | on | off
    chat_lane: Literal["auto", "on", "off"] = "auto"
    model_opts: dict[str, ModelOpts] = Field(default_factory=dict)

    def opts_for(self, model: str) -> ModelOpts:
        """Exact key first, then a key that is a prefix of the model string (so `ollama/lfm2.5` covers all tags)."""
        if model in self.model_opts:
            return self.model_opts[model]
        for key, opts in self.model_opts.items():
            if model.startswith(key):
                return opts
        return ModelOpts()


class STTCfg(BaseModel):
    engine: Literal["faster_whisper", "openai", "groq"] = "faster_whisper"
    model: str = "large-v3-turbo"
    device: Literal["cuda", "cpu", "auto"] = "cuda"
    compute_type: str = "int8_float16"
    beam_size: int = 1


class TTSCfg(BaseModel):
    engine: Literal["kokoro", "elevenlabs", "openai"] = "kokoro"
    voice: str = "bm_george"
    speed: float = 1.0


class AudioCfg(BaseModel):
    input_device: int | str | None = None
    output_device: int | str | None = None
    sample_rate: int = 16000
    frame_ms: int = 80
    vad_threshold: float = 0.5
    vad_silence_ms: int = 600
    max_utterance_s: float = 15


Corner = Literal["bottom-right", "bottom-left", "top-right", "top-left"]
TILES = ("wave", "spectrum", "system", "radar", "clock", "globe", "load", "hardware", "pipeline")  # instruments, see hud/src/widgets.ts
FX = ("depth", "energy", "frame", "landing", "details")  # optional visual effects, see hud/src/scene.ts and fx.ts


class UICfg(BaseModel):
    mode: Literal["compact", "panel", "cinematic"] = "compact"
    host: str = "127.0.0.1"
    port: int = 8765
    hotkey_text_input: str = "<ctrl>+<shift>+j"
    hotkey_toggle_hud: str = "<ctrl>+<shift>+h"
    # ---- user preferences (editable from the HUD's settings drawer; persisted in data/ui.json, which overrides the
    # values below — see load_ui_prefs / save_ui_prefs) -------------------------------------------------------------
    # Attention behaviour (compact mode): the reactor sits dimmed in the corner; "Hey Jarvis" brings it to full
    # brightness and unfolds the last lines of conversation next to it; `linger_s` after the turn it folds and dims again.
    corner: Corner = "bottom-right"  # where the compact reactor (and the panel) dock
    idle_opacity: float = Field(0.55, ge=0.1, le=1.0)
    linger_s: float = Field(8.0, ge=0.0, le=120.0)
    reactor_size: int = Field(300, ge=200, le=400)  # px, compact mode
    show_convo: bool = True  # unfold the last lines of conversation beside the reactor while engaged
    show_status: bool = True  # the STANDBY / LISTENING word under the reactor
    auto_hide: bool = False  # hide the window completely while resting; it reappears on "Hey Jarvis" / activity
    widgets: bool = True  # master switch for the side instruments in panel/cinematic modes
    tiles: dict[str, bool] = Field(default_factory=lambda: dict.fromkeys(TILES, True))  # per-instrument switches
    fx: dict[str, bool] = Field(default_factory=lambda: dict.fromkeys(FX, True))  # per-effect switches (all optional looks)
    cinematic_dim: float = Field(0.45, ge=0.0, le=0.9)  # how much the full-screen mode darkens the desktop behind it
    scanlines: bool = True  # cinematic mode only
    # Text-only mode: Jarvis never speaks — replies (and confirmations, reminders) appear on the HUD only. He still
    # listens. Toggled from the settings drawer, the header, the tray or by voice ("text mode" / "speak again").
    text_only: bool = False


# Keys of UICfg that the HUD may change at runtime and that are persisted to data/ui.json.
UI_PREF_KEYS = (
    "corner", "idle_opacity", "linger_s", "reactor_size", "show_convo", "show_status", "auto_hide", "widgets", "tiles", "fx", "cinematic_dim", "scanlines", "text_only",
)
UI_PREFS_PATH = DATA_DIR / "ui.json"


def ui_prefs(ui: UICfg) -> dict[str, Any]:
    """The user-editable subset of the UI config, as sent to the HUD (`hello.ui`, `ui.prefs`)."""
    d = ui.model_dump(mode="json")
    return {k: d[k] for k in UI_PREF_KEYS}


def load_ui_prefs() -> dict[str, Any]:
    """Overrides saved from the HUD's settings drawer (unknown keys ignored; a corrupt file is ignored, not fatal)."""
    try:
        data = json.loads(UI_PREFS_PATH.read_text(encoding="utf-8")) if UI_PREFS_PATH.exists() else {}
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if k in UI_PREF_KEYS} if isinstance(data, dict) else {}


def save_ui_prefs(ui: UICfg) -> None:
    UI_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    UI_PREFS_PATH.write_text(json.dumps(ui_prefs(ui), indent=2), encoding="utf-8")


def update_ui_prefs(ui: UICfg, patch: dict[str, Any]) -> UICfg:
    """Validated merge of a (partial) prefs patch; `tiles` and `fx` merge per key. Raises pydantic.ValidationError on bad values."""
    data = ui.model_dump()
    for k, v in patch.items():
        if k not in UI_PREF_KEYS:
            continue
        if k == "tiles" and isinstance(v, dict):
            data["tiles"] = {**data["tiles"], **{t: bool(on) for t, on in v.items() if t in TILES}}
        elif k == "fx" and isinstance(v, dict):
            data["fx"] = {**data["fx"], **{f: bool(on) for f, on in v.items() if f in FX}}
        else:
            data[k] = v
    return UICfg.model_validate(data)


# Settings outside `ui:` that can be changed while Jarvis runs ("speak slower", "follow-up window 15 seconds" — see
# jarvis/options.py, which owns the list) are remembered here as {"section.key": value}.
RUNTIME_PATH = DATA_DIR / "settings.json"


def load_runtime_overrides() -> dict[str, Any]:
    """Values changed at runtime, for the keys that may be (anything else in the file is ignored; so is a corrupt file)."""
    try:
        data = json.loads(RUNTIME_PATH.read_text(encoding="utf-8")) if RUNTIME_PATH.exists() else {}
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not data:
        return {}
    from jarvis.options import persisted_paths  # here, not at the top: that module imports this one

    allowed = persisted_paths()
    return {k: v for k, v in data.items() if k in allowed}


def save_runtime_override(path: str, value: Any) -> None:
    """Remember one runtime-changed setting ("tts.speed") for the next start."""
    try:
        data = json.loads(RUNTIME_PATH.read_text(encoding="utf-8")) if RUNTIME_PATH.exists() else {}
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data[path] = value
    RUNTIME_PATH.parent.mkdir(parents=True, exist_ok=True)
    RUNTIME_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


class ToolsCfg(BaseModel):
    everything_path: str = r"C:\Program Files\Everything\Everything.exe"
    allow_shell: bool = True
    confirm_timeout_s: float = 15


class MemoryCfg(BaseModel):
    db_path: str = "data/jarvis.db"
    history_turns: int = 12
    # On start, resume the conversation if the last exchange is younger than this (0 = always start fresh).
    resume_hours: float = 6


class LoggingCfg(BaseModel):
    level: str = "INFO"
    file: str = "logs/jarvis.log"


class PermissionsCfg(BaseModel):
    tiers: dict[str, list[str]] = Field(default_factory=dict)
    allowed_roots: list[str] = Field(default_factory=list)
    denied_paths: list[str] = Field(default_factory=list)

    def tier_of(self, tool_name: str) -> Literal["safe", "confirm", "dangerous"]:
        if tool_name in self.tiers.get("dangerous", []):
            return "dangerous"
        if tool_name in self.tiers.get("confirm", []):
            return "confirm"
        return "safe"

    def expanded_roots(self) -> list[Path]:
        return [Path(os.path.expandvars(p)) for p in self.allowed_roots if Path(os.path.expandvars(p)).exists()]

    def expanded_denied(self) -> list[Path]:
        return [Path(os.path.expandvars(p)) for p in self.denied_paths]


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _file_settings() -> dict[str, Any]:
    """settings.yaml + permissions.yaml, with what was changed at runtime laid over them: the HUD's preferences
    (data/ui.json) over the `ui:` section, the other runtime-changeable settings (data/settings.json) over theirs."""
    data = _load_yaml(CONFIG_DIR / "settings.yaml")
    data["permissions"] = _load_yaml(CONFIG_DIR / "permissions.yaml")
    # Preferences changed from the HUD's settings drawer win over settings.yaml (both the window process and the
    # backend read this, so they agree on e.g. the corner at start-up).
    overrides = load_ui_prefs()
    if overrides:
        ui = data.get("ui") or {}
        for key in ("tiles", "fx"):  # per-key switches: what the file does not mention keeps its settings.yaml value
            if key in overrides and isinstance(ui.get(key), dict):
                overrides[key] = {**ui[key], **overrides[key]}
        data["ui"] = {**ui, **overrides}
    for path, value in load_runtime_overrides().items():
        section, _, key = path.partition(".")
        if key and "." not in key:
            data[section] = {**(data.get(section) or {}), key: value}
    return data


class _FileSource(PydanticBaseSettingsSource):
    """The config files as a pydantic-settings *source*, ranked below the environment.

    They used to be passed as constructor arguments, which pydantic-settings ranks *above* environment variables — so
    the documented `JARVIS__SECTION__KEY` overrides silently never applied to any key present in settings.yaml."""

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:  # unused: __call__ returns it all
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        return _file_settings()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="JARVIS__", env_nested_delimiter="__", extra="ignore")

    assistant: AssistantCfg = AssistantCfg()
    llm: LLMCfg = LLMCfg()
    stt: STTCfg = STTCfg()
    tts: TTSCfg = TTSCfg()
    audio: AudioCfg = AudioCfg()
    ui: UICfg = UICfg()
    tools: ToolsCfg = ToolsCfg()
    memory: MemoryCfg = MemoryCfg()
    logging: LoggingCfg = LoggingCfg()
    permissions: PermissionsCfg = PermissionsCfg()

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # explicit arguments > environment (JARVIS__SECTION__KEY, also from .env) > the config files > defaults
        return init_settings, env_settings, dotenv_settings, _FileSource(settings_cls)

    @property
    def db_path(self) -> Path:
        p = Path(self.memory.db_path)
        return p if p.is_absolute() else ROOT / p

    @property
    def log_path(self) -> Path:
        p = Path(self.logging.file)
        return p if p.is_absolute() else ROOT / p


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


# ---- persona -------------------------------------------------------------------------------------
def describe_self(settings: Settings, model: str | None = None) -> str:
    """True facts about the running stack for the persona's "About yourself" section, so "what model are you?" and
    "how do you work?" get a real answer instead of "I am an advanced AI system"."""
    a, llm = settings.assistant, settings.llm
    m = model or llm.primary
    local_brain = m.startswith(("ollama/", "ollama_chat/"))
    brain = (
        f"the {m.split('/', 1)[1]} language model, running locally on this laptop's GPU through Ollama"
        if local_brain
        else f"the {m} language model, a cloud model reached over the internet"
    )
    ears = {
        "faster_whisper": f"Whisper {settings.stt.model} speech recognition, running locally",
        "openai": "OpenAI's cloud speech recognition",
        "groq": "Whisper speech recognition hosted by Groq",
    }[settings.stt.engine]
    voice = {
        "kokoro": f"Kokoro text-to-speech (voice {settings.tts.voice}), running locally",
        "openai": f"OpenAI's cloud text-to-speech (voice {settings.tts.voice})",
        "elevenlabs": "ElevenLabs cloud text-to-speech",
    }[settings.tts.engine]
    wake = a.wake_word.replace("_", " ").title() if "." not in a.wake_word else "the wake word"
    lines = [
        f"- Brain: {brain}.",
        f'- Ears: {ears}; the wake phrase "{wake}" is spotted by openWakeWord, and the end of a sentence by Silero VAD.',
        f"- Voice: {voice}.",
    ]
    if llm.vision:
        vision = llm.vision.split("/", 1)[1] if llm.vision.startswith("ollama/") else llm.vision
        lines.append(f"- Eyes: the {vision} vision model, used only when asked to look at the screen or at an image.")
    lines.append(
        "- Hands: about fifty tools that operate Windows — apps and windows, files, volume, brightness, media keys, power, "
        "Wi-Fi and Bluetooth, clipboard, the keyboard and the mouse (typing, key presses and clicks on things named on "
        "screen — each only after asking; scrolling freely), screenshots, PowerShell (after confirmation), reminders and "
        "timers, long-term memory, weather and the web."
    )
    everything_local = local_brain and settings.stt.engine == "faster_whisper" and settings.tts.engine == "kokoro"
    lines.append(
        f"- Home: a personal project built by {a.user_name}. "
        + ("Everything runs on this laptop; nothing said to you leaves it." if everything_local else "Parts of you run in the cloud.")
    )
    return "\n".join(lines)


def load_persona(settings: Settings, context: str, model: str | None = None) -> str:
    """config/persona.md with its placeholders filled: {user_name}, {user_title}, {about} (describe_self) and {context}."""
    template = (CONFIG_DIR / "persona.md").read_text(encoding="utf-8")
    return (
        template.replace("{about}", describe_self(settings, model))
        .replace("{user_name}", settings.assistant.user_name)
        .replace("{user_title}", settings.assistant.user_title)
        .replace("{context}", context)
    )


def load_examples(settings: Settings) -> list[dict[str, Any]]:
    """config/examples.yaml → chat messages placed between the system prompt and the real conversation.

    A small model imitates the exchanges it can see far more faithfully than it follows written rules, so a handful of
    examples sets the tone (short, in character, no "How can I assist you?") and shows the tool-then-confirm pattern.
    Each entry: `user`, `jarvis`, optional `context` (the bracketed live-context line) and optional
    `tool: {name, args, result}`. Raises ValueError if the file is not a list of such entries.
    """
    path = CONFIG_DIR / "examples.yaml"
    if not path.exists():
        return []
    try:
        items = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    except yaml.YAMLError as e:
        raise ValueError(f"{path.name} is not valid YAML: {e}") from e
    if not isinstance(items, list):
        raise ValueError(f"{path.name} must be a list of exchanges")  # noqa: TRY004 - bad file content, same as bad YAML

    def fill(s: Any) -> str:
        return str(s).replace("{user_title}", settings.assistant.user_title).replace("{user_name}", settings.assistant.user_name)

    messages: list[dict[str, Any]] = []
    for i, ex in enumerate(items):
        if not isinstance(ex, dict) or "user" not in ex or "jarvis" not in ex:
            raise ValueError(f"{path.name}: entry {i + 1} needs both `user` and `jarvis`")
        user = fill(ex["user"])
        messages.append({"role": "user", "content": f"[{fill(ex['context'])}]\n{user}" if ex.get("context") else user})
        tool = ex.get("tool")
        if isinstance(tool, dict) and tool.get("name"):
            call_id = f"example_{i + 1}"
            call = {"id": call_id, "type": "function", "function": {"name": str(tool["name"]), "arguments": json.dumps(tool.get("args") or {})}}
            messages.append({"role": "assistant", "content": None, "tool_calls": [call]})
            messages.append({"role": "tool", "tool_call_id": call_id, "name": str(tool["name"]), "content": fill(tool.get("result", "Done."))})
        messages.append({"role": "assistant", "content": fill(ex["jarvis"])})
    return messages
