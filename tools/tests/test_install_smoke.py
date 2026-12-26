"""Tests for the installed-user lifecycle test (tools/evals/install_smoke.py).

The install itself needs a healthy ``hermes`` CLI, so these tests cover the
deterministic half: locating an installed tree, the structural assertions that
encode #168 (root scripts survive packaging) and #169 (dual lockfile), the
post-remove absence check, and tolerant parsing of `hermes plugins list --json`.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "install_smoke", ROOT / "tools" / "evals" / "install_smoke.py"
)
assert SPEC and SPEC.loader
smoke = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)


def make_tree(base: Path, skills: int = 2) -> Path:
    """Minimal installed-tree fixture with every shipped component."""
    tree = base / "plugins" / "pstack"
    (tree / "skills").mkdir(parents=True)
    (tree / "config").mkdir()
    (tree / "scripts").mkdir()
    (tree / "skills" / "poteto-mode").mkdir(parents=True)
    (tree / "skills" / "poteto-mode" / "scripts").mkdir(parents=True)
    (tree / "plugin.json").write_text('{"name": "pstack", "version": "0.0.0"}', encoding="utf-8")
    for i in range(skills):
        d = tree / "skills" / f"skill-{i}"
        d.mkdir()
        (d / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    (tree / "skills" / "poteto-mode" / "scripts" / "orch").write_text("#!/bin/sh\n", encoding="utf-8")
    (tree / "skills" / "poteto-mode" / "scripts" / "watch-pr").write_text("#!/bin/sh\n", encoding="utf-8")
    (tree / "skills" / "poteto-mode" / "scripts" / "package.json").write_text("{}", encoding="utf-8")
    (tree / "skills" / "poteto-mode" / "scripts" / "bun.lock").write_text("", encoding="utf-8")
    (tree / "config" / "models.json").write_text("{}", encoding="utf-8")
    return tree


def test_complete_tree_passes(tmp_path):
    tree = make_tree(tmp_path, skills=3)
    facts = smoke.assert_tree(tree, expected_skills=3)
    assert facts["skills"] == "3"
    assert "orch" in facts["scripts"]


def test_missing_poteto_mode_script_fails_168(tmp_path):
    tree = make_tree(tmp_path)
    (tree / "skills" / "poteto-mode" / "scripts" / "orch").unlink()
    with pytest.raises(smoke.StepFailed, match="#168"):
        smoke.assert_tree(tree, expected_skills=2)


def test_missing_lockfile_fails_169(tmp_path):
    tree = make_tree(tmp_path)
    (tree / "skills" / "poteto-mode" / "scripts" / "bun.lock").unlink()
    with pytest.raises(smoke.StepFailed, match="#169"):
        smoke.assert_tree(tree, expected_skills=2)


def test_skill_count_mismatch_fails(tmp_path):
    tree = make_tree(tmp_path, skills=2)
    with pytest.raises(smoke.StepFailed, match="installed 2 skills"):
        smoke.assert_tree(tree, expected_skills=3)


def test_no_skills_fails(tmp_path):
    tree = make_tree(tmp_path, skills=0)
    with pytest.raises(smoke.StepFailed, match="no skills"):
        smoke.assert_tree(tree, expected_skills=None)


def test_missing_config_panel_fails(tmp_path):
    tree = make_tree(tmp_path)
    (tree / "config" / "models.json").unlink()
    with pytest.raises(smoke.StepFailed, match="config/models.json"):
        smoke.assert_tree(tree, expected_skills=2)


def test_find_installed_locates_tree(tmp_path):
    tree = make_tree(tmp_path)
    assert smoke.find_installed(tmp_path) == tree


def test_find_installed_reports_when_absent(tmp_path):
    (tmp_path / "home").mkdir()
    with pytest.raises(smoke.StepFailed, match="no installed package"):
        smoke.find_installed(tmp_path / "home")


def test_count_skills_counts_only_skill_manifests(tmp_path):
    tree = make_tree(tmp_path, skills=4)
    (tree / "skills" / "stray.txt").write_text("x", encoding="utf-8")
    assert smoke.count_skills(tree) == 4


def test_write_panel_roundtrips(tmp_path):
    payload = smoke.write_panel(tmp_path)
    assert (tmp_path / "pstack-models.json").read_bytes() == payload
    smoke.assert_panel_survives(tmp_path, payload)  # must not raise


def test_panel_survival_fails_when_panel_removed(tmp_path):
    payload = smoke.write_panel(tmp_path)
    (tmp_path / "pstack-models.json").unlink()
    with pytest.raises(smoke.StepFailed, match="removed the profile panel"):
        smoke.assert_panel_survives(tmp_path, payload)


def test_panel_survival_fails_when_panel_altered(tmp_path):
    payload = smoke.write_panel(tmp_path)
    (tmp_path / "pstack-models.json").write_bytes(payload + b" ")
    with pytest.raises(smoke.StepFailed, match="altered the profile panel"):
        smoke.assert_panel_survives(tmp_path, payload)


def test_prepare_unpinned_source_clones_and_checks_out_ref(tmp_path, monkeypatch):
    seen = []

    def fake_run(cmd, **kwargs):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(smoke.subprocess, "run", fake_run)
    uri = smoke.prepare_unpinned_source("iap/pstack", "a" * 40, tmp_path / "src")
    assert seen[0][:3] == ["git", "clone", "-q"]
    assert seen[0][3] == "https://github.com/iap/pstack.git"
    assert seen[1][:3] == ["git", "-C", str(tmp_path / "src")]
    assert "smoke-ref" in seen[1]  # branch checkout, not detached HEAD
    assert uri.startswith("file:///")


def test_prepare_unpinned_source_passes_ssh_url_through(tmp_path, monkeypatch):
    seen = []

    def fake_run(cmd, **kwargs):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(smoke.subprocess, "run", fake_run)
    smoke.prepare_unpinned_source("git@github.com:iap/pstack.git", "b" * 40, tmp_path / "src")
    assert seen[0][3] == "git@github.com:iap/pstack.git"


def test_assert_absent_passes_after_remove(tmp_path):
    tree = make_tree(tmp_path)
    shutil.rmtree(tree)
    smoke.assert_absent(tmp_path)  # must not raise


def test_assert_absent_fails_when_directory_remains(tmp_path):
    make_tree(tmp_path)
    with pytest.raises(smoke.StepFailed, match="remove left the install directory"):
        smoke.assert_absent(tmp_path)


def test_listing_contains_handles_list_of_objects():
    entries = [{"name": "other"}, {"name": "pstack"}]
    assert smoke.listing_contains(entries, "pstack")
    assert not smoke.listing_contains(entries, "pstack-hermes")


def test_listing_contains_handles_mapping_of_objects():
    entries = {"pstack": {"name": "pstack", "enabled": True}}
    assert smoke.listing_contains(entries, "pstack")


def test_assert_absent_ignores_the_generation_member_cache(tmp_path):
    """plugins remove leaves hermes' lease-managed uv workspace member behind;
    pm gc owns it, and it holds nothing importable for a content-only package."""
    member = (
        tmp_path / "installs" / "abc" / "environments" / "def" / "workspace"
        / "plugin-sources" / "pstack-123"
    )
    member.mkdir(parents=True)
    (member / "plugin.json").write_text('{"name": "pstack"}', encoding="utf-8")
    smoke.assert_absent(tmp_path)  # must not raise


def test_assert_absent_fails_on_a_nested_copy_inside_the_generation_member(tmp_path):
    """Only the member's own manifest is the generation cache; a nested copy is not."""
    nested = (
        tmp_path / "installs" / "abc" / "environments" / "def" / "workspace"
        / "plugin-sources" / "pstack-123" / "vendor"
    )
    nested.mkdir(parents=True)
    (nested / "plugin.json").write_text('{"name": "pstack"}', encoding="utf-8")
    with pytest.raises(smoke.StepFailed, match="parked copy"):
        smoke.assert_absent(tmp_path)


