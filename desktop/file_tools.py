"""
Stage 2 Desktop File Tools: create_file, move_file, list_folder, and delete_file.
Restricts file operations strictly to the allowed workspace directory.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from desktop.registry import DesktopRegistry, RiskLevel, register_tool, registry as default_registry
from kai.paths import WORKSPACE_DIR

WORKSPACE_ROOT = WORKSPACE_DIR.resolve()


def set_allowed_folder(folder: Union[str, Path]) -> None:
    """Set the allowed root folder for desktop file operations."""
    global WORKSPACE_ROOT
    WORKSPACE_ROOT = Path(folder).resolve()


def get_allowed_folder() -> Path:
    """Get the current allowed root folder."""
    return WORKSPACE_ROOT


def resolve_safe_path(file_path: str, base_dir: Optional[Path] = None) -> Path:
    """
    Resolve and validate that a file path is strictly within the allowed folder.
    Raises ValueError on empty path or if path attempts to escape the root.
    """
    if not file_path or not str(file_path).strip():
        raise ValueError("Path is required")
    root = (base_dir or WORKSPACE_ROOT).resolve()
    raw = Path(file_path)
    candidate = raw.resolve() if raw.is_absolute() else (root / file_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError("Path is outside the allowed folder") from exc
    return candidate


def _get_relative_path(path: Path) -> str:
    """Helper to get a clean path relative to WORKSPACE_ROOT when possible."""
    try:
        rel = path.relative_to(WORKSPACE_ROOT)
        return str(rel) if str(rel) != "." else "."
    except ValueError:
        return str(path)


# --- Windows Recycle Bin Interop ---

FO_DELETE = 3
FOF_ALLOWUNDO = 0x0040
FOF_NOCONFIRMATION = 0x0010
FOF_SILENT = 0x0004
FOF_NOERRORUI = 0x0400


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", wintypes.WORD),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", wintypes.LPVOID),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


def _default_recycle_bin_func(path: Path) -> None:
    """Move file to the Windows Recycle Bin using SHFileOperationW."""
    if sys.platform != "win32":
        raise OSError("Recycle Bin is only available on Windows")
    abs_str = str(path.resolve()) + "\0\0"
    fileop = _SHFILEOPSTRUCTW()
    fileop.hwnd = None
    fileop.wFunc = FO_DELETE
    fileop.pFrom = abs_str
    fileop.pTo = None
    fileop.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI

    ret = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(fileop))
    if ret != 0:
        raise OSError(f"Failed to move to Recycle Bin (error code {ret})")
    if fileop.fAnyOperationsAborted:
        raise OSError("Move to Recycle Bin was aborted")


# Hookable function for Recycle Bin deletion (can be mocked in tests)
_send_to_recycle_bin: Callable[[Path], None] = _default_recycle_bin_func


# --- Desktop File Tools ---

def create_file(file_path: str, content: str = "") -> str:
    """
    Create a new file with content in the allowed folder.
    Refuses if the file already exists.
    """
    if not isinstance(file_path, str) or not file_path.strip():
        return "Error: File path cannot be empty."
    cleaned = file_path.strip()
    try:
        path = resolve_safe_path(cleaned)
    except ValueError as exc:
        return f"Error: {exc}"

    if path.exists():
        rel = _get_relative_path(path)
        return f"Error: File '{rel}' already exists."

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content or "", encoding="utf-8")
        rel = _get_relative_path(path)
        return f"Created file: {rel}"
    except Exception as exc:
        return f"Error: Failed to create file '{file_path}': {exc}"


def move_file(source_path: str, destination_path: str, overwrite: bool = False) -> str:
    """
    Move or rename a file within the allowed folder.
    """
    if isinstance(overwrite, str):
        overwrite = overwrite.strip().lower() in ("1", "true", "yes", "on")
    try:
        src = resolve_safe_path(source_path)
        dst = resolve_safe_path(destination_path)
    except ValueError as exc:
        return f"Error: {exc}"

    if not src.exists():
        return f"Error: Source '{source_path}' does not exist."

    target = dst / src.name if dst.is_dir() else dst

    if target.resolve() == src.resolve():
        return f"Moved '{_get_relative_path(src)}' to '{_get_relative_path(target)}'"

    if target.exists() and not overwrite:
        return f"Error: Destination '{_get_relative_path(target)}' already exists."

    backup_dir: Optional[Path] = None
    backup_path: Optional[Path] = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and overwrite:
            backup_dir = Path(tempfile.mkdtemp(prefix=".kai_move_backup_", dir=target.parent))
            backup_path = backup_dir / target.name
            target.replace(backup_path)
        shutil.move(str(src), str(target))
        return f"Moved '{_get_relative_path(src)}' to '{_get_relative_path(target)}'"
    except Exception as exc:
        if backup_path is not None and backup_path.exists() and not target.exists():
            backup_path.replace(target)
        return f"Error: Failed to move '{source_path}' to '{destination_path}': {exc}"
    finally:
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)


def list_folder(folder_path: str = ".") -> str:
    """
    List contents of a directory in the allowed folder.
    """
    try:
        path = resolve_safe_path(folder_path or ".")
    except ValueError as exc:
        return f"Error: {exc}"

    if not path.exists():
        return f"Error: Directory '{folder_path}' does not exist."

    if not path.is_dir():
        return f"Error: Path '{folder_path}' is not a directory."

    try:
        entries = sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        rel = _get_relative_path(path)
        if not entries:
            return f"Directory '{rel}' is empty."

        lines = [f"Contents of '{rel}':"]
        for entry in entries:
            if entry.is_dir():
                lines.append(f"  [DIR]  {entry.name}")
            else:
                try:
                    size = entry.stat().st_size
                    lines.append(f"  [FILE] {entry.name} ({size} bytes)")
                except OSError:
                    lines.append(f"  [FILE] {entry.name}")
        return "\n".join(lines)
    except Exception as exc:
        return f"Error: Failed to list directory '{folder_path}': {exc}"


def delete_file(file_path: str) -> str:
    """
    Move a file to the Windows Recycle Bin instead of deleting permanently.
    Refuses directories.
    """
    if not isinstance(file_path, str) or not file_path.strip():
        return "Error: File path cannot be empty."
    cleaned = file_path.strip()
    try:
        path = resolve_safe_path(cleaned)
    except ValueError as exc:
        return f"Error: {exc}"

    if path == WORKSPACE_ROOT:
        return "Error: Cannot delete the allowed root directory."

    if not path.exists():
        return f"Error: File '{file_path}' does not exist."

    if path.is_dir():
        return f"Error: '{file_path}' is a directory. delete_file operates on files only."

    if not path.is_file():
        return f"Error: '{file_path}' is not a regular file."

    try:
        _send_to_recycle_bin(path)
        rel = _get_relative_path(path)
        return f"Moved to Recycle Bin: {rel}"
    except Exception as exc:
        return f"Error: Failed to move '{file_path}' to Recycle Bin: {exc}"


ALLOWED_OPEN_FILE_EXTENSIONS = {".txt", ".md", ".png", ".pdf", ".csv", ".json"}


def validate_open_file_args(args: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate open_file arguments before user confirmation."""
    file_path = args.get("file_path")
    if not file_path or not isinstance(file_path, str) or not file_path.strip():
        return False, "Error: File path is required."

    if not isinstance(file_path, str) or not file_path.strip():
        return "Error: File path cannot be empty."
    cleaned = file_path.strip()
    try:
        path = resolve_safe_path(cleaned)
    except ValueError as exc:
        return False, f"Error: {exc}"

    ext = path.suffix.lower()
    if ext not in ALLOWED_OPEN_FILE_EXTENSIONS:
        allowed = ", ".join(f"'{e}'" for e in sorted(ALLOWED_OPEN_FILE_EXTENSIONS))
        return (
            False,
            f"Error: File extension '{ext}' is not permitted. "
            f"Allowed extensions are: {allowed}",
        )

    return True, ""


