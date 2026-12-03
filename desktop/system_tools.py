"""
Stage 3 Desktop System Tools: take_screenshot, run_command, get_clipboard, set_clipboard.
Restricts screenshots strictly to the allowed workspace directory.
Restricts run_command to an exact-match allowlist of harmless commands, runs with shell=False, 10s timeout, and truncates long output.
Pre-validation hooks ensure validation runs before any user prompt.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from desktop.file_tools import (
    get_allowed_folder,
    list_folder,
    resolve_safe_path,
    _get_relative_path,
)
from desktop.registry import (
    DesktopRegistry,
    RiskLevel,
    register_tool,
    registry as default_registry,
)

MAX_COMMAND_OUTPUT = 2000
COMMAND_TIMEOUT_SECONDS = 10

# Exact allowed command strings -> argument list for subprocess.run
# dir is mapped to None because it is handled natively in Python via list_folder
COMMAND_ALLOWLIST: Dict[str, Optional[List[str]]] = {
    "ipconfig": ["ipconfig"],
    "ipconfig /all": ["ipconfig", "/all"],
    "python --version": ["python", "--version"],
    "python -v": ["python", "-V"],
    "dir": None,
    "whoami": ["whoami"],
    "hostname": ["hostname"],
}


# --- Screenshot Implementation & Hook ---

def _default_capture_screenshot(target_path: Path) -> None:
    """Capture screen and save as PNG using standard library ctypes (Windows GDI+) or Pillow if available."""
    # Check if Pillow is available
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab()
        target_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(str(target_path), format="PNG")
        return
    except ImportError:
        pass

    # Windows GDI+ capture via standard library ctypes
    if sys.platform != "win32":
        raise OSError("Screen capture without Pillow is only supported on Windows")

    gdiplus = ctypes.windll.gdiplus
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32

    class GdiplusStartupInput(ctypes.Structure):
        _fields_ = [
            ("GdiplusVersion", wintypes.UINT),
            ("DebugEventCallback", ctypes.c_void_p),
            ("SuppressBackgroundThread", wintypes.BOOL),
            ("SuppressExternalCodecs", wintypes.BOOL),
        ]

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_byte * 8),
        ]

    # PNG encoder CLSID: {557cf406-1a04-11d3-9a73-0000f81ef32e}
    png_clsid = GUID(
        0x557CF406,
        0x1A04,
        0x11D3,
        (ctypes.c_byte * 8)(0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E),
    )

    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.BitBlt.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
    ]
    gdi32.BitBlt.restype = wintypes.BOOL
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL

    gdiplus.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(GdiplusStartupInput), ctypes.c_void_p]
    gdiplus.GdiplusStartup.restype = ctypes.c_int
    gdiplus.GdiplusShutdown.argtypes = [ctypes.c_size_t]
    gdiplus.GdiplusShutdown.restype = None
    gdiplus.GdipCreateBitmapFromHBITMAP.argtypes = [wintypes.HBITMAP, wintypes.HPALETTE, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipCreateBitmapFromHBITMAP.restype = ctypes.c_int
    gdiplus.GdipSaveImageToFile.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(GUID), ctypes.c_void_p]
    gdiplus.GdipSaveImageToFile.restype = ctypes.c_int
    gdiplus.GdipDisposeImage.argtypes = [ctypes.c_void_p]
    gdiplus.GdipDisposeImage.restype = ctypes.c_int

    token = ctypes.c_size_t()
    startup_in = GdiplusStartupInput(1, None, False, False)
    status = gdiplus.GdiplusStartup(ctypes.byref(token), ctypes.byref(startup_in), None)
    if status != 0:
        raise OSError(f"GdiplusStartup failed with status {status}")

    hdc_screen = None
    hdc_mem = None
    hbm = None
    old_obj = None
    p_bitmap = ctypes.c_void_p()
    try:
        w = user32.GetSystemMetrics(0)  # SM_CXSCREEN
        h = user32.GetSystemMetrics(1)  # SM_CYSCREEN
        hdc_screen = user32.GetDC(None)
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        hbm = gdi32.CreateCompatibleBitmap(hdc_screen, w, h)
        old_obj = gdi32.SelectObject(hdc_mem, hbm)
        gdi32.BitBlt(hdc_mem, 0, 0, w, h, hdc_screen, 0, 0, 0x00CC0020)

        gdiplus.GdipCreateBitmapFromHBITMAP(hbm, None, ctypes.byref(p_bitmap))

        target_path.parent.mkdir(parents=True, exist_ok=True)
        save_status = gdiplus.GdipSaveImageToFile(
            p_bitmap, str(target_path), ctypes.byref(png_clsid), None
        )
        if save_status != 0:
            raise OSError(f"GdipSaveImageToFile failed with status {save_status}")
    finally:
        if p_bitmap.value:
            gdiplus.GdipDisposeImage(p_bitmap)
        if hdc_mem and old_obj:
            gdi32.SelectObject(hdc_mem, old_obj)
        if hbm:
            gdi32.DeleteObject(hbm)
        if hdc_mem:
            gdi32.DeleteDC(hdc_mem)
        if hdc_screen:
            user32.ReleaseDC(None, hdc_screen)
        gdiplus.GdiplusShutdown(token)


# Hookable function for screen capture (mocked in tests)
_capture_screenshot: Callable[[Path], None] = _default_capture_screenshot


# --- Command Execution Hook ---

_run_process: Callable[..., subprocess.CompletedProcess] = subprocess.run


# --- Clipboard Implementation & Hooks ---

def _default_get_clipboard() -> str:
    """Read text from clipboard using standard library tkinter."""
    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        try:
            return root.clipboard_get()
        except tk.TclError:
            return ""
        finally:
            root.destroy()
    except Exception as exc:
        raise OSError(f"Clipboard access error: {exc}")


def _default_set_clipboard(text: str) -> None:
    """Write text to clipboard using standard library tkinter."""
    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        try:
            root.clipboard_clear()
            root.clipboard_append(text)
            root.update()
        finally:
            root.destroy()
    except Exception as exc:
        raise OSError(f"Clipboard write error: {exc}")


_get_clipboard_func: Callable[[], str] = _default_get_clipboard
_set_clipboard_func: Callable[[str], None] = _default_set_clipboard


# --- Validation Helpers (Run before user confirmation prompt) ---

def validate_screenshot_args(args: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate screenshot arguments before asking user confirmation."""
    file_path = args.get("file_path")
    if file_path is None or not str(file_path).strip():
        return True, ""

    clean_path = str(file_path).strip()
    if not clean_path.lower().endswith(".png"):
        return False, "Error: Screenshot filename must have a .png extension."

    try:
        resolve_safe_path(clean_path)
    except ValueError as exc:
        return False, f"Error: {exc}"

    return True, ""


