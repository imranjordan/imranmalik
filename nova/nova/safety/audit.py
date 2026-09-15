"""Append-only audit log. Every tool call the agent attempts lands here."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Optional

from ..config import app_dir


class AuditLog:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else app_dir() / "audit.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(
        self,
        *,
        tool: str,
        args: dict[str, Any],
        risk: str,
        decision: str,
        reason: str = "",
        result: str = "",
        session: str = "",
    ) -> None:
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "session": session,
            "tool": tool,
            "args": _truncate_values(args),
            "risk": risk,
            "decision": decision,
            "reason": reason,
            "result": result[:2000],
        }
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")

    def tail(self, n: int = 20) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()[-n:]
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out


def _truncate_values(args: dict[str, Any], limit: int = 500) -> dict[str, Any]:
    return {
        k: (v[:limit] + "…" if isinstance(v, str) and len(v) > limit else v)
        for k, v in args.items()
    }
