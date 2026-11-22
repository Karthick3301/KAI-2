"""
Safe desktop tools: open_url and open_app (Windows).
"""

from __future__ import annotations

import re
import subprocess
import webbrowser
from typing import Dict
from urllib.parse import urlsplit

WINDOWS_APP_ALIASES: Dict[str, str] = {
    "notepad": "notepad.exe",
    "calc": "calc.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
    "mspaint": "mspaint.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
}

_PROHIBITED_TERMINAL_APPS = {
    "cmd",
    "cmd.exe",
    "powershell",
    "powershell.exe",
    "pwsh",
    "pwsh.exe",
    "bash",
    "bash.exe",
    "wsl",
    "wsl.exe",
    "wt",
    "wt.exe",
    "command prompt",
}

_FORBIDDEN_APP_CHARS_PATTERN = re.compile(r"[\&\|\;\>\<\\\^\n\r\x00\%]")


def open_url(url: str) -> str:
    """Open a URL in the default web browser. Only http and https schemes are permitted."""
    cleaned = (url or "").strip()
    if not cleaned:
        return "Error: URL is required."

    try:
        parsed = urlsplit(cleaned)
    except Exception as exc:
        return f"Error: Malformed URL '{cleaned}': {exc}"

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https") or not parsed.netloc:
        return f"Error: Invalid or unsupported URL '{cleaned}'. Only http and https URLs are allowed."

    try:
        opened = webbrowser.open(cleaned, new=2)
        if opened is False:
            # Some platforms return False if no browser could be found
            return f"Error: Could not launch browser for URL: {cleaned}"
        return f"Opened URL: {cleaned}"
    except Exception as exc:
        return f"Error: Failed to open URL '{cleaned}': {exc}"


def open_app(app_name: str) -> str:
    """Launch a Windows application by name or common alias."""
    cleaned = (app_name or "").strip()
    if not cleaned:
        return "Error: Application name is required."

    # Prevent shell injection metacharacters
    if _FORBIDDEN_APP_CHARS_PATTERN.search(cleaned):
        return f"Error: Prohibited characters detected in application name '{cleaned}'."

    normalized_key = cleaned.lower()

    if normalized_key in _PROHIBITED_TERMINAL_APPS:
        return f"Error: Terminal applications ('{cleaned}') cannot be launched via open_app."

    target_executable = WINDOWS_APP_ALIASES.get(normalized_key, cleaned)
    if target_executable.lower() in _PROHIBITED_TERMINAL_APPS:
        return f"Error: Terminal applications ('{cleaned}') cannot be launched via open_app."

    try:
        # Launch without shell=True to avoid cmd.exe command injection vulnerabilities
        subprocess.Popen([target_executable], shell=False)
        return f"Opened {cleaned}"
    except FileNotFoundError:
        return f"Error: Application '{cleaned}' not found."
    except Exception as exc:
        return f"Error: Failed to open '{cleaned}': {exc}"
