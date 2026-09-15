"""Filesystem tools. Every path argument goes through the PathGuard."""
from __future__ import annotations

import hashlib
import shutil
import time
import zipfile
from collections import defaultdict
from pathlib import Path

from ..config import app_dir
from ..safety.permissions import Risk
from .registry import ToolContext, tool

CATEGORIES: dict[str, tuple[str, ...]] = {
    "Images": (".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp", ".svg", ".tiff"),
    "Video": (".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".wmv"),
    "Audio": (".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg"),
    "Documents": (".pdf", ".docx", ".doc", ".txt", ".md", ".rtf", ".odt", ".pptx", ".xlsx", ".csv"),
    "Archives": (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"),
    "Installers": (".exe", ".msi", ".dmg", ".pkg", ".deb", ".appimage"),
    "Code": (".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".json", ".c", ".cpp", ".rs", ".go", ".java", ".sh"),
}


def _category(path: Path) -> str:
    ext = path.suffix.lower()
    for name, exts in CATEGORIES.items():
        if ext in exts:
            return name
    return "Other"


def _human(n: int) -> str:
    step = 1024.0
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < step:
            return f"{size:.0f}{unit}" if unit == "B" else f"{size:.1f}{unit}"
        size /= step
    return f"{size:.1f}PB"


def quarantine_dir() -> Path:
    d = app_dir() / "quarantine"
    d.mkdir(parents=True, exist_ok=True)
    return d


@tool(
    description="List the files and folders in a directory, with sizes and modification dates.",
    risk=Risk.SAFE,
    params={"path": "Directory to list", "limit": "Maximum entries to return"},
)
def list_directory(ctx: ToolContext, path: str, limit: int = 100) -> str:
    d = ctx.guard.resolve(path)
    if not d.is_dir():
        return f"Not a directory: {d}"
    rows, total = [], 0
    for entry in sorted(d.iterdir(), key=lambda p: (p.is_file(), p.name.lower())):
        total += 1
        if len(rows) >= limit:
            continue
        try:
            st = entry.stat()
            when = time.strftime("%Y-%m-%d", time.localtime(st.st_mtime))
            rows.append(
                f"  {'DIR ' if entry.is_dir() else '    '}{entry.name}"
                f"{'' if entry.is_dir() else f'  ({_human(st.st_size)})'}  {when}"
            )
        except OSError:
            rows.append(f"      {entry.name}  (unreadable)")
    more = f"\n  … {total - len(rows)} more" if total > len(rows) else ""
    return f"{d} — {total} entries\n" + "\n".join(rows) + more


@tool(
    description=(
        "Find files matching a glob pattern under a directory. Use this to locate files "
        "before acting on them. Supports filters for size and age."
    ),
    risk=Risk.SAFE,
    params={
        "path": "Directory to search under",
        "pattern": "Glob pattern, e.g. '*.pdf' or '**/*.log'",
        "min_size_mb": "Only files at least this many megabytes",
        "older_than_days": "Only files not modified in this many days",
        "limit": "Maximum results",
    },
)
def find_files(
    ctx: ToolContext,
    path: str,
    pattern: str = "*",
    min_size_mb: float = 0.0,
    older_than_days: int = 0,
    limit: int = 200,
) -> str:
    d = ctx.guard.resolve(path)
    cutoff = time.time() - older_than_days * 86400 if older_than_days else None
    hits: list[str] = []
    count = 0
    for p in d.glob(pattern):
        if not p.is_file():
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        if min_size_mb and st.st_size < min_size_mb * 1024 * 1024:
            continue
        if cutoff and st.st_mtime > cutoff:
            continue
        count += 1
        if len(hits) < limit:
            hits.append(f"  {p}  ({_human(st.st_size)})")
    if not count:
        return f"No files matching {pattern!r} under {d}."
    more = f"\n  … {count - len(hits)} more" if count > len(hits) else ""
    return f"{count} match(es) for {pattern!r} under {d}:\n" + "\n".join(hits) + more


@tool(
    description="Read a text file. Returns at most max_chars characters.",
    risk=Risk.SAFE,
    params={"path": "File to read", "max_chars": "Truncate output to this length"},
)
def read_text_file(ctx: ToolContext, path: str, max_chars: int = 5000) -> str:
    f = ctx.guard.resolve(path)
    if not f.is_file():
        return f"Not a file: {f}"
    try:
        text = f.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"Could not read {f}: {exc}"
    if len(text) > max_chars:
        return text[:max_chars] + f"\n… [truncated, {len(text)} chars total]"
    return text or "(empty file)"


@tool(
    description=(
        "Find duplicate files by content hash under a directory. Reports groups of "
        "identical files and the space that could be reclaimed. Does not delete anything."
    ),
    risk=Risk.SAFE,
    params={"path": "Directory to scan", "min_size_kb": "Ignore files smaller than this"},
)
def find_duplicates(ctx: ToolContext, path: str, min_size_kb: int = 64) -> str:
    d = ctx.guard.resolve(path)
    by_size: dict[int, list[Path]] = defaultdict(list)
    for p in d.rglob("*"):
        if not p.is_file():
            continue
        try:
            size = p.stat().st_size
        except OSError:
            continue
        if size >= min_size_kb * 1024:
            by_size[size].append(p)

    groups: list[list[Path]] = []
    reclaimable = 0
    for size, candidates in by_size.items():
        if len(candidates) < 2:
            continue
        by_hash: dict[str, list[Path]] = defaultdict(list)
        for p in candidates:
            digest = _hash_file(p)
            if digest:
                by_hash[digest].append(p)
        for same in by_hash.values():
            if len(same) > 1:
                groups.append(same)
                reclaimable += size * (len(same) - 1)

    if not groups:
        return f"No duplicates found under {d}."
    lines = [f"{len(groups)} duplicate group(s) under {d} — {_human(reclaimable)} reclaimable:"]
    for group in groups[:25]:
        lines.append(f"  {_human(group[0].stat().st_size)} ×{len(group)}")
        for p in group:
            lines.append(f"    {p}")
    return "\n".join(lines)


def _hash_file(p: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    try:
        with p.open("rb") as fh:
            while block := fh.read(chunk):
                h.update(block)
    except OSError:
        return ""
    return h.hexdigest()


@tool(
    description=(
        "Sort the files in a directory into category subfolders (Images, Video, Audio, "
        "Documents, Archives, Installers, Code, Other). Only touches files at the top level."
    ),
    risk=Risk.CAUTION,
    params={"path": "Directory to organize"},
)
def organize_directory(ctx: ToolContext, path: str) -> str:
    d = ctx.guard.resolve(path)
    if not d.is_dir():
        return f"Not a directory: {d}"
    moved: dict[str, int] = defaultdict(int)
    for entry in list(d.iterdir()):
        if not entry.is_file():
            continue
        category = _category(entry)
        dest_dir = d / category
        dest = dest_dir / entry.name
        if ctx.dry_run:
            moved[category] += 1
            continue
        dest_dir.mkdir(exist_ok=True)
        shutil.move(str(entry), str(_unique(dest)))
        moved[category] += 1
    if not moved:
        return f"Nothing to organize in {d}."
    summary = ", ".join(f"{n} → {cat}" for cat, n in sorted(moved.items()))
    prefix = "[dry run] would move" if ctx.dry_run else "Moved"
    return f"{prefix} {sum(moved.values())} file(s) in {d}: {summary}"


def _unique(dest: Path) -> Path:
    """Never overwrite: foo.txt → foo (1).txt."""
    if not dest.exists():
        return dest
    stem, suffix, n = dest.stem, dest.suffix, 1
    while True:
        candidate = dest.with_name(f"{stem} ({n}){suffix}")
        if not candidate.exists():
            return candidate
        n += 1


@tool(
    description=(
        "Rename files matching a glob by replacing text in their names. "
        "Never overwrites an existing file."
    ),
    risk=Risk.CAUTION,
    params={
        "path": "Directory containing the files",
        "pattern": "Glob selecting which files to rename, e.g. '*.jpg'",
        "find": "Text to find in the filename",
        "replace": "Text to replace it with",
    },
)
def rename_files(ctx: ToolContext, path: str, pattern: str, find: str, replace: str) -> str:
    d = ctx.guard.resolve(path)
    changes: list[str] = []
    for p in sorted(d.glob(pattern)):
        if not p.is_file() or find not in p.name:
            continue
        dest = _unique(p.with_name(p.name.replace(find, replace)))
        changes.append(f"  {p.name} → {dest.name}")
        if not ctx.dry_run:
            p.rename(dest)
    if not changes:
        return f"No files under {d} matching {pattern!r} contain {find!r}."
    prefix = "[dry run] would rename" if ctx.dry_run else "Renamed"
    return f"{prefix} {len(changes)} file(s):\n" + "\n".join(changes[:50])


@tool(
    description="Move files matching a glob into a destination directory.",
    risk=Risk.CAUTION,
    params={"path": "Source directory", "pattern": "Glob selecting files", "destination": "Target directory"},
)
def move_files(ctx: ToolContext, path: str, pattern: str, destination: str) -> str:
    src = ctx.guard.resolve(path)
    dest_dir = ctx.guard.resolve(destination)
    matches = [p for p in sorted(src.glob(pattern)) if p.is_file()]
    if not matches:
        return f"No files matching {pattern!r} in {src}."
    if ctx.dry_run:
        return f"[dry run] would move {len(matches)} file(s) from {src} to {dest_dir}"
    dest_dir.mkdir(parents=True, exist_ok=True)
    for p in matches:
        shutil.move(str(p), str(_unique(dest_dir / p.name)))
    return f"Moved {len(matches)} file(s) to {dest_dir}"


@tool(
    description=(
        "Compress a directory into a .zip archive placed alongside it. "
        "Use this to archive old projects before removing them."
    ),
    risk=Risk.CAUTION,
    params={"path": "Directory to archive"},
)
def archive_directory(ctx: ToolContext, path: str) -> str:
    d = ctx.guard.resolve(path)
    if not d.is_dir():
        return f"Not a directory: {d}"
    target = _unique(d.with_suffix(".zip")) if d.suffix else _unique(d.parent / f"{d.name}.zip")
    if ctx.dry_run:
        return f"[dry run] would archive {d} to {target}"
    count = 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in d.rglob("*"):
            if p.is_file():
                zf.write(p, p.relative_to(d.parent))
                count += 1
    return f"Archived {count} file(s) from {d} to {target} ({_human(target.stat().st_size)})"


@tool(
    description=(
        "Move files to Nova's quarantine folder instead of deleting them permanently. "
        "They stay recoverable until the user empties the quarantine themselves."
    ),
    risk=Risk.DESTRUCTIVE,
    params={"path": "Directory containing the files", "pattern": "Glob selecting files to remove"},
)
def quarantine_files(ctx: ToolContext, path: str, pattern: str) -> str:
    d = ctx.guard.resolve(path)
    matches = [p for p in sorted(d.glob(pattern)) if p.is_file()]
    if not matches:
        return f"No files matching {pattern!r} in {d}."
    if ctx.dry_run:
        return f"[dry run] would quarantine {len(matches)} file(s) from {d}"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bucket = quarantine_dir() / stamp
    bucket.mkdir(parents=True, exist_ok=True)
    for p in matches:
        shutil.move(str(p), str(_unique(bucket / p.name)))
    return (
        f"Moved {len(matches)} file(s) to quarantine at {bucket}. "
        f"Nothing was permanently deleted; restore from there if needed."
    )


@tool(
    description="Write text to a file, creating parent directories as needed.",
    risk=Risk.CAUTION,
    params={"path": "File to write", "content": "Text to write", "append": "Append instead of overwriting"},
)
def write_text_file(ctx: ToolContext, path: str, content: str, append: bool = False) -> str:
    f = ctx.guard.resolve(path)
    if ctx.dry_run:
        return f"[dry run] would write {len(content)} chars to {f}"
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a" if append else "w", encoding="utf-8") as fh:
        fh.write(content)
    return f"{'Appended' if append else 'Wrote'} {len(content)} chars to {f}"
