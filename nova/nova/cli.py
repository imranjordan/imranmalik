"""Text-driven REPL. Voice and the HUD will drive the same Agent underneath."""
from __future__ import annotations

import argparse
import sys

from .agent.loop import Agent, Event
from .config import Config, app_dir
from .llm.base import ProviderError
from .llm.ollama import OllamaProvider
from .safety.audit import AuditLog
from .safety.permissions import PermissionBroker, Risk
from .tools import apps, files, system  # noqa: F401  (import registers the tools)
from .tools.registry import REGISTRY

# ANSI is fine on Windows 10+ terminals; NO_COLOR disables it.
class C:
    DIM = "\033[2m"
    BOLD = "\033[1m"
    CYAN = "\033[36m"
    YELLOW = "\033[33m"
    RED = "\033[31m"
    GREEN = "\033[32m"
    OFF = "\033[0m"


def _plain() -> bool:
    import os
    return bool(os.environ.get("NO_COLOR")) or not sys.stdout.isatty()


def paint(text: str, color: str) -> str:
    return text if _plain() else f"{color}{text}{C.OFF}"


def confirm(description: str, risk: Risk) -> bool:
    label = paint(f"[{risk.name}]", C.RED if risk is Risk.DESTRUCTIVE else C.YELLOW)
    print(f"\n  {label} Nova wants to run: {paint(description, C.BOLD)}")
    try:
        answer = input("  Allow? [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in ("y", "yes")


def render(event: Event) -> None:
    if event.kind == "thinking":
        print(paint(f"  … {event.text}", C.DIM))
    elif event.kind == "tool_call":
        print(paint(f"  → {event.text}", C.CYAN))
    elif event.kind == "tool_result":
        for line in event.text.splitlines()[:20]:
            print(paint(f"    {line}", C.DIM))
        extra = len(event.text.splitlines()) - 20
        if extra > 0:
            print(paint(f"    … {extra} more line(s)", C.DIM))
    elif event.kind == "denied":
        print(paint(f"  ✗ {event.text}", C.YELLOW))
    elif event.kind == "error":
        print(paint(f"  ! {event.text}", C.RED))
    elif event.kind == "final":
        print(f"\n{paint('Nova:', C.GREEN)} {event.text}\n")


HELP = """Commands:
  /tools          list the tools Nova can use
  /audit [n]      show the last n audited actions (default 10)
  /reset          clear the conversation
  /dryrun on|off  simulate mutating actions instead of performing them
  /help           this message
  /quit           exit
Anything else is an instruction for Nova."""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="nova", description="Nova — a local desktop agent.")
    p.add_argument("--model", help="Ollama model tag, e.g. qwen3:8b")
    p.add_argument("--host", help="Ollama host URL")
    p.add_argument("--workspace", action="append", metavar="DIR",
                   help="Directory Nova may touch (repeatable). Defaults to your home folder.")
    p.add_argument("--dry-run", action="store_true", help="Plan and log, but change nothing")
    p.add_argument("--confirm-caution", action="store_true",
                   help="Ask before every modifying action, not just destructive ones")
    p.add_argument("--max-steps", type=int, help="Cap on tool-calling steps per instruction")
    p.add_argument("--once", metavar="INSTRUCTION", help="Run one instruction and exit")
    p.add_argument("--save-config", action="store_true", help="Persist these settings and exit")
    return p


def load_config(args: argparse.Namespace) -> Config:
    cfg = Config.load()
    if args.model:
        cfg.model = args.model
    if args.host:
        cfg.ollama_host = args.host
    if args.workspace:
        cfg.workspace_roots = args.workspace
    if args.max_steps:
        cfg.max_steps = args.max_steps
    cfg.dry_run = cfg.dry_run or args.dry_run
    cfg.confirm_caution = cfg.confirm_caution or args.confirm_caution
    return cfg


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config(args)

    if args.save_config:
        print(f"Saved {cfg.save()}")
        return 0

    provider = OllamaProvider(
        model=cfg.model, host=cfg.ollama_host,
        temperature=cfg.temperature, timeout=cfg.request_timeout,
    )

    print(paint("NOVA", C.BOLD) + paint("  local desktop agent", C.DIM))
    try:
        print(paint(f"  {provider.preflight()}", C.DIM))
    except ProviderError as exc:
        print(paint(f"  {exc}", C.RED))
        print(paint("  Start Ollama first:  ollama serve", C.DIM))
        return 1

    print(paint(f"  workspace: {', '.join(str(r) for r in cfg.roots)}", C.DIM))
    print(paint(f"  {len(REGISTRY)} tools · audit log at {app_dir() / 'audit.jsonl'}", C.DIM))
    if cfg.dry_run:
        print(paint("  DRY RUN — nothing will actually be changed", C.YELLOW))

    agent = Agent(
        provider, config=cfg,
        broker=PermissionBroker(
            confirmer=confirm,
            confirm_caution=cfg.confirm_caution,
            dry_run=cfg.dry_run,
        ),
    )

    if args.once:
        agent.run(args.once, render)
        return 0

    print(paint("  /help for commands, /quit to exit\n", C.DIM))
    while True:
        try:
            line = input(paint("you> ", C.BOLD)).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line.startswith("/"):
            if _command(line, agent):
                return 0
            continue
        try:
            agent.run(line, render)
        except KeyboardInterrupt:
            print(paint("\n  interrupted\n", C.YELLOW))


def _command(line: str, agent: Agent) -> bool:
    """Handle a /command. Returns True if the REPL should exit."""
    parts = line.split()
    cmd, rest = parts[0].lower(), parts[1:]

    if cmd in ("/quit", "/exit", "/q"):
        return True
    if cmd == "/help":
        print(HELP)
    elif cmd == "/tools":
        for t in REGISTRY.all():
            print(f"  {paint(t.name, C.CYAN):<28} [{t.risk.name}] {t.description.splitlines()[0]}")
    elif cmd == "/audit":
        n = int(rest[0]) if rest and rest[0].isdigit() else 10
        entries = AuditLog().tail(n)
        if not entries:
            print("  (nothing audited yet)")
        for e in entries:
            mark = "✓" if e["decision"] == "allow" else "✗"
            print(f"  {e['ts']}  {mark} {e['tool']}({', '.join(f'{k}={v!r}' for k, v in e['args'].items())})")
    elif cmd == "/reset":
        agent.reset()
        print("  conversation cleared")
    elif cmd == "/dryrun":
        on = bool(rest) and rest[0].lower() in ("on", "true", "1")
        agent.config.dry_run = on
        agent.broker.dry_run = on
        print(f"  dry run {'ON — nothing will be changed' if on else 'OFF'}")
    else:
        print(f"  unknown command {cmd}. /help for the list.")
    return False


if __name__ == "__main__":
    raise SystemExit(main())
