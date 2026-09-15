"""The agent loop: plan, act, observe, repeat."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Optional

from ..config import Config
from ..llm.base import LLMProvider, Message, ProviderError, ToolCall
from ..safety.audit import AuditLog
from ..safety.permissions import PathGuard, PermissionBroker, Risk
from ..tools.registry import REGISTRY, ToolContext, ToolRegistry
from .prompts import system_prompt


@dataclass
class Event:
    kind: str  # thinking | tool_call | tool_result | denied | error | final
    text: str = ""
    data: dict[str, Any] | None = None


Listener = Callable[[Event], None]


class Agent:
    def __init__(
        self,
        provider: LLMProvider,
        *,
        config: Optional[Config] = None,
        registry: Optional[ToolRegistry] = None,
        broker: Optional[PermissionBroker] = None,
        audit: Optional[AuditLog] = None,
    ):
        self.config = config or Config()
        self.provider = provider
        self.registry = registry if registry is not None else REGISTRY
        self.guard = PathGuard(self.config.roots)
        self.broker = broker or PermissionBroker(
            confirm_caution=self.config.confirm_caution,
            dry_run=self.config.dry_run,
        )
        self.audit = audit or AuditLog()
        self.session = uuid.uuid4().hex[:8]
        self.messages: list[Message] = [
            Message(role="system", content=system_prompt(self.config.roots))
        ]

    def reset(self) -> None:
        """Clear the conversation but keep the session and its audit trail."""
        del self.messages[1:]

    def run(self, instruction: str, listener: Optional[Listener] = None) -> str:
        emit = listener or (lambda _e: None)
        self.messages.append(Message(role="user", content=instruction))
        schemas = self.registry.schemas()

        for step in range(1, self.config.max_steps + 1):
            try:
                reply = self.provider.chat(self.messages, schemas)
            except ProviderError as exc:
                emit(Event("error", str(exc)))
                return str(exc)

            self.messages.append(reply)

            if not reply.tool_calls:
                text = reply.content or "(no response)"
                emit(Event("final", text))
                return text

            if reply.content:
                emit(Event("thinking", reply.content))

            for call in reply.tool_calls:
                result = self._invoke(call, emit)
                self.messages.append(
                    Message(role="tool", content=result, tool_name=call.name)
                )

        msg = (
            f"Stopped after {self.config.max_steps} steps without finishing. "
            "Tell me the next step, or raise max_steps."
        )
        emit(Event("error", msg))
        return msg

    # --- internals ---
    def _invoke(self, call: ToolCall, emit: Listener) -> str:
        tool = self.registry.get(call.name)
        if tool is None:
            known = ", ".join(t.name for t in self.registry.all())
            msg = f"No such tool {call.name!r}. Available tools: {known}"
            emit(Event("error", msg))
            self._log(call.name, call.arguments, "unknown", "deny", "no such tool", msg)
            return msg

        description = tool.describe_call(call.arguments)
        emit(Event("tool_call", description, {"tool": tool.name, "risk": tool.risk.name}))

        verdict = self.broker.check(description, tool.risk)
        if not verdict.allowed:
            msg = f"Declined: {verdict.reason}"
            emit(Event("denied", msg, {"tool": tool.name}))
            self._log(tool.name, call.arguments, tool.risk.name, "deny", verdict.reason, msg)
            return (
                f"The user did not approve this action ({verdict.reason}). "
                "Do not retry it; continue with what you can do, or ask them."
            )

        ctx = ToolContext(guard=self.guard, dry_run=self.config.dry_run)
        try:
            output = tool.func(ctx, **call.arguments) if tool.wants_context else tool.func(**call.arguments)
            result = str(output)
        except PermissionError as exc:
            result = f"Refused: {exc}"
        except TypeError as exc:
            result = f"Bad arguments for {tool.name}: {exc}. Expected {json.dumps(tool.schema()['function']['parameters'])}"
        except Exception as exc:  # a tool failing must not kill the session
            result = f"{tool.name} failed: {type(exc).__name__}: {exc}"

        emit(Event("tool_result", result, {"tool": tool.name}))
        self._log(tool.name, call.arguments, tool.risk.name, "allow", verdict.reason, result)
        return result

    def _log(self, tool: str, args: dict, risk: str, decision: str, reason: str, result: str) -> None:
        self.audit.record(
            tool=tool, args=args, risk=risk, decision=decision,
            reason=reason, result=result, session=self.session,
        )