def validate_command_args(args: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate command arguments before asking user confirmation (exact allowlist match)."""
    command = args.get("command")
    if not command or not isinstance(command, str) or not command.strip():
        return False, "Error: Command is required."

    cleaned = command.strip()
    cleaned_lower = cleaned.lower()

    # Exact match on full command string only (no prefix matching, no extra args)
    matched = any(k.lower() == cleaned_lower for k in COMMAND_ALLOWLIST)
    if not matched:
        allowed_str = ", ".join(f"'{k}'" for k in sorted(COMMAND_ALLOWLIST.keys()))
        return (
            False,
            f"Error: Command '{cleaned}' is not in the allowlist. "
            f"Allowed commands are: {allowed_str}",
        )

    return True, ""


def validate_get_clipboard_args(args: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate get_clipboard arguments."""
    return True, ""


def validate_set_clipboard_args(args: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate set_clipboard arguments before asking user confirmation."""
    text = args.get("text")
    if text is None or not isinstance(text, str):
        return False, "Error: Text parameter (string) is required for set_clipboard."
    return True, ""


# --- Tool Implementations ---

def take_screenshot(file_path: Optional[str] = None) -> str:
    """
    Capture a screenshot of the display and save it as a PNG file inside the allowed workspace.
    """
    valid, err = validate_screenshot_args({"file_path": file_path})
    if not valid:
        return err

    if file_path and str(file_path).strip():
        target_path = resolve_safe_path(str(file_path).strip())
    else:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target_path = get_allowed_folder() / f"screenshot_{timestamp}.png"

    try:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        _capture_screenshot(target_path)
        rel = _get_relative_path(target_path)
        return f"Screenshot saved: {rel}"
    except Exception as exc:
        return f"Error: Failed to take screenshot: {exc}"


def run_command(command: str) -> str:
    """
    Execute an allowlisted system command with shell=False and a 10-second timeout.
    Truncates output longer than 2,000 characters.
    """
    valid, err = validate_command_args({"command": command})
    if not valid:
        return err

    cleaned = command.strip()
    cleaned_lower = cleaned.lower()

    # Re-use list_folder logic for dir without shell=True or cmd /c
    if cleaned_lower == "dir":
        try:
            return list_folder(".")
        except Exception as exc:
            return f"Error: Failed to execute dir: {exc}"

    matched_args = None
    for key, argv in COMMAND_ALLOWLIST.items():
        if key.lower() == cleaned_lower:
            matched_args = argv
            break

    if not matched_args:
        return f"Error: Command '{cleaned}' is not executable."

    try:
        proc = _run_process(
            matched_args,
            shell=False,
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )
        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()

        combined = stdout
        if stderr:
            combined = f"{stdout}\n{stderr}".strip() if stdout else stderr

        if not combined:
            combined = f"Command '{cleaned}' completed with exit code {proc.returncode} (no output)."
        elif proc.returncode != 0:
            combined = f"Command '{cleaned}' failed with exit code {proc.returncode}:\n{combined}"

        if len(combined) > MAX_COMMAND_OUTPUT:
            truncated_len = len(combined)
            combined = (
                combined[:MAX_COMMAND_OUTPUT]
                + f"\n... [Output truncated: showing first {MAX_COMMAND_OUTPUT} of {truncated_len} characters]"
            )

        return combined
    except subprocess.TimeoutExpired:
        return f"Error: Command '{cleaned}' timed out after {COMMAND_TIMEOUT_SECONDS} seconds."
    except Exception as exc:
        return f"Error: Failed to execute command '{cleaned}': {exc}"


def get_clipboard() -> str:
    """Read the current text content from the system clipboard."""
    try:
        val = _get_clipboard_func()
        if not val:
            return "(Clipboard is empty)"
        return val
    except Exception as exc:
        return f"Error: Failed to read clipboard: {exc}"


def set_clipboard(text: str) -> str:
    """Set the system clipboard text content."""
    valid, err = validate_set_clipboard_args({"text": text})
    if not valid:
        return err

    try:
        _set_clipboard_func(text)
        return "Clipboard updated."
    except Exception as exc:
        return f"Error: Failed to set clipboard: {exc}"


# Attach pre-validation methods to functions
take_screenshot.validate = validate_screenshot_args
run_command.validate = validate_command_args
get_clipboard.validate = validate_get_clipboard_args
set_clipboard.validate = validate_set_clipboard_args


# --- Registration Helper ---

def register_system_tools(reg: Optional[DesktopRegistry] = None) -> None:
    """Register Stage 3 system tools into the specified or default registry."""
    active_reg = reg or default_registry

    active_reg.register(
        take_screenshot,
        name="take_screenshot",
        risk_level=RiskLevel.CONFIRM,
        description="Capture a screenshot and save it inside the allowed workspace as a PNG.",
        parameters={
            "file_path": {
                "type": "string",
                "description": "Relative filename/path ending in .png to save the screenshot",
                "required": False,
            }
        },
    )

    active_reg.register(
        run_command,
        name="run_command",
        risk_level=RiskLevel.CONFIRM,
        description="Execute a harmless allowlisted command (ipconfig, python --version, dir) with a 10s timeout.",
        parameters={
            "command": {
                "type": "string",
                "description": "The exact allowlisted command string to execute",
                "required": True,
            }
        },
    )

    active_reg.register(
        get_clipboard,
        name="get_clipboard",
        risk_level=RiskLevel.CONFIRM,
        description="Read the current text content from the system clipboard.",
        parameters={},
    )

    active_reg.register(
        set_clipboard,
        name="set_clipboard",
        risk_level=RiskLevel.CONFIRM,
        description="Set the text content of the system clipboard.",
        parameters={
            "text": {
                "type": "string",
                "description": "The text to copy into the clipboard",
                "required": True,
            }
        },
    )


# Automatically register in default registry on import
register_system_tools(default_registry)
