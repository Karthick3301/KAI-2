"""
Safety checks and user confirmation policies for desktop tools.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, Optional, Tuple, Union

from desktop.registry import DesktopRegistry, DesktopTool, RiskLevel, registry as default_registry


def default_confirm_handler(message: str) -> bool:
    """Prompt the user via console for y/n confirmation."""
    try:
        prompt = f"\n{message}\nAllow? (y/n): "
        answer = input(prompt).strip().lower()
        return answer in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def check_safety(
    tool: Union[DesktopTool, str],
    arguments: Optional[Dict[str, Any]] = None,
    confirm_handler: Optional[Callable[[str], bool]] = None,
    registry: Optional[DesktopRegistry] = None,
) -> Tuple[bool, str]:
    """
    Evaluate safety policy for a tool execution.

    Returns:
        (is_allowed: bool, reason: str)
    """
    target_registry = registry or default_registry

    if isinstance(tool, str):
        found = target_registry.get(tool)
        if not found:
            return False, f"Error: Tool '{tool}' not found in registry."
        tool_obj = found
    elif isinstance(tool, DesktopTool):
        tool_obj = tool
    else:
        return False, f"Error: Invalid tool definition: {type(tool)}."

    risk_level = tool_obj.risk_level
    tool_name = tool_obj.name
    args = arguments or {}

    # 1. Blocked tools are refused immediately without prompting
    if risk_level == RiskLevel.BLOCKED:
        return False, f"Blocked: Tool '{tool_name}' is blocked by security policy."

    # 2. Confirm tools require explicit user approval (y/n)
    if risk_level == RiskLevel.CONFIRM:
        handler = confirm_handler if confirm_handler is not None else default_confirm_handler
        args_repr = json.dumps(args, ensure_ascii=False) if args else "{}"
        if len(args_repr) > 200:
            args_repr = args_repr[:200] + "..."
        message = f"KAI wants to execute desktop tool '{tool_name}' with arguments: {args_repr}"
        
        try:
            approved = bool(handler(message))
        except Exception as exc:
            return False, f"Blocked: Confirmation handler encountered an error: {exc}"

        if approved:
            return True, "Approved by user"
        return False, f"Blocked: Execution of '{tool_name}' was denied by user."

    # 3. Safe tools execute directly without confirmation
    if risk_level == RiskLevel.SAFE:
        return True, "Safe to execute"

    # 4. Fail-closed on any unexpected risk level
    return False, f"Blocked: Unknown risk level '{risk_level}' for tool '{tool_name}'."
