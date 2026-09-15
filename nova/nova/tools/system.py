"""System telemetry and process control."""
from __future__ import annotations

import platform
import shutil
import sys

import psutil

from ..safety.permissions import Risk
from .registry import ToolContext, tool


def _human(n: float) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0:
            return f"{size:.1f}{unit}"
        size /= 1024.0
    return f"{size:.1f}PB"


@tool(
    description=(
        "Report overall system health: CPU load, memory, disk space on every drive, "
        "battery, and uptime. Use this for 'how is my PC doing' style questions."
    ),
    risk=Risk.SAFE,
)
def system_status(ctx: ToolContext) -> str:
    lines = [f"{platform.system()} {platform.release()} ({platform.machine()})"]

    cpu = psutil.cpu_percent(interval=0.4)
    cores = psutil.cpu_count(logical=True)
    lines.append(f"CPU: {cpu:.0f}% across {cores} logical core(s)")

    vm = psutil.virtual_memory()
    lines.append(f"Memory: {_human(vm.used)} / {_human(vm.total)} used ({vm.percent:.0f}%)")

    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except (PermissionError, OSError):
            continue
        lines.append(
            f"Disk {part.device or part.mountpoint}: "
            f"{_human(usage.used)} / {_human(usage.total)} used "
            f"({usage.percent:.0f}%, {_human(usage.free)} free)"
        )

    battery = getattr(psutil, "sensors_battery", lambda: None)()
    if battery is not None:
        state = "charging" if battery.power_plugged else "on battery"
        lines.append(f"Battery: {battery.percent:.0f}% ({state})")

    boot = psutil.boot_time()
    import time as _time
    up = _time.time() - boot
    lines.append(f"Uptime: {int(up // 3600)}h {int((up % 3600) // 60)}m")
    return "\n".join(lines)


@tool(
    description=(
        "List the processes currently using the most CPU or memory. "
        "Use this to find what is slowing the machine down."
    ),
    risk=Risk.SAFE,
    params={"sort_by": "Either 'cpu' or 'memory'", "limit": "How many processes to return"},
)
def list_processes(ctx: ToolContext, sort_by: str = "cpu", limit: int = 10) -> str:
    psutil.cpu_percent(interval=None)  # prime the per-process counters
    procs = []
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            procs.append((p, p.cpu_percent(interval=None)))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    def key(item):
        p, cpu = item
        if sort_by.lower().startswith("mem"):
            info = p.info.get("memory_info")
            return info.rss if info else 0
        return cpu

    top = sorted(procs, key=key, reverse=True)[:limit]
    lines = [f"Top {len(top)} process(es) by {sort_by}:"]
    for p, cpu in top:
        info = p.info.get("memory_info")
        rss = _human(info.rss) if info else "?"
        lines.append(f"  {p.info.get('pid'):>7}  {(p.info.get('name') or '?')[:32]:<32} cpu {cpu:5.1f}%  mem {rss}")
    return "\n".join(lines)


@tool(
    description=(
        "Terminate a running process by its PID. Ask the user which process they mean "
        "before calling this if there is any ambiguity."
    ),
    risk=Risk.DESTRUCTIVE,
    params={"pid": "Process ID to terminate"},
)
def terminate_process(ctx: ToolContext, pid: int) -> str:
    try:
        p = psutil.Process(pid)
        name = p.name()
    except psutil.NoSuchProcess:
        return f"No process with PID {pid}."
    except psutil.AccessDenied:
        return f"Access denied inspecting PID {pid}."

    if p.pid == psutil.Process().pid:
        return "Refusing to terminate Nova itself."
    if ctx.dry_run:
        return f"[dry run] would terminate {name} (PID {pid})"
    try:
        p.terminate()
        p.wait(timeout=5)
    except psutil.TimeoutExpired:
        p.kill()
        return f"Force-killed {name} (PID {pid}) after it ignored terminate."
    except psutil.AccessDenied:
        return f"Access denied terminating {name} (PID {pid}). Try running Nova as administrator."
    return f"Terminated {name} (PID {pid})."


@tool(
    description="Report free and used space for a specific drive or mount point.",
    risk=Risk.SAFE,
    params={"drive": "Drive letter or mount point, e.g. 'C:\\\\' or '/'"},
)
def disk_usage(ctx: ToolContext, drive: str = "") -> str:
    target = drive or ("C:\\" if sys.platform == "win32" else "/")
    total, used, free = shutil.disk_usage(target)
    pct = used / total * 100 if total else 0
    return f"{target}: {_human(used)} / {_human(total)} used ({pct:.0f}%), {_human(free)} free"
