"""
KAI website - a small local web server (no extra packages needed).

Run:  python web_server.py      then open  http://127.0.0.1:8000
It only listens on your own computer, so nobody else on the network can use it.
"""

from __future__ import annotations

import argparse
import json
import re
import threading
import time
import urllib.parse
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from kai.paths import ROOT, UI_DIR

STATIC_DIR = UI_DIR
MAX_BODY_BYTES = 64 * 1024
MAX_UPLOAD_BODY_BYTES = 8 * 1024 * 1024  # a 5 MB file grows to about 6.7 MB as base64
MAX_MESSAGE_CHARS = 4000
CONFIRM_TIMEOUT_SECONDS = 120
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="16" fill="#0b6e8a"/>'
    '<path d="M22 16v32M22 33l18-17M27 30l15 18" stroke="#fff" stroke-width="6" stroke-linecap="round" '
    'stroke-linejoin="round" fill="none"/></svg>'
)
MANIFEST = {
    "name": "KAI",
    "short_name": "KAI",
    "description": "Your personal AI assistant, running on your own computer.",
    "start_url": "/",
    "display": "standalone",
    "background_color": "#0d1418",
    "theme_color": "#0b6e8a",
    "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"}],
}
PERSONA_LIMITS = {"name": 40, "role": 200, "tone": 100, "instructions": 2000}
HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
DEFAULT_UI_SETTINGS: Dict[str, Any] = {
    "accent_color": "",
    "read_aloud": False,
    "voice_uri": "",
    "reply_chime": True,
    "mic_device": "",
    "model": "",
    "provider": "",
}


def normalize_hex_color(value: Any) -> Optional[str]:
    """Validate and normalize a hex colour (#RGB or #RRGGBB -> #rrggbb). Empty string means default."""
    if value is None:
        return ""
    raw = str(value).strip()
    if not raw:
        return ""
    if not HEX_COLOR_RE.match(raw):
        return None
    if len(raw) == 4:
        r, g, b = raw[1], raw[2], raw[3]
        raw = f"#{r}{r}{g}{g}{b}{b}"
    return raw.lower()


def list_ollama_models(base_url: str) -> list:
    """Names of models installed in Ollama. Empty list if Ollama is not reachable."""
    import requests

    try:
        resp = requests.get(base_url.rstrip("/") + "/api/tags", timeout=3)
        resp.raise_for_status()
        return sorted(str(m.get("name")) for m in resp.json().get("models", []) if m.get("name"))
    except Exception:
        return []


def _host_only(value: str) -> str:
    value = (value or "").strip().lower()
    if value.startswith("["):
        return value.split("]")[0] + "]"
    return value.split(":")[0]


_SERVER_START_TIME = time.time()
_net_lock = threading.Lock()
_last_net_bytes: Optional[int] = None
_last_net_time: Optional[float] = None

_cpu_lock = threading.Lock()
_latest_cpu_percent: Optional[float] = None
_cpu_sampler_thread: Optional[threading.Thread] = None
_cpu_sampler_stop = threading.Event()


def start_cpu_sampler(interval: float = 1.0) -> None:
    """Start background sampler thread to keep psutil.cpu_percent primed on a single persistent thread."""
    global _cpu_sampler_thread
    with _cpu_lock:
        if _cpu_sampler_thread is not None and _cpu_sampler_thread.is_alive():
            return
        try:
            import psutil
        except ImportError:
            return

        def _sampler() -> None:
            global _latest_cpu_percent
            try:
                import psutil
                psutil.cpu_percent(interval=None)  # prime baseline on this thread
            except Exception:
                return
            while not _cpu_sampler_stop.is_set():
                if _cpu_sampler_stop.wait(interval):
                    break
                try:
                    val = float(psutil.cpu_percent(interval=None))
                    with _cpu_lock:
                        _latest_cpu_percent = val
                except Exception:
                    pass

        _cpu_sampler_stop.clear()
        _cpu_sampler_thread = threading.Thread(target=_sampler, daemon=True, name="kai-cpu-sampler")
        _cpu_sampler_thread.start()


def stop_cpu_sampler(timeout: float = 1.0) -> None:
    """Signal the background CPU sampler thread to stop and wait briefly."""
    global _cpu_sampler_thread
    _cpu_sampler_stop.set()
    with _cpu_lock:
        thread = _cpu_sampler_thread
        _cpu_sampler_thread = None
    if thread is not None and thread.is_alive():
        thread.join(timeout=timeout)


def get_system_stats() -> Dict[str, Optional[float]]:
    """Return CPU, RAM, and network utilization using psutil if available."""
    try:
        import psutil
    except ImportError:
        return {"cpu_percent": None, "memory_percent": None, "network_kbps": None}

    try:
        start_cpu_sampler()

        # If psutil.cpu_percent is mocked in a test, calling it directly returns the mock
        cpu_raw = psutil.cpu_percent(interval=None)
        with _cpu_lock:
            if _latest_cpu_percent is not None and (cpu_raw == 0.0 or cpu_raw is None):
                cpu = _latest_cpu_percent
            else:
                cpu = float(cpu_raw) if cpu_raw is not None else None

        mem = float(psutil.virtual_memory().percent)

        net_kbps = 0.0
        global _last_net_bytes, _last_net_time
        with _net_lock:
            now = time.time()
            net = psutil.net_io_counters()
            current_bytes = int(net.bytes_sent + net.bytes_recv)
            if _last_net_bytes is not None and _last_net_time is not None:
                dt = now - _last_net_time
                if dt > 0:
                    db = current_bytes - _last_net_bytes
                    if db >= 0:
                        net_kbps = round((db / 1024.0) / dt, 1)
            _last_net_bytes = current_bytes
            _last_net_time = now

        return {
            "cpu_percent": cpu,
            "memory_percent": mem,
            "network_kbps": net_kbps,
        }
    except Exception:
        return {"cpu_percent": None, "memory_percent": None, "network_kbps": None}


