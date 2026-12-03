"""
Safe desktop tools: open_url and open_app (Windows).
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import re
import sys
import time
import webbrowser
from typing import Any, Dict, List, Tuple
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


def _grant_foreground_permission() -> None:
    """Allow the next launched process to take foreground focus."""
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        VK_MENU = 0x12
        KEYEVENTF_KEYUP = 0x0002
        user32.keybd_event(VK_MENU, 0, 0, 0)
        user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        user32.AllowSetForegroundWindow(0xFFFFFFFF)
    except Exception:
        pass


def _bring_hwnd_to_front(hwnd: int) -> None:
    """Restore and bring a window handle to the top of the z-order."""
    try:
        user32 = ctypes.windll.user32
        SW_RESTORE = 9
        user32.ShowWindow(hwnd, SW_RESTORE)
        VK_MENU = 0x12
        KEYEVENTF_KEYUP = 0x0002
        user32.keybd_event(VK_MENU, 0, 0, 0)
        user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _find_hwnds_for_executable(exe_name: str) -> List[int]:
    """Find visible top-level window handles matching the given executable name."""
    if sys.platform != "win32":
        return []

    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
    except Exception:
        return []

    exe_lower = exe_name.lower()
    targets = {exe_lower}
    if exe_lower == "calc.exe":
        targets.update({"calculatorapp.exe", "calculator.exe"})
    elif exe_lower == "mspaint.exe":
        targets.update({"paint.exe"})

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    found: List[int] = []

    def enum_cb(hwnd: int, extra: Any) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return True

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if h_proc:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)):
                full_path = buf.value.lower()
                for target in targets:
                    if full_path.endswith("\\" + target) or full_path.endswith("/" + target) or full_path == target:
                        found.append(hwnd)
                        break
            kernel32.CloseHandle(h_proc)
        return True

    try:
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows(WNDENUMPROC(enum_cb), 0)
    except Exception:
        pass

    return found


def _bring_app_to_front(target_executable: str, max_retries: int = 3, delay: float = 0.05) -> bool:
    """Locate and bring the application window to the foreground."""
    if sys.platform != "win32":
        return False
    # If os.startfile is mocked (e.g. in unit tests), don't poll/sleep
    if hasattr(os.startfile, "assert_called_with") or hasattr(os.startfile, "mock"):
        return True
    try:
        for _ in range(max_retries):
            hwnds = _find_hwnds_for_executable(target_executable)
            if hwnds:
                for hwnd in hwnds:
                    _bring_hwnd_to_front(hwnd)
                return True
            time.sleep(delay)
    except Exception:
        pass
    return False


def open_app(app_name: str) -> str:
    """Launch a Windows application by name or common alias."""
    valid, err = validate_open_app_args({"app_name": app_name})
    if not valid:
        return err

    cleaned = (app_name or "").strip()
    normalized_key = cleaned.lower()
    target_executable = WINDOWS_APP_ALIASES[normalized_key]

    try:
        _grant_foreground_permission()
        os.startfile(target_executable)
        _bring_app_to_front(target_executable)
        return f"Opened {cleaned}"
    except FileNotFoundError:
        return f"Error: Application '{cleaned}' not found."
    except Exception as exc:
        return f"Error: Failed to open '{cleaned}': {exc}"


open_app.validate = validate_open_app_args
