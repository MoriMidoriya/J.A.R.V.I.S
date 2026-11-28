# J.A.R.V.I.S.

Voice-first, local-first AI assistant for Windows with full PC control and an Iron Man style HUD that pulses with his voice.


> "Hey Jarvis, daddy's home." → *"Good evening, sir. Welcome home. What can I do for you?"*

## What works today

| | |
|---|---|
| Wake word | "Hey Jarvis" (openWakeWord, offline) — works mid-sentence to interrupt him |
| Speech → text | faster-whisper `large-v3-turbo` on your GPU (~150 ms) |
| Brain | Ollama `qwen3:8b` locally by default; any Claude / GPT / Gemini / Groq model via API key |
| Talks back | not only commands: ask him anything, argue about hot dogs, tell him about your day — he answers in character (dry, British, opinionated) instead of "How can I assist you?" |
| Voice | Kokoro-82M, British male (`bm_george`), streamed sentence by sentence |
| PC control (53 tools) | open/close/switch apps and windows, find & open files/folders/movies (Everything index), volume/mute/brightness, play-pause/skip, lock/sleep/shutdown/restart, Wi-Fi/Bluetooth, clipboard, screenshots, PowerShell, open sites by name, web/YouTube search, system status with CPU and GPU temperatures, network status |
| Keyboard and mouse | "type hello world in the browser", "press control S", "click the Subscribe button", "double-click …", "scroll down" — in the window in front or one you name. **He asks first**: "Type 'hello world' into Notepad?", "Click 'Subscribe' in Opera?" ([details](#keyboard-and-mouse)) |
| Sees the screen | "what's on my screen?" / "read that error" → local vision model (qwen2.5vl) |
| Remembers | "remember my car is on level 3" → persistent facts, injected into every conversation |
| Reminders & timers | "remind me to call mum at 7 pm", "set a 12 minute timer for the pasta" → spoken when due, survive restarts |
| Weather & web | Open-Meteo weather (no key), reads web pages aloud/summarises |
| Safety | risky actions ask for spoken confirmation — and so does every use of the keyboard or the mouse (typing, key presses, clicks); PowerShell only behind confirmation + audit log; file access limited to allow-listed folders |
| Follow-ups | after a reply you have 8 s to speak again without the wake word (so a conversation flows); speech he is unsure about in that window — other people, the TV — is ignored. Longer, shorter or off: "follow-up window 15 seconds", "stop listening for follow-ups" |
| Everything by voice or text | every switch, effect, instrument, mode and setting of his own can be changed by saying it or typing it — "turn off the particles", "effects off", "hide the clock", "panel mode", "speak slower", "wait longer before answering", "start with Windows", "is auto-hide on?" — instantly, without the language model ([the list](#everything-by-voice-or-text)) |
| HUD | transparent always-on-top arc reactor: concentric instrument rings whose bars lengthen with the spectrum of his voice (cyan idle/speaking, amber listening, racing rings while thinking); conversation unfolds beside it while he's engaged, then folds away; side instruments (audio, spectrum, system gauges, load history, hardware temperatures, clock, globe, latencies) in the bigger modes; tray icon tinted by state; three layout modes with an animated switch between them |
| Stays out of the way | click-through in the corner; hide it completely (hotkey, tray, settings or "hide yourself") and he keeps listening; optional auto-hide while idle; settings drawer to pick the corner, size, brightness and which instruments show — or just tell him ("move to the top left", "hide the clock") |
| Text-only mode | "text mode" / the speaker icon / the tray: he shows his replies instead of speaking them and keeps listening; "speak again" turns the voice back on |
| Type or drop images | `Ctrl+Shift+J` opens the text box — typed commands behave exactly like spoken ones; drag-drop / paste an image and ask about it |
| Picks up where you left off | conversations are saved; after a restart (within 6 h) he still knows what you were talking about |
| Starts without a terminal | `uv run jarvis shortcut` puts **JARVIS** in the Start Menu (`--desktop` for a Desktop icon); `uv run jarvis autostart on` launches him silently at sign-in — no console and no Ollama window flash up. Launching him again while he runs just brings his HUD back. "Power down" (or the tray) shuts him off |

## Requirements

- Windows 11, NVIDIA GPU (tested: RTX 5070 Ti Laptop 12 GB; works on CPU too, slower)
- Microphone + speakers
- ~25 GB disk for models

## Install (one time)

```powershell
# 1. Tools (winget)
winget install astral-sh.uv OpenJS.NodeJS.LTS Ollama.Ollama voidtools.Everything eSpeak-NG.eSpeak-NG Git.Git

# 2. Local models
ollama pull qwen3:8b
ollama pull qwen2.5vl:7b          # vision ("what's on my screen?", image drops)

# 3. Python environment (Python 3.12 is downloaded automatically)
cd C:\Users\Mori\jarvis
uv sync

# 4. Build the HUD (Vite + Three.js → hud/dist, served by Jarvis himself)
cd hud; npm install; npm run build; cd ..

# 5. Health check — should end with "All systems nominal, sir."
uv run jarvis doctor -v
```

Whisper, Kokoro and the wake-word models download automatically on first run (a few minutes once).

Optional cloud keys go in `.env` (never committed):

```
ANTHROPIC_API_KEY=...
OPENAI_API_KEY=...
GEMINI_API_KEY=...
GROQ_API_KEY=...
```

## Run

```powershell
uv run jarvis run                  # HUD overlay + voice backend (tray icon in the corner). Quit from the tray or Ctrl+C.
uv run jarvis run --no-ui          # backend only; the HUD is still served at http://127.0.0.1:8765/ for a browser tab
uv run jarvis hud                  # just the overlay window, attaching to a backend already running
uv run jarvis chat                 # text REPL with the same brain and tools
uv run jarvis say "Good evening, sir."
uv run jarvis doctor -v            # diagnostics
uv run jarvis run --debug          # verbose console; file logs are always at logs/jarvis.log (backend) + logs/hud.log (window)
uv run jarvis autostart on         # start at Windows sign-in, no console window (off | status)
uv run jarvis shortcut             # Start Menu shortcut "JARVIS" (no terminal needed); --desktop adds one on the Desktop
```

Boot takes ~11 s with warm caches (loading models onto the GPU; up to a minute the first time after a reboot); the HUD
appears within a second and plays its boot sequence meanwhile. Jarvis says *"Systems online"* when ready. If Ollama
isn't running he starts its server himself — windowless, no Ollama app or terminal popping up — and stops it again
when he quits (an Ollama you started yourself is used and left alone). The language model may take another minute
after a cold reboot and he'll tell you if you ask something before it's ready.

`jarvis run` is two processes: the window, and the voice backend it spawns (`jarvis run --no-ui`). The backend can
never outlive the window (Windows Job Object), is restarted if it crashes, and a crash in the window's Chromium never
takes your assistant down. Only one Jarvis runs at a time: starting him again shows the running one's HUD.
Conversations are saved to `data/jarvis.db`; if you restart within `memory.resume_hours`
(6) he continues the thread ("what did I just ask you?" works). "New conversation" (or `/reset` in `jarvis chat`)
starts a clean slate.

### The HUD

Just say "Hey Jarvis" — nothing covers your screen unless you ask for it.

| | |
|---|---|
| **Compact** (default) | the reactor rests dimmed in a corner of your choice, click-through — your mouse, keyboard and focus stay with whatever you're doing. On "Hey Jarvis" it brightens, goes amber while listening, and the last lines of the conversation unfold beside it while he answers; ~8 s after the turn (`ui.linger_s`) it folds and dims again |
| **Panel** | a framed console: reactor, up to three instruments, scrolling transcript, text box; drag it by its header |
| **Cinematic** | full-screen takeover with the desktop dimmed (`ui.cinematic_dim`) and the instruments around a big reactor — only when you switch to it: audio and spectrum, CPU / memory / GPU / VRAM gauges with temperatures, load history with one bar per core, GPU and CPU temperature and GPU power, drive space, uptime, clock, globe, the last turn's latencies. Switching is animated: the reactor flies from the corner to the centre and the rest unfolds around it |
| **Hide it** | `Ctrl+Shift+H`, tray → *Hide HUD*, the drawer's *Hide HUD*, or say **"hide yourself"** — the window is gone but he keeps listening (the tray icon shows his state); the same ways bring it back ("show yourself"). Prefer it to vanish on its own? Turn on **Hide completely while idle** in settings: it fades out after `linger_s` and fades back in on "Hey Jarvis" |
| **Settings** | ⚙ in the panel/cinematic header, tray → *Settings…*, or say **"open your settings"**: text-only mode, corner, reactor size, idle brightness, linger, conversation / status word on or off, auto-hide, which instruments show, desktop dim, scanlines, effects — applied live and saved to `data/ui.json`. **Every one of them can also be changed by just telling him**: "move to the top left", "a bit bigger", "hide the clock", "turn on auto-hide", "what are your settings?" |
| **Effects** | five optional looks, all on by default, each with its own switch — under *EFFECTS* in settings, or by voice / typed: **"turn off the particles"**, **"disable the 3D reactor"**, **"effects off"**, "are the effects on?". **3D reactor** — the rings sit at different depths and tilt as he listens, thinks and speaks; **Energy** — particles spiral into the core while he thinks, arcs strike and rings run outwards with his voice (inwards with yours); **Screen frame** — in the full interface a bezel, hex grid and wiring from the reactor to every instrument; **Landing effect** — when a mode switch lands, a shockwave runs out and the instruments are traced in by lines; **Details** — decoding text, a glint on the instruments, animated chips |
| **Text-only mode** | he stops speaking and shows his replies on the HUD instead — still listening for "Hey Jarvis" (and still asking before risky actions, as a card you answer by voice or button). Toggle: the speaker icon in the header, the *Voice* switch in settings, tray → *Text only*, or say **"text mode"** / **"stop talking"**; **"speak again"** / **"voice mode"** turns the voice back on. The acknowledgement of the switch itself is spoken both ways, so you always hear what happened. A `TEXT ONLY` badge sits next to the status word while it is on |
| **Shut him down** | tray → *Shut down J.A.R.V.I.S.*, the red button in settings, or say **"power down"** (he asks you to confirm, says goodbye, and both processes exit) |
| `Ctrl+Shift+J` | show the HUD and focus the text box (switches compact → panel; typed commands are spoken back, like voice) |
| `Ctrl+Shift+H` / `Ctrl+Shift+M` | hide/show · HUD ⇄ full interface (also in the tray menu) |
| Voice | "show the full interface" / "panel mode" / "back to the corner" / "hide yourself" / "show yourself" / "text mode" / "speak again" / "move to the bottom left" / "hide the globe" / "effects off" / "open your settings" / "power down" — the full list is [below](#everything-by-voice-or-text) |
| Click the reactor | same as saying "Hey Jarvis" (panel / cinematic — compact is click-through) |
| Drop / paste an image | thumbnail appears → ask a question → the vision model answers aloud |
| `Esc` | close settings · cancel a pending confirmation · interrupt him · otherwise back to the corner |

The reactor tells you the state: cyan standby/speaking — the 96 bars around the core lengthen with the spectrum of his
voice (lows at the bottom) while the light itself only pulses gently; amber listening — the same bars follow your
voice; white-blue thinking — pulses chase around the ring; red if the link drops. A risky action brings an amber card:
**Confirm / Cancel** in panel/cinematic, "say yes or no" in compact.

## Talk to him

- "Hey Jarvis, daddy's home" / "good morning" → time-of-day greeting
- "Hey Jarvis, open Spotify" / "close Chrome" (asks first) / "open settings"
- "Hey Jarvis, find the tax PDF from last year" → lists matches → "open the first one"
- "Hey Jarvis, play Interstellar" → finds the biggest matching video and plays it
- "Hey Jarvis, open YouTube" / "open Gmail" (a website opens in the browser unless an app of that name is installed) /
  "search for weather in Pune" / "what time is it" / "how's the battery" / "what are the CPU and GPU temperatures?"
- "Hey Jarvis, volume to 40" / "mute" / "dim the screen" / "pause the music" / "switch to Discord" / "show the desktop"
- "Hey Jarvis, type hello world" / "type good morning in Discord" / "press control S" / "click the Subscribe button" /
  "scroll down" / "go to the bottom of the page" — he says what he is about to type, press or click and waits for your yes
- "Hey Jarvis, what's on my screen?" / "take a screenshot" / "copy that to the clipboard"
- "Hey Jarvis, remind me to call mum at 7 pm" / "set a timer for 12 minutes" / "what reminders do I have?"
- "Hey Jarvis, remember that my passport is in the top drawer" / "where's my passport?"
- "Hey Jarvis, lock the PC" / "shut down in 10 minutes" (asks you to confirm) / "cancel the shutdown"
- "Hey Jarvis, what's up?" / "tell me a joke" / "is a hot dog a sandwich?" / "what do you run on?" / "I had a rough day" —
  just talk; keep going without the wake word while the reactor is amber
- "Hey Jarvis, stop" interrupts speech; "stop", "never mind" or "thanks" ends the exchange (he stops listening for
  follow-ups until the next "Hey Jarvis")

### Everything by voice or text

Whatever can be switched or set about Jarvis himself can be said after "Hey Jarvis" or typed into the text box
(`Ctrl+Shift+J`) — both go the same way. These requests never reach the language model: they are recognised directly,
so they take effect at once, work while the model is still loading, and cannot be misunderstood by it. Looser wording
("get rid of those sparks flying into the reactor") does go to the model, which uses the same switches.

| Say or type | |
|---|---|
| "turn off the particles" · "disable the 3D reactor" · "no more shockwave" · "lose the screen frame" · "turn off the details" · **"effects off"** / "effects on" | the five effects, one by one or all together |
| "hide the clock and the globe" · "show the load history" · "instruments off" · "turn on all the instruments" | the instruments |
| "auto-hide on" · "scanlines off" · "hide the conversation" · "hide the status word" · "toggle the scanlines" | HUD switches |
| "move to the top left" · "make the reactor bigger" · "reactor size 350" · "idle brightness 40 percent" · "linger 10 seconds" · "desktop dim 30 percent" | HUD values |
| "show the full interface" · "panel mode" · "back to the corner" · "hide yourself" · "show yourself" · "open your settings" | modes, the window, the settings drawer |
| "text mode" · "speak again" | his voice on or off |
| "speak slower" · "speak faster" · "speech speed 1.2" · "speak normally" · "change your voice to Lewis" (George, Lewis, Daniel, Fable, Emma, Isabella, Alice, Lily) | how he sounds |
| "wait longer before answering" · "you keep cutting me off" · "respond faster" · "set the pause before answering to one second" | how long a pause ends your sentence |
| "follow-up window 15 seconds" · "stop listening for follow-ups" · "turn follow-ups back on" | listening on after a reply |
| "make the wake word more sensitive" / "less sensitive" · "wake word sensitivity 60 percent" | how easily "Hey Jarvis" triggers |
| "turn off casual mode" / "casual mode on" | casual conversation (off = commands only, the old single-pass behaviour) |
| "start with Windows" / "turn off autostart" | launch at sign-in |
| "new conversation" · "forget this conversation" | a clean slate (what he was asked to *remember* stays) |
| "is auto-hide on?" · "are the effects on?" · "what's the speech speed?" · **"what are your settings?"** | he tells you |

Changes are remembered: HUD preferences in `data/ui.json`, the rest (speed, voice, pause, follow-ups, wake
sensitivity, casual mode) in `data/settings.json`; both override `config/settings.yaml` at the next start.

Deliberately not switchable by voice — they need a restart, or should not be changed by something overheard: which
language / speech / vision model he runs on, microphone and speaker, the hotkeys, what he is called and what he calls
you, and anything in `config/permissions.yaml` (what needs confirmation, PowerShell, reachable folders).

**Adding a feature later.** All of the above is one list, `src/jarvis/options.py`. A new HUD effect or instrument
(a key in `config.py`'s `FX` / `TILES`) or a new on/off preference is switchable by its name the moment it exists; one
entry in that list adds the other things people call it. Anything else — a number, a choice, something outside the
HUD — is one entry naming where its value lives in the settings. Either way it is then understood by voice and typed
text, offered to the model for loose wording, included in "what are your settings?", and remembered.
`uv run python tests/test_options.py` checks the list against 386 phrases — what must be understood, and what must be
left alone ("turn off the wifi" is not his to switch).

### Keyboard and mouse

| Say or type | |
|---|---|
| "type hello world" · "type cute cats in the browser" · "write good morning in Discord and press enter" | typed as if on the keyboard, into the window in front or the one you name |
| "press enter" · "press control S" · "hit escape" | a key or a shortcut |
| "click the Subscribe button" · "click on Sign in" · "select the Settings tab" · "tick the Remember me box" · "double-click the Reports folder" · "right-click …" · "click" (where the pointer is) | the mouse, on something named on screen |
| "scroll down" · "scroll up a little" · "go to the bottom of the page" · "back to the top" | the wheel, over the part of the window that scrolls |

**With your approval.** Before he types, presses or clicks he says exactly what and where, and waits for your yes —
by voice, or the Confirm / Cancel card on the HUD: *"Type 'hello world' into Notepad?"*, *"Press Control S in Word?"*,
*"Click 'Subscribe' in Opera?"*. The question comes from what he actually found — the window that will get the keys,
the button as it is labelled — and if he cannot find the thing he says so (and what he can see instead) rather than
asking. "No", silence or "Hey Jarvis" cancels it. Scrolling and pointing at something change nothing and are not asked
about. To let him act at once, delete `type_text`, `press_keys` and `mouse_click` from the `confirm:` list in
`config/permissions.yaml` (deliberately not a voice command: it should not be switched off by something he overheard).

**Where it goes.** The window you name ("in the browser" is whichever browser you used last; "in Notepad"), otherwise
the one in front — never his own HUD: a command typed into his text box is meant for the window behind it. A named
window is brought to the front first; nothing is typed or clicked unless that really happened, and nothing is
clicked where something else covers the spot. If his own panel or full interface is in the way, it folds back into
the corner first. The window his question names is the one that gets the keys or the click, whatever has come to the
front while he waited for your answer — and if it has closed in the meantime, nothing happens.

**What a click can find.** Anything the window names to assistive tools — buttons, links, tabs, fields, menu and list
items; that is exact and covers ordinary Windows programs. Where a window names nothing (web pages in most browsers,
games, canvas-drawn apps) he reads the text that is visibly written in it with Windows' built-in text recognition
— on this machine, nothing leaves it — and clicks that; it takes about a second. What has neither a name nor a label
(an icon on its own) he cannot find; say what is written next to it, or point at it yourself and say "click" — he
clicks where the pointer was when you said it, even if you have moved it to press Confirm since. His own display he
never clicks. Windows that run as administrator ignore him, as they ignore every ordinary program.

`uv run python tests/input_check.py --browser` shows all of it for real — in a small test window of its own and on a
local test page in your browser, with every approval question printed.

How he tells a chat from a command: every request first goes to the model with the tools attached. If it calls a tool,
it is a command. If it starts talking instead, that reply is dropped after its first words, the model is asked one
multiple-choice question ("which tool does this — or none?") as a second opinion, and unless that names a lookup tool
the same request is asked again with a cue that puts him in conversation mode. A small local model cannot chat and
call 53 tools from one prompt; details and measurements in `src/jarvis/llm/agent.py`. The detour costs about half a
second before his first word.

## Configure

Everything lives in `config/settings.yaml` (model, voice, wake sensitivity, hot window, devices…) and
`config/permissions.yaml` (what needs confirmation, which folders are reachable). His character is `config/persona.md`
(who he is, how he talks, when he acts); `config/examples.yaml` holds a few example exchanges he imitates. Any setting
can also be overridden with an environment variable `JARVIS__SECTION__KEY` (or a line in `.env`).
HUD looks (corner, size, brightness, instruments, effects…) are easier from the HUD's own settings drawer or by voice;
those are saved to `data/ui.json` and override the `ui:` defaults in the yaml. What else can be changed while he runs
(his speed and voice, the pause, follow-ups, wake sensitivity, casual mode — see
[Everything by voice or text](#everything-by-voice-or-text)) is saved to `data/settings.json` and overrides the yaml the same way;
delete either file to go back to the yaml.

Why these models: Qwen3-8B, Whisper large-v3-turbo and Qwen2.5-VL-7B were benchmarked against the smaller Liquid LFM2.5 family
and NVIDIA Parakeet on this machine (tool-calling suite, 737-clip speech set, ground-truth screenshots) and kept.

Switch to a cloud brain:

```yaml
llm:
  primary: anthropic/claude-sonnet-4-5      # any LiteLLM model string
  fallback: ollama/qwen3:8b                 # used if the primary fails
```

## Project layout

```
config/        settings.yaml, permissions.yaml, persona.md, examples.yaml
src/jarvis/    app.py (boot), voice.py (state machine), options.py (everything switchable by voice / text),
               audio/, stt/, tts/, llm/, tools/, memory/,
               server/ (FastAPI + WebSocket hub), ui/ (PySide6 overlay window, backend launcher, shortcuts, autostart)
tests/         fast, no screen or model: test_options.py (phrase table), test_settings_by_voice.py (typed text through
               the real pipeline), test_apps_and_sites.py (which app or website a name means), test_inputs.py (which
               button, which window, the approval step). By hand: input_check.py (real typing and clicking in a
               test window), model_check.py (scores with the real model). None of them touches your settings
hud/           Vite + TypeScript + Three.js HUD → hud/dist (built once; npm run dev for hot reload)
assets/        jarvis.ico (Start Menu / Desktop / Startup shortcut icon, generated by ui/shortcuts.py)
models/        wake-word ONNX + Everything SDK dll (downloaded, gitignored)
data/          app index cache, voice samples, SQLite — facts, reminders, conversation (gitignored)
logs/          jarvis.log (backend) + hud.log (window), rotating, gitignored
```