def get_extended_system_stats() -> Dict[str, Any]:
    """Return base stats plus optional GPU, temperature, uptime, process count, and platform."""
    import platform as _platform

    stats: Dict[str, Any] = dict(get_system_stats())
    stats["uptime_seconds"] = int(max(0, time.time() - _SERVER_START_TIME))
    stats["platform"] = _platform.system().upper() or "UNKNOWN"
    stats["gpu_percent"] = None
    stats["temp_c"] = None
    stats["process_count"] = None

    try:
        import psutil
        stats["process_count"] = len(psutil.pids())
        if hasattr(psutil, "sensors_temperatures"):
            temps = psutil.sensors_temperatures() or {}
            for entries in temps.values():
                if entries and getattr(entries[0], "current", None) is not None:
                    stats["temp_c"] = round(float(entries[0].current), 1)
                    break
    except Exception:
        pass

    return stats


MAX_ACTIVITY_ITEMS = 10
MAX_ACTIVITY_LABEL_CHARS = 60
_FILE_ACTIVITY_LABELS = {
    "read_file": "Read file",
    "write_file": "Write file",
    "list_files": "List files",
    "create_file": "Create file",
    "move_file": "Move file",
    "list_folder": "List folder",
    "delete_file": "Delete file",
    "open_file": "Open file",
}


