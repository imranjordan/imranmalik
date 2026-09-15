import json

import pytest
from conftest import ScriptedProvider, act, say

from nova.agent.loop import Agent
from nova.config import Config
from nova.safety.audit import AuditLog
from nova.safety.permissions import PermissionBroker, Risk, deny_all
from nova.tools.registry import ToolContext, ToolRegistry, tool


@pytest.fixture
def registry():
    reg = ToolRegistry()

    @tool(description="Read a value", risk=Risk.SAFE, registry=reg)
    def peek(ctx: ToolContext, what: str) -> str:
        return f"peeked at {what}"

    @tool(description="Destroy a thing", risk=Risk.DESTRUCTIVE, registry=reg)
    def wreck(ctx: ToolContext, target: str) -> str:
        return f"wrecked {target}"

    @tool(description="Always explodes", risk=Risk.SAFE, registry=reg)
    def boom(ctx: ToolContext) -> str:
        raise ValueError("kaboom")

    return reg


def build(provider, registry, workspace, **cfg):
    config = Config(workspace_roots=[str(workspace)], **cfg)
    broker = PermissionBroker(
        confirmer=cfg.pop("confirmer", deny_all),
        confirm_caution=config.confirm_caution,
        dry_run=config.dry_run,
    )
    return Agent(provider, config=config, registry=registry, broker=broker,
                 audit=AuditLog(workspace / "audit.jsonl"))


def test_agent_calls_a_tool_then_summarises(registry, workspace):
    provider = ScriptedProvider([act("peek", what="downloads"), say("I looked at downloads.")])
    agent = build(provider, registry, workspace)
    events = []

    result = agent.run("check my downloads", events.append)

    assert result == "I looked at downloads."
    kinds = [e.kind for e in events]
    assert kinds == ["tool_call", "tool_result", "final"]
    assert "peeked at downloads" in events[1].text


def test_tool_output_is_fed_back_to_the_model(registry, workspace):
    provider = ScriptedProvider([act("peek", what="x"), say("done")])
    agent = build(provider, registry, workspace)
    agent.run("go")

    second_turn = provider.seen[1]
    tool_msgs = [m for m in second_turn if m.role == "tool"]
    assert len(tool_msgs) == 1
    assert tool_msgs[0].content == "peeked at x"
    assert tool_msgs[0].tool_name == "peek"


def test_destructive_tool_is_blocked_when_user_declines(registry, workspace):
    provider = ScriptedProvider([act("wreck", target="everything"), say("I did not do that.")])
    agent = build(provider, registry, workspace)
    events = []

    agent.run("wreck everything", events.append)

    assert "denied" in [e.kind for e in events]
    feedback = [m for m in provider.seen[1] if m.role == "tool"][0].content
    assert "did not approve" in feedback
    assert "Do not retry" in feedback


def test_destructive_tool_runs_when_user_approves(registry, workspace):
    provider = ScriptedProvider([act("wreck", target="cache"), say("Done.")])
    config = Config(workspace_roots=[str(workspace)])
    agent = Agent(
        provider, config=config, registry=registry,
        broker=PermissionBroker(confirmer=lambda *_: True),
        audit=AuditLog(workspace / "audit.jsonl"),
    )
    events = []
    agent.run("clear the cache", events.append)
    assert "wrecked cache" in [e.text for e in events if e.kind == "tool_result"]


def test_unknown_tool_is_reported_not_fatal(registry, workspace):
    provider = ScriptedProvider([act("teleport", to="mars"), say("That tool does not exist.")])
    agent = build(provider, registry, workspace)
    result = agent.run("teleport me", lambda _e: None)
    feedback = [m for m in provider.seen[1] if m.role == "tool"][0].content
    assert "No such tool" in feedback
    assert result == "That tool does not exist."


def test_tool_exception_is_caught_and_surfaced(registry, workspace):
    provider = ScriptedProvider([act("boom"), say("It failed.")])
    agent = build(provider, registry, workspace)
    agent.run("do the thing")
    feedback = [m for m in provider.seen[1] if m.role == "tool"][0].content
    assert "boom failed: ValueError: kaboom" in feedback


def test_bad_arguments_return_the_schema_for_self_correction(registry, workspace):
    provider = ScriptedProvider([act("peek", wrong_arg="x"), say("retrying")])
    agent = build(provider, registry, workspace)
    agent.run("peek")
    feedback = [m for m in provider.seen[1] if m.role == "tool"][0].content
    assert "Bad arguments for peek" in feedback
    assert "what" in feedback


def test_loop_stops_at_max_steps(registry, workspace):
    provider = ScriptedProvider([act("peek", what="x") for _ in range(20)])
    agent = build(provider, registry, workspace, max_steps=3)
    result = agent.run("loop forever")
    assert "Stopped after 3 steps" in result


def test_every_attempt_is_audited(registry, workspace):
    provider = ScriptedProvider([act("peek", what="x"), act("wreck", target="y"), say("done")])
    agent = build(provider, registry, workspace)
    agent.run("do two things")

    entries = [json.loads(line) for line in (workspace / "audit.jsonl").read_text().splitlines()]
    assert [e["tool"] for e in entries] == ["peek", "wreck"]
    assert entries[0]["decision"] == "allow"
    assert entries[1]["decision"] == "deny"
    assert all(e["session"] == agent.session for e in entries)


def test_system_prompt_names_the_workspace(registry, workspace):
    provider = ScriptedProvider([say("hi")])
    agent = build(provider, registry, workspace)
    agent.run("hello")
    assert str(workspace) in provider.seen[0][0].content


def test_tools_are_advertised_to_the_model(registry, workspace):
    provider = ScriptedProvider([say("hi")])
    agent = build(provider, registry, workspace)
    agent.run("hello")
    names = {t["function"]["name"] for t in provider.tools_seen[0]}
    assert names == {"peek", "wreck", "boom"}
