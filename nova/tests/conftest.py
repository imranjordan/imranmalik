import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from nova.llm.base import LLMProvider, Message, ToolCall


class ScriptedProvider(LLMProvider):
    """Replays a fixed list of assistant messages, recording what it was sent."""

    name = "scripted"

    def __init__(self, script: list[Message]):
        self.script = list(script)
        self.seen: list[list[Message]] = []
        self.tools_seen: list[list[dict]] = []

    def chat(self, messages, tools):
        self.seen.append(list(messages))
        self.tools_seen.append(tools)
        if not self.script:
            return Message(role="assistant", content="done")
        return self.script.pop(0)


def say(text: str) -> Message:
    return Message(role="assistant", content=text)


def act(name: str, **arguments) -> Message:
    return Message(role="assistant", tool_calls=[ToolCall(name=name, arguments=arguments)])


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """An isolated workspace plus a redirected NOVA_HOME so tests never touch real state."""
    ws = tmp_path / "ws"
    ws.mkdir()
    home = tmp_path / "nova-home"
    home.mkdir()
    monkeypatch.setenv("NOVA_HOME", str(home))
    return ws
