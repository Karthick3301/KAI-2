"""Single source of truth for all project paths and non-destructive user data migration."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import List, Tuple

ROOT: Path = Path(__file__).resolve().parent.parent

DATA_DIR: Path = ROOT / "data"
CHATS_DIR: Path = DATA_DIR / "chats"
LOGS_DIR: Path = DATA_DIR / "logs"

CHAT_HISTORY_FILE: Path = DATA_DIR / "chat_history.jsonl"
MEMORY_FILE: Path = DATA_DIR / "memory.json"
PERSONA_FILE: Path = DATA_DIR / "persona.json"
DESKTOP_LOG_FILE: Path = LOGS_DIR / "desktop_actions.log"
VOICE_TIMING_LOG_FILE: Path = LOGS_DIR / "voice_timing.jsonl"
VOICE_SAMPLES_DIR: Path = DATA_DIR / "voice_samples"

UI_DIR: Path = ROOT / "ui"
WORKSPACE_DIR: Path = ROOT / "workspace"
MODELS_DIR: Path = ROOT / "models"
REMINDERS_FILE: Path = WORKSPACE_DIR / "data" / "reminders.json"


def resolve_from_root(value: str | Path, base: Path = ROOT) -> Path:
    """Resolve a path relative to project ROOT if it is not already absolute."""
    path = Path(value)
    if path.is_absolute():
        return path
    return base / path


def migrate_user_data(
    root: Path = ROOT,
    data_dir: Path = DATA_DIR,
    *,
    skip_history: bool = False,
    skip_memory: bool = False,
    skip_persona: bool = False,
    skip_chats: bool = False,
    skip_log: bool = False,
) -> List[Tuple[Path, Path]]:
    """Copy legacy root-level user data into data/ without deleting or overwriting anything."""
    copied: List[Tuple[Path, Path]] = []

    file_mappings: List[Tuple[bool, Path, Path]] = [
        (skip_history, root / "chat_history.jsonl", data_dir / "chat_history.jsonl"),
        (skip_memory, root / "memory.json", data_dir / "memory.json"),
        (skip_persona, root / "persona.json", data_dir / "persona.json"),
        (skip_log, root / "desktop_actions.log", data_dir / "logs" / "desktop_actions.log"),
    ]

    for skip, src, dst in file_mappings:
        if skip:
            continue
        if src.is_file() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            print(f"[KAI] Migrated {src} -> {dst}")
            copied.append((src, dst))

    if not skip_chats:
        old_chats = root / "chats"
        new_chats = data_dir / "chats"
        if old_chats.is_dir():
            chat_count = 0
            for item in sorted(old_chats.iterdir()):
                if item.is_file():
                    dst = new_chats / item.name
                    if not dst.exists():
                        new_chats.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(item, dst)
                        copied.append((item, dst))
                        chat_count += 1
            if chat_count:
                print(f"[KAI] Migrated {chat_count} chat file(s) from {old_chats} -> {new_chats}")

    return copied


def migrate_from_env(root: Path = ROOT, data_dir: Path = DATA_DIR) -> List[Tuple[Path, Path]]:
    """Run non-destructive migration while honoring .env / environment path overrides."""
    skip_history = bool(os.getenv("CHAT_HISTORY_FILE", "").strip())
    skip_memory = bool(os.getenv("MEMORY_FILE", "").strip())
    skip_persona = bool(os.getenv("PERSONA_FILE", "").strip())
    skip_chats = skip_history
    return migrate_user_data(
        root=root,
        data_dir=data_dir,
        skip_history=skip_history,
        skip_memory=skip_memory,
        skip_persona=skip_persona,
        skip_chats=skip_chats,
    )
