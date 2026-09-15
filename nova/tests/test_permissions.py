import pytest

from nova.safety.permissions import (
    Decision, PathGuard, PermissionBroker, Risk, deny_all,
)


def test_guard_allows_paths_inside_workspace(workspace):
    guard = PathGuard([workspace])
    (workspace / "a.txt").write_text("hi")
    assert guard.resolve(str(workspace / "a.txt")).name == "a.txt"


def test_guard_rejects_paths_outside_workspace(workspace, tmp_path):
    guard = PathGuard([workspace])
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    with pytest.raises(PermissionError, match="outside the workspace"):
        guard.resolve(str(outside))


def test_guard_rejects_traversal_escape(workspace):
    guard = PathGuard([workspace])
    with pytest.raises(PermissionError):
        guard.resolve(str(workspace / ".." / ".." / "etc"))


@pytest.mark.parametrize("bad", ["/etc/passwd", "/boot", "/sys/kernel"])
def test_guard_rejects_system_locations_even_if_rooted_there(bad):
    guard = PathGuard(["/"])
    with pytest.raises(PermissionError, match="protected system location"):
        guard.resolve(bad)


def test_guard_does_not_confuse_similarly_named_dirs(workspace):
    # "/etchings" must not match the "/etc" block rule.
    d = workspace / "etchings"
    d.mkdir()
    guard = PathGuard([workspace])
    assert guard.resolve(str(d)).name == "etchings"


def test_safe_actions_never_prompt():
    broker = PermissionBroker(confirmer=deny_all)
    assert broker.check("list files", Risk.SAFE).allowed


def test_destructive_actions_require_approval():
    broker = PermissionBroker(confirmer=deny_all)
    verdict = broker.check("delete everything", Risk.DESTRUCTIVE)
    assert verdict.decision is Decision.DENY


def test_destructive_actions_run_when_approved():
    broker = PermissionBroker(confirmer=lambda *_: True)
    assert broker.check("delete everything", Risk.DESTRUCTIVE).allowed


def test_caution_auto_approved_by_default_and_gated_when_configured():
    assert PermissionBroker(confirmer=deny_all).check("rename", Risk.CAUTION).allowed
    strict = PermissionBroker(confirmer=deny_all, confirm_caution=True)
    assert not strict.check("rename", Risk.CAUTION).allowed


def test_dry_run_denies_every_mutating_action():
    broker = PermissionBroker(confirmer=lambda *_: True, dry_run=True)
    assert broker.check("read", Risk.SAFE).allowed
    assert not broker.check("rename", Risk.CAUTION).allowed
    assert not broker.check("delete", Risk.DESTRUCTIVE).allowed
