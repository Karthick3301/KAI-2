"""
Safe desktop tools: open_url and open_app (Windows).
"""

from __future__ import annotations

import os
import re
import webbrowser
from typing import Any, Dict, Tuple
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
    "brave": "brave.exe",
    "brave browser": "brave.exe",
    "firefox": "firefox.exe",
    "mozilla firefox": "firefox.exe",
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


def validate_open_app_args(args: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate open_app arguments before execution."""
    app_name = args.get("app_name")
    if not app_name or not isinstance(app_name, str) or not app_name.strip():
        return False, "Error: Application name is required."

    cleaned = app_name.strip()
    if _FORBIDDEN_APP_CHARS_PATTERN.search(cleaned):
        return False, f"Error: Prohibited characters detected in application name '{cleaned}'."

    normalized_key = cleaned.lower()
    if normalized_key in _PROHIBITED_TERMINAL_APPS:
        return False, f"Error: Terminal applications ('{cleaned}') cannot be launched via open_app."

    if normalized_key not in WINDOWS_APP_ALIASES:
        allowed = ", ".join(f"'{k}'" for k in sorted(WINDOWS_APP_ALIASES.keys()))
        return (
            False,
            f"Error: Application '{cleaned}' is not in the allowed list. "
            f"Allowed applications are: {allowed}",
        )

    return True, ""


def open_app(app_name: str) -> str:
    """Launch a Windows application by name or common alias."""
    valid, err = validate_open_app_args({"app_name": app_name})
    if not valid:
        return err

    cleaned = (app_name or "").strip()
    normalized_key = cleaned.lower()
    target_executable = WINDOWS_APP_ALIASES[normalized_key]

    try:
        os.startfile(target_executable)
        return f"Opened {cleaned}"
    except FileNotFoundError:
        return f"Error: Application '{cleaned}' not found."
    except Exception as exc:
        return f"Error: Failed to open '{cleaned}': {exc}"


open_app.validate = validate_open_app_args