def test_assert_absent_fails_on_a_copy_outside_the_generation_cache(tmp_path):
    copy = tmp_path / "backups" / "pstack-1"
    copy.mkdir(parents=True)
    (copy / "plugin.json").write_text('{"name": "pstack"}', encoding="utf-8")
    with pytest.raises(smoke.StepFailed, match="parked copy"):
        smoke.assert_absent(tmp_path)


PINNED_REFUSAL_GIT = (
    "Plugin 'pstack' is pinned to 08db89f384c8fbf63ece78e6ec8d116dfd7b0aec. "
    "To move it, run `hermes plugins install iap/pstack --force "
    "--ref <40-character commit SHA>`."
)
PINNED_REFUSAL_TRANSACTION = (
    "Plugin 'pstack' is pinned; reinstall with an explicit --ref to change it."
)


def test_pinned_install_refusal_is_recognised():
    assert smoke.is_pinned_install_refusal(PINNED_REFUSAL_GIT)
    assert smoke.is_pinned_install_refusal(PINNED_REFUSAL_TRANSACTION)


def test_unrelated_update_failure_is_not_a_pinned_refusal():
    assert not smoke.is_pinned_install_refusal("force push rejected by upstream")
    assert not smoke.is_pinned_install_refusal("commit abc unavailable")
    assert not smoke.is_pinned_install_refusal(
        "Failed to reinstall pinned dependency: connection timed out."
    )


def test_listing_contains_ignores_unrelated_shapes():
    assert not smoke.listing_contains("not-a-listing", "pstack")
    assert not smoke.listing_contains([], "pstack")


