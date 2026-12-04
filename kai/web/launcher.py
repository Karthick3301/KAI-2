"""
Launcher module for KAI: handles port checking, background server startup,
server-readiness polling, and UI launch modes (native desktop window or browser).
"""

from __future__ import annotations

import argparse
import json
import socket
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional

# Native desktop window specifications
WINDOW_TITLE = "KAI"
WINDOW_WIDTH = 1100
WINDOW_HEIGHT = 750
MIN_WINDOW_WIDTH = 800
MIN_WINDOW_HEIGHT = 600

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000


def get_launch_mode(args: Any) -> str:
    """Determine the launch mode ('window', 'web', or 'cli').

    Default when no mode flag is specified is 'web'.
    """
    if getattr(args, "window", False):
        return "window"
    if getattr(args, "cli", False):
        return "cli"
    return "web"


def get_launch_url(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, ui: str = "classic") -> str:
    """Construct the target URL for the given host, port, and UI mode."""
    path = "/hud" if (ui or "").strip().lower() == "hud" else ""
    return f"http://{host}:{port}{path}"


def is_port_in_use(port: int, host: str = DEFAULT_HOST) -> bool:
    """Check whether a TCP port is in use and accepting connections or already bound."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        if s.connect_ex((host, port)) == 0:
            return True
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((host, port))
            return False
    except OSError:
        return True


def is_kai_server(port: int, host: str = DEFAULT_HOST, timeout: float = 1.0) -> bool:
    """Check whether the process listening on host:port is an active KAI server."""
    url = f"http://{host}:{port}/api/state"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "KAI-Launcher"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                server_hdr = resp.headers.get("Server", "")
                if "KAIWeb" in server_hdr:
                    return True
                content = resp.read()
                try:
                    data = json.loads(content.decode("utf-8"))
                    if isinstance(data, dict) and "chat_id" in data and "provider" in data:
                        return True
                except Exception:
                    pass
    except Exception:
        pass
    return False


def get_target_port(
    default_port: int = DEFAULT_PORT,
    host: str = DEFAULT_HOST,
    max_scan: int = 100,
    on_port_conflict: Optional[Callable[[int, int], None]] = None,
) -> tuple[int, bool]:
    """Determine the port to use.

    Returns:
        (port, is_already_kai):
        - If the port is in use by KAI, returns (port, True).
        - If the port is free, returns (port, False).
        - If the port is in use by something else, scans for the next free port,
          notifies via callback or stdout, and returns (free_port, False).
    """
    if not is_port_in_use(default_port, host=host):
        return default_port, False

    if is_kai_server(default_port, host=host):
        return default_port, True

    # Port is in use by another application; pick the next free port
    for port in range(default_port + 1, default_port + 1 + max_scan):
        if not is_port_in_use(port, host=host):
            if on_port_conflict:
                on_port_conflict(default_port, port)
            else:
                print(f"Port {default_port} is in use by another application. Using port {port} instead.")
            return port, False

    raise RuntimeError(f"Could not find an available port in range {default_port + 1} to {default_port + max_scan}.")


def wait_for_server(url: str, timeout: float = 10.0, poll_interval: float = 0.1) -> bool:
    """Poll URL until it responds with HTTP 200 or timeout expires."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "KAI-Launcher"})
            with urllib.request.urlopen(req, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(poll_interval)
    return False


def create_server(
    port: int = DEFAULT_PORT,
    host: str = DEFAULT_HOST,
    no_tools: bool = False,
    history_file: Optional[str] = None,
    clear_history: bool = False,
) -> ThreadingHTTPServer:
    """Instantiate KAI's ThreadingHTTPServer with its standard configuration."""
    from kai.core.assistant import Assistant
    from kai.core.chat_store import ChatStore
    from kai.core.config import get_config
    from kai.web.web_server import make_server

    config = get_config()
    if no_tools:
        config.app_config.tools_enabled = False
    config.app_config.plain_text = False
    if history_file:
        config.app_config.chat_history_file = history_file

    assistant = Assistant(config)
    if clear_history:
        assistant.clear_history()
    hfile = Path(assistant.app_config.chat_history_file)
    store = ChatStore(hfile.parent / "chats")
    return make_server(assistant, host=host, port=port, store=store, old_history_file=str(hfile))


def start_server_thread(server: ThreadingHTTPServer) -> threading.Thread:
    """Start the HTTP server in a background daemon thread."""
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


def open_browser(url: str) -> bool:
    """Open URL in the user's default web browser."""
    return webbrowser.open(url)


def launch_window(url: str) -> bool:
    """Open the URL in a native desktop window using pywebview.

    If pywebview is not installed, prints an informative message and
    falls back to open_browser.

    Returns:
        True if the native window was opened and blocked until closed,
        False if fell back to browser.
    """
    try:
        import webview
    except ImportError:
        print("pywebview is not installed. Install it with: pip install pywebview")
        print("Falling back to opening the default browser...")
        open_browser(url)
        return False

    webview.create_window(
        title=WINDOW_TITLE,
        url=url,
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        min_size=(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT),
    )
    webview.start()
    return True


def launch(
    mode: str = "web",
    port: int = DEFAULT_PORT,
    host: str = DEFAULT_HOST,
    no_tools: bool = False,
    history_file: Optional[str] = None,
    ui: str = "classic",
    clear_history: bool = False,
) -> None:
    """Launch KAI in the specified mode ('web' or 'window') and UI ('classic' or 'hud')."""
    target_port, already_running = get_target_port(default_port=port, host=host)
    base_url = f"http://{host}:{target_port}"
    url = get_launch_url(host=host, port=target_port, ui=ui)

    server: Optional[ThreadingHTTPServer] = None
    if not already_running:
        server = create_server(
            port=target_port,
            host=host,
            no_tools=no_tools,
            history_file=history_file,
            clear_history=clear_history,
        )
        start_server_thread(server)
        print(f"Starting KAI web server at {base_url}...")
        if not wait_for_server(f"{base_url}/api/state", timeout=10.0):
            print("Warning: Timed out waiting for server to respond. Attempting to open anyway...")
    else:
        print(f"Reusing existing KAI server at {base_url}...")

    from kai.web.web_server import shutdown_server

    if mode == "window":
        print(f"Opening KAI ({ui} UI) in native desktop window: {url}")
        window_launched = False
        window_failed = False
        try:
            window_launched = launch_window(url)
        except BaseException:
            window_failed = True
            raise
        finally:
            if (window_launched or window_failed) and server:
                shutdown_server(server)

        if not window_launched and server:
            # Fell back to browser; keep server alive until Ctrl+C
            print("KAI web server is running. Press Ctrl+C to stop.")
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                print("\nStopping server...")
            finally:
                shutdown_server(server)
    else:
        print(f"Opening KAI ({ui} UI) in web browser: {url}")
        open_browser(url)
        if server:
            print("KAI web server is running. Press Ctrl+C to stop.")
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                print("\nStopping server...")
            finally:
                shutdown_server(server)
