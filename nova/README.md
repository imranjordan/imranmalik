# Nova

A local-first desktop agent for Windows. Speak or type an instruction; Nova plans
the steps, operates your computer, and tells you what it did. Reasoning runs on
your own machine through [Ollama](https://ollama.com) — no API keys, no per-token
cost, nothing sent to a cloud provider.

*(`nova` is a working name — it appears only in the package name, the CLI entry
point and the config directory, so renaming is a find-and-replace.)*

**Status: Milestone 1 complete.** The agent core, tool layer, permission system
and audit log work and are tested. Voice and the HUD come next.

## Quick start

```bash
# 1. Install Ollama and pull a model that supports tool calling
ollama pull qwen3:8b

# 2. Install Nova
pip install -e ".[dev]"          # add ".[windows]" on Windows for window control

# 3. Run it
nova --workspace "%USERPROFILE%\Downloads" --dry-run
```

Start with `--dry-run`. Nova will plan and log everything but change nothing, so
you can watch how it reasons before handing it real power. Drop the flag when you
trust it.

```
you> my downloads folder is a mess, sort it out

  → list_directory(path='C:\Users\you\Downloads')
    C:\Users\you\Downloads — 214 entries
  → find_duplicates(path='C:\Users\you\Downloads')
    3 duplicate group(s) — 1.2GB reclaimable
  → organize_directory(path='C:\Users\you\Downloads')
    Moved 214 file(s): 96 → Images, 41 → Documents, 12 → Installers …

Nova: Sorted 214 files into category folders. I also found 1.2GB of duplicates —
say the word and I'll quarantine the copies.
```

## How it is put together

```
instruction ──► Agent loop ──► model (Ollama) ──► tool calls
                    ▲                                 │
                    │                                 ▼
                    └──── results ◄── Permission broker ──► Tools
                                            │                 │
                                       Audit log          PathGuard
```

| Module | Does |
|---|---|
| `nova/agent/loop.py` | Plan → act → observe. Runs tools, feeds results back, emits events. |
| `nova/llm/` | Provider protocol + Ollama backend. Swapping in a cloud model is one class. |
| `nova/tools/` | The powers: filesystem, system telemetry, app and window control. |
| `nova/tools/registry.py` | `@tool` decorator; JSON schemas derived from type hints. |
| `nova/safety/permissions.py` | Risk levels, the approval gate, and the workspace sandbox. |
| `nova/safety/audit.py` | Append-only JSONL record of every attempted action. |
| `nova/cli.py` | Text REPL. Voice and the HUD will drive the same `Agent`. |

### The safety model

An agent with filesystem and shell access is only as good as the gate in front of
it, so the gate was built before the powers.

Every tool declares a risk level:

| Risk | Meaning | Default |
|---|---|---|
| `SAFE` | Read-only — listing, searching, reading stats | Runs automatically |
| `CAUTION` | Creates or modifies — write, rename, move, launch | Runs; `--confirm-caution` to gate |
| `DESTRUCTIVE` | Irreversible or arbitrary — remove, kill, shell | **Always asks** |

Three further rules hold regardless:

- **Workspace sandbox.** Every path a tool receives is resolved through `PathGuard`
  and must land inside a configured root. `..` escapes are resolved before the
  check, and system locations (`System32`, `/etc`, `Program Files`) are refused
  even if a root would otherwise permit them.
- **No true delete.** `quarantine_files` moves files to a timestamped quarantine
  folder. Nothing in the tool layer calls `unlink`. Emptying quarantine is a human
  decision.
- **Nothing is overwritten.** Every move and rename resolves collisions to
  `name (1).ext`.

A denial is fed back to the model as a tool result telling it not to retry, so
declining an action steers the agent instead of derailing it.

## Configuration

`--save-config` persists settings to `%APPDATA%\nova\config.json`.

| Setting | Default | |
|---|---|---|
| `model` | `qwen3:8b` | Any Ollama model with tool-calling support |
| `ollama_host` | `http://127.0.0.1:11434` | |
| `workspace_roots` | your home folder | Directories Nova may touch |
| `max_steps` | `12` | Tool-calling steps per instruction |
| `confirm_caution` | `false` | Ask before modifying actions too |
| `dry_run` | `false` | Simulate mutating actions |

The audit log lives at `%APPDATA%\nova\audit.jsonl`; `/audit` shows the tail.

## Model notes

Local tool calling is the weak link, not the tooling. Models known to work:
`qwen3`, `qwen2.5`, `llama3.1`, `llama3.2`, `mistral-nemo`. `qwen3:8b` is the
sweet spot on 16GB RAM; `qwen3:14b` plans multi-step work noticeably better if you
have the VRAM. Nova warns at startup if the configured model is unlikely to call
tools at all.

If planning quality disappoints, `nova/llm/base.py` defines the whole provider
surface — a cloud backend is one class implementing `chat()`.

## Development

```bash
pytest -q          # 33 tests, no network and no model required
```

Tests use a `ScriptedProvider` that replays canned assistant turns, so the loop,
the permission gate and the tools are all verified without a GPU. Windows-only
tools degrade to a clear message elsewhere, so the suite runs on any platform.

## Roadmap

- [x] **M1 — Agent core.** Loop, tools, permission broker, audit log, REPL.
- [ ] **M2 — Voice.** Wake word, Whisper STT, Piper TTS. Same `Agent`, new front end.
- [ ] **M3 — Screen awareness.** Screenshot capture → local vision model → a tool
      that answers "what's on my screen".
- [ ] **M4 — HUD.** Electron overlay on a local WebSocket, consuming the `Event`
      stream the loop already emits. Live action log and inline approve/deny.
- [ ] **M5 — Browser automation.** Playwright-driven navigation as tools.
- [ ] **M6 — Multi-agent.** Supervisor delegating to specialist agents over MCP.
