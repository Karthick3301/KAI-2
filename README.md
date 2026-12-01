# KAI - Personal AI Assistant

KAI is a personal AI assistant that runs on **your own computer**. Use it in the terminal or in a browser.
It works with a local model through **Ollama** (no API key, chat stays on your machine), or with **Gemini** or **Mistral** in the cloud.
It can search the web, read your documents, use tools, and remember facts you give it.

| Light | Dark |
|---|---|
| ![KAI light theme](docs/kai-light.png) | ![KAI dark theme](docs/kai-dark.png) |

## Features

**Assistant**
- Streaming replies, in the terminal or in the browser
- Three providers: Ollama (local, for example `qwen2.5:7b`), Gemini, Mistral
- Tools the model can call: time and date, calculator, read/write files (inside `workspace/` only), web search, read a web page, remember and recall facts
- Web search with no API key (DuckDuckGo through the `ddgs` package). KAI is instructed to search without asking for questions about people, events, or recent facts and to include source links (results can vary by model)
- Long-term memory in `memory.json`. KAI is told to claim only what is saved there, not to invent shared history
- KAI is told not to claim abilities it does not have (calls, email)

**Website** (`python main.py --web`)
- Chat page with live replies, bold text, lists, code blocks with language badges and "Copy code" buttons, and clickable links
- Quick prompt editing: press **Up Arrow (`↑`)** in an empty input to recall your last message, or click the **Edit** button (✎) on any previous user message bubble
- Several saved chats with sidebar live search filter, pin chats to top (📌), inline renaming (✎), and delete
- 1-click **Export Chat** button in the header bar to download your active conversation as a clean Markdown file (`.md`)
- **Model Quick-Switcher** in the top navigation bar to seamlessly switch between local Ollama models and cloud providers on the fly
- **Visual Memory Editor**: interactive drawer to search, edit in place (✎), add, or remove long-term memories
- **JARVIS HUD Audio Chime**: subtle, futuristic Web Audio API confirmation tone on reply completion (toggleable in Settings)
- Floating **Scroll-to-Bottom** button that smoothly appears whenever you scroll up on long technical explanations
- Attach a **PDF, Word or text file** and ask questions about it. KAI reads only the passages that match the question, so a small model is not overloaded
- Settings: change name, role, tone, instructions, model, voice, and HUD sound effects
- Light, dark or automatic theme, and four colours
- "Used 2 tools" steps you can expand to see what KAI did
- Works on a phone-sized screen

**Voice** (optional): terminal `/voice on` needs `requirements-voice.txt`. Browser has built-in Mic (speak to type) + Speak (read replies) buttons using your browser's speech — no install, works best in Chrome/Edge. By default terminal (`VOICE_STT=auto`) tries offline first, then Google cloud. Set `VOICE_STT=offline` (+ `pocketsphinx`) to stay fully local — Google mode sends audio to Google.

## Safety choices

Giving a model tools is risky, so KAI has guard rails:

- Web pages, search results and attached documents are treated as **untrusted**. After reading them, KAI must ask you (Allow/Deny) before it saves a file or stores a memory. This blocks "prompt injection" from a malicious page or file.
- `web_fetch` only opens **public** addresses (no `localhost` or home-network addresses) and re-checks every redirect.
- File tools can only touch the `workspace/` folder.
- The calculator refuses huge expressions such as `9**9**9**9`.
- The website listens only on `127.0.0.1`, rejects requests from other websites, checks every chat id, and limits upload size.
- Network errors and rate limits show a clear message instead of a crash.
- The page never inserts model text as HTML, so a reply cannot run code in your browser.
- Desktop control (Windows only) has its own safety guard rails (risk levels, confirmation prompts, workspace sandbox, and command allowlisting) detailed in [Desktop control](#desktop-control).

## Setup (Windows)

```powershell
git clone https://github.com/Karthick3301/KAI-2.git
cd KAI-2
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
# optional voice mode only:
# python -m pip install -r requirements-voice.txt
# optional desktop window mode:
# python -m pip install pywebview
# optional HUD system stats:
# python -m pip install psutil
copy env.example .env
```

Edit `.env` and pick **one** provider:

```
# Ollama, fully local (install Ollama, then run: ollama pull qwen2.5:7b)
MODEL_PROVIDER=ollama
MODEL_NAME=qwen2.5:7b

# or Gemini (free key from Google AI Studio)
MODEL_PROVIDER=gemini
MODEL_NAME=gemini-2.0-flash
GEMINI_API_KEY=your-key-here

# or Mistral
MODEL_PROVIDER=mistral
MODEL_NAME=mistral-small-latest
MISTRAL_API_KEY=your-key-here
```

Keep `.env` private. It is already in `.gitignore`. Never upload API keys or share screenshots that show them.

Tips for local models:
- A 7B model such as `qwen2.5:7b` works well. 3B models call tools when they should not.
- `OLLAMA_NUM_CTX` (default 8192) sets how much text the local model can see at once.

## Run

### Browser mode (default)

Opens KAI's web interface in your default browser at `http://127.0.0.1:8000`:

```powershell
python main.py
# or explicitly:
python main.py --web
```

### Desktop window mode

Opens KAI in its own native desktop window:

```powershell
python main.py --window
```

> **Note:** Desktop window mode requires `pywebview` (`pip install pywebview`). If `pywebview` is not installed, KAI prints a message and automatically falls back to opening your browser instead of crashing.

### Tactical HUD Interface

Opens KAI in a futuristic Jarvis-style HUD interface (dark cyberpunk aesthetic, animated core orb, systems telemetry gauges, network activity graph, communications log, and voice controls):

```powershell
# Open HUD in your default web browser:
python main.py --ui hud
# or explicitly:
python main.py --web --ui hud

# Open HUD in a native desktop window:
python main.py --window --ui hud
```

You can also toggle between the Classic UI and HUD UI at any time using the one-click switcher button in the top navigation bar of either interface, or by navigating directly to `http://127.0.0.1:8000/hud`. Both UIs share the same active chat session on the server, so starting or switching a chat in one updates the active chat for the other (refresh or take an action in the other tab to sync).

### Terminal (CLI) mode

Run the interactive terminal CLI assistant:

```powershell
python main.py --cli
python main.py --cli --clear      # fresh chat history
python main.py --cli --no-tools
python main.py --cli --voice
```

Direct server start (without auto-launching UI):

```powershell
python -m kai.web.web_server
python -m kai.web.web_server --port 9000
```

In the terminal, type `/help` for commands such as `/clear`, `/memory list`, `/persona` and `/tools`.

The terminal keeps its chat in `data/chat_history.jsonl`. The website keeps its chats in `data/chats/`. On startup, any legacy root-level `chat_history.jsonl`, `memory.json`, `persona.json`, `chats/`, and `desktop_actions.log` are copied non-destructively into `data/`. The first time you open the website, your old terminal history is copied in as a chat.

## Reminders & Routines

KAI supports one-time reminders and recurring daily/weekday routines using only the Python standard library (zero external dependencies):

- **Natural-language creation** (supported on Mistral, Gemini, and Ollama via `set_reminder`, `list_reminders`, `delete_reminder`):
  - *"Remind me in 10 minutes to drink water"*
  - *"Remind me at 18:30 to call Kiran"*
  - *"Remind me tomorrow at 9:00 about the interview"*
  - *"Every weekday at 09:00, remind me to check job portals"*
- **Atomic persistence**: Stored in `workspace/data/reminders.json` using safe temporary-file atomic replacement so reminders survive restarts.
- **Missed reminders**: If KAI was closed when a reminder was due, it is flagged on startup as `"Missed reminder (missed by N min): ..."`.
- **Delivery across all modes**:
  - **HUD (`/hud`)**: Displays upcoming reminders (with time-left & delete button) and routines (with ON/OFF toggle) in the `TASKS // ROUTINES` panel, pushes due alerts to the Communications Log, and plays a synthesized audio chime.
  - **Classic UI (`/`)**: Pushes fired and missed reminders directly into the chat stream.
  - **CLI (`--cli`)**: Prints a clear notification line to the terminal when due.
  - **Windows Toast**: Attempts an optional non-blocking Windows desktop toast notification if supported.
- **HTTP API**: `GET/POST/DELETE /api/reminders`, `GET/POST/DELETE /api/routines`, and `GET /api/notifications`.

## Hands-Free Voice Mode (Local & Offline)

KAI supports optional server-side hands-free voice conversation (`sounddevice` capture/playback, `openWakeWord` wake phrase, `faster-whisper` CPU int8 STT, and `Piper` offline TTS). Voice is **OFF by default** and never listens until enabled.

- **Optional packages** (install only what you need):
  ```powershell
  pip install sounddevice faster-whisper piper-tts openwakeword onnxruntime
  # Optional online TTS (sends text to Microsoft Edge):
  pip install edge-tts
  ```
- **Models folder**: Models download on first use into `models/` (git-ignored) with size notices printed before downloading.
- **Settings (`.env`)**:
  - `VOICE_ENABLED=false`, `WAKE_MODEL=hey_jarvis` (or `keyword` fallback using Whisper, higher CPU), `WAKE_SENSITIVITY=0.5`
  - `VAD_SENSITIVITY=2.5`, `VAD_SILENCE_MS=900`
  - `WHISPER_MODEL=base` (`tiny` | `base` | `small`), `WHISPER_LANGUAGE=en`, `WHISPER_BEAM_SIZE=5`, `WHISPER_PROMPT="KAI, Karthick, HUD, Ollama, Antigravity"`
  - `TTS_ENGINE=piper` (`piper` | `edge` | `legacy`), `TTS_VOICE=`, `TTS_RATE=1.0`, `TTS_SENTENCE_PAUSE_MS=120`, `TTS_PRONUNCIATIONS=`, `MIC_DEVICE=`, `SPEAKER_DEVICE=`, `ECHO_TAIL_MS=`, `BARGE_IN=false`
  - `VOICE_STYLE_PROMPT=...`, `VOICE_MODEL=` (optional separate Ollama model for voice turns), `OLLAMA_KEEP_ALIVE=30m`
- **Controls & Safety**:
  - **HUD (`/hud`)**: `VOICE: OFF/LIVE` toggle, `MIC` (single turn), `MUTE` (`F4`), `AUDIO` device dropdowns, and `STOP` (`Esc`). Fired reminders are spoken aloud when voice is on.
  - **Classic UI (`/`)**: `Voice off/on` and `Mute` (`F4`) buttons in the header.
  - **CLI (`--cli`)**: `/voice on`, `/voice off`, `/mute` (or `/voice mute`).
  - **Confirm-risk tools**: Voice commands go through the exact same tool safety checks and **never** accept spoken confirmation; typed or UI button approval is always required.

## Desktop control

Desktop control (Windows only) allows KAI to interact with your environment (open apps, open URLs, manage workspace files, take screenshots, run allowlisted commands, and access the clipboard).

It is **off by default** and must be explicitly enabled by setting `DESKTOP_CONTROL=on` in `.env`. When disabled, desktop tools are omitted from the model's schema and system prompt, and KAI is instructed never to claim desktop abilities.

### Risk levels
Every desktop tool is registered with an explicit risk level:
- **`safe`** (`open_url`, `open_app`, `list_folder`): Execute directly without a confirmation prompt.
- **`confirm`** (`create_file`, `move_file`, `delete_file`, `open_file`, `take_screenshot`, `run_command`, `get_clipboard`, `set_clipboard`): Require explicit user approval before execution.
- **`blocked`**: Prohibited tools or actions that are refused immediately by security policy.

### Application allowlist
- `open_app` only launches applications from a fixed alias list and blocks terminal applications.
- Allowed aliases: `notepad` (`notepad.exe`), `calc` / `calculator` (`calc.exe`), `paint` / `mspaint` (`mspaint.exe`), `explorer` / `file explorer` (`explorer.exe`), `chrome` / `google chrome` (`chrome.exe`), `edge` / `microsoft edge` (`msedge.exe`), `brave` / `brave browser` (`brave.exe`), and `firefox` / `mozilla firefox` (`firefox.exe`).
- Blocked terminal applications: `cmd`, `powershell`, `pwsh`, `bash`, `wsl`, `wt`, and `command prompt`.

### Confirmation flow
- **Terminal (CLI)**: When KAI calls a `confirm`-level tool, execution pauses and prompts `Allow? (y/n): `. The tool runs only if you explicitly type `y` or `yes`.
- **Web UI & Voice mode**: `confirm`-level tools fail closed and are automatically denied by default until a dedicated confirmation interface is implemented.
- **Pre-validation hooks**: Argument validation (such as unknown application names or commands outside the allowlist) runs *before* prompting the user, so invalid requests are rejected immediately without unnecessary prompts.

### Workspace-only file rule
- File tools (`create_file`, `move_file`, `list_folder`, `delete_file`, `open_file`) and screenshots (`take_screenshot`) can only touch files inside the `workspace/` folder.
- Relative paths attempting directory traversal (`..`) or absolute paths outside `workspace/` are strictly blocked.
- `open_file` opens a workspace file in its default Windows application via `os.startfile`. Only an allowlist of extensions (`.txt`, `.md`, `.png`, `.pdf`, `.csv`, `.json`) is permitted; any other extension is refused before any confirmation prompt.
- `delete_file` sends files to the Windows Recycle Bin (using the Windows Shell API) rather than permanently deleting them, and refuses to delete directories.

### Exact-match command allowlist
- `run_command` only executes commands that match an exact allowlist: `ipconfig`, `ipconfig /all`, `python --version`, `python -V`, `dir`, `whoami`, `hostname`.
- Any prefixes, chained commands (`&&`, `;`), or additional parameters (such as `dir /s` or `python script.py`) are strictly rejected.
- All external commands run with `shell=False` and a 10-second timeout; outputs exceeding 2,000 characters are truncated.
- The `dir` command is executed natively in Python by listing the allowed workspace folder, never invoking `cmd.exe`.

### Audit log
All desktop actions—whether safe, confirmed, denied by user, blocked by policy, or failed—are recorded in `data/logs/desktop_actions.log` with UTC timestamps, tool names, arguments, decisions, and output.

### Desktop control limits
- **Prompt injection**: Safe tools (`open_url`, `open_app`, and `list_folder`) run without confirmation, so web content the model reads could trigger them. Confirm-risk tools protect against the dangerous cases (file modifications, command execution, screenshots, and clipboard changes).
- **Provider privacy**: With Gemini or Mistral, tool results go to the cloud provider; with Ollama they stay local. Avoid `get_clipboard` with sensitive clipboard contents.

## Project structure

How the pieces fit together is explained in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

| Path | What it does |
|---|---|
| `main.py` | Thin CLI and launcher entrypoint (`--cli`, `--web`, `--window`, `--ui hud`) |
| `kai/paths.py` | Single source of truth for project paths (`ROOT`, `DATA_DIR`, `UI_DIR`, `WORKSPACE_DIR`, `MODELS_DIR`) and non-destructive `data/` migration |
| `kai/core/` | Core brain & storage: `assistant.py`, `config.py`, `history.py`, `memory.py`, `chat_store.py`, `retry.py`, `search_query.py` |
| `kai/tools/` | Model tools & helpers: `tools.py`, `documents.py`, `links.py`, `reminders.py` |
| `kai/web/` | Local HTTP server & launcher: `web_server.py`, `launcher.py` |
| `ui/` | Classic UI (`index.html`, `app.js`), Tactical HUD (`hud.html`, `hud.css`, `hud.js`), and shared `render-md.js` |
| `desktop/` | Desktop control package: tool registry, safety checks, audit logger, file, app, and system tools |
| `voice/` | Optional speech input and output (`pipeline.py`, `stt.py`, `tts.py`, `wake.py`, `audio.py`, `legacy.py`) |
| `tests/` | Automated Python (`test_*.py`) and JS (`test_render_md.js`) tests |
| `docs/` | Architecture & planning docs (`ARCHITECTURE.md`, `DESKTOP_PLAN.md`) and screenshots |
| `scripts/` | Manual voice smoke-test scripts |

Created while running (git-ignored): `data/` (`chat_history.jsonl`, `chats/`, `memory.json`, `persona.json`, `logs/desktop_actions.log`), `workspace/` (including `workspace/data/reminders.json`), and `models/`.

## Run the tests

```powershell
python -m unittest discover -s tests -t .
node tests/test_render_md.js
```

## Known limits

- Web search uses DuckDuckGo through a scraping package, so it can be rate-limited if you search too fast.
- Local-only by design: the website binds `127.0.0.1`, checks `Host`/`Origin`, has no login, and answers one chat at a time (second tab gets `409 KAI is busy`). Do not expose it to the internet — use an SSH tunnel if you need remote access.
- Scanned PDFs (pictures of text) cannot be read.
- Small local models make mistakes and can invent details. Check important answers, especially anything about people or facts.

## Built with

Python (standard library web server, `requests`, `ddgs`, `pypdf`), plain HTML/CSS/JavaScript, and the Ollama, Gemini and Mistral APIs.
