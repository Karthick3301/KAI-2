"""
Audit and execution logger for desktop actions.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from kai.paths import DESKTOP_LOG_FILE


@dataclass
class DesktopLogEntry:
    timestamp: str
    tool_name: str
    arguments: Dict[str, Any]
    risk_level: str
    decision: str
    output: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_line(self) -> str:
        args_str = json.dumps(self.arguments, ensure_ascii=False)
        return (
            f"[{self.timestamp}] [{self.risk_level.upper()}] "
            f"{self.tool_name}({args_str}) -> {self.decision}: {self.output}\n"
        )


class DesktopLogger:
    """Logger tracking tool execution attempts, approvals, blocks, and outcomes."""

    def __init__(self, log_file: Optional[Union[str, Path]] = DESKTOP_LOG_FILE) -> None:
        self.log_file = Path(log_file) if log_file else None
        self._history: List[DesktopLogEntry] = []

    def log(
        self,
        tool_name: str,
        arguments: Optional[Dict[str, Any]],
        risk_level: str,
        decision: str,
        output: str = "",
    ) -> DesktopLogEntry:
        entry = DesktopLogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            tool_name=tool_name,
            arguments=dict(arguments or {}),
            risk_level=str(risk_level),
            decision=str(decision),
            output=str(output),
        )
        self._history.append(entry)

        if self.log_file:
            try:
                self.log_file.parent.mkdir(parents=True, exist_ok=True)
                with open(self.log_file, "a", encoding="utf-8") as f:
                    f.write(entry.to_line())
            except Exception:
                # Logging to file should never crash the tool execution
                pass

        return entry

    def get_history(self) -> List[DesktopLogEntry]:
        return list(self._history)

    def clear_history(self) -> None:
        self._history.clear()


# Default global logger
logger = DesktopLogger()
