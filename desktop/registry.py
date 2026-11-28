"""
Tool registry with risk levels for desktop control.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Union


class RiskLevel(str, Enum):
    SAFE = "safe"
    CONFIRM = "confirm"
    BLOCKED = "blocked"

    @classmethod
    def from_value(cls, value: Union[RiskLevel, str]) -> RiskLevel:
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            for member in cls:
                if member.value == normalized:
                    return member
        raise ValueError(
            f"Invalid risk level: {value!r}. Must be one of: "
            f"{', '.join(m.value for m in cls)}"
        )


@dataclass
class DesktopTool:
    name: str
    func: Callable[..., Any]
    risk_level: RiskLevel = RiskLevel.CONFIRM
    description: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.risk_level = RiskLevel.from_value(self.risk_level)


class DesktopRegistry:
    """Registry managing desktop tools and their risk classifications."""

    def __init__(self) -> None:
        self._tools: Dict[str, DesktopTool] = {}

    def register(
        self,
        tool_or_func: Optional[Union[DesktopTool, Callable[..., Any]]] = None,
        *,
        name: Optional[str] = None,
        risk_level: Union[RiskLevel, str] = RiskLevel.CONFIRM,
        description: str = "",
        parameters: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Register a tool directly or as a decorator."""
        # Decorator mode: @registry.register(name="...", risk_level="...")
        if tool_or_func is None:
            def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
                tool_name = name or fn.__name__
                tool_desc = description or (fn.__doc__ or "").strip()
                tool = DesktopTool(
                    name=tool_name,
                    func=fn,
                    risk_level=risk_level,
                    description=tool_desc,
                    parameters=parameters or {},
                )
                self._tools[tool.name] = tool
                return fn
            return decorator

        # Passing an existing DesktopTool instance
        if isinstance(tool_or_func, DesktopTool):
            self._tools[tool_or_func.name] = tool_or_func
            return tool_or_func

        # Passing a function directly: registry.register(fn, name="...", ...)
        if callable(tool_or_func):
            tool_name = name or tool_or_func.__name__
            tool_desc = description or (tool_or_func.__doc__ or "").strip()
            tool = DesktopTool(
                name=tool_name,
                func=tool_or_func,
                risk_level=risk_level,
                description=tool_desc,
                parameters=parameters or {},
            )
            self._tools[tool.name] = tool
            return tool

        raise TypeError(f"Cannot register object of type {type(tool_or_func)}")

    def get(self, name: str) -> Optional[DesktopTool]:
        return self._tools.get(name)

    def list_tools(self) -> List[DesktopTool]:
        return list(self._tools.values())

    def set_risk_level(self, name: str, risk_level: Union[RiskLevel, str]) -> None:
        tool = self.get(name)
        if not tool:
            raise KeyError(f"Tool '{name}' not found in registry")
        tool.risk_level = RiskLevel.from_value(risk_level)

    def unregister(self, name: str) -> Optional[DesktopTool]:
        return self._tools.pop(name, None)

    def clear(self) -> None:
        self._tools.clear()


# Default global registry
registry = DesktopRegistry()


def register_tool(
    tool_or_func: Optional[Union[DesktopTool, Callable[..., Any]]] = None,
    *,
    name: Optional[str] = None,
    risk_level: Union[RiskLevel, str] = RiskLevel.CONFIRM,
    description: str = "",
    parameters: Optional[Dict[str, Any]] = None,
) -> Any:
    return registry.register(
        tool_or_func,
        name=name,
        risk_level=risk_level,
        description=description,
        parameters=parameters,
    )


def get_tool(name: str) -> Optional[DesktopTool]:
    return registry.get(name)


def list_tools() -> List[DesktopTool]:
    return registry.list_tools()


def set_risk_level(name: str, risk_level: Union[RiskLevel, str]) -> None:
    registry.set_risk_level(name, risk_level)