def open_file(file_path: str) -> str:
    """
    Open an allowlisted workspace file (.txt, .md, .png, .pdf, .csv, .json)
    using the default system application via os.startfile.
    """
    valid, err = validate_open_file_args({"file_path": file_path})
    if not valid:
        return err

    if not isinstance(file_path, str) or not file_path.strip():
        return "Error: File path cannot be empty."
    cleaned = file_path.strip()
    try:
        path = resolve_safe_path(cleaned)
    except ValueError as exc:
        return f"Error: {exc}"

    if not path.exists():
        rel = _get_relative_path(path)
        return f"Error: File '{rel}' does not exist."

    if not path.is_file():
        rel = _get_relative_path(path)
        return f"Error: '{rel}' is not a regular file."

    try:
        os.startfile(str(path))
        rel = _get_relative_path(path)
        return f"Opened file: {rel}"
    except Exception as exc:
        return f"Error: Failed to open file '{file_path}': {exc}"


open_file.validate = validate_open_file_args


# --- Registration Helper ---

def register_file_tools(reg: Optional[DesktopRegistry] = None) -> None:
    """Register Stage 2 file tools into the specified or default registry."""
    active_reg = reg or default_registry

    active_reg.register(
        create_file,
        name="create_file",
        risk_level=RiskLevel.CONFIRM,
        description="Create a new file with content in the allowed workspace. Refuses if the file already exists.",
        parameters={
            "file_path": {
                "type": "string",
                "description": "Relative path of the file to create",
                "required": True,
            },
            "content": {
                "type": "string",
                "description": "Text content to write to the file",
                "required": False,
            },
        },
    )

    active_reg.register(
        move_file,
        name="move_file",
        risk_level=RiskLevel.CONFIRM,
        description="Move or rename a file within the allowed workspace.",
        parameters={
            "source_path": {
                "type": "string",
                "description": "Path to the existing file to move",
                "required": True,
            },
            "destination_path": {
                "type": "string",
                "description": "Destination path or directory",
                "required": True,
            },
            "overwrite": {
                "type": "boolean",
                "description": "Whether to overwrite destination if it exists",
                "required": False,
            },
        },
    )

    active_reg.register(
        list_folder,
        name="list_folder",
        risk_level=RiskLevel.SAFE,
        description="List contents of a directory in the allowed workspace.",
        parameters={
            "folder_path": {
                "type": "string",
                "description": "Directory path to list (defaults to '.')",
                "required": False,
            }
        },
    )

    active_reg.register(
        delete_file,
        name="delete_file",
        risk_level=RiskLevel.CONFIRM,
        description="Move a file to the Windows Recycle Bin. Refuses directories.",
        parameters={
            "file_path": {
                "type": "string",
                "description": "Path of the file to move to Recycle Bin",
                "required": True,
            }
        },
    )

    active_reg.register(
        open_file,
        name="open_file",
        risk_level=RiskLevel.CONFIRM,
        description="Open an allowlisted workspace file (.txt, .md, .png, .pdf, .csv, .json) in its default application.",
        parameters={
            "file_path": {
                "type": "string",
                "description": "Relative path of the workspace file to open",
                "required": True,
            }
        },
    )


# Automatically register in default registry on import
register_file_tools(default_registry)
