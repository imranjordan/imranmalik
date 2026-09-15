import pytest

from nova.safety.permissions import PathGuard
from nova.tools import files as f
from nova.tools.registry import REGISTRY, ToolContext


@pytest.fixture
def ctx(workspace):
    return ToolContext(guard=PathGuard([workspace]), dry_run=False)


@pytest.fixture
def dry(workspace):
    return ToolContext(guard=PathGuard([workspace]), dry_run=True)


def test_every_registered_tool_has_a_valid_schema():
    assert len(REGISTRY) > 0
    for tool in REGISTRY.all():
        schema = tool.schema()["function"]
        assert schema["name"] and schema["description"]
        assert schema["parameters"]["type"] == "object"
        for prop in schema["parameters"]["properties"].values():
            assert "type" in prop


def test_organize_sorts_files_into_categories(workspace, ctx):
    for name in ("a.png", "b.mp4", "c.pdf", "d.weird"):
        (workspace / name).write_text("x")
    out = f.organize_directory(ctx, str(workspace))
    assert (workspace / "Images" / "a.png").exists()
    assert (workspace / "Video" / "b.mp4").exists()
    assert (workspace / "Documents" / "c.pdf").exists()
    assert (workspace / "Other" / "d.weird").exists()
    assert "4 file(s)" in out


def test_organize_dry_run_moves_nothing(workspace, dry):
    (workspace / "a.png").write_text("x")
    out = f.organize_directory(dry, str(workspace))
    assert "[dry run]" in out
    assert (workspace / "a.png").exists()
    assert not (workspace / "Images").exists()


def test_organize_never_overwrites_an_existing_file(workspace, ctx):
    (workspace / "Images").mkdir()
    (workspace / "Images" / "a.png").write_text("original")
    (workspace / "a.png").write_text("new")
    f.organize_directory(ctx, str(workspace))
    assert (workspace / "Images" / "a.png").read_text() == "original"
    assert (workspace / "Images" / "a (1).png").read_text() == "new"


def test_rename_replaces_text_in_filenames(workspace, ctx):
    (workspace / "IMG_001.jpg").write_text("x")
    (workspace / "IMG_002.jpg").write_text("x")
    (workspace / "skip.txt").write_text("x")
    out = f.rename_files(ctx, str(workspace), "*.jpg", "IMG_", "Holiday_")
    assert (workspace / "Holiday_001.jpg").exists()
    assert (workspace / "skip.txt").exists()
    assert "2 file(s)" in out


def test_find_duplicates_detects_identical_content(workspace, ctx):
    payload = "z" * 200_000
    (workspace / "one.bin").write_text(payload)
    (workspace / "two.bin").write_text(payload)
    (workspace / "other.bin").write_text("q" * 200_000)
    out = f.find_duplicates(ctx, str(workspace), min_size_kb=1)
    assert "1 duplicate group" in out
    assert "one.bin" in out and "two.bin" in out
    assert "other.bin" not in out


def test_quarantine_moves_files_without_deleting(workspace, ctx):
    (workspace / "junk.log").write_text("x")
    out = f.quarantine_files(ctx, str(workspace), "*.log")
    assert not (workspace / "junk.log").exists()
    assert "quarantine" in out
    recovered = list(f.quarantine_dir().rglob("junk.log"))
    assert len(recovered) == 1, "quarantined file must remain recoverable"


def test_tools_refuse_paths_outside_the_workspace(ctx, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(PermissionError):
        f.list_directory(ctx, str(outside))


def test_archive_creates_a_zip(workspace, ctx):
    project = workspace / "project"
    project.mkdir()
    (project / "main.py").write_text("print(1)")
    out = f.archive_directory(ctx, str(project))
    assert (workspace / "project.zip").exists()
    assert "Archived 1 file" in out


def test_read_text_file_truncates(workspace, ctx):
    (workspace / "big.txt").write_text("a" * 100)
    out = f.read_text_file(ctx, str(workspace / "big.txt"), max_chars=10)
    assert out.startswith("a" * 10)
    assert "truncated" in out
