"""
Desktop control package for KAI.
Stage 1: Tool registry, safety checks, audit logger, and safe tools (open_url, open_app).
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from desktop.logger import DesktopLogEntry, DesktopLogger, logger as default_logger
from desktop.registry import (
    DesktopRegistry,
    DesktopTool,
    RiskLevel,
    get_tool,
    list_tools,
    register_tool,
    registry as default_registry,
    set_risk_level,
)
from desktop.safety import check_safety, default_confirm_handler
from desktop.tools import open_app, open_url
from desktop.file_tools import (
    create_file,
    delete_file,
    get_allowed_folder,
    list_folder,
    move_file,
    resolve_safe_path,
    set_allowed_folder,
)


def execute_desktop_tool(
    name: str,
    arguments: Optional[Dict[str, Any]] = None,
    confirm_handler: Optional[Callable[[str], bool]] = None,
    registry: Optional[DesktopRegistry] = None,
    logger: Optional[DesktopLogger] = None,
) -> str:
    """
    Execute a desktop tool with safety checks and logging.

    Args:
        name: The name of the registered desktop tool.
        arguments: Arguments dictionary to pass to the tool.
        confirm_handler: Optional callback `(prompt: str) -> bool` for 'confirm' level tools.
        registry: Custom registry instance (defaults to global registry).
        logger: Custom logger instance (defaults to global logger).

    Returns:
        Result string or error/blocked message.
    """
    active_registry = registry or default_registry
    active_logger = logger or default_logger
    args = dict(arguments or {})

    tool = active_registry.get(name)
    if not tool:
        err = f"Error: Tool '{name}' not found in desktop registry."
        active_logger.log(name, args, "unknown", "ERROR", err)
        return err

    allowed, reason = check_safety(
        tool=tool,
        arguments=args,
        confirm_handler=confirm_handler,
        registry=active_registry,
    )

    if not allowed:
        decision = "BLOCKED" if tool.risk_level == RiskLevel.BLOCKED else "DENIED"
        active_logger.log(tool.name, args, tool.risk_level.value, decision, reason)
        return reason

    try:
        result = str(tool.func(**args))
        active_logger.log(tool.name, args, tool.risk_level.value, "SUCCESS", result)
        return result
    except Exception as exc:
        err_msg = f"Error: {exc}"
        active_logger.log(tool.name, args, tool.risk_level.value, "ERROR", err_msg)
        return err_msg


# Auto-register built-in safe tools
register_tool(
    open_url,
    name="open_url",
    risk_level=RiskLevel.SAFE,
    description="Open a web URL in the default browser (http and https only).",
    parameters={"url": {"type": "string", "description": "The URL to open", "required": True}},
)

register_tool(
    open_app,
    name="open_app",
    risk_level=RiskLevel.SAFE,
    description="Open a Windows desktop application by name or common alias.",
    parameters={
        "app_name": {
            "type": "string",
            "description": "Name or alias of the application to open",
            "required": True,
        }
    },
)

__all__ = [
    "RiskLevel",
    "DesktopTool",
    "DesktopRegistry",
    "register_tool",
    "get_tool",
    "list_tools",
    "set_risk_level",
    "DesktopLogger",
    "DesktopLogEntry",
    "logger",
    "check_safety",
    "default_confirm_handler",
    "execute_desktop_tool",
    "open_url",
    "open_app",
    "create_file",
    "move_file",
    "list_folder",
    "delete_file",
    "resolve_safe_path",
    "set_allowed_folder",
    "get_allowed_folder",
    "default_registry",
]
