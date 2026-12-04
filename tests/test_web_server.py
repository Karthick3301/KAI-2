import http.client
import json
import shutil
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace

from kai.web import web_server


class FakeMemory:
    def __init__(self):
        self.facts = ["likes tea"]

    def add(self, text):
        self.facts.append(text)
        return "Remembered"

    def update(self, index, text):
        self.facts[index - 1] = text
        return "Updated"

    def remove(self, index):
        self.facts.pop(index - 1)
        return "Removed"

    def clear(self):
        self.facts = []
        return "Cleared"


class FakeAssistant:
    def __init__(self):
        from kai.core.config import Persona
        self.persona = Persona(name="KAI", role="helper")
        self.model_config = SimpleNamespace(name="fake-model", provider="fake", ollama_base_url="http://x")
        self.config = SimpleNamespace(gemini_api_key=None, mistral_api_key=None)
        self.app_config = SimpleNamespace(desktop_control=False)
        self.tools_enabled = True
        self.memory = FakeMemory()
        self.confirm = None
        self.history = []
        self.cleared = False
        self.ask_before_reply = None
        self.last_question = None
        self.undone = False

    def get_history(self):
        return self.history

    def clear_history(self):
        self.history = []
        self.cleared = True

    def set_persona(self, persona):
        self.persona = persona

    def enable_tools(self, enabled):
        self.tools_enabled = enabled

    def undo_last_turn(self):
        self.undone = True
        return self.last_question

    def switch_chat(self, filepath):
        self.chat_file = filepath

    def refresh_system_prompt(self):
        pass

    def chat(self, message, on_token=None, on_event=None, context=None, **kwargs):
        self.last_context = context
        self.last_question = message
        if on_event:
            on_event("Using tool get_current_time({})")
        if self.ask_before_reply and self.confirm:
            allowed = self.confirm(self.ask_before_reply)
            reply = "allowed" if allowed else "denied"
        else:
            reply = "Echo: " + message
        for piece in (reply[:3], reply[3:]):
            if on_token:
                on_token(piece)
        return reply


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.assistant = FakeAssistant()
        self.assistant.app_config.workspace_dir = self.temp_dir
        self.server = web_server.make_server(self.assistant, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        try:
            self.server.state.stop_reminders()
        except Exception:
            pass
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def request(self, method, path, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = {"Host": host or f"127.0.0.1:{self.port}"}
        if body is not None:
            hdrs["Content-Type"] = "application/json"
        hdrs.update(headers or {})
        conn.request(method, path, json.dumps(body) if body is not None else None, hdrs)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    def events(self, data):
        return [json.loads(l[6:]) for l in data.decode().split("\n\n") if l.startswith("data: ")]



class WebServerTests(ServerCase):
    def test_home_page_and_state(self):
        resp, data = self.request("GET", "/")
        self.assertEqual(resp.status, 200)
        self.assertIn(b"KAI", data)
        resp, data = self.request("GET", "/api/state")
        state = json.loads(data)
        self.assertEqual(state["model"], "fake-model")
        self.assertEqual(state["memories"], ["likes tea"])

    def test_hud_page(self):
        resp, data = self.request("GET", "/hud")
        self.assertEqual(resp.status, 200)
        self.assertIn(b"KAI // HUD INTERFACE", data)
        self.assertIn(b"hud-container", data)
        self.assertIn(b"tasks-section", data)
        self.assertIn(b"tasks-container", data)

        resp_css, _ = self.request("GET", "/ui/hud.css")
        self.assertEqual(resp_css.status, 200)
        self.assertIn("text/css", resp_css.headers.get("Content-Type", ""))

        resp_js, _ = self.request("GET", "/ui/hud.js")
        self.assertEqual(resp_js.status, 200)
        self.assertIn("application/javascript", resp_js.headers.get("Content-Type", ""))

        resp_app, _ = self.request("GET", "/app.js")
        self.assertEqual(resp_app.status, 200)
        self.assertIn("application/javascript", resp_app.headers.get("Content-Type", ""))

    def test_ui_static_routes(self):
        for route in ("/", "/index.html", "/app.js", "/hud", "/ui/hud.css", "/ui/hud.js", "/ui/render-md.js"):
            resp, _ = self.request("GET", route)
            self.assertEqual(resp.status, 200, f"Expected 200 for {route}, got {resp.status}")

    def test_api_system_stats(self):
        resp, data = self.request("GET", "/api/system")
        self.assertEqual(resp.status, 200)
        stats = json.loads(data)
        self.assertIn("cpu_percent", stats)
        self.assertIn("memory_percent", stats)
        self.assertIn("network_kbps", stats)

    def test_api_system_stats_missing_psutil(self):
        from unittest import mock
        import builtins
        orig_import = builtins.__import__

        def mock_import(name, *args, **kwargs):
            if name == "psutil":
                raise ImportError("No module named 'psutil'")
            return orig_import(name, *args, **kwargs)

        with mock.patch("builtins.__import__", side_effect=mock_import):
            resp, data = self.request("GET", "/api/system")
            self.assertEqual(resp.status, 200)
            stats = json.loads(data)
            self.assertEqual(stats, {"cpu_percent": None, "memory_percent": None, "network_kbps": None})

    def test_api_system_stats_mocked_cpu(self):
        from unittest import mock
        with mock.patch("psutil.cpu_percent", return_value=37.5):
            resp, data = self.request("GET", "/api/system")
            self.assertEqual(resp.status, 200)
            stats = json.loads(data)
            self.assertEqual(stats["cpu_percent"], 37.5)

    def test_state_desktop_control_flag(self):
        self.assistant.app_config.desktop_control = True
        resp, data = self.request("GET", "/api/state")
        self.assertEqual(resp.status, 200)
        self.assertTrue(json.loads(data)["desktop_control"])

        self.assistant.app_config.desktop_control = False
        resp, data = self.request("GET", "/api/state")
        self.assertEqual(resp.status, 200)
        self.assertFalse(json.loads(data)["desktop_control"])

    def test_api_notifications_endpoints(self):
        # Initial: empty notifications
        resp, data = self.request("GET", "/api/notifications")
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(data), {"notifications": []})

        # Add a notification to queue
        self.server.state.notification_queue.push({
            "id": "notif_1",
            "text": "Reminder: Drink water",
            "timestamp": 12345.0,
        })
        resp, data = self.request("GET", "/api/notifications")
        self.assertEqual(resp.status, 200)
        res = json.loads(data)
        self.assertEqual(len(res["notifications"]), 1)
        self.assertEqual(res["notifications"][0]["id"], "notif_1")

        # Clear notifications
        resp, _ = self.request("POST", "/api/notifications/clear", {})
        self.assertEqual(resp.status, 200)
        resp, data = self.request("GET", "/api/notifications")
        self.assertEqual(json.loads(data), {"notifications": []})

    def test_api_reminders_crud(self):
        # Initial: no reminders
        resp, data = self.request("GET", "/api/reminders")
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(data), {"reminders": []})

        # Create a reminder
        payload = {"message": "Call Kiran", "in_minutes": 15}
        resp, data = self.request("POST", "/api/reminders", payload)
        self.assertEqual(resp.status, 200)
        created = json.loads(data)
        self.assertTrue(created.get("success"))
        rem_id = created["reminder"]["id"]

        # List reminders
        resp, data = self.request("GET", "/api/reminders")
        self.assertEqual(resp.status, 200)
        reminders = json.loads(data)["reminders"]
        self.assertEqual(len(reminders), 1)
        self.assertEqual(reminders[0]["id"], rem_id)
        self.assertEqual(reminders[0]["message"], "Call Kiran")

        # Delete reminder via DELETE /api/reminders?id=...
        resp, data = self.request("DELETE", f"/api/reminders?id={rem_id}")
        self.assertEqual(resp.status, 200)
        self.assertTrue(json.loads(data).get("success"))

        # Verify gone
        resp, data = self.request("GET", "/api/reminders")
        self.assertEqual(json.loads(data)["reminders"], [])

        # Deleting non-existent returns 404
        resp, _ = self.request("DELETE", f"/api/reminders?id={rem_id}")
        self.assertEqual(resp.status, 404)

    def test_api_routines_crud(self):
        # Initial: no routines
        resp, data = self.request("GET", "/api/routines")
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(data), {"routines": []})

        # Create a routine
        payload = {"title": "Check job portals", "time": "09:00", "frequency": "weekday"}
        resp, data = self.request("POST", "/api/routines", payload)
        self.assertEqual(resp.status, 200)
        created = json.loads(data)
        self.assertTrue(created.get("success"))
        rtn_id = created["routine"]["id"]

        # List routines
        resp, data = self.request("GET", "/api/routines")
        self.assertEqual(resp.status, 200)
        routines = json.loads(data)["routines"]
        self.assertEqual(len(routines), 1)
        self.assertEqual(routines[0]["id"], rtn_id)
        self.assertTrue(routines[0]["enabled"])

        # Toggle routine
        resp, data = self.request("POST", "/api/routines", {"id": rtn_id, "action": "toggle"})
        self.assertEqual(resp.status, 200)
        self.assertFalse(json.loads(data)["routine"]["enabled"])

        # Delete routine via DELETE /api/routines?id=...
        resp, data = self.request("DELETE", f"/api/routines?id={rtn_id}")
        self.assertEqual(resp.status, 200)
        self.assertTrue(json.loads(data).get("success"))

        # Verify gone
        resp, data = self.request("GET", "/api/routines")
        self.assertEqual(json.loads(data)["routines"], [])

    def test_api_voice_devices_and_extended_stats(self):
        from unittest import mock

        # Devices endpoint
        with mock.patch("voice.audio.list_audio_devices", return_value={
            "inputs": [{"index": 0, "name": "Built-in Mic", "default": True}],
            "outputs": [{"index": 1, "name": "Speakers", "default": True}],
        }):
            resp, data = self.request("GET", "/api/voice/devices")
            self.assertEqual(resp.status, 200)
            devs = json.loads(data)
            self.assertEqual(devs["inputs"][0]["name"], "Built-in Mic")
            self.assertEqual(devs["mic_device"], "")

        # Set mic device
        resp, data = self.request("POST", "/api/voice/device", {"mic_device": "0"})
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(data)["mic_device"], "0")

        # Extended system stats
        resp, data = self.request("GET", "/api/system?extended=1")
        self.assertEqual(resp.status, 200)
        ext = json.loads(data)
        self.assertIn("uptime_seconds", ext)
        self.assertIn("platform", ext)
        self.assertIn("gpu_percent", ext)
        self.assertIn("temp_c", ext)

    def test_push_to_talk_start_stop_and_errors(self):
        from unittest import mock
        import numpy as np
        from voice.fakes import FakeSTTEngine

        # 1. Missing sounddevice -> 503 with clear error
        with mock.patch("voice.audio._import_sounddevice", return_value=None):
            resp, data = self.request("POST", "/api/voice/start", {})
            self.assertEqual(resp.status, 503)
            self.assertIn("sounddevice", json.loads(data)["error"])

        # 2. Missing faster-whisper -> 503 with clear error
        with mock.patch("voice.audio._import_sounddevice", return_value=object()), \
             mock.patch("voice.stt._import_faster_whisper", return_value=None):
            resp, data = self.request("POST", "/api/voice/start", {})
            self.assertEqual(resp.status, 503)
            self.assertIn("faster-whisper", json.loads(data)["error"])

        # 3. Mic open failure -> 503 with clear error
        class FailingRecorder:
            is_recording = False

            def start(self):
                return False

            def stop(self):
                return None

            def cancel(self):
                pass

        self.server.state.ptt_recorder = FailingRecorder()
        self.server.state.ptt_stt = FakeSTTEngine(["hello"])
        resp, data = self.request("POST", "/api/voice/start", {})
        self.assertEqual(resp.status, 503)
        self.assertIn("microphone", json.loads(data)["error"].lower())

        # 4. Stop when not recording -> clean empty text
        resp, data = self.request("POST", "/api/voice/stop", {})
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(data), {"recording": False, "text": ""})

        # 5. Full start -> stop flow passes assistant persona name as transcription hint
        class WorkingRecorder:
            def __init__(self, audio):
                self._audio = audio
                self.is_recording = False

            def start(self):
                self.is_recording = True
                return True

            def stop(self):
                self.is_recording = False
                return self._audio

            def cancel(self):
                self.is_recording = False

        fake_stt = FakeSTTEngine(["Hey KAI, check my calendar"])
        self.server.state.ptt_recorder = WorkingRecorder(np.full(3200, 0.1, dtype=np.float32))
        self.server.state.ptt_stt = fake_stt
        self.server.state.assistant.persona.name = "KAI"

        resp, data = self.request("POST", "/api/voice/start", {})
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(data), {"recording": True})

        resp, data = self.request("POST", "/api/voice/stop", {})
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(data), {"recording": False, "text": "Hey KAI, check my calendar"})
        self.assertEqual(fake_stt.seen_prompts, ["Assistant name: KAI."])

    def test_chat_streams_tokens_and_events(self):
        resp, data = self.request("POST", "/api/chat", {"message": "hi"})
        evs = self.events(data)
        self.assertEqual(resp.status, 200)
        self.assertEqual(evs[0]["type"], "event")
        self.assertEqual("".join(e["text"] for e in evs if e["type"] == "token"), "Echo: hi")
        self.assertEqual(evs[-1], {"type": "done", "reply": "Echo: hi"})

    def test_regenerate_repeats_the_last_question(self):
        self.request("POST", "/api/chat", {"message": "first question"})
        resp, data = self.request("POST", "/api/regenerate", {})
        evs = self.events(data)
        self.assertEqual(resp.status, 200)
        self.assertTrue(self.assistant.undone)
        self.assertEqual(evs[-1], {"type": "done", "reply": "Echo: first question"})

    def test_regenerate_with_nothing_to_repeat(self):
        resp, _ = self.request("POST", "/api/regenerate", {})
        self.assertEqual(resp.status, 400)
        self.assertFalse(self.server.state.busy.locked())

    def test_icon_and_manifest(self):
        resp, data = self.request("GET", "/icon.svg")
        self.assertEqual(resp.status, 200)
        self.assertIn(b"<svg", data)
        resp, data = self.request("GET", "/manifest.webmanifest")
        self.assertEqual(json.loads(data)["short_name"], "KAI")

    def test_empty_and_long_messages_rejected(self):
        self.assertEqual(self.request("POST", "/api/chat", {"message": "  "})[0].status, 400)
        big = "x" * (web_server.MAX_MESSAGE_CHARS + 1)
        self.assertEqual(self.request("POST", "/api/chat", {"message": big})[0].status, 400)

    def test_wrong_host_is_blocked(self):
        resp, _ = self.request("GET", "/api/state", host="evil.example.com")
        self.assertEqual(resp.status, 403)

    def test_other_website_origin_is_blocked(self):
        resp, _ = self.request("POST", "/api/clear", {}, headers={"Origin": "https://evil.example.com"})
        self.assertEqual(resp.status, 403)
        self.assertFalse(self.assistant.cleared)
        resp, _ = self.request("POST", "/api/clear", {}, headers={"Origin": f"http://localhost:{self.port}"})
        self.assertEqual(resp.status, 200)

    def test_post_needs_json(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", "/api/clear", "x=1", {"Content-Type": "text/plain"})
        self.assertEqual(conn.getresponse().status, 400)
        conn.close()

    def test_busy_returns_409(self):
        self.server.state.busy.acquire()
        try:
            resp, _ = self.request("POST", "/api/chat", {"message": "hi"})
            self.assertEqual(resp.status, 409)
        finally:
            self.server.state.busy.release()

    def test_approval_allow_and_deny(self):
        for allow, word in ((True, "allowed"), (False, "denied")):
            self.assistant.ask_before_reply = "Allow write_file?"
            result = {}

            def run():
                result["resp"], result["data"] = self.request("POST", "/api/chat", {"message": "go"})

            t = threading.Thread(target=run)
            t.start()
            for _ in range(200):
                with self.server.state.pending_lock:
                    ids = list(self.server.state.pending)
                if ids:
                    break
                threading.Event().wait(0.02)
            self.assertTrue(ids)
            resp, data = self.request("POST", "/api/confirm", {"id": ids[0], "allow": allow})
            self.assertTrue(json.loads(data)["ok"])
            t.join(10)
            evs = self.events(result["data"])
            self.assertTrue(any(e["type"] == "confirm" for e in evs))
            self.assertEqual(evs[-1]["reply"], word)

    def test_unknown_confirm_id(self):
        _, data = self.request("POST", "/api/confirm", {"id": "nope", "allow": True})
        self.assertFalse(json.loads(data)["ok"])

    def test_memory_tools_and_clear(self):
        _, data = self.request("POST", "/api/memory", {"action": "add", "text": "likes chess"})
        self.assertIn("likes chess", json.loads(data)["memories"])
        _, data = self.request("POST", "/api/memory", {"action": "edit", "index": 2, "text": "likes chess & coffee"})
        self.assertIn("likes chess & coffee", json.loads(data)["memories"])
        _, data = self.request("POST", "/api/memory", {"action": "remove", "index": 1})
        self.assertEqual(json.loads(data)["memories"], ["likes chess & coffee"])
        _, data = self.request("POST", "/api/tools", {"enabled": False})
        self.assertFalse(json.loads(data)["tools"])
        resp, _ = self.request("POST", "/api/memory", {"action": "remove", "index": "x"})
        self.assertEqual(resp.status, 400)
        self.request("POST", "/api/clear", {})
        self.assertTrue(self.assistant.cleared)

    def test_persona_update_and_reset(self):
        _, data = self.request("POST", "/api/persona", {"name": "Max", "role": "a coder", "tone": "brief", "instructions": ""})
        state = json.loads(data)
        self.assertEqual((state["name"], state["role"], state["tone"]), ("Max", "a coder", "brief"))
        self.assertEqual(self.assistant.persona.name, "Max")
        _, data = self.request("POST", "/api/persona", {"reset": True})
        self.assertEqual(json.loads(data)["name"], "KAI")

    def test_persona_validation(self):
        resp, _ = self.request("POST", "/api/persona", {"name": "  "})
        self.assertEqual(resp.status, 400)
        resp, _ = self.request("POST", "/api/persona", {"name": "x" * 41})
        self.assertEqual(resp.status, 400)

    def test_models_not_switchable_for_other_providers(self):
        _, data = self.request("POST", "/api/models", {})
        self.assertFalse(json.loads(data)["can_switch"])
        resp, _ = self.request("POST", "/api/model", {"name": "x"})
        self.assertEqual(resp.status, 400)

    def test_ollama_model_switch(self):
        from unittest import mock
        self.assistant.model_config.provider = "ollama"
        with mock.patch.object(web_server, "list_ollama_models", return_value=["a:1", "b:2"]):
            _, data = self.request("POST", "/api/models", {})
            info = json.loads(data)
            self.assertTrue(info["can_switch"])
            self.assertEqual(info["models"][0], "fake-model")
            resp, _ = self.request("POST", "/api/model", {"name": "b:2"})
            self.assertEqual(resp.status, 200)
            self.assertEqual(self.assistant.model_config.name, "b:2")
            resp, _ = self.request("POST", "/api/model", {"name": "../evil"})
            self.assertEqual(resp.status, 400)

    def test_tools_and_memory_return_409_while_chat_busy(self):
        self.assertTrue(self.server.state.busy.acquire(blocking=False))
        try:
            resp, _ = self.request("POST", "/api/tools", {"enabled": False})
            self.assertEqual(resp.status, 409)
            self.assertTrue(self.assistant.tools_enabled)

            resp, _ = self.request("POST", "/api/memory", {"action": "add", "text": "during busy"})
            self.assertEqual(resp.status, 409)
            self.assertEqual(self.assistant.memory.facts, ["likes tea"])
        finally:
            self.server.state.busy.release()

    def test_state_confirm_and_stop_do_not_block_during_streaming_chat(self):
        started = threading.Event()
        release = threading.Event()
        orig_chat = self.assistant.chat

        def streaming_chat(msg, on_token=None, on_event=None, context=None, is_cancelled=None):
            if on_token:
                on_token("part1 ")
            started.set()
            if msg == "need_confirm":
                ok = self.assistant.confirm("Allow write?")
                return "Confirmed" if ok else "Denied"
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if is_cancelled and is_cancelled():
                    return "Stopped."
                if on_token:
                    on_token(".")
                if release.wait(0.02):
                    break
            return "Done"

        self.assistant.chat = streaming_chat
        try:
            # 1. Confirmation + non-blocking GET /api/state
            result_box = {}
            def run_confirm_chat():
                result_box["resp"], result_box["data"] = self.request("POST", "/api/chat", {"message": "need_confirm"})

            t = threading.Thread(target=run_confirm_chat, daemon=True)
            t.start()
            self.assertTrue(started.wait(timeout=3.0))

            # Wait briefly for confirm event to be registered
            deadline = time.monotonic() + 2.0
            confirm_id = None
            while time.monotonic() < deadline and not confirm_id:
                with self.server.state.pending_lock:
                    if self.server.state.pending:
                        confirm_id = next(iter(self.server.state.pending))
                if not confirm_id:
                    time.sleep(0.02)
            self.assertIsNotNone(confirm_id)

            # GET /api/state must not freeze while chat is waiting on confirm
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
            conn.request("GET", "/api/state", headers={"Host": f"127.0.0.1:{self.port}"})
            st_resp = conn.getresponse()
            st_data = json.loads(st_resp.read())
            conn.close()
            self.assertEqual(st_resp.status, 200)
            self.assertTrue(st_data["busy"])

            # POST /api/confirm must unblock chat
            c_resp, _ = self.request("POST", "/api/confirm", {"id": confirm_id, "allow": True})
            self.assertEqual(c_resp.status, 200)
            t.join(timeout=3.0)
            self.assertFalse(t.is_alive())
            self.assertEqual(self.events(result_box["data"])[-1]["reply"], "Confirmed")

            # 2. Stop/Interrupt via client disconnect aborts stream and releases busy
            started.clear()
            conn2 = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
            conn2.request(
                "POST",
                "/api/chat",
                json.dumps({"message": "long_stream"}),
                {"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json"},
            )
            self.assertTrue(started.wait(timeout=3.0))
            conn2.close()

            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and self.server.state.busy.locked():
                time.sleep(0.02)
            self.assertFalse(self.server.state.busy.locked())
        finally:
            release.set()
            self.assistant.chat = orig_chat


class UploadTests(ServerCase):

    def upload(self, name, raw):
        import base64
        return self.request("POST", "/api/upload", {"name": name, "data": base64.b64encode(raw).decode()})

    def test_upload_then_question_gets_excerpts(self):
        resp, data = self.upload("notes.txt", b"The warranty is 24 months for the battery.")
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(data)["docs"], [{"name": "notes.txt", "chars": 42}])
        self.request("POST", "/api/chat", {"message": "how long is the warranty?"})
        self.assertIn("24 months", self.assistant.last_context)

    def test_no_documents_means_no_context(self):
        self.request("POST", "/api/chat", {"message": "hi"})
        self.assertIsNone(self.assistant.last_context)

    def test_remove_document(self):
        self.upload("a.txt", b"hello there")
        _, data = self.request("POST", "/api/docs/remove", {"name": "a.txt"})
        self.assertEqual(json.loads(data)["docs"], [])

    def test_bad_uploads_are_rejected_with_a_message(self):
        resp, data = self.upload("virus.exe", b"MZ")
        self.assertEqual(resp.status, 400)
        self.assertIn("Unsupported", json.loads(data)["error"])
        resp, _ = self.request("POST", "/api/upload", {"name": "a.txt", "data": "%%%"})
        self.assertEqual(resp.status, 400)

    def test_oversized_body_is_rejected(self):
        big = "A" * (web_server.MAX_UPLOAD_BODY_BYTES + 10)
        try:
            resp, _ = self.request("POST", "/api/upload", {"name": "a.txt", "data": big})
        except (ConnectionError, OSError):
            return  # server closed the connection: also a rejection
        self.assertEqual(resp.status, 400)


class SavedChatTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from kai.core.chat_store import ChatStore
        self.tmp = Path(tempfile.mkdtemp())
        self.old = self.tmp / "chat_history.jsonl"
        self.old.write_text(json.dumps({"role": "user", "content": "first question"}) + "\n", encoding="utf-8")
        self.assistant = FakeAssistant()
        self.store = ChatStore(self.tmp / "chats")
        self.server = web_server.make_server(self.assistant, "127.0.0.1", 0, store=self.store,
                                             old_history_file=str(self.old))
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def post(self, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", path, json.dumps(body or {}), {"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json"})
        resp = conn.getresponse()
        data = json.loads(resp.read())
        conn.close()
        return resp.status, data

    def test_old_history_is_imported_and_opened(self):
        status, data = self.post("/api/chats")
        self.assertEqual([c["title"] for c in data["chats"]], ["first question"])
        self.assertEqual(data["active"], data["chats"][0]["id"])
        self.assertTrue(self.assistant.chat_file.endswith(data["active"] + ".jsonl"))

    def test_new_open_delete(self):
        _, first = self.post("/api/chats")
        first_id = first["active"]
        status, snap = self.post("/api/chat/new")
        self.assertEqual(status, 200)
        new_id = snap["chat_id"]
        self.assertNotEqual(new_id, first_id)
        # an empty new chat is only listed while it is open
        self.assertIn(new_id, [c["id"] for c in snap["chats"]])
        status, snap = self.post("/api/chat/open", {"id": first_id})
        self.assertEqual(snap["chat_id"], first_id)
        self.assertNotIn(new_id, [c["id"] for c in snap["chats"]])
        status, snap = self.post("/api/chat/delete", {"id": first_id})
        self.assertEqual(status, 200)
        self.assertNotEqual(snap["chat_id"], first_id)
        self.assertFalse(self.store.exists(first_id))

    def test_bad_ids_are_rejected(self):
        for bad in ("../../etc/passwd", "", "UPPER", "a" * 40, "x y"):
            self.assertEqual(self.post("/api/chat/open", {"id": bad})[0], 404)
            self.assertEqual(self.post("/api/chat/delete", {"id": bad})[0], 404)
            self.assertEqual(self.post("/api/chat/rename", {"id": bad, "title": "test"})[0], 404)
            self.assertEqual(self.post("/api/chat/pin", {"id": bad, "pinned": True})[0], 404)

    def test_store_titles_are_trimmed(self):
        cid = self.store.new_id()
        self.store.path(cid).write_text(json.dumps({"role": "user", "content": "w " * 100}) + "\n", encoding="utf-8")
        row = [r for r in self.store.list() if r["id"] == cid][0]
        self.assertTrue(row["title"].endswith("..."))
        self.assertLessEqual(len(row["title"]), 51)

    def test_rename_and_pin_chats(self):
        _, chats_resp = self.post("/api/chats")
        chat_id = chats_resp["chats"][0]["id"]

        # Rename chat
        status, snap = self.post("/api/chat/rename", {"id": chat_id, "title": "My Custom Title"})
        self.assertEqual(status, 200)
        chat = [c for c in snap["chats"] if c["id"] == chat_id][0]
        self.assertEqual(chat["title"], "My Custom Title")
        self.assertEqual(chat["custom_title"], "My Custom Title")

        # Create a second chat
        cid2 = self.store.new_id()
        self.store.path(cid2).write_text(json.dumps({"role": "user", "content": "Second chat", "timestamp": time.time() + 10}) + "\n", encoding="utf-8")
        status, snap = self.post("/api/chats")
        # cid2 is newer, so cid2 is first
        self.assertEqual(snap["chats"][0]["id"], cid2)

        # Pin the first chat: it should now become first despite being older
        status, snap = self.post("/api/chat/pin", {"id": chat_id, "pinned": True})
        self.assertEqual(status, 200)
        self.assertEqual(snap["chats"][0]["id"], chat_id)
        self.assertTrue(snap["chats"][0]["pinned"])

        # Unpin
        status, snap = self.post("/api/chat/pin", {"id": chat_id, "pinned": False})
        self.assertEqual(status, 200)
        self.assertEqual(snap["chats"][0]["id"], cid2)
        self.assertFalse([c for c in snap["chats"] if c["id"] == chat_id][0]["pinned"])

        # Delete removes meta
        self.assertTrue(self.store.meta_path(chat_id).exists())
        self.post("/api/chat/delete", {"id": chat_id})
        self.assertFalse(self.store.meta_path(chat_id).exists())


class OpenUrlTests(ServerCase):
    def test_open_url_accepts_https_and_http(self):
        from unittest.mock import patch

        with patch("kai.web.web_server.webbrowser.open", return_value=True) as mock_open:
            resp, raw = self.request("POST", "/api/open-url", {"url": "https://en.wikipedia.org/wiki/Dhanush"})
            self.assertEqual(resp.status, 200)
            self.assertTrue(json.loads(raw)["ok"])
            mock_open.assert_called_once_with("https://en.wikipedia.org/wiki/Dhanush", new=2)

        with patch("kai.web.web_server.webbrowser.open", return_value=True) as mock_open:
            resp, raw = self.request("POST", "/api/open-url", {"url": "http://localhost:8000/hud"})
            self.assertEqual(resp.status, 200)
            self.assertTrue(json.loads(raw)["ok"])
            mock_open.assert_called_once_with("http://localhost:8000/hud", new=2)

    def test_open_url_rejects_unsafe_and_empty(self):
        from unittest.mock import patch

        bad_urls = [
            "javascript:alert(1)",
            "file:///C:/Windows/System32/calc.exe",
            "data:text/html,<script>alert(1)</script>",
            "",
            "   ",
            None,
        ]
        with patch("kai.web.web_server.webbrowser.open") as mock_open:
            for bad in bad_urls:
                resp, _ = self.request("POST", "/api/open-url", {"url": bad})
                self.assertEqual(resp.status, 400, f"Expected 400 for {bad!r}")
            mock_open.assert_not_called()


class ActivityTests(ServerCase):
    def test_record_tool_activity_caps_truncates_and_sanitizes(self):
        state = self.server.state
        # Record 12 items; only last 10 should remain, newest first
        for i in range(12):
            state.record_tool_activity("web_search", {"query": f"query number {i}"}, status="ok")

        items = state.get_activity()
        self.assertEqual(len(items), web_server.MAX_ACTIVITY_ITEMS)
        self.assertEqual(items[0]["label"], "Web search: query number 11")
        self.assertEqual(items[0]["status"], "ok")
        self.assertRegex(items[0]["time"], r"^\d{2}:\d{2}:\d{2}$")

        # Long query is truncated to <= 60 chars
        state.record_tool_activity("web_search", {"query": "x" * 100}, status="failed")
        latest = state.get_activity()[0]
        self.assertLessEqual(len(latest["label"]), 60)
        self.assertTrue(latest["label"].endswith("..."))
        self.assertEqual(latest["status"], "failed")

        # File and desktop tools never include file contents or clipboard text
        state.record_tool_activity(
            "write_file",
            {"path": "C:/secret/folder/notes.txt", "content": "TOP_SECRET_CONTENT"},
            status="ok",
        )
        state.record_tool_activity(
            "set_clipboard",
            {"text": "PRIVATE_CLIPBOARD_PASSWORD"},
            status="ok",
        )
        labels = [item["label"] for item in state.get_activity()]
        self.assertEqual(labels[0], "Set clipboard")
        self.assertEqual(labels[1], "Write file: notes.txt")
        joined = " ".join(labels)
        self.assertNotIn("TOP_SECRET_CONTENT", joined)
        self.assertNotIn("PRIVATE_CLIPBOARD_PASSWORD", joined)
        self.assertNotIn("C:/secret/folder", joined)

    def test_get_activity_endpoint_and_chat_tool_event(self):
        resp, raw = self.request("GET", "/api/activity")
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(raw), [])

        # FakeAssistant emits "Using tool get_current_time({})"
        resp, _ = self.request("POST", "/api/chat", {"message": "what time is it?"})
        self.assertEqual(resp.status, 200)

        resp, raw = self.request("GET", "/api/activity")
        self.assertEqual(resp.status, 200)
        data = json.loads(raw)
        self.assertIsInstance(data, list)
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["label"], "Current time")
        self.assertEqual(data[0]["status"], "ok")

    def test_chat_done_event_sources_field_and_cleaned_activity(self):
        state = self.server.state
        state.record_tool_activity("web_search", {"query": "hi do you actor vijay"}, status="ok")
        self.assertEqual(state.get_activity()[0]["label"], "Web search: actor vijay")

        # Without sources: "sources" key is absent from done payload
        state.assistant._last_turn_sources = []
        resp, raw = self.request("POST", "/api/chat", {"message": "hello"})
        self.assertEqual(resp.status, 200)
        events = [json.loads(line[6:]) for line in raw.decode("utf-8").splitlines() if line.startswith("data: ")]
        done_ev = [e for e in events if e.get("type") == "done"][-1]
        self.assertNotIn("sources", done_ev)

        # With sources (including duplicate and non-http): present, deduped, http/https only
        state.assistant._last_turn_sources = [
            {"title": "Vijay Bio", "url": "https://example.com/vijay", "snippet": "Actor"},
            {"title": "Vijay Dup", "url": "https://example.com/vijay", "snippet": "Dup"},
            {"title": "Bad", "url": "javascript:alert(1)", "snippet": "No"},
            {"title": "News", "url": "https://news.example.com/2", "snippet": "Update"},
        ]
        resp, raw = self.request("POST", "/api/chat", {"message": "actor vijay"})
        self.assertEqual(resp.status, 200)
        events = [json.loads(line[6:]) for line in raw.decode("utf-8").splitlines() if line.startswith("data: ")]
        done_ev = [e for e in events if e.get("type") == "done"][-1]
        self.assertIn("sources", done_ev)
        self.assertEqual(len(done_ev["sources"]), 2)
        self.assertEqual([s["url"] for s in done_ev["sources"]], [
            "https://example.com/vijay",
            "https://news.example.com/2",
        ])


