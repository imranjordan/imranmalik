"""Configuration: where Nova stores state and how it talks to the model."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

APP_NAME = "nova"


def app_dir() -> Path:
    """Per-user state directory. %APPDATA%\\nova on Windows, ~/.config/nova elsewhere."""
    base = (
        os.environ.get("NOVA_HOME")
        or os.environ.get("APPDATA")
        or os.environ.get("XDG_CONFIG_HOME")
        or str(Path.home() / ".config")
    )
    d = Path(base)
    if not os.environ.get("NOVA_HOME"):
        d = d / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class Config:
    # --- model ---
    model: str = "qwen3:8b"
    ollama_host: str = "http://127.0.0.1:11434"
    temperature: float = 0.2
    request_timeout: int = 300

    # --- agent loop ---
    max_steps: int = 12

    # --- safety ---
    # Directories the agent may read from and write to. Empty means "home only".
    workspace_roots: list[str] = field(default_factory=list)
    # Ask before CAUTION actions too, not just DESTRUCTIVE ones.
    confirm_caution: bool = False
    # Plan and log everything, execute nothing that mutates state.
    dry_run: bool = False

    @property
    def roots(self) -> list[Path]:
        if self.workspace_roots:
            return [Path(p).expanduser().resolve() for p in self.workspace_roots]
        return [Path.home().resolve()]

    # --- persistence ---
    @classmethod
    def path(cls) -> Path:
        return app_dir() / "config.json"

    @classmethod
    def load(cls) -> "Config":
        p = cls.path()
        if not p.exists():
            return cls()
        data = json.loads(p.read_text(encoding="utf-8"))
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self) -> Path:
        p = self.path()
        p.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        return p
