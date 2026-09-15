"""Tool registry: decorate a function, get a model-callable tool.

JSON schemas are derived from type hints so a tool's signature is the single
source of truth — there is no second place to keep in sync.
"""
from __future__ import annotations

import inspect
import types
import typing
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, get_args, get_origin

from ..safety.permissions import PathGuard, Risk

_PRIMITIVES: dict[Any, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
}


@dataclass
class ToolContext:
    """Everything a tool needs that isn't a model-supplied argument."""
    guard: PathGuard
    dry_run: bool = False


@dataclass
class Tool:
    name: str
    description: str
    risk: Risk
    func: Callable[..., Any]
    params: dict[str, str] = field(default_factory=dict)
    wants_context: bool = False

    def schema(self) -> dict[str, Any]:
        sig = inspect.signature(self.func)
        hints = typing.get_type_hints(self.func)
        properties: dict[str, Any] = {}
        required: list[str] = []

        for pname, param in sig.parameters.items():
            if pname == "ctx":
                continue
            prop = _json_type(hints.get(pname, str))
            if pname in self.params:
                prop["description"] = self.params[pname]
            properties[pname] = prop
            if param.default is inspect.Parameter.empty:
                required.append(pname)

        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                },
            },
        }

    def describe_call(self, args: dict[str, Any]) -> str:
        rendered = ", ".join(f"{k}={v!r}" for k, v in args.items())
        return f"{self.name}({rendered})"


def _json_type(hint: Any) -> dict[str, Any]:
    origin = get_origin(hint)
    if origin is typing.Union or origin is types.UnionType:  # Optional[X] / X | None
        inner = [a for a in get_args(hint) if a is not type(None)]
        return _json_type(inner[0]) if inner else {"type": "string"}
    if origin in (list, set, tuple):
        args = get_args(hint)
        item = _json_type(args[0]) if args else {"type": "string"}
        return {"type": "array", "items": item}
    if origin is dict:
        return {"type": "object"}
    if hint in _PRIMITIVES:
        return {"type": _PRIMITIVES[hint]}
    return {"type": "string"}


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool name: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        return sorted(self._tools.values(), key=lambda t: t.name)

    def schemas(self) -> list[dict[str, Any]]:
        return [t.schema() for t in self.all()]

    def __len__(self) -> int:
        return len(self._tools)


# Tools register themselves into this at import time.
REGISTRY = ToolRegistry()


def tool(
    *,
    description: str,
    risk: Risk,
    params: Optional[dict[str, str]] = None,
    name: Optional[str] = None,
    registry: Optional[ToolRegistry] = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        sig = inspect.signature(func)
        t = Tool(
            name=name or func.__name__,
            description=description,
            risk=risk,
            func=func,
            params=params or {},
            wants_context="ctx" in sig.parameters,
        )
        target = REGISTRY if registry is None else registry
        target.register(t)
        func.__nova_tool__ = t  # type: ignore[attr-defined]
        return func

    return decorator