def test_listing_status_reads_status_and_enabled_fields():
    assert smoke.listing_status([{"name": "pstack", "status": "enabled"}], "pstack") is True
    assert smoke.listing_status([{"name": "pstack", "status": "disabled"}], "pstack") is False
    assert smoke.listing_status({"pstack": {"enabled": False}}, "pstack") is False
    assert smoke.listing_status([{"name": "pstack"}], "pstack") is None
    assert smoke.listing_status([{"name": "other", "status": "disabled"}], "pstack") is None


def test_listed_rejects_present_but_disabled(monkeypatch):
    monkeypatch.setattr(
        smoke, "run", lambda *a, **k: (0, '[{"name": "pstack", "status": "disabled"}]')
    )
    # Distinct from absent (False): the post-remove check requires exactly
    # False, so a disabled leftover entry must not pass as removed.
    assert smoke.listed("hermes", {}, timeout=5) == "disabled"


def test_parse_args_default_timeout():
    args = smoke.parse_args([])
    assert args.timeout == 1800


def test_parse_args_timeout_override():
    args = smoke.parse_args(["--timeout", "77"])
    assert args.timeout == 77


def test_help_lists_timeout():
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "evals" / "install_smoke.py"), "--help"],
        capture_output=True,
        text=True,
    )
    assert "--timeout" in result.stdout


def test_install_forwards_timeout(monkeypatch):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured.update(kwargs)
        return 0, ""

    monkeypatch.setattr(smoke, "run", fake_run)
    smoke.install("hermes", {}, "iap/pstack", "abc123", timeout=1234)
    assert captured["timeout"] == 1234
    assert captured["cmd"][-2:] == ["--ref", "abc123"]


def test_listed_forwards_timeout(monkeypatch):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured.update(kwargs)
        return 0, "[]"

    monkeypatch.setattr(smoke, "run", fake_run)
    assert smoke.listed("hermes", {}, timeout=1234) is False
    assert captured["timeout"] == 1234
    assert captured["allow_fail"] is True


def test_run_reports_configured_timeout(monkeypatch):
    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs["timeout"])

    monkeypatch.setattr(smoke.subprocess, "run", raise_timeout)
    with pytest.raises(smoke.StepFailed, match=r"timed out after 77s"):
        smoke.run(["hermes"], env={}, timeout=77)


def test_run_is_non_interactive(monkeypatch):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured.update(kwargs)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(smoke.subprocess, "run", fake_run)
    smoke.run(["hermes"], env={}, timeout=5)

    assert captured["stdin"] is subprocess.DEVNULL


def test_listed_requires_a_successful_parse(monkeypatch):
    monkeypatch.setattr(
        smoke, "run", lambda *a, **k: (1, "Error: plugin 'pstack' not found in any source")
    )
    assert smoke.listed("hermes", {}, timeout=5) is None

    # Present but with no status field: enablement is unverified, never a
    # pass - presence alone is not affirmative evidence of activation.
    monkeypatch.setattr(
        smoke, "run", lambda *a, **k: (0, '[{"name": "pstack"}]\nwarning: catalog unreachable')
    )
    assert smoke.listed("hermes", {}, timeout=5) == "unverified"

    monkeypatch.setattr(
        smoke, "run", lambda *a, **k: (0, '{"plugins": [{"name": "pstack"}]}\nwarning: x')
    )
    assert smoke.listed("hermes", {}, timeout=5) == "unverified"

    monkeypatch.setattr(
        smoke, "run", lambda *a, **k: (0, "[]\nwarning: pstack was removed")
    )
    assert smoke.listed("hermes", {}, timeout=5) is False

    monkeypatch.setattr(smoke, "run", lambda *a, **k: (0, "Error: something broke"))
    assert smoke.listed("hermes", {}, timeout=5) is None


def test_pinned_refusal_is_the_refusal_sentence_only():
    assert not smoke.is_pinned_install_refusal(
        "Failed to reinstall pinned dependency: connection timed out; retry with --ref abc123"
    )
    assert not smoke.is_pinned_install_refusal("error: pinned checkout is dirty; run git checkout --ref")
    assert smoke.is_pinned_install_refusal(
        "Plugin 'pstack' is pinned at abc123, refusing to move without --force"
    )


def test_assert_absent_sees_a_parked_copy(tmp_path):
    parked = tmp_path / "cache" / "plugin-pending-delete" / "pstack-1" / "plugin"
    parked.mkdir(parents=True)
    (parked / "plugin.json").write_text('{"name": "pstack"}', encoding="utf-8")

    with pytest.raises(smoke.StepFailed, match="parked copy"):
        smoke.assert_absent(tmp_path)


def test_installed_commit_surfaces_timeout(monkeypatch):
    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="git", timeout=7)

    monkeypatch.setattr(smoke.subprocess, "run", raise_timeout)
    with pytest.raises(smoke.StepFailed, match="timed out"):
        smoke.installed_commit(Path("."), timeout=7)


def test_parse_args_rejects_non_positive_timeout():
    with pytest.raises(SystemExit):
        smoke.parse_args(["--timeout", "0"])