def _truncate_activity_label(label: str, limit: int = MAX_ACTIVITY_LABEL_CHARS) -> str:
    cleaned = " ".join(str(label or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3].rstrip() + "..."


def _format_tool_activity_label(tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> str:
    args = arguments if isinstance(arguments, dict) else {}
    name = str(tool_name or "").strip()
    if name == "web_search":
        from kai.core.search_query import clean_search_query
        q = clean_search_query(str(args.get("query") or "").strip())
        return _truncate_activity_label(f"Web search: {q}" if q else "Web search")
    if name == "web_fetch":
        url = str(args.get("url") or "").strip()
        return _truncate_activity_label(f"Web fetch: {url}" if url else "Web fetch")
    if name in _FILE_ACTIVITY_LABELS:
        prefix = _FILE_ACTIVITY_LABELS[name]
        raw_path = ""
        for key in ("path", "filepath", "file_path", "folder", "src", "source", "target", "destination"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                raw_path = val.strip()
                break
        if raw_path:
            base = raw_path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] or raw_path
            return _truncate_activity_label(f"{prefix}: {base}")
        return _truncate_activity_label(prefix)
    if name == "get_clipboard":
        return "Get clipboard"
    if name == "set_clipboard":
        return "Set clipboard"
    if name == "open_app":
        app = str(args.get("app_name") or args.get("name") or args.get("app") or "").strip()
        return _truncate_activity_label(f"Open app: {app}" if app else "Open app")
    if name == "open_url":
        url = str(args.get("url") or "").strip()
        return _truncate_activity_label(f"Open URL: {url}" if url else "Open URL")
    if name == "take_screenshot":
        return "Take screenshot"
    if name == "run_command":
        cmd = str(args.get("command") or "").strip()
        return _truncate_activity_label(f"Run command: {cmd}" if cmd else "Run command")
    if name == "set_reminder":
        msg = str(args.get("message") or "").strip()
        return _truncate_activity_label(f"Reminder: {msg}" if msg else "Set reminder")
    if name == "list_reminders":
        return "List reminders"
    if name == "delete_reminder":
        return "Delete reminder"
    if name == "remember":
        return "Save memory"
    if name == "recall_memory":
        return "Recall memory"
    if name == "get_current_time":
        return "Current time"
    if name == "get_current_date":
        return "Current date"
    if name == "calculate":
        return "Calculate"
    return _truncate_activity_label(name.replace("_", " ").capitalize() or "Tool")


class KaiState:
    """Everything the server shares: the assistant, a 'busy' lock and pending approvals."""

    def __init__(self, assistant: Any, store: Any = None, settings_file: Optional[Path] = None) -> None:
        self.assistant = assistant
        self.store = store  # ChatStore, or None when saved chats are off
        self.chat_id: Optional[str] = None
        self.busy = threading.Lock()
        self.pending: Dict[str, Dict[str, Any]] = {}
        self.pending_lock = threading.Lock()
        self.activities: List[Dict[str, Any]] = []
        self._activity_lock = threading.Lock()
        if hasattr(assistant, "on_tool_activity"):
            assistant.on_tool_activity = self.record_tool_activity

        from kai.tools.reminders import NotificationQueue, ReminderScheduler, ReminderStore, get_default_reminders_path
        from kai.tools import tools
        workspace_dir = getattr(getattr(assistant, "app_config", None), "workspace_dir", "workspace")
        self.reminder_store = ReminderStore(get_default_reminders_path(workspace_dir))
        tools.REMINDER_STORE = self.reminder_store
        self.notification_queue = NotificationQueue()
        self.reminder_scheduler = ReminderScheduler(
            store=self.reminder_store,
            notifications=self.notification_queue,
            on_notify=self._on_reminder_notify,
        )
        self._ptt_lock = threading.Lock()
        self.ptt_recorder: Optional[Any] = None
        self.ptt_stt: Optional[Any] = None
        self._settings_lock = threading.Lock()
        app_settings_path = getattr(getattr(assistant, "app_config", None), "ui_settings_file", None)
        if settings_file is not None:
            self.settings_file: Optional[Path] = Path(settings_file)
        elif app_settings_path:
            self.settings_file = Path(app_settings_path)
        elif store is not None:
            self.settings_file = Path(store.folder).parent / "ui_settings.json"
        else:
            self.settings_file = None
        self._ui_settings_raw: Dict[str, Any] = self._load_ui_settings()
        self._apply_saved_startup_settings()

    def record_activity(self, label: str, status: str = "ok", time_str: Optional[str] = None) -> Optional[Dict[str, Any]]:
        clean = _truncate_activity_label(label)
        if not clean:
            return None
        entry = {
            "time": time_str or time.strftime("%H:%M:%S"),
            "label": clean,
            "status": "failed" if status == "failed" else "ok",
        }
        with self._activity_lock:
            self.activities.insert(0, entry)
            if len(self.activities) > MAX_ACTIVITY_ITEMS:
                del self.activities[MAX_ACTIVITY_ITEMS:]
        return dict(entry)

    def record_tool_activity(self, tool_name: str, arguments: Optional[Dict[str, Any]] = None, status: str = "ok") -> Optional[Dict[str, Any]]:
        label = _format_tool_activity_label(tool_name, arguments)
        return self.record_activity(label, status=status)

    def record_using_tool_event(self, event_text: str, status: str = "ok") -> Optional[Dict[str, Any]]:
        text = str(event_text or "").strip()
        if not text.startswith("Using tool ") or "(" not in text or not text.endswith(")"):
            return None
        head, _, tail = text[len("Using tool "):].partition("(")
        tool_name = head.strip()
        raw_args = tail[:-1].strip()
        try:
            parsed = json.loads(raw_args) if raw_args else {}
        except json.JSONDecodeError:
            parsed = {}
        return self.record_tool_activity(tool_name, parsed if isinstance(parsed, dict) else {}, status=status)

    def get_activity(self) -> List[Dict[str, Any]]:
        with self._activity_lock:
            return [dict(item) for item in self.activities]

    def _on_reminder_notify(self, event: Dict[str, Any]) -> None:
        """Record reminder activity when a reminder fires or is missed."""
        ev_status = str(event.get("status") or "").lower()
        msg_text = str(event.get("message") or event.get("text") or "").strip()
        if ev_status == "fired" and msg_text:
            self.record_activity(f"Reminder: {msg_text}", status="ok")
        elif ev_status == "missed" and msg_text:
            self.record_activity(f"Missed reminder: {msg_text}", status="failed")

    def get_voice_devices(self) -> Dict[str, Any]:
        from voice.audio import list_audio_devices
        devices = dict(list_audio_devices())
        cfg = getattr(self.assistant, "app_config", None)
        devices["mic_device"] = str(getattr(cfg, "mic_device", ""))
        return devices

    def _load_ui_settings(self) -> Dict[str, Any]:
        if self.settings_file is None or not self.settings_file.exists():
            return {}
        try:
            data = json.loads(self.settings_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_ui_settings(self) -> None:
        if self.settings_file is None:
            return
        try:
            self.settings_file.parent.mkdir(parents=True, exist_ok=True)
            self.settings_file.write_text(
                json.dumps(self._ui_settings_raw, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _is_saved_model_available(self, provider: str, model_name: str) -> bool:
        cfg = getattr(self.assistant, "config", None)
        mc = getattr(self.assistant, "model_config", None)
        if not provider or not model_name or mc is None:
            return False
        if provider == "gemini":
            return bool(getattr(cfg, "gemini_api_key", None))
        if provider == "mistral":
            return bool(getattr(cfg, "mistral_api_key", None))
        if provider == "ollama":
            installed = list_ollama_models(getattr(mc, "ollama_base_url", "http://localhost:11434"))
            return model_name in installed
        return False

    def _apply_saved_startup_settings(self) -> None:
        raw = self._ui_settings_raw
        app_cfg = getattr(self.assistant, "app_config", None)
        if "mic_device" in raw and app_cfg is not None:
            app_cfg.mic_device = str(raw.get("mic_device") or "").strip()

        saved_provider = str(raw.get("provider") or "").strip().lower()
        saved_model = str(raw.get("model") or "").strip()
        mc = getattr(self.assistant, "model_config", None)
        if saved_provider and saved_model and mc is not None:
            if self._is_saved_model_available(saved_provider, saved_model):
                mc.provider = saved_provider
                mc.name = saved_model
            else:
                self.record_activity(
                    f"Saved model {saved_model} unavailable; using {mc.name}",
                    status="failed",
                )

    def get_ui_settings(self) -> Dict[str, Any]:
        with self._settings_lock:
            merged = dict(DEFAULT_UI_SETTINGS)
            for key in DEFAULT_UI_SETTINGS:
                if key in self._ui_settings_raw:
                    merged[key] = self._ui_settings_raw[key]
            merged["saved_keys"] = sorted(k for k in self._ui_settings_raw if k in DEFAULT_UI_SETTINGS)
            return merged

    def update_ui_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        cleaned_updates: Dict[str, Any] = {}
        if "accent_color" in updates:
            norm = normalize_hex_color(updates.get("accent_color"))
            if norm is None:
                raise ValueError("Invalid hex colour (use #RRGGBB)")
            cleaned_updates["accent_color"] = norm
        if "read_aloud" in updates:
            cleaned_updates["read_aloud"] = bool(updates.get("read_aloud"))
        if "reply_chime" in updates:
            cleaned_updates["reply_chime"] = bool(updates.get("reply_chime"))
        if "voice_uri" in updates:
            cleaned_updates["voice_uri"] = str(updates.get("voice_uri") or "").strip()[:200]
        if "mic_device" in updates:
            mic_val = str(updates.get("mic_device") or "").strip()[:200]
            cleaned_updates["mic_device"] = mic_val
            cfg = getattr(self.assistant, "app_config", None)
            if cfg is not None:
                cfg.mic_device = mic_val
            with self._ptt_lock:
                if self.ptt_recorder is not None:
                    self.ptt_recorder.cancel()
                    self.ptt_recorder = None
        if "provider" in updates:
            cleaned_updates["provider"] = str(updates.get("provider") or "").strip().lower()[:40]
        if "model" in updates:
            cleaned_updates["model"] = str(updates.get("model") or "").strip()[:120]

        with self._settings_lock:
            self._ui_settings_raw.update(cleaned_updates)
            self._save_ui_settings()
        return self.get_ui_settings()

    def set_mic_device(self, mic_device: str) -> Dict[str, Any]:
        cleaned = str(mic_device or "").strip()
        self.update_ui_settings({"mic_device": cleaned})
        return {"mic_device": cleaned}

    def _ensure_ptt_components(self) -> tuple[Any, Any]:
        cfg = getattr(self.assistant, "app_config", None)
        if self.ptt_recorder is None:
            from voice.audio import PushToTalkRecorder
            mic_dev = getattr(cfg, "mic_device", "")
            self.ptt_recorder = PushToTalkRecorder(device=mic_dev)
        if self.ptt_stt is None:
            from voice.stt import FasterWhisperSTT
            whisper_model = getattr(cfg, "whisper_model", "base")
            whisper_lang = getattr(cfg, "whisper_language", "en")
            self.ptt_stt = FasterWhisperSTT(model_size=whisper_model, language=whisper_lang)
        return self.ptt_recorder, self.ptt_stt

    def start_push_to_talk(self) -> tuple[int, Dict[str, Any]]:
        with self._ptt_lock:
            if self.ptt_recorder is None:
                from voice.audio import _import_sounddevice
                if _import_sounddevice() is None:
                    return 503, {
                        "error": "Microphone recording requires sounddevice. Install it with: pip install sounddevice",
                        "recording": False,
                    }
            if self.ptt_stt is None:
                from voice.stt import _import_faster_whisper
                if _import_faster_whisper() is None:
                    return 503, {
                        "error": "Speech transcription requires faster-whisper. Install it with: pip install faster-whisper",
                        "recording": False,
                    }
            rec, _stt = self._ensure_ptt_components()
            if rec.is_recording:
                return 409, {"error": "Recording is already in progress.", "recording": True}
            if not rec.start():
                return 503, {
                    "error": "Could not open microphone. Check your mic device and permissions.",
                    "recording": False,
                }
            return 200, {"recording": True}

    def stop_push_to_talk(self) -> tuple[int, Dict[str, Any]]:
        with self._ptt_lock:
            rec = self.ptt_recorder
            stt = self.ptt_stt
            if rec is None or not rec.is_recording:
                return 200, {"recording": False, "text": ""}
            audio = rec.stop()
            if stt is None:
                from voice.stt import _import_faster_whisper
                if _import_faster_whisper() is None:
                    return 503, {
                        "error": "Speech transcription requires faster-whisper. Install it with: pip install faster-whisper",
                        "recording": False,
                    }
                _, stt = self._ensure_ptt_components()

        if audio is None:
            return 200, {"recording": False, "text": ""}

        persona_name = str(getattr(getattr(self.assistant, "persona", None), "name", "") or "").strip()
        hint = f"Assistant name: {persona_name}." if persona_name else None
        try:
            text = (stt.transcribe(audio, initial_prompt=hint) or "").strip()
        except Exception as exc:
            return 500, {"error": f"Transcription failed: {exc}", "recording": False}
        return 200, {"recording": False, "text": text}

    def start_reminders(self) -> None:
        self.reminder_scheduler.start()

    def stop_reminders(self) -> None:
        self.reminder_scheduler.stop()
        with self._ptt_lock:
            if self.ptt_recorder is not None:
                self.ptt_recorder.cancel()

    def start_chats(self, old_history_file: Optional[str] = None) -> None:
        """Pick the chat to open at startup (newest saved one, or a fresh one)."""
        if not self.store:
            return
        if old_history_file:
            self.store.import_old_history(old_history_file)
        self.open_chat(self.store.latest_id() or self.store.new_id())

    def open_chat(self, chat_id: str) -> None:
        self.chat_id = chat_id
        if self.store:
            self.store.prune_empty(keep=chat_id)
            self.assistant.switch_chat(str(self.store.path(chat_id)))

    def documents(self):
        """The ChatDocuments for the chat that is open right now."""
        from kai.tools.documents import ChatDocuments

        if self.store and self.chat_id:
            return ChatDocuments(self.store.folder / f"{self.chat_id}.docs.json")
        if not hasattr(self, "_mem_docs"):
            self._mem_docs = ChatDocuments(None)
        return self._mem_docs

    def ask_user(self, message: str, send, is_alive: Optional[Callable[[], bool]] = None) -> bool:
        import time

        confirm_id = uuid.uuid4().hex
        slot = {"event": threading.Event(), "allow": False}
        with self.pending_lock:
            self.pending[confirm_id] = slot
        try:
            send({"type": "confirm", "id": confirm_id, "message": message})
            deadline = time.monotonic() + CONFIRM_TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                if slot["event"].wait(0.25):
                    return bool(slot["allow"])
                if is_alive and not is_alive():
                    return False
            return False
        finally:
            with self.pending_lock:
                self.pending.pop(confirm_id, None)

    def answer(self, confirm_id: str, allow: bool) -> bool:
        with self.pending_lock:
            slot = self.pending.get(confirm_id)
        if not slot:
            return False
        slot["allow"] = allow
        slot["event"].set()
        return True


class Handler(BaseHTTPRequestHandler):
    server_version = "KAIWeb/1.0"

    @property
    def state(self) -> KaiState:
        return self.server.state  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:  # keep the terminal quiet
        pass

    # ---------- safety checks ----------
    def _allowed(self) -> bool:
        if _host_only(self.headers.get("Host", "")) not in LOCAL_HOSTS:
            return False  # blocks DNS-rebinding tricks
        origin = self.headers.get("Origin")
        if origin:
            host = origin.split("://", 1)[-1].split("/")[0]
            if _host_only(host) not in LOCAL_HOSTS:
                return False  # blocks other websites calling KAI
        return True

    def _reject(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 0:
                self.rfile.read(min(length, MAX_BODY_BYTES))
        except Exception:
            pass
        self._json({"error": "Forbidden"}, 403)

    def _serve_static(self, filename: str, content_type: str) -> None:
        target = STATIC_DIR / filename
        if not target.exists():
            return self._json({"error": f"{filename} is missing"}, 404)
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    # ---------- helpers ----------
    def _json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if status >= 400:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self, limit: int = MAX_BODY_BYTES) -> Optional[Dict[str, Any]]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            if length > 0:
                try:
                    self.rfile.read(min(length, limit))
                except Exception:
                    pass
            return None
        if length <= 0 or length > limit:
            if length > 0:
                try:
                    self.rfile.read(min(length, limit))
                except Exception:
                    pass
            return None
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def _snapshot(self) -> Dict[str, Any]:
        a = self.state.assistant
        history = []
        for msg in list(a.get_history()):
            if msg.role in ("user", "assistant") and msg.content and not msg.tool_calls:
                history.append({"role": msg.role, "content": msg.content})
        chat_id = self.state.chat_id
        chat_title = (
            self.state.store.title_for(chat_id)
            if self.state.store and chat_id
            else "New chat"
        )
        return {
            "name": a.persona.name,
            "role": a.persona.role,
            "tone": getattr(a.persona, "tone", ""),
            "instructions": getattr(a.persona, "instructions", ""),
            "model": a.model_config.name,
            "provider": a.model_config.provider,
            "chat_id": chat_id,
            "chat_title": chat_title,
            "busy": bool(self.state.busy.locked()),
            "docs": self.state.documents().summary(self.state.documents().load()),
            "tools": bool(a.tools_enabled),
            "desktop_control": bool(getattr(getattr(a, "app_config", None), "desktop_control", False)),
            "memories": list(a.memory.facts),
            "settings": self.state.get_ui_settings(),
            "history": history,
        }

    # ---------- GET ----------
    def do_GET(self) -> None:
        if not self._allowed():
            return self._reject()
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            page = STATIC_DIR / "index.html"
            if not page.exists():
                return self._json({"error": "index.html is missing"}, 500)
            body = page.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:")
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/app.js":
            page = STATIC_DIR / "app.js"
            if not page.exists():
                return self._json({"error": "app.js is missing"}, 500)
            body = page.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/icon.svg":
            body = ICON_SVG.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/manifest.webmanifest":
            body = json.dumps(MANIFEST).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/manifest+json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path in ("/hud", "/hud/", "/ui/hud.html"):
            hud_page = STATIC_DIR / "hud.html"
            if not hud_page.exists():
                return self._json({"error": "hud.html is missing"}, 500)
            body = hud_page.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:")
            self.end_headers()
            self.wfile.write(body)
            return
        if path in ("/hud.css", "/ui/hud.css"):
            css_file = STATIC_DIR / "hud.css"
            if not css_file.exists():
                return self._json({"error": "hud.css is missing"}, 404)
            body = css_file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/css; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
            return
        if path in ("/hud.js", "/ui/hud.js"):
            js_file = STATIC_DIR / "hud.js"
            if not js_file.exists():
                return self._json({"error": "hud.js is missing"}, 404)
            body = js_file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
            return
        if path in ("/render-md.js", "/ui/render-md.js"):
            return self._serve_static("render-md.js", "application/javascript; charset=utf-8")
        if path in ("/shared-theme.css", "/ui/shared-theme.css"):
            return self._serve_static("shared-theme.css", "text/css; charset=utf-8")
        if path in ("/shared-settings.js", "/ui/shared-settings.js"):
            return self._serve_static("shared-settings.js", "application/javascript; charset=utf-8")
        if path == "/api/state":
            return self._json(self._snapshot())
        if path == "/api/chats":
            return self._chats(path, {})
        if path == "/api/activity":
            return self._json(self.state.get_activity())
        if path == "/api/system":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if qs.get("extended", ["0"])[0] in ("1", "true", "yes"):
                return self._json(get_extended_system_stats())
            return self._json(get_system_stats())
        if path == "/api/notifications":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            since_val = qs.get("since", [None])[0]
            if since_val:
                try:
                    since_ts = float(since_val)
                    return self._json({"notifications": self.state.notification_queue.get_since(since_ts)})
                except ValueError:
                    pass
            return self._json({"notifications": self.state.notification_queue.get_all()})
        if path == "/api/reminders":
            rems = [r.to_dict() for r in self.state.reminder_store.list_reminders()]
            return self._json({"reminders": rems})
        if path == "/api/routines":
            routs = [r.to_dict() for r in self.state.reminder_store.list_routines()]
            return self._json({"routines": routs})
        if path == "/api/voice/devices":
            return self._json(self.state.get_voice_devices())
        if path == "/api/settings":
            return self._json(self.state.get_ui_settings())
        self._json({"error": "Not found"}, 404)

    # ---------- POST ----------
    def do_POST(self) -> None:
        if not self._allowed():
            return self._reject()
        path = self.path.split("?", 1)[0]
        data = self._read_json(MAX_UPLOAD_BODY_BYTES if path == "/api/upload" else MAX_BODY_BYTES)
        if data is None:
            return self._json({"error": "Send JSON (Content-Type: application/json), and keep it small."}, 400)
        a = self.state.assistant

        if path == "/api/chat":
            return self._chat(data)
        if path == "/api/regenerate":
            return self._chat({}, regenerate=True)
        if path == "/api/confirm":
            ok = self.state.answer(str(data.get("id", "")), bool(data.get("allow")))
            return self._json({"ok": ok})
        if path == "/api/clear":
            if not self.state.busy.acquire(blocking=False):
                return self._json({"error": "KAI is busy"}, 409)
            try:
                a.clear_history()
            finally:
                self.state.busy.release()
            return self._json(self._snapshot())
        if path == "/api/tools":
            if not self.state.busy.acquire(blocking=False):
                return self._json({"error": "KAI is busy"}, 409)
            try:
                a.enable_tools(bool(data.get("enabled")))
            finally:
                self.state.busy.release()
            return self._json(self._snapshot())
        if path in ("/api/upload", "/api/docs/remove"):
            return self._docs(path, data)
        if path.startswith("/api/chats") or path.startswith("/api/chat/"):
            return self._chats(path, data)
        if path == "/api/persona":
            return self._persona(data)
        if path == "/api/models":
            return self._json(self._models())
        if path == "/api/model":
            return self._set_model(data)
        if path == "/api/memory":
            if not self.state.busy.acquire(blocking=False):
                return self._json({"error": "KAI is busy"}, 409)
            try:
                action = data.get("action")
                if action == "add":
                    result = a.memory.add(str(data.get("text", ""))[:500])
                elif action in ("edit", "update"):
                    try:
                        result = a.memory.update(int(data.get("index")), str(data.get("text", ""))[:500])
                    except (TypeError, ValueError):
                        return self._json({"error": "index must be a number"}, 400)
                elif action == "remove":
                    try:
                        result = a.memory.remove(int(data.get("index")))
                    except (TypeError, ValueError):
                        return self._json({"error": "index must be a number"}, 400)
                elif action == "clear":
                    result = a.memory.clear()
                else:
                    return self._json({"error": "Unknown action"}, 400)
                a.refresh_system_prompt()
            finally:
                self.state.busy.release()
            snap = self._snapshot()
            snap["message"] = result
            return self._json(snap)
        if path == "/api/notifications/clear":
            self.state.notification_queue.clear()
            return self._json({"success": True})
        if path == "/api/voice/start":
            code, payload = self.state.start_push_to_talk()
            return self._json(payload, code)
        if path == "/api/voice/stop":
            code, payload = self.state.stop_push_to_talk()
            return self._json(payload, code)
        if path == "/api/voice/device":
            return self._json(self.state.set_mic_device(str(data.get("mic_device") or "")))
        if path == "/api/settings":
            return self._update_settings(data)
        if path == "/api/shortcut":
            return self._create_shortcut()
        if path == "/api/open-url":
            raw_url = str(data.get("url") or "").strip()
            if not raw_url or len(raw_url) > 2048:
                return self._json({"error": "Invalid URL"}, 400)
            parsed = urllib.parse.urlparse(raw_url)
            if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
                return self._json({"error": "Only http and https URLs are allowed"}, 400)
            try:
                webbrowser.open(raw_url, new=2)
            except Exception as exc:
                return self._json({"error": f"Could not open URL: {exc}"}, 500)
            return self._json({"ok": True, "url": raw_url})
        if path == "/api/reminders":
            if data.get("action") == "delete":
                rem_id = str(data.get("id") or data.get("reminder_id") or "")
                if self.state.reminder_store.delete_reminder(rem_id):
                    return self._json({"success": True, "deleted": rem_id})
                return self._json({"error": f"Reminder '{rem_id}' not found"}, 404)
            msg = data.get("message")
            if not msg:
                return self._json({"error": "message is required"}, 400)
            from kai.tools.reminders import parse_reminder_time
            try:
                due = parse_reminder_time(
                    in_minutes=data.get("in_minutes"),
                    time_str=data.get("time") or data.get("time_str"),
                    day=data.get("day"),
                )
                rem = self.state.reminder_store.add_reminder(msg, due)
                self.state.record_activity(f"Reminder created: {msg}", status="ok")
                return self._json({"success": True, "reminder": rem.to_dict()})
            except Exception as exc:
                return self._json({"error": str(exc)}, 400)
        if path == "/api/routines":
            if data.get("action") == "delete":
                rou_id = str(data.get("id") or "")
                if self.state.reminder_store.delete_routine(rou_id):
                    return self._json({"success": True, "deleted": rou_id})
                return self._json({"error": f"Routine '{rou_id}' not found"}, 404)
            if data.get("action") == "toggle" or ("enabled" in data and "id" in data):
                rou_id = str(data.get("id") or "")
                en = data.get("enabled")
                rou = self.state.reminder_store.toggle_routine(rou_id, None if en is None else bool(en))
                if not rou:
                    return self._json({"error": f"Routine '{rou_id}' not found"}, 404)
                if rou.enabled:
                    self.state.reminder_scheduler.ensure_routine_reminders()
                return self._json({"success": True, "routine": rou.to_dict()})
            title = data.get("title") or data.get("message")
            time_str = data.get("time_str") or data.get("time")
            frequency = data.get("frequency", "daily")
            if not title or not time_str:
                return self._json({"error": "title and time are required"}, 400)
            try:
                rou = self.state.reminder_store.add_routine(title, time_str, frequency)
                self.state.reminder_scheduler.ensure_routine_reminders()
                return self._json({"success": True, "routine": rou.to_dict()})
            except Exception as exc:
                return self._json({"error": str(exc)}, 400)
        self._json({"error": "Not found"}, 404)

    # ---------- DELETE ----------
    def do_DELETE(self) -> None:
        if not self._allowed():
            return self._reject()
        path = self.path.split("?", 1)[0]
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        item_id = qs.get("id", [None])[0]
        if not item_id:
            body = self._read_json()
            if body and isinstance(body, dict):
                item_id = body.get("id") or body.get("reminder_id")

        if path == "/api/reminders":
            if not item_id:
                return self._json({"error": "id parameter is required"}, 400)
            if self.state.reminder_store.delete_reminder(str(item_id)):
                return self._json({"success": True, "deleted": str(item_id)})
            return self._json({"error": f"Reminder '{item_id}' not found"}, 404)

        if path == "/api/routines":
            if not item_id:
                return self._json({"error": "id parameter is required"}, 400)
            if self.state.reminder_store.delete_routine(str(item_id)):
                return self._json({"success": True, "deleted": str(item_id)})
            return self._json({"error": f"Routine '{item_id}' not found"}, 404)

        self._json({"error": "Not found"}, 404)

    def _create_shortcut(self) -> None:
        import os
        import subprocess
        import sys

        if os.name != "nt":
            return self._json({"error": "Desktop shortcuts are supported on Windows only."}, 400)
        try:
            root = ROOT
            py_exe = Path(sys.executable)
            pyw_exe = py_exe.with_name("pythonw.exe")
            target = str(pyw_exe if pyw_exe.exists() else py_exe)
            target_ps = target.replace("'", "''")
            main_ps = str(root / "main.py").replace("'", "''").replace('"', '`"')
            root_ps = str(root).replace("'", "''")
            ps = (
                "$ws = New-Object -ComObject WScript.Shell; "
                "$desk = [Environment]::GetFolderPath('Desktop'); "
                "$sc = $ws.CreateShortcut((Join-Path $desk 'KAI.lnk')); "
                f"$sc.TargetPath = '{target_ps}'; "
                f"$sc.Arguments = '\"{main_ps}\" --window --ui hud'; "
                f"$sc.WorkingDirectory = '{root_ps}'; "
                "$sc.Description = 'KAI Tactical HUD'; "
                "$sc.Save()"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if res.returncode != 0:
                return self._json({"error": (res.stderr or "Failed to create shortcut").strip()}, 500)
            return self._json({"success": True, "message": "Desktop shortcut 'KAI.lnk' created."})
        except Exception as exc:
            return self._json({"error": str(exc)}, 500)

    def _docs(self, path: str, data: Dict[str, Any]) -> None:
        from kai.tools.documents import ChatDocuments, DocumentError, decode_upload, extract_text, safe_name

        if not self.state.busy.acquire(blocking=False):
            return self._json({"error": "KAI is busy"}, 409)
        try:
            docs = self.state.documents()
            if path == "/api/upload":
                name = safe_name(data.get("name", ""))
                text = extract_text(name, decode_upload(str(data.get("data", ""))))
                docs.add(name, text)
            else:
                docs.remove(safe_name(data.get("name", "")))
        except DocumentError as exc:
            return self._json({"error": str(exc)}, 400)
        finally:
            self.state.busy.release()
        return self._json(self._snapshot())

    def _chats(self, path: str, data: Dict[str, Any]) -> None:
        state = self.state
        store = state.store
        if store is None:
            return self._json({"error": "Saved chats are not enabled"}, 404)
        if path == "/api/chats":
            return self._json({"chats": store.list(keep=state.chat_id), "active": state.chat_id})
        if not state.busy.acquire(blocking=False):
            return self._json({"error": "KAI is busy"}, 409)
        try:
            if path == "/api/chat/new":
                state.open_chat(store.new_id())
            elif path == "/api/chat/open":
                chat_id = str(data.get("id", ""))
                if not store.exists(chat_id):
                    return self._json({"error": "Chat not found"}, 404)
                state.open_chat(chat_id)
            elif path == "/api/chat/delete":
                chat_id = str(data.get("id", ""))
                if not store.valid_id(chat_id) or not store.delete(chat_id):
                    return self._json({"error": "Chat not found"}, 404)
                if chat_id == state.chat_id:
                    state.open_chat(store.latest_id() or store.new_id())
            elif path == "/api/chat/rename":
                chat_id = str(data.get("id", ""))
                title = str(data.get("title", "")).strip()[:64]
                if not store.valid_id(chat_id) or not store.exists(chat_id):
                    return self._json({"error": "Chat not found"}, 404)
                store.set_meta(chat_id, {"title": title})
            elif path == "/api/chat/pin":
                chat_id = str(data.get("id", ""))
                pinned = bool(data.get("pinned", False))
                if not store.valid_id(chat_id) or not store.exists(chat_id):
                    return self._json({"error": "Chat not found"}, 404)
                store.set_meta(chat_id, {"pinned": pinned})
            else:
                return self._json({"error": "Not found"}, 404)
        finally:
            state.busy.release()
        snap = self._snapshot()
        snap["chats"] = store.list(keep=state.chat_id)
        return self._json(snap)

    def _persona(self, data: Dict[str, Any]) -> None:
        from kai.core.config import Persona

        a = self.state.assistant
        values = {}
        for key, limit in PERSONA_LIMITS.items():
            value = str(data.get(key, "")).strip()
            if len(value) > limit:
                return self._json({"error": f"{key} is too long (max {limit} characters)"}, 400)
            values[key] = value
        if data.get("reset"):
            fresh = Persona()
            values = {"name": fresh.name, "role": fresh.role, "tone": fresh.tone, "instructions": ""}
        if not values["name"]:
            return self._json({"error": "Name cannot be empty"}, 400)
        if not self.state.busy.acquire(blocking=False):
            return self._json({"error": "KAI is busy"}, 409)
        try:
            current = a.persona
            a.set_persona(Persona(
                name=values["name"],
                role=values["role"] or current.role,
                tone=values["tone"] or current.tone,
                instructions=values["instructions"],
                capabilities=current.capabilities,
                limitations=current.limitations,
            ))
        finally:
            self.state.busy.release()
        return self._json(self._snapshot())

    def _models(self) -> Dict[str, Any]:
        a = self.state.assistant
        mc = a.model_config
        cfg = a.config
        options = []

        # Local Ollama models
        ollama_names = list_ollama_models(mc.ollama_base_url)
        # Prioritize qwen2.5:7b at the very top of local models
        if "qwen2.5:7b" in ollama_names:
            ollama_names.remove("qwen2.5:7b")
            ollama_names.insert(0, "qwen2.5:7b")
        elif mc.provider == "ollama" and mc.name and mc.name not in ollama_names:
            ollama_names.insert(0, mc.name)
        for m in ollama_names:
            options.append({
                "provider": "ollama",
                "name": m,
                "label": f"{m} (Local)",
            })

        # Gemini Cloud models
        if getattr(cfg, "gemini_api_key", None):
            gemini_defaults = ["gemini-3.6-flash", "gemini-3.8-flash", "gemini-2.5-flash", "gemini-flash-latest"]
            if mc.provider == "gemini" and mc.name not in gemini_defaults:
                gemini_defaults.insert(0, mc.name)
            for m in gemini_defaults:
                options.append({
                    "provider": "gemini",
                    "name": m,
                    "label": f"{m} (Gemini Cloud)",
                })

        # Mistral Cloud models
        if getattr(cfg, "mistral_api_key", None):
            mistral_defaults = ["mistral-small-latest", "mistral-large-latest", "codestral-latest"]
            if mc.provider == "mistral" and mc.name not in mistral_defaults:
                mistral_defaults.insert(0, mc.name)
            for m in mistral_defaults:
                options.append({
                    "provider": "mistral",
                    "name": m,
                    "label": f"{m} (Mistral Cloud)",
                })

        # Ensure current model is listed if not already
        if not any(opt["provider"] == mc.provider and opt["name"] == mc.name for opt in options):
            options.insert(0, {
                "provider": mc.provider,
                "name": mc.name,
                "label": f"{mc.name} ({mc.provider})",
            })

        legacy_models = [opt["name"] for opt in options if opt["provider"] == mc.provider]
        return {
            "provider": mc.provider,
            "current": mc.name,
            "models": legacy_models,
            "options": options,
            "can_switch": len(options) > 1,
        }

    def _set_model(self, data: Dict[str, Any]) -> None:
        a = self.state.assistant
        cfg = a.config
        provider = str(data.get("provider", "")).strip().lower() or a.model_config.provider
        name = str(data.get("name", "")).strip()
        if not name:
            return self._json({"error": "Model name cannot be empty"}, 400)

        if provider == "ollama":
            installed = list_ollama_models(a.model_config.ollama_base_url)
            if installed and name not in installed and name != a.model_config.name:
                return self._json({"error": "That model is not installed in Ollama."}, 400)
        elif provider == "gemini":
            if not getattr(cfg, "gemini_api_key", None):
                return self._json({"error": "Put your Gemini API key in .env as GEMINI_API_KEY to use Gemini."}, 400)
        elif provider == "mistral":
            if not getattr(cfg, "mistral_api_key", None):
                return self._json({"error": "Put your Mistral API key in .env as MISTRAL_API_KEY to use Mistral."}, 400)
        else:
            return self._json({"error": f"Unknown provider: {provider}"}, 400)

        if not self.state.busy.acquire(blocking=False):
            return self._json({"error": "KAI is busy"}, 409)
        try:
            a.model_config.provider = provider
            a.model_config.name = name
            self.state.update_ui_settings({"provider": provider, "model": name})
        finally:
            self.state.busy.release()
        return self._json(self._snapshot())

    def _update_settings(self, data: Dict[str, Any]) -> None:
        allowed = {k: data[k] for k in ("accent_color", "read_aloud", "voice_uri", "reply_chime", "mic_device") if k in data}
        try:
            updated = self.state.update_ui_settings(allowed)
        except ValueError as exc:
            return self._json({"error": str(exc)}, 400)
        snap = self._snapshot()
        snap["settings"] = updated
        return self._json(snap)

    def _chat(self, data: Dict[str, Any], regenerate: bool = False) -> None:
        message = str(data.get("message", "")).strip()
        if not regenerate:
            if not message:
                return self._json({"error": "Message is empty"}, 400)
            if len(message) > MAX_MESSAGE_CHARS:
                return self._json({"error": f"Message is too long (max {MAX_MESSAGE_CHARS} characters)"}, 400)
        if not self.state.busy.acquire(blocking=False):
            return self._json({"error": "KAI is still answering. Wait a moment."}, 409)
        try:
            if regenerate:
                # take back the last answer and ask the same question again
                message = (self.state.assistant.undo_last_turn() or "").strip()
                if not message:
                    return self._json({"error": "There is nothing to try again."}, 400)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            try:
                self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
            except Exception:
                pass

            alive = True
            write_lock = threading.Lock()

            def send(payload: Dict[str, Any]) -> None:
                nonlocal alive
                if not alive:
                    return
                line = ("data: " + json.dumps(payload, ensure_ascii=False) + "\n\n").encode("utf-8")
                with write_lock:
                    try:
                        self.wfile.write(line)
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionError, OSError):
                        alive = False

            assistant = self.state.assistant
            from kai.tools.documents import build_context

            context = build_context(self.state.documents().load(), message)
            previous_confirm = assistant.confirm
            assistant.confirm = (
                lambda text: self.state.ask_user(text, send, is_alive=lambda: alive) if alive else False
            )
            try:
                import inspect
                extra = {"context": context} if context else {}
                sig = inspect.signature(assistant.chat)
                if "is_cancelled" in sig.parameters or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                    extra["is_cancelled"] = lambda: not alive
                def handle_event(text: str) -> None:
                    if not hasattr(assistant, "on_tool_activity") and str(text or "").startswith("Using tool "):
                        self.state.record_using_tool_event(text)
                    send({"type": "event", "text": text})

                reply = assistant.chat(
                    message,
                    on_token=lambda piece: send({"type": "token", "text": piece}),
                    on_event=handle_event,
                    **extra,
                )
                done_payload: Dict[str, Any] = {"type": "done", "reply": reply}
                raw_sources = getattr(assistant, "_last_turn_sources", None) or []
                clean_sources: List[Dict[str, str]] = []
                seen_urls = set()
                for src in raw_sources:
                    if not isinstance(src, dict):
                        continue
                    url = str(src.get("url") or "").strip()
                    if not url.lower().startswith(("http://", "https://")) or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    clean_sources.append({
                        "title": str(src.get("title") or url).strip(),
                        "url": url,
                        "snippet": str(src.get("snippet") or "").strip(),
                    })
                    if len(clean_sources) >= 5:
                        break
                if clean_sources:
                    done_payload["sources"] = clean_sources
                send(done_payload)
            except Exception as exc:  # the assistant handles most errors itself
                send({"type": "error", "text": f"{type(exc).__name__}: {exc}"})
            finally:
                assistant.confirm = previous_confirm
        finally:
            self.state.busy.release()


def make_server(assistant: Any, host: str = "127.0.0.1", port: int = 8000, store: Any = None,
                old_history_file: Optional[str] = None) -> ThreadingHTTPServer:
    # Desktop confirm-risk tools are denied by default in the web UI until a web confirmation UI is built
    assistant.desktop_confirm = None
    start_cpu_sampler()
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.state = KaiState(assistant, store)  # type: ignore[attr-defined]
    server.state.start_chats(old_history_file)  # type: ignore[attr-defined]
    server.state.start_reminders()  # type: ignore[attr-defined]
    return server


def shutdown_server(server: ThreadingHTTPServer) -> None:
    """Stop background reminder scheduler, CPU sampler, active recordings, and HTTP server."""
    state = getattr(server, "state", None)
    if state is not None and hasattr(state, "stop_reminders"):
        try:
            state.stop_reminders()
        except Exception:
            pass
    try:
        stop_cpu_sampler()
    except Exception:
        pass
    try:
        server.shutdown()
    except Exception:
        pass
    try:
        server.server_close()
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="KAI website (local)")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-tools", action="store_true")
    args = parser.parse_args()

    from kai.core.assistant import Assistant
    from kai.core.config import get_config

    config = get_config()
    if args.no_tools:
        config.app_config.tools_enabled = False
    config.app_config.plain_text = False  # the web page shows bold, lists and links properly
    assistant = Assistant(config)
    from kai.core.chat_store import ChatStore

    history_file = Path(assistant.app_config.chat_history_file)
    store = ChatStore(history_file.parent / "chats")
    server = make_server(assistant, "127.0.0.1", args.port, store=store, old_history_file=str(history_file))
    print(f"KAI website is running: http://127.0.0.1:{args.port}")
    print(f"Model: {assistant.model_config.name} ({assistant.model_config.provider}). Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        try:
            server.state.stop_reminders()  # type: ignore[attr-defined]
        except Exception:
            pass
        stop_cpu_sampler()
        server.server_close()


if __name__ == "__main__":
    main()
