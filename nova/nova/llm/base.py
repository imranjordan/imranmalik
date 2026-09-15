"""Provider-agnostic chat types.

The agent loop only knows about these. Swapping Ollama for a cloud provider later
means writing one new class, not touching the loop.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])


@dataclass
class Message:
    role: str  # "system" | "user" | "assistant" | "tool"
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_name: str = ""  # set on role == "tool"

    def to_wire(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_calls:
            msg["tool_calls"] = [
                {"function": {"name": tc.name, "arguments": tc.arguments}}
                for tc in self.tool_calls
            ]
        if self.role == "tool" and self.tool_name:
            # Ollama accepts tool_name; name is the OpenAI-compatible spelling.
            msg["tool_name"] = self.tool_name
            msg["name"] = self.tool_name
        return msg


class ProviderError(RuntimeError):
    """Raised when the model backend is unreachable or returns something unusable."""


@runtime_checkable
class LLMProvider(Protocol):
    name: str

    def chat(self, messages: list[Message], tools: list[dict[str, Any]]) -> Message:
        """Send the conversation and return the assistant's next message."""
        ...
