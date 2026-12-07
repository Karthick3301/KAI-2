# KAI - Personal AI Assistant

[![Tests](https://github.com/Karthick3301/KAI-2/actions/workflows/tests.yml/badge.svg)](https://github.com/Karthick3301/KAI-2/actions/workflows/tests.yml)

KAI is a personal AI assistant that runs on **your own computer**. Use it in a web browser (Classic chat UI or Tactical HUD), in a native desktop window, or in the terminal.
It works offline with a local model through **Ollama** (no API key needed), or with **Gemini** or **Mistral** in the cloud. It can search the web, read attached documents, manage reminders and routines, remember facts, and optionally control allowlisted Windows desktop actions.

## Screenshots

| Classic UI (Light) | Classic UI (Dark) |
|---|---|
| ![KAI light theme](docs/kai-light.png) | ![KAI dark theme](docs/kai-dark.png) |

| Tactical HUD (`/hud`) | Shared Settings & Colour Wheel |
|---|---|
| ![KAI tactical HUD](docs/kai-hud.png) | ![KAI shared settings](docs/kai-settings.png) |

## Key Features

**Assistant & Tools**
- Streaming replies in the browser and terminal
- Three providers: **Ollama** (local, default `qwen2.5:7b`), **Gemini** (`gemini-3.6-flash`), and **Mistral** (`mistral-small-latest`)
- Built-in tools: current time and date (`get_current_time`, `get_current_date`), safe calculator (`calculate`), workspace-only file tools (`read_file`, `write_file`, `list_files`), DuckDuckGo web search (`web_search`, no API key), public web page reader (`web_fetch`), long-term memory (`remember`, `recall_memory`), and reminders/routines (`set_reminder`, `list_reminders`, `delete_reminder`)
- **Document Q&A**: Attach `.pdf`, `.docx`, `.txt`, `.md`, `.csv`, `.json`, `.log`, or `.py` files (up to 5 files, 5 MB each per chat). KAI extracts text and retrieves matching passages by keyword so small local models are not overloaded

**Two Web Interfaces (Classic UI & Tactical HUD)**
- **Classic UI (`/`)**: Clean chat layout with a collapsible sidebar, saved chats (live search, pin to top, inline rename, delete), 1-click Markdown export (`.md`), prompt editing (`↑` arrow in an empty box or **Edit** on a user message), follow-up suggestion chips, a Memory drawer, a Model quick-switcher, and light/dark/auto themes
- **Tactical HUD (`/hud`)**: Full-screen command interface with an animated core orb (Holo Core / Reactor Core), live CPU/Memory/Network telemetry gauges (when `psutil` is installed), Recent Activity feed, Tasks & Routines panel, Communications log, drag-and-drop file upload, `NEW CHAT` (`Ctrl+Shift+N`), `CHATS` switcher, `READ ALOUD: OFF/ON`, `MIC`, and `INTERRUPT` (`Esc`)
- Both UIs share the same active chat session and settings on the server, and include a one-click switcher button in the top bar

**Shared Settings & Colour Wheel**
- Both UIs use the same **Settings** dialog (`data/ui_settings.json` via `/api/settings`), so changes stay in sync across Classic and HUD
- **Colour wheel**: Pick any accent colour on the wheel or type a hex code (such as `#00d4ff`), or click **Default**. Classic UI automatically adjusts text contrast for light and dark themes; the HUD updates its accent colour across gauges, orb, and borders
- **Persona & Model**: Customize assistant name, role, tone, extra instructions, switch models/providers, and add, edit, or delete long-term memories
- **Audio & Speech**: Choose your microphone device, toggle reply read-aloud, pick and test a browser voice, and toggle or test the reply chime

**Reminders & Routines**
- One-time reminders (e.g. *"Remind me in 10 minutes to drink water"*, *"Remind me at 18:30 to call Kiran"*, *"Remind me tomorrow at 9:00..."*) and recurring daily/weekday routines stored atomically in `workspace/data/reminders.json`
- Missed reminders from while KAI was closed are flagged on startup
- Due reminders appear in the Classic UI chat stream, the HUD Communications log + `TASKS`/`ROUTINES` panel (with a chime), the CLI terminal, and optional Windows toast notifications

**Push-to-Talk & Read-Aloud**
- **Push-to-talk (optional, offline)**: Click **Mic** (Classic) or **MIC** (HUD) to start recording with `sounddevice`, click again to stop, and `faster-whisper` transcribes locally into the input box without auto-sending
- **Read-aloud (built-in)**: Uses your browser's `speechSynthesis` to speak replies and due reminders aloud, with selectable browser voices in Settings

**Safety Choices**
- Web search results, fetched pages, and attached documents are treated as **untrusted**; KAI asks for **Allow / Deny** approval before running `write_file` or `remember` (and `open_url` / `open_app`) after reading untrusted content
- `web_fetch` blocks private/internal addresses (SSRF protection) and re-checks every redirect with pinned DNS
- File tools are sandboxed to `workspace/`; the calculator uses a restricted AST evaluator with power limits
- All HTML in model replies is escaped by `ui/render-md.js` before rendering markdown (bold, italic, inline code, fenced code blocks with language labels and `Copy code` buttons, `#`–`####` headings, bullet and numbered lists, `http`/`https` links, and inline/block math)
- The web server binds to `127.0.0.1` only, validates `Host` and `Origin` headers, and caps request/upload sizes

## Setup (Windows)

```powershell
git clone https://github.com/Karthick3301/KAI-2.git
cd KAI-2
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
copy env.example .env
```

Edit `.env` and pick **one** provider:

```ini
# Ollama, fully local (install Ollama, then run: ollama pull qwen2.5:7b)
MODEL_PROVIDER=ollama
MODEL_NAME=qwen2.5:7b

# or Gemini (key from Google AI Studio)
MODEL_PROVIDER=gemini
MODEL_NAME=gemini-3.6-flash
GEMINI_API_KEY=your-key-here

# or Mistral
MODEL_PROVIDER=mistral
MODEL_NAME=mistral-small-latest
MISTRAL_API_KEY=your-key-here
```

Keep `.env` private (it is in `.gitignore`). For local models, a 7B model like `qwen2.5:7b` works well; `OLLAMA_NUM_CTX` (default `8192`) controls context length.

## How to Run

### Classic Web UI (default)

Opens `http://127.0.0.1:8000` in your default browser:

```powershell
python main.py
# or explicitly:
python main.py --web
```

### Tactical HUD UI

Opens `http://127.0.0.1:8000/hud` in your browser or in a native window:

```powershell
python main.py --ui hud
python main.py --window --ui hud
```

### Native Desktop Window

Requires `pywebview` (`python -m pip install pywebview`). If not installed, KAI prints a message and falls back to opening your browser:

```powershell
python main.py --window
```

### Terminal (CLI) Mode

```powershell
python main.py --cli
python main.py --cli --clear      # start with fresh chat history
python main.py --cli --no-tools   # chat only, no tools
```

Type `/help` in the terminal for CLI commands (`/clear`, `/save`, `/tools`, `/persona`, `/memory`, `/history`, `/info`, `/exit`).

### Direct Server Start (without auto-launching UI)

```powershell
python -m kai.web.web_server
python -m kai.web.web_server --port 9000
```

## Optional Features

### Push-to-Talk Voice (Local & Offline)

```powershell
python -m pip install -r requirements-voice.txt
```

- Installs `sounddevice`, `faster-whisper`, and `numpy`.
- Whisper models download on first use into `models/` (configurable in `.env` via `WHISPER_MODEL=base`, `WHISPER_LANGUAGE=en`, `MIC_DEVICE=`).
- Pick your microphone in **Settings -> Audio & Speech -> Microphone**.

### HUD System Telemetry

```powershell
python -m pip install psutil
```

Enables live CPU, Memory, Network KB/s, and process count gauges in the HUD.

### Desktop Control (Windows Only)

Desktop control is **off by default**. Enable it by setting `DESKTOP_CONTROL=on` in `.env`.

- **Safe tools** (`open_url`, `open_app`, `list_folder`): Run without a prompt (`open_app` only allows `notepad`, `calc`/`calculator`, `paint`/`mspaint`, `explorer`/`file explorer`, `chrome`/`google chrome`, `edge`/`microsoft edge`, `brave`/`brave browser`, `firefox`/`mozilla firefox`; terminals like `cmd`, `powershell`, `pwsh`, `bash`, `wsl`, `wt` are blocked).
- **Confirm-risk tools** (`create_file`, `move_file`, `delete_file`, `open_file`, `take_screenshot`, `run_command`, `get_clipboard`, `set_clipboard`):
  - **CLI**: Prompts `Allow? (y/n): ` before running.
  - **Web UI**: Fail closed (automatically denied).
- **Workspace & allowlist rules**: File tools and screenshots stay inside `workspace/`; `delete_file` uses the Windows Recycle Bin; `open_file` allows `.txt`, `.md`, `.png`, `.pdf`, `.csv`, `.json`; `run_command` only allows exact matches from `ipconfig`, `ipconfig /all`, `python --version`, `python -V`, `dir`, `whoami`, `hostname`.
- **Audit log**: Every desktop tool call is logged to `data/logs/desktop_actions.log`.

## Project Structure & Data Storage

| Path | Purpose |
|---|---|
| `main.py` | CLI and launcher entrypoint (`--web`, `--window`, `--cli`, `--ui classic\|hud`) |
| `kai/paths.py` | Central path definitions and non-destructive migration into `data/` |
| `kai/core/` | Core assistant loop, config, history, memory, chat store, retries, search query cleanup |
| `kai/tools/` | Model tools, document Q&A, link sanitizing, reminders & routines |
| `kai/web/` | Standard-library HTTP server (`web_server.py`) and launcher (`launcher.py`) |
| `ui/` | Classic UI (`index.html`, `app.js`), HUD (`hud.html`, `hud.css`, `hud.js`), and shared `render-md.js`, `shared-settings.js`, `shared-theme.css` |
| `desktop/` | Windows desktop control registry, safety checks, audit logger, file/system tools |
| `voice/` | Optional local push-to-talk audio capture and `faster-whisper` transcription |
| `tests/` | Python (`unittest`) and JavaScript (`test_render_md.js`) test suites |
| `docs/` | [ARCHITECTURE.md](docs/ARCHITECTURE.md), [DESKTOP_PLAN.md](docs/DESKTOP_PLAN.md), and screenshots |

Runtime user data is stored in `data/` (`data/chat_history.jsonl`, `data/chats/`, `data/memory.json`, `data/persona.json`, `data/ui_settings.json`, `data/logs/desktop_actions.log`), `workspace/` (including `workspace/data/reminders.json`), and `models/`. On first startup, any legacy root-level data files are copied non-destructively into `data/`.

## Tests

```powershell
python -m unittest discover -s tests -t .
node tests/test_render_md.js
```

## Known Limitations

- **Confirm-risk desktop tools in Web UI**: Tools marked `confirm` are automatically denied in the browser UI; interactive `y/n` confirmation is available in CLI mode only.
- **Keyword-based document search**: Document Q&A uses local TF/keyword matching rather than embeddings, so it may miss passages phrased with different words.
- **Single active chat turn**: The server processes one chat request at a time (`409 KAI is busy` if another request arrives mid-reply).
- **Windows-only desktop control**: Desktop tools (`os.startfile`, Recycle Bin shell API, desktop shortcuts) target Windows.
- **Markdown rendering**: Classic UI and HUD share `ui/render-md.js`, which renders bold, italic, inline code, fenced code blocks (with a language label and `Copy code` button), `#`–`####` headings, bullet and numbered lists, `http`/`https` links (markdown and bare URLs), and inline (`\(...\)`) / block (`\[...\]`, `$$...$$`) math via lightweight HTML/Unicode formatting (`formatMathHtml`).