class HudChatTests(unittest.TestCase):
    def setUp(self):
        from kai.core.chat_store import ChatStore
        from kai.core.config import AppConfig, Persona
        from kai.core.history import ChatHistory, Message

        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = ChatStore(f"{self.tmp}/chats")

        class HistoryBackedAssistant(FakeAssistant):
            def __init__(self, tmp_dir):
                super().__init__()
                self.persona = Persona(name="KAI", role="helper")
                self.chat_history = ChatHistory(
                    AppConfig(auto_save=True, chat_history_file=f"{tmp_dir}/init_unused.jsonl")
                )
                self.chat_history.add_message(Message(role="system", content="You are KAI."))

            def get_history(self):
                return self.chat_history.messages

            def switch_chat(self, filepath):
                self.chat_file = filepath
                self.chat_history.history_file = web_server.Path(filepath)
                self.chat_history.messages = []
                self.chat_history.load()
                self.chat_history.normalize()
                self.chat_history.truncate()
                if not any(m.role == "system" for m in self.chat_history.messages):
                    self.chat_history.messages.insert(0, Message(role="system", content="You are KAI."))

            def chat(self, message, on_token=None, on_event=None, context=None, **kwargs):
                self.chat_history.add_message(Message(role="user", content=message))
                reply = super().chat(message, on_token=on_token, on_event=on_event, context=context, **kwargs)
                self.chat_history.add_message(Message(role="assistant", content=reply))
                return reply

        self.assistant = HistoryBackedAssistant(self.tmp)
        self.assistant.app_config.workspace_dir = self.tmp
        self.server = web_server.make_server(self.assistant, "127.0.0.1", 0, store=self.store)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        try:
            self.server.state.stop_reminders()
        except Exception:
            pass
        self.server.shutdown()
        self.server.server_close()

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = {"Host": f"127.0.0.1:{self.port}"}
        if body is not None:
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, json.dumps(body) if body is not None else None, hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        return resp.status, json.loads(raw) if raw.startswith(b"{") else raw

    def test_snapshot_exposes_chat_title_and_busy(self):
        status, st = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(st["chat_title"], "New chat")
        self.assertFalse(st["busy"])

        self.request("POST", "/api/chat", {"message": "First topic title"})
        status, st = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(st["chat_title"], "First topic title")

    def test_hud_chats_dropdown_markup_present(self):
        hud_html = (web_server.STATIC_DIR / "hud.html").read_text(encoding="utf-8")
        for marker in ('id="chatsBtn"', 'id="chatsMenu"', 'id="hudChatSearch"', 'id="hudChatList"', 'id="hudChatTitle"'):
            self.assertIn(marker, hud_html)

    def test_hud_uses_chats_open_rename_and_delete_endpoints(self):
        hud_js = (web_server.STATIC_DIR / "hud.js").read_text(encoding="utf-8")
        app_js = (web_server.STATIC_DIR / "app.js").read_text(encoding="utf-8")

        self.assertIn('fetch("/api/chats"', hud_js)
        self.assertIn('fetch("/api/chat/open"', hud_js)
        self.assertIn('api("/api/chat/open"', app_js)
        self.assertIn("stopActiveReplyIfBusy", hud_js)
        self.assertIn("/api/chat/delete", hud_js)
        self.assertIn("/api/chat/rename", hud_js)
        self.assertIn('confirm("Delete this chat?")', hud_js)

    def test_open_chat_switches_active_chat_restores_history_and_updates_title(self):
        self.request("POST", "/api/chat", {"message": "Alpha topic"})
        chat1_id = self.server.state.chat_id

        status, snap2 = self.request("POST", "/api/chat/new", {})
        self.assertEqual(status, 200)
        chat2_id = snap2["chat_id"]
        self.request("POST", "/api/chat", {"message": "Beta topic"})

        status, listed = self.request("GET", "/api/chats")
        self.assertEqual(status, 200)
        self.assertEqual(listed["active"], chat2_id)
        self.assertEqual({c["id"] for c in listed["chats"]}, {chat1_id, chat2_id})

        status, opened = self.request("POST", "/api/chat/open", {"id": chat1_id})
        self.assertEqual(status, 200)
        self.assertEqual(opened["chat_id"], chat1_id)
        self.assertEqual(opened["chat_title"], "Alpha topic")
        self.assertEqual([m["content"] for m in opened["history"]], ["Alpha topic", "Echo: Alpha topic"])
        self.assertEqual(self.server.state.chat_id, chat1_id)

    def test_open_chat_rejected_when_busy_and_succeeds_after_release(self):
        self.request("POST", "/api/chat", {"message": "Chat one"})
        chat1_id = self.server.state.chat_id
        self.request("POST", "/api/chat/new", {})
        self.request("POST", "/api/chat", {"message": "Chat two"})

        self.assertTrue(self.server.state.busy.acquire(blocking=False))
        try:
            status, st = self.request("GET", "/api/state")
            self.assertEqual(status, 200)
            self.assertTrue(st["busy"])

            status, err = self.request("POST", "/api/chat/open", {"id": chat1_id})
            self.assertEqual(status, 409)
            self.assertEqual(err.get("error"), "KAI is busy")
        finally:
            self.server.state.busy.release()

        status, st = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertFalse(st["busy"])

        status, opened = self.request("POST", "/api/chat/open", {"id": chat1_id})
        self.assertEqual(status, 200)
        self.assertEqual(opened["chat_id"], chat1_id)

    def test_hud_uses_same_new_chat_endpoint_and_never_calls_clear(self):
        hud_html = (web_server.STATIC_DIR / "hud.html").read_text(encoding="utf-8")
        hud_js = (web_server.STATIC_DIR / "hud.js").read_text(encoding="utf-8")
        app_js = (web_server.STATIC_DIR / "app.js").read_text(encoding="utf-8")

        self.assertIn('id="newChatBtn"', hud_html)
        self.assertIn('fetch("/api/chat/new"', hud_js)
        self.assertIn('api("/api/chat/new"', app_js)
        self.assertNotIn("/api/clear", hud_js)
        self.assertIn("e.ctrlKey && e.shiftKey", hud_js)

    def test_new_chat_resets_context_to_system_prompt_only(self):
        status, _ = self.request("POST", "/api/chat", {"message": "Remember secret alpha"})
        self.assertEqual(status, 200)
        old_id = self.server.state.chat_id
        self.assertTrue(any(m.content == "Remember secret alpha" for m in self.assistant.get_history()))

        status, snap = self.request("POST", "/api/chat/new", {})
        self.assertEqual(status, 200)
        self.assertNotEqual(snap["chat_id"], old_id)
        self.assertEqual(snap["history"], [])
        self.assertFalse(snap["busy"])

        msgs = self.assistant.get_history()
        self.assertEqual([m.role for m in msgs], ["system"])
        self.assertEqual(msgs[0].content, "You are KAI.")
        # Old chat remains saved on disk
        self.assertTrue(self.store.exists(old_id))

    def test_repeated_new_chat_on_empty_chat_does_not_accumulate_files(self):
        self.request("POST", "/api/chat", {"message": "first chat"})
        self.request("POST", "/api/chat/new", {})
        self.request("POST", "/api/chat/new", {})
        self.request("POST", "/api/chat/new", {})
        jsonl_files = list(self.store.folder.glob("*.jsonl"))
        # Only the first chat (non-empty) has a saved file; empty active chat has none until first message
        self.assertEqual(len(jsonl_files), 1)

    def test_busy_rejects_new_chat_with_409_and_reports_busy_in_state(self):
        self.assertTrue(self.server.state.busy.acquire(blocking=False))
        try:
            status, st = self.request("GET", "/api/state")
            self.assertEqual(status, 200)
            self.assertTrue(st["busy"])

            status, err = self.request("POST", "/api/chat/new", {})
            self.assertEqual(status, 409)
            self.assertEqual(err.get("error"), "KAI is busy")
        finally:
            self.server.state.busy.release()

        status, st = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertFalse(st["busy"])

        status, snap = self.request("POST", "/api/chat/new", {})
        self.assertEqual(status, 200)
        self.assertEqual(snap["history"], [])
        self.assertEqual(snap["chat_title"], "New chat")

    def test_snapshot_chat_title_updates_after_first_message_and_resets_on_new_chat(self):
        _, st = self.request("GET", "/api/state")
        self.assertEqual(st["chat_title"], "New chat")

        self.request("POST", "/api/chat", {"message": "Explain quantum entanglement briefly"})
        _, st = self.request("GET", "/api/state")
        self.assertEqual(st["chat_title"], "Explain quantum entanglement briefly")

        _, snap = self.request("POST", "/api/chat/new", {})
        self.assertEqual(snap["chat_title"], "New chat")

    def test_hud_step3_ui_elements_and_tooltip(self):
        hud_html = (web_server.STATIC_DIR / "hud.html").read_text(encoding="utf-8")
        hud_js = (web_server.STATIC_DIR / "hud.js").read_text(encoding="utf-8")

        self.assertIn('id="hudChatTitle"', hud_html)
        self.assertIn('title="Clear screen only (keeps chat context)"', hud_html)
        self.assertIn('"New chat started."', hud_js)
        self.assertIn('setState("IDLE")', hud_js)

    def test_hud_open_chat_stops_mic_and_read_aloud_without_sendVoiceAction(self):
        hud_js = (web_server.STATIC_DIR / "hud.js").read_text(encoding="utf-8")
        self.assertNotIn("sendVoiceAction", hud_js)
        start = hud_js.index("async function openHudChat(chatId)")
        end = hud_js.index("if ($(\"chatsBtn\"))", start)
        open_fn = hud_js[start:end]
        self.assertIn("resetHudMic(true)", open_fn)
        self.assertIn("speakReset()", open_fn)
        self.assertLess(open_fn.index("resetHudMic(true)"), open_fn.index('fetch("/api/chat/open"'))
        self.assertLess(open_fn.index("speakReset()"), open_fn.index('fetch("/api/chat/open"'))

    def test_kai_state_ask_user_type_hints_resolve(self):
        import typing
        hints = typing.get_type_hints(web_server.KaiState.ask_user)
        self.assertIn("is_alive", hints)



if __name__ == "__main__":
    unittest.main()
