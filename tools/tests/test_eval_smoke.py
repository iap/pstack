"""Tests for the deterministic-first smoke entry point (#260)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "eval_smoke", ROOT / "tools" / "evals" / "smoke.py"
)
assert SPEC and SPEC.loader
smoke = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)


def test_default_checks_are_deterministic_only():
    checks = smoke.select_checks(live=False, model=None)

    names = [name for name, _tier in checks]
    assert "validate" in names
    assert "check_docs" in names
    assert "scanner_vocab" in names
    assert "dual_lock" in names
    assert "plugin_doctor" in names
    assert "seed_home_baseline" in names
    assert "trajectory_negative" in names
    assert all(tier == "deterministic" for _name, tier in checks)
    assert "activation" not in names
    assert "delegate" not in names


def test_live_checks_require_an_explicit_model():
    with pytest.raises(ValueError, match="model"):
        smoke.select_checks(live=True, model=None)

    checks = smoke.select_checks(live=True, model="tencent/hy4-flash:free")
    assert any(name == "activation" and tier == "live" for name, tier in checks)
    assert any(name == "delegate" and tier == "live" for name, tier in checks)


def test_record_carries_tiers_host_and_model():
    record = smoke.make_record(
        [{"name": "validate", "tier": "deterministic", "status": "pass", "detail": "ok"}],
        host={"platform": "test"},
        model="tencent/hy4-flash:free",
    )

    assert record["schema_version"] == "1"
    assert record["checks"][0]["tier"] == "deterministic"
    assert record["model"] == "tencent/hy4-flash:free"
    assert record["summary"] == {"pass": 1, "fail": 0, "error": 0}


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class _SessionDb:
    def execute(self, sql):
        if "PRAGMA table_info" in sql:
            return _Rows([(0, "id"), (1, "model"), (2, "model_config")])
        if "source='oneshot'" in sql:
            return _Rows([("parent-1",)])
        return _Rows([("child-model", "[]")])

    def close(self):
        pass


def test_live_delegate_tolerates_non_object_session_config(monkeypatch):
    """A JSON list/str in model_config is valid JSON but not metadata; skip it."""
    proc = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
    monkeypatch.setattr(smoke.subprocess, "run", lambda *a, **k: proc)
    monkeypatch.setattr(
        smoke.run,
        "seed_home",
        lambda home, active, **kwargs: (home / "state.db").write_text(""),
    )
    monkeypatch.setattr(smoke.sqlite3, "connect", lambda *a, **k: _SessionDb())
    check = smoke.live_delegate(Path("root"), Path("active"), "hermes", "model")
    assert check["name"] == "delegate"
    assert check["status"] == "fail"


def test_plugin_doctor_stages_package_and_reports_stdout_verdict(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    (root / "skills" / "ok").mkdir(parents=True)
    (root / "skills" / "ok" / "SKILL.md").write_text("x", encoding="utf-8")
    (root / "plugin.json").write_text("{}", encoding="utf-8")
    (root / ".pytest-tmp").mkdir()
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        staged = Path(argv[argv.index("doctor") + 1])
        captured["staged_entries"] = sorted(p.name for p in staged.iterdir())
        return subprocess.CompletedProcess(
            argv, 0,
            "Plugin Doctor: staged\n  manifest: pstack 0.18.0\n  OK: discovery passed\n",
            "install out of sync warning",
        )

    monkeypatch.setattr(smoke.subprocess, "run", fake_run)
    entry = smoke.check_plugin_doctor(root, "hermes")

    assert entry["status"] == "pass", entry
    assert "OK: discovery passed" in entry["detail"]
    assert "out of sync" not in entry["detail"]
    staged_arg = captured["argv"][captured["argv"].index("doctor") + 1]
    assert staged_arg != str(root)
    assert ".pytest-tmp" not in captured["staged_entries"]


def test_plugin_doctor_surfaces_stderr_on_startup_failure(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    (root / "skills" / "ok").mkdir(parents=True)
    (root / "plugin.json").write_text("{}", encoding="utf-8")

    def fake_run(argv, **kwargs):
        return subprocess.CompletedProcess(
            argv, 1, "", "run: hermes pm repair to rebuild the environment\n"
        )

    monkeypatch.setattr(smoke.subprocess, "run", fake_run)
    entry = smoke.check_plugin_doctor(root, "hermes")

    assert entry["status"] == "fail"
    assert "hermes pm repair" in entry["detail"]


def test_plugin_doctor_appends_stderr_to_stdout_verdict_on_failure(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    (root / "skills" / "ok").mkdir(parents=True)
    (root / "plugin.json").write_text("{}", encoding="utf-8")

    def fake_run(argv, **kwargs):
        return subprocess.CompletedProcess(
            argv, 1, "  manifest: pstack 0.18.1\n", "second failure line\n"
        )

    monkeypatch.setattr(smoke.subprocess, "run", fake_run)
    entry = smoke.check_plugin_doctor(root, "hermes")

    assert entry["status"] == "fail"
    assert "manifest: pstack 0.18.1" in entry["detail"]
    assert "second failure line" in entry["detail"]


def test_plugin_doctor_reports_staging_refusal_as_failed_check(tmp_path):
    root = tmp_path / "checkout"
    ok = root / "skills" / "ok"
    ok.mkdir(parents=True)
    (root / "plugin.json").write_text("{}", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    try:
        (ok / "link.txt").symlink_to(outside)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")

    entry = smoke.check_plugin_doctor(root, "hermes")

    assert entry["status"] == "fail"
    assert "staging refused" in entry["detail"]


@pytest.mark.parametrize(
    "failure",
    [OSError("hermes not found"), subprocess.TimeoutExpired("hermes", 180)],
)
def test_plugin_doctor_launch_and_timeout_are_errors(tmp_path, monkeypatch, failure):
    root = tmp_path / "checkout"
    (root / "skills" / "ok").mkdir(parents=True)
    (root / "plugin.json").write_text("{}", encoding="utf-8")

    def fake_run(argv, **kwargs):
        raise failure

    monkeypatch.setattr(smoke.subprocess, "run", fake_run)
    entry = smoke.check_plugin_doctor(root, "hermes")

    assert entry["status"] == "error"
    assert "could not run doctor" in entry["detail"]


def test_plugin_doctor_staging_oserror_is_a_failed_check(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    (root / "skills" / "ok").mkdir(parents=True)
    (root / "plugin.json").write_text("{}", encoding="utf-8")

    def fail_stage(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(smoke, "stage_package_copy", fail_stage)
    entry = smoke.check_plugin_doctor(root, "hermes")

    assert entry["status"] == "fail"
    assert "staging refused" in entry["detail"]


def test_plugin_doctor_surfaces_stderr_with_error_verdict(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    (root / "skills" / "ok").mkdir(parents=True)
    (root / "plugin.json").write_text("{}", encoding="utf-8")

    def fake_run(argv, **kwargs):
        return subprocess.CompletedProcess(
            argv, 1, "  ERROR: manifest invalid\n", "traceback-cause-line\n"
        )

    monkeypatch.setattr(smoke.subprocess, "run", fake_run)
    entry = smoke.check_plugin_doctor(root, "hermes")

    assert entry["status"] == "fail"
    assert "ERROR: manifest invalid" in entry["detail"]
    assert "traceback-cause-line" in entry["detail"]


def test_seed_home_check_detects_baseline_contamination(tmp_path):
    active = tmp_path / "active"
    active.mkdir()
    (active / "config.yaml").write_text("plugins:\n  enabled: []\n", encoding="utf-8")

    result = smoke.check_seed_home(ROOT, active)

    assert result["status"] == "pass", result["detail"]


def test_activation_fixture_reports_permission_error_instead_of_crashing(tmp_path, monkeypatch):
    skill = tmp_path / "skills" / "poteto-mode" / "SKILL.md"
    real_is_file = Path.is_file

    def fake_is_file(self):
        if self == skill:
            raise PermissionError("permission denied")
        return real_is_file(self)

    monkeypatch.setattr(Path, "is_file", fake_is_file)
    entry = smoke.check_activation_fixture(tmp_path)

    assert entry["status"] == "error"
    assert "could not read shipped skill" in entry["detail"]


def test_shipped_skill_contains_activation_quote():
    entry = smoke.check_activation_fixture(ROOT)

    assert entry["status"] == "pass", entry["detail"]


def test_activation_fixture_fails_without_the_quote(tmp_path):
    skill = tmp_path / "skills" / "poteto-mode" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("unrelated prose", encoding="utf-8")

    entry = smoke.check_activation_fixture(tmp_path)

    assert entry["status"] == "fail"
    assert "verbatim quote missing" in entry["detail"]


def test_seed_home_prunes_alternate_checkout_skills(tmp_path):
    import tempfile

    alt = tmp_path / "other-checkout"
    (alt / "skills").mkdir(parents=True)
    active = tmp_path / "active"
    active.mkdir()
    (active / "config.yaml").write_text(
        f"skills:\n  external_dirs:\n    - {alt / 'skills'}\n", encoding="utf-8"
    )

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        smoke.run.seed_home(home, active, register_checkout_skills=False, skills_root=alt)
        data = smoke.yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
        dirs = (data.get("skills") or {}).get("external_dirs") or []

    assert str(alt / "skills") not in dirs


def test_write_record_creates_parent_directory(tmp_path):
    target = tmp_path / "new" / "dir" / "record.json"

    smoke.write_record({"schema_version": "1", "checks": []}, target)

    assert target.is_file()


def test_resolve_root_makes_relative_path_absolute(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    assert smoke.resolve_root(Path("some-checkout")) == (tmp_path / "some-checkout").resolve()


def test_runner_errors_are_detected_from_provider_diagnostics():
    assert smoke.is_runner_error("provider 429 rate_limit_exceeded")
    assert not smoke.is_runner_error("OK")


def test_summary_counts_runner_errors():
    record = smoke.make_record(
        [{"name": "delegate", "tier": "live", "status": "error", "detail": "timeout"}],
        host={"platform": "test"},
    )

    assert record["summary"] == {"pass": 0, "fail": 0, "error": 1}


def test_first_line_handles_empty_output():
    assert smoke.first_line("") == "unknown"
    assert smoke.first_line("v1\nnext") == "v1"


def test_trajectory_negative_check_is_default_deny():
    result = smoke.check_trajectory_negative()

    assert result["status"] == "pass", result["detail"]


def test_runner_error_line_returns_first_matching_line():
    assert smoke.runner_error_line("all good\nprovider 429 limit\nother") == "provider 429 limit"
    assert smoke.runner_error_line("all good") == "no output"


def test_live_delegate_prunes_the_selected_root(tmp_path, monkeypatch):
    captured = {}

    def fake_seed(home, active, register_checkout_skills=True, skills_root=None):
        captured["skills_root"] = skills_root

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        raise OSError("stop")

    monkeypatch.setattr(smoke.run, "seed_home", fake_seed)
    monkeypatch.setattr(smoke.subprocess, "run", fake_run)
    root = tmp_path / "other-checkout"
    entry = smoke.live_delegate(root, tmp_path / "home", "hermes", "model")

    assert captured["skills_root"] == root
    assert entry["status"] == "error"


def test_live_activation_selects_the_seeded_skill(tmp_path, monkeypatch):
    quote = "The Principles section below grounds every trigger."
    root = tmp_path / "checkout"
    (root / "skills" / "poteto-mode").mkdir(parents=True)
    (root / "skills" / "poteto-mode" / "SKILL.md").write_text(quote, encoding="utf-8")

    def fake_seed(home, active, register_checkout_skills=True, skills_root=None):
        snapshot = home / smoke.run.SKILL_SNAPSHOT / "poteto-mode"
        snapshot.mkdir(parents=True)
        (snapshot / "SKILL.md").write_text(quote, encoding="utf-8")
        (home / "config.yaml").write_text(
            f"skills:\n  external_dirs:\n  - '{home / smoke.run.SKILL_SNAPSHOT}'\n",
            encoding="utf-8",
        )

    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        return subprocess.CompletedProcess(argv, 0, quote, "")

    monkeypatch.setattr(smoke.run, "seed_home", fake_seed)
    monkeypatch.setattr(smoke.subprocess, "run", fake_run)
    entry = smoke.live_activation(root, tmp_path / "home", "hermes", "model")

    assert captured["argv"][captured["argv"].index("-s") + 1] == "poteto-mode"
    assert entry["status"] == "pass"


def test_seed_home_prunes_equivalent_checkout_path(tmp_path):
    checkout = tmp_path / "checkout"
    active = tmp_path / "active"
    active.mkdir()
    (active / "config.yaml").write_text(
        smoke.yaml.safe_dump(
            {"skills": {"external_dirs": [str(checkout / "skills") + "/"]}}
        ),
        encoding="utf-8",
    )
    home = tmp_path / "home"

    smoke.run.seed_home(home, active, register_checkout_skills=False, skills_root=checkout)

    data = smoke.yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
    assert data["skills"]["external_dirs"] == []


def test_live_without_model_exits_as_cli_error(capsys):
    with pytest.raises(SystemExit) as exc:
        smoke.main(["--live"])

    assert exc.value.code == 2
    assert "--model is required with --live" in capsys.readouterr().err


class _RoutingDb:
    def __init__(self, child, pinned=True):
        self.child = child
        self.pinned = pinned

    def execute(self, sql, *args):
        if "PRAGMA table_info" in sql:
            return _Rows([(0, "id"), (1, "model"), (2, "model_config")])
        if "FROM messages" in sql:
            task = {"goal": "Reply CHILD_OK"}
            if self.pinned:
                task["model"] = "parent-model:routing-probe"
            calls = json.dumps(
                [
                    {
                        "call_id": "c1",
                        "function": {
                            "name": "delegate_task",
                            "arguments": json.dumps({"tasks": [task]}),
                        },
                    }
                ]
            )
            return _Rows([("assistant", "", calls, "delegate_task", "c1")])
        if "subagent" in sql:
            return _Rows([(self.child, '{"_delegate_from": "parent-1"}')])
        return _Rows([("parent-1",)])

    def close(self):
        pass


def _routing_setup(monkeypatch, tmp_path, child_model, pinned=True):
    proc = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")

    def fake_seed(home, active, **kwargs):
        (home / "config.yaml").write_text(
            "delegation:\n  model: eff-model\n", encoding="utf-8"
        )
        (home / "state.db").write_text("", encoding="utf-8")

    monkeypatch.setattr(smoke.run, "seed_home", fake_seed)
    monkeypatch.setattr(smoke.subprocess, "run", lambda *a, **k: proc)
    monkeypatch.setattr(
        smoke.sqlite3, "connect", lambda *a, **k: _RoutingDb(child_model, pinned)
    )
    return tmp_path


def test_live_delegate_routing_passes_when_child_uses_delegation_model(monkeypatch, tmp_path):
    _routing_setup(monkeypatch, tmp_path, "eff-model")
    check = smoke.live_delegate_routing(Path("root"), Path("active"), "hermes", "parent-model")
    assert check["name"] == "delegate_routing"
    assert check["status"] == "pass"
    assert "requested=parent-model:routing-probe" in check["detail"]
    assert "effective=eff-model" in check["detail"]


def test_live_delegate_routing_fails_when_child_honors_per_task_pin(monkeypatch, tmp_path):
    _routing_setup(monkeypatch, tmp_path, "parent-model:routing-probe")
    check = smoke.live_delegate_routing(Path("root"), Path("active"), "hermes", "parent-model")
    assert check["status"] == "fail"
    assert "child=parent-model:routing-probe" in check["detail"]


def test_live_delegate_routing_inconclusive_without_recorded_pin(monkeypatch, tmp_path):
    _routing_setup(monkeypatch, tmp_path, "eff-model", pinned=False)
    check = smoke.live_delegate_routing(Path("root"), Path("active"), "hermes", "parent-model")
    assert check["status"] == "error"
    assert "inconclusive" in check["detail"]


def test_write_record_is_atomic_on_failure(tmp_path, monkeypatch):
    target = tmp_path / "record.json"
    smoke.write_record({"ok": 1}, target)
    before = target.read_text(encoding="utf-8")

    def boom(_src, _dst):
        raise OSError("disk full")

    monkeypatch.setattr(smoke.os, "replace", boom)
    with pytest.raises(OSError):
        smoke.write_record({"ok": 2}, target)

    assert target.read_text(encoding="utf-8") == before
    assert list(tmp_path.iterdir()) == [target]


def test_command_check_survives_undecodable_output(monkeypatch):
    proc = subprocess.CompletedProcess(args=[], returncode=0, stdout=None, stderr=None)
    monkeypatch.setattr(smoke.subprocess, "run", lambda *a, **k: proc)

    entry = smoke.command_check("x", "deterministic", ["cmd"], Path("."))

    assert entry["status"] == "pass"


def test_command_check_timeout_is_an_error(monkeypatch):
    def fake_run(*_a, **_k):
        raise subprocess.TimeoutExpired("cmd", 1)

    monkeypatch.setattr(smoke.subprocess, "run", fake_run)

    entry = smoke.command_check("x", "deterministic", ["cmd"], Path("."))

    assert entry["status"] == "error"


def test_delegate_child_model_tolerates_older_schema(monkeypatch, tmp_path):
    (tmp_path / "state.db").write_text("", encoding="utf-8")

    class _OldSchemaDb:
        def execute(self, sql):
            if "PRAGMA table_info" in sql:
                return _Rows([(0, "id"), (1, "model")])
            if "source='oneshot'" in sql:
                return _Rows([("parent-1",)])
            return _Rows([("child-model",)])

        def close(self):
            pass

    monkeypatch.setattr(smoke.sqlite3, "connect", lambda *a, **k: _OldSchemaDb())

    # A missing model_config column means "unknown", not "unreadable".
    assert smoke._delegate_child_model(tmp_path) == ("unknown", "")


def test_delegate_child_model_missing_record_is_inconclusive(tmp_path):
    _model, detail = smoke._delegate_child_model(tmp_path)

    assert "missing" in detail


def test_live_delegate_missing_record_is_an_error(monkeypatch):
    proc = subprocess.CompletedProcess(args=[], returncode=0, stdout="OK", stderr="")
    monkeypatch.setattr(smoke.subprocess, "run", lambda *a, **k: proc)
    monkeypatch.setattr(smoke.run, "seed_home", lambda home, active, **kwargs: None)

    check = smoke.live_delegate(Path("root"), Path("active"), "hermes", "model")

    assert check["status"] == "error"


def test_plugin_doctor_keeps_stdout_failure_line(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    (root / "skills" / "ok").mkdir(parents=True)
    (root / "skills" / "ok" / "SKILL.md").write_text("x", encoding="utf-8")
    proc = subprocess.CompletedProcess(
        args=[],
        returncode=1,
        stdout="FAIL skills/foo: missing description\n",
        stderr="install out of sync warning\n",
    )
    monkeypatch.setattr(smoke.subprocess, "run", lambda *a, **k: proc)

    check = smoke.check_plugin_doctor(root, "hermes")

    assert check["status"] == "fail"
    assert "missing description" in check["detail"]
    assert "out of sync" in check["detail"]


def test_seed_home_baseline_fails_when_inherited_dir_is_dropped(tmp_path, monkeypatch):
    active = tmp_path / "active"
    (active / "skills").mkdir(parents=True)
    (active / "config.yaml").write_text(
        "skills:\n  external_dirs:\n    - " + str(tmp_path / "third-party") + "\n",
        encoding="utf-8",
    )
    root = tmp_path / "checkout"
    (root / "skills").mkdir(parents=True)

    def dropping_seed(home, _active, **_kwargs):
        (home / "config.yaml").write_text("skills:\n  external_dirs: []\n", encoding="utf-8")

    monkeypatch.setattr(smoke.run, "seed_home", dropping_seed)

    check = smoke.check_seed_home(root, active)

    assert check["status"] == "fail"
    assert "dropped inherited" in check["detail"]


def test_write_record_never_follows_a_planted_temp_link(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me", encoding="utf-8")
    record_path = tmp_path / "smoke.json"
    planted = record_path.with_name(f".{record_path.name}.tmp-{os.getpid()}")
    try:
        planted.symlink_to(victim)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this platform")

    smoke.write_record({"ok": True}, record_path)

    assert victim.read_text(encoding="utf-8") == "keep me"
    assert json.loads(record_path.read_text(encoding="utf-8")) == {"ok": True}
    if os.name == "posix":
        assert record_path.stat().st_mode & 0o777 == 0o600
