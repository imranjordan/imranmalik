"""Risk classification and the permission broker.

Every tool declares a risk level. The broker decides, per call, whether it runs,
needs a human yes, or is refused outright. Nothing touches the disk or the shell
without passing through here.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional


class Risk(enum.IntEnum):
    SAFE = 0         # read-only: list files, read system stats
    CAUTION = 1      # creates or modifies: write a file, rename, launch an app
    DESTRUCTIVE = 2  # irreversible or arbitrary: delete, overwrite, run a shell command


class Decision(enum.Enum):
    ALLOW = "allow"
    DENY = "deny"


@dataclass
class Verdict:
    decision: Decision
    reason: str = ""

    @property
    def allowed(self) -> bool:
        return self.decision is Decision.ALLOW


class PathGuard:
    """Keeps filesystem tools inside the configured workspace roots."""

    # Refused even when a root would otherwise permit them.
    BLOCKED_PARTS = {
        "windows", "system32", "syswow64", "program files", "program files (x86)",
        "$recycle.bin", "system volume information",
        "/etc", "/boot", "/sys", "/proc", "/dev",
    }

    def __init__(self, roots: list[Path]):
        self.roots = [Path(r).expanduser().resolve() for r in roots]

    def resolve(self, raw: str) -> Path:
        """Resolve a user/model-supplied path, or raise PermissionError."""
        p = Path(raw).expanduser()
        try:
            p = p.resolve()
        except OSError as exc:  # pragma: no cover - platform dependent
            raise PermissionError(f"cannot resolve path {raw!r}: {exc}") from exc

        lowered = str(p).lower().replace("\\", "/")
        for part in self.BLOCKED_PARTS:
            needle = part.lower().replace("\\", "/")
            if needle.startswith("/"):
                if lowered == needle or lowered.startswith(needle + "/"):
                    raise PermissionError(f"{p} is a protected system location")
            elif needle in lowered.split("/"):
                raise PermissionError(f"{p} is a protected system location")

        for root in self.roots:
            if p == root or root in p.parents:
                return p
        raise PermissionError(
            f"{p} is outside the workspace ({', '.join(str(r) for r in self.roots)})"
        )


# A confirmer receives a human-readable description and returns True to proceed.
Confirmer = Callable[[str, Risk], bool]


def deny_all(_description: str, _risk: Risk) -> bool:
    """Default confirmer for unattended runs: never approve anything risky."""
    return False


class PermissionBroker:
    def __init__(
        self,
        *,
        confirmer: Optional[Confirmer] = None,
        confirm_caution: bool = False,
        dry_run: bool = False,
    ):
        self.confirmer = confirmer or deny_all
        self.confirm_caution = confirm_caution
        self.dry_run = dry_run

    def check(self, description: str, risk: Risk) -> Verdict:
        if risk is Risk.SAFE:
            return Verdict(Decision.ALLOW, "read-only")

        if self.dry_run:
            return Verdict(Decision.DENY, "dry-run mode: mutating actions are simulated only")

        needs_human = risk is Risk.DESTRUCTIVE or (risk is Risk.CAUTION and self.confirm_caution)
        if not needs_human:
            return Verdict(Decision.ALLOW, "within auto-approve policy")

        if self.confirmer(description, risk):
            return Verdict(Decision.ALLOW, "approved by user")
        return Verdict(Decision.DENY, "declined by user")
