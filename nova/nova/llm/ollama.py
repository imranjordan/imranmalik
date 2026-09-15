"""Ollama backend — local inference over HTTP, no data leaves the machine."""
from __future__ import annotations

import json
from typing import Any

import requests

from .base import LLMProvider, Message, ProviderError, ToolCall

# Models that reliably emit tool calls. Others will chat but not act.
RECOMMENDED = ("qwen3", "qwen2.5", "llama3.1", "llama3.2", "mistral-nemo", "firefunction")


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(
        self,
        model: str = "qwen3:8b",
        host: str = "http://127.0.0.1:11434",
        *,
        temperature: float = 0.2,
        timeout: int = 300,
    ):
        self.model = model
        self.host = host.rstrip("/")
        self.temperature = temperature
        self.timeout = timeout

    # --- health ---
    def available_models(self) -> list[str]:
        try:
            r = requests.get(f"{self.host}/api/tags", timeout=10)
            r.raise_for_status()
        except requests.RequestException as exc:
            raise ProviderError(
                f"Cannot reach Ollama at {self.host}. Is it running? ({exc})"
            ) from exc
        return [m.get("name", "") for m in r.json().get("models", [])]

    def preflight(self) -> str:
        """Human-readable readiness check, used by the CLI on startup."""
        models = self.available_models()
        if not models:
            return f"Ollama is running at {self.host} but has no models. Try: ollama pull {self.model}"
        if self.model not in models and not any(m.startswith(self.model.split(":")[0]) for m in models):
            return (
                f"Model {self.model!r} is not pulled. Available: {', '.join(models[:8])}\n"
                f"Pull it with: ollama pull {self.model}"
            )
        if not any(self.model.startswith(p) for p in RECOMMENDED):
            return (
                f"Ready, but {self.model!r} may not support tool calling. "
                f"Models known to work: {', '.join(RECOMMENDED)}"
            )
        return f"Ollama ready at {self.host} — model {self.model}"

    # --- chat ---
    def chat(self, messages: list[Message], tools: list[dict[str, Any]]) -> Message:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [m.to_wire() for m in messages],
            "stream": False,
            "options": {"temperature": self.temperature},
        }
        if tools:
            payload["tools"] = tools

        try:
            r = requests.post(f"{self.host}/api/chat", json=payload, timeout=self.timeout)
        except requests.RequestException as exc:
            raise ProviderError(f"Ollama request failed: {exc}") from exc

        if r.status_code != 200:
            raise ProviderError(f"Ollama returned {r.status_code}: {r.text[:400]}")

        try:
            body = r.json()
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Ollama returned non-JSON: {r.text[:400]}") from exc

        msg = body.get("message") or {}
        return Message(
            role="assistant",
            content=(msg.get("content") or "").strip(),
            tool_calls=_parse_tool_calls(msg.get("tool_calls") or []),
        )


def _parse_tool_calls(raw: list[dict[str, Any]]) -> list[ToolCall]:
    calls: list[ToolCall] = []
    for item in raw:
        fn = item.get("function") or {}
        name = fn.get("name")
        if not name:
            continue
        args = fn.get("arguments", {})
        # Some builds hand back a JSON string rather than an object.
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {}
        if not isinstance(args, dict):
            args = {}
        calls.append(ToolCall(name=name, arguments=args))
    return calls
