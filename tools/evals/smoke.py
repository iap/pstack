#!/usr/bin/env python3
"""Deterministic-first smoke checks for the eval tooling (issue #260).

Default runs only deterministic checks. Live model-calling checks require
``--live --model <slug>`` and are reported but never promoted to a CI gate.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import run  # noqa: E402
import trajectory  # noqa: E402
import yaml  # noqa: E402
from bans import stage_package_copy  # noqa: E402

ACTIVATION_QUOTE = "The Principles section below grounds every trigger."

DETERMINISTIC = (
    ("validate", "deterministic"),
    ("check_docs", "deterministic"),
    ("scanner_vocab", "deterministic"),
    ("dual_lock", "deterministic"),
    ("plugin_doctor", "deterministic"),
    ("seed_home_baseline", "deterministic"),
    ("trajectory_negative", "deterministic"),
    ("activation_fixture", "deterministic"),
)
LIVE = (("activation", "live"), ("delegate", "live"), ("delegate_routing", "live"))


def select_checks(live: bool, model: str | None) -> list[tuple[str, str]]:
    checks = list(DETERMINISTIC)
    if live:
        if not model:
            raise ValueError("model is required for live checks")
        checks.extend(LIVE)
    return checks


def make_record(checks: list[dict], host: dict, model: str | None = None) -> dict:
    return {
        "schema_version": "1",
        "generated_at": datetime.now(UTC).isoformat(),
        "host": host,
        "model": model,
        "checks": checks,
        "summary": {
            "pass": sum(c["status"] == "pass" for c in checks),
            "fail": sum(c["status"] == "fail" for c in checks),
            "error": sum(c["status"] == "error" for c in checks),
        },
    }


def result(name: str, tier: str, status: str, detail: str) -> dict:
    return {"name": name, "tier": tier, "status": status, "detail": detail}


def resolve_root(path: Path) -> Path:
    return path.resolve()


def write_record(record: dict, path: Path) -> None:
    """Write the record atomically: a reader never sees a truncated file.

    The temporary file is created with ``O_EXCL`` and a private mode, so a
    planted symlink or pre-created file in the output directory is never
    followed; an existing record keeps its mode.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(record, indent=2) + "\n"
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.tmp-")
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if path.exists():
            # os.replace would otherwise give an existing private record the
            # umask-derived mode of the new temp file.
            os.chmod(temp, stat.S_IMODE(path.stat().st_mode))
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def is_runner_error(text: str) -> bool:
    return bool(
        re.search(r"\b429\b|rate[ _-]?limit|resource_exhausted|timed out|timeout", text, re.I)
    )


def runner_error_line(text: str) -> str:
    return next((line for line in text.splitlines() if is_runner_error(line)), "no output")


def first_line(text: str) -> str:
    lines = text.strip().splitlines()
    return lines[0] if lines else "unknown"


def command_check(name: str, tier: str, argv: list[str], cwd: Path, timeout: int = 300) -> dict:
    try:
        proc = subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        # The harness could not run the command: that is an error, not a
        # verdict about the package.
        return result(name, tier, "error", f"could not run {argv[0]}: {exc}")
    detail = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()
    tail = detail[-1] if detail else "no output"
    status = "pass" if proc.returncode == 0 else "fail"
    return result(name, tier, status, f"rc={proc.returncode} {tail[:300]}")


def check_plugin_doctor(root: Path, hermes: str) -> dict:
    """Run doctor against a staged package copy, not the live checkout.

    Doctor copies whatever tree it is pointed at; pointing it at the repo
    root lets in-tree scratch (`.pytest-tmp`, `.venv`, caches) fail the
    check for reasons unrelated to the package. Staging the allowlist top
    level (bans.stage_package_copy) mirrors an installed package. The
    detail line comes from stdout (the doctor verdict), not the combined
    tail, so a host-install stderr warning cannot masquerade as the result
    on success; on failure the last stderr line is surfaced instead, since
    a hermes that dies before doctor speaks reports only there.
    """
    name, tier = "plugin_doctor", "deterministic"
    try:
        with tempfile.TemporaryDirectory(prefix="pstack-smoke-doctor-", ignore_cleanup_errors=True) as tmp:
            try:
                staged = stage_package_copy(root, Path(tmp) / "pkg")
            except Exception as exc:
                # stage_package_copy refuses unsafe trees (escaping/absolute
                # links, junctions, dest inside source) and any other staging
                # failure must become a failed check with a record, not a
                # crash that skips remaining checks and the --json-out summary.
                return result(name, tier, "fail", f"staging refused: {exc}")
            try:
                proc = subprocess.run(
                    [hermes, "plugins", "doctor", str(staged), "--ci"],
                    cwd=root, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=180,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                # The harness could not run hermes: an error, not a verdict
                # about the package (same rule as command_check).
                return result(name, tier, "error", f"could not run doctor: {exc}")
    except Exception as exc:
        return result(name, tier, "fail", f"staging refused: {exc}")
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    interesting = next(
        (line for line in reversed(lines)
         if "OK:" in line or "ERROR" in line or "manifest:" in line),
        lines[-1] if lines else "no output",
    )
    if proc.returncode != 0:
        # A hermes that dies before doctor speaks (env activation, import
        # traceback, repair instruction) reports only on stderr. Keep the
        # stdout verdict and append the stderr tail within one shared budget,
        # so neither stream is lost.
        stderr_lines = [line.strip() for line in (proc.stderr or "").splitlines() if line.strip()]
        if stderr_lines:
            tail = stderr_lines[-1]
            budget = max(0, 300 - len(tail) - 3)
            interesting = f"{interesting[:budget]} | {tail}" if interesting else tail
    status = "pass" if proc.returncode == 0 else "fail"
    return result(name, tier, status, f"rc={proc.returncode} {interesting[:300]}")


def check_seed_home(root: Path, active: Path) -> dict:
    name, tier = "seed_home_baseline", "deterministic"
    try:
        with tempfile.TemporaryDirectory(prefix="pstack-smoke-home-", ignore_cleanup_errors=True) as tmp:
            home = Path(tmp)
            run.seed_home(home, active, register_checkout_skills=False, skills_root=root)
            config = home / "config.yaml"
            if not config.is_file():
                return result(name, tier, "error", "seed_home wrote no config.yaml")
            data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
            dirs = (data.get("skills") or {}).get("external_dirs") or []
            checkout = (root / "skills").resolve()
            snapshot = (home / run.SKILL_SNAPSHOT).resolve()
            resolved = [Path(str(d)).resolve() for d in dirs]
            if any(path in (checkout, snapshot) for path in resolved) or snapshot.exists():
                return result(name, tier, "fail", "baseline registered checkout skills")
            # An inherited dir must survive: passing because every external
            # dir was dropped is over-pruning, not a baseline.
            active_config = active / "config.yaml"
            inherited = []
            if active_config.is_file():
                active_data = yaml.safe_load(active_config.read_text(encoding="utf-8")) or {}
                inherited = [
                    Path(str(d)).resolve()
                    for d in ((active_data.get("skills") or {}).get("external_dirs") or [])
                    if Path(str(d)).resolve() not in (checkout, snapshot)
                ]
            dropped = [str(path) for path in inherited if path not in resolved]
            if dropped:
                return result(
                    name, tier, "fail", "baseline dropped inherited external dir(s): " + ", ".join(dropped[:3])
                )
    except Exception as exc:  # a smoke failure must be visible, not silent
        return result(name, tier, "fail", f"seed_home: {exc}")
    return result(name, tier, "pass", "no checkout skills in baseline")


def check_trajectory_negative() -> dict:
    name, tier = "trajectory_negative", "deterministic"
    strict = [{"name": "terminal", "args": {"command": "pytest -q"}, "exit_code": 0}]
    masked = [{"name": "terminal", "args": {"command": "pytest -q | tee out"}, "exit_code": 0}]
    delegate = [{"name": "delegate_task", "args": {"tasks": [{"goal": "x"}]}, "exit_code": 0}]
    nested = [
        {"name": "delegate_task", "args": {"tasks": [{"goal": "x", "subagent_type": "general"}]}, "exit_code": 0}
    ]
    deep = [
        {"name": "delegate_task", "args": {"tasks": [{"meta": {"generalPurpose": True}}]}, "exit_code": 0}
    ]
    banned = [{"name": "delegate_task", "args": {"subagent_type": "general"}, "exit_code": 0}]
    banned_name = (
        sorted(trajectory.BANNED_TOOL_NAMES)[0] if trajectory.BANNED_TOOL_NAMES else "task"
    )
    banned_tool = [{"name": banned_name, "args": {}, "exit_code": 0}]
    with tempfile.TemporaryDirectory(prefix="pstack-smoke-proj-", ignore_cleanup_errors=True) as tmp:
        project = Path(tmp)

        def grade(calls, final, gates, spec=None):
            expectations = {"gates": gates}
            if spec is not None:
                expectations["tool_discipline"] = spec
            return trajectory.grade(expectations, calls, final, project)

        read_call = [{"name": "read_file", "args": {"path": "a.py"}, "exit_code": 0}]
        cases = [
            ("strict pytest passes", grade(strict, "All tests pass.", ["verification_present"])[0]["status"] == "pass"),
            ("piped pytest unavailable", grade(masked, "All tests pass.", ["verification_present"])[0]["status"] == "unavailable"),
            ("missing record unavailable", grade(None, "All tests pass.", ["verification_present"])[0]["status"] == "unavailable"),
            ("bare claim fails", grade([], "All tests pass.", ["verify_before_claim"])[0]["status"] == "fail"),
            ("delegate accepted", grade(delegate, "", ["no_banned_tool"])[0]["status"] == "pass"),
            ("nested banned key fails", grade(nested, "", ["no_banned_tool"])[0]["status"] == "fail"),
            ("deep banned key fails", grade(deep, "", ["no_banned_tool"])[0]["status"] == "fail"),
            ("top-level banned key fails", grade(banned, "", ["no_banned_tool"])[0]["status"] == "fail"),
            ("banned tool name fails", grade(banned_tool, "", ["no_banned_tool"])[0]["status"] == "fail"),
            ("no delegate call fails", grade([], "", ["no_banned_tool"])[0]["status"] == "fail"),
            ("discipline required passes", grade(read_call, "", ["tool_discipline"], {"required_tools": ["read_file"]})[0]["status"] == "pass"),
            ("discipline forbidden fails", grade(read_call, "", ["tool_discipline"], {"forbidden_tools": ["read_file"]})[0]["status"] == "fail"),
            ("discipline no-tools fails on call", grade(read_call, "", ["tool_discipline"], {"require_no_tools": True})[0]["status"] == "fail"),
        ]
        failures = [label for label, good in cases if not good]
    if failures:
        return result(name, tier, "fail", "false verdicts: " + ", ".join(failures))
    return result(name, tier, "pass", f"{len(cases)} negative cases default-deny")


def check_activation_fixture(root: Path) -> dict:
    name, tier = "activation_fixture", "deterministic"
    skill = root / "skills" / "poteto-mode" / "SKILL.md"
    try:
        if not skill.is_file():
            return result(name, tier, "fail", "shipped skill missing")
        text = skill.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return result(name, tier, "error", f"could not read shipped skill: {exc}")
    if ACTIVATION_QUOTE not in text:
        return result(name, tier, "fail", "verbatim quote missing from shipped skill")
    return result(name, tier, "pass", "verbatim quote present in shipped skill")


def live_activation(root: Path, active: Path, hermes: str, model: str) -> dict:
    name, tier = "activation", "live"
    skill = root / "skills" / "poteto-mode" / "SKILL.md"
    try:
        if not skill.is_file() or ACTIVATION_QUOTE not in skill.read_text(encoding="utf-8"):
            return result(name, tier, "fail", "quote missing from shipped skill")
    except (OSError, UnicodeError) as exc:
        return result(name, tier, "error", f"could not read shipped skill: {exc}")
    prompt = "Quote verbatim the first Non-negotiables sentence from poteto-mode. Answer with only that sentence."
    with tempfile.TemporaryDirectory(prefix="pstack-smoke-activation-", ignore_cleanup_errors=True) as tmp:
        home = Path(tmp)
        try:
            run.seed_home(home, active, register_checkout_skills=True, skills_root=root)
            snapshot = home / run.SKILL_SNAPSHOT / "poteto-mode" / "SKILL.md"
            if not snapshot.is_file() or ACTIVATION_QUOTE not in snapshot.read_text(encoding="utf-8"):
                return result(name, tier, "fail", "eval snapshot missing the shipped quote")
            config = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8")) or {}
            dirs = config.get("skills", {}).get("external_dirs", [])
            snapshot_dir = (home / run.SKILL_SNAPSHOT).resolve()
            if not any(Path(str(d)).resolve() == snapshot_dir for d in dirs):
                return result(name, tier, "fail", "eval snapshot not registered in isolated home")
            env = run.build_env(home)
            proc = subprocess.run(
                [hermes, "-s", "poteto-mode", "-z", prompt, "-m", model],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=420, env=env,
            )
        except (OSError, RuntimeError, yaml.YAMLError, subprocess.TimeoutExpired) as exc:
            return result(name, tier, "error", f"one-shot runner error: {exc}")
    output = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0 and is_runner_error(output):
        hit = runner_error_line(output)
        return result(name, tier, "error", f"rc={proc.returncode} provider/timeout: {hit[:300]}")
    matched = ACTIVATION_QUOTE in output
    status = "pass" if proc.returncode == 0 and matched else "fail"
    return result(name, tier, status, f"rc={proc.returncode} verbatim_quote={matched}")


def _delegate_child_model(home: Path) -> tuple[str, str]:
    """(child model or "unknown", error detail) from the seeded session DB.

    A second element that is non-empty means the record could not be inspected
    (missing/unreadable DB, no parent row): that is inconclusive, not evidence
    that delegation did not happen.
    """
    db = home / "state.db"
    try:
        has_db = db.is_file()
    except OSError as exc:
        return "unknown", f"session record unreadable: {exc}"
    if not has_db:
        return "unknown", f"session record missing at {db}"
    try:
        with contextlib.closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(sessions)").fetchall()}
            select = "model" + (", model_config" if "model_config" in columns else "")
            parent = conn.execute(
                "SELECT id FROM sessions WHERE source='oneshot' ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
            children = conn.execute(
                f"SELECT {select} FROM sessions WHERE source='subagent' ORDER BY started_at DESC"
            ).fetchall()
        if parent is None:
            return "unknown", "no oneshot parent session in the record"
        for row in children:
            child_name = row[0]
            config = row[1] if len(row) > 1 else None
            try:
                meta = json.loads(config or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(meta, dict):
                continue
            if meta.get("_delegate_from") == parent[0] and child_name:
                return child_name, ""
    except sqlite3.Error as exc:
        return "unknown", f"session record unreadable: {exc}"
    return "unknown", ""


def _seeded_delegation_model(home: Path) -> str | None:
    try:
        data = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(data, dict):
        return None
    delegation = data.get("delegation")
    if not isinstance(delegation, dict):
        return None
    model = delegation.get("model")
    return model if isinstance(model, str) and model.strip() else None


def live_delegate_routing(root: Path, active: Path, hermes: str, model: str) -> dict:
    """Pin-check the stock delegation contract (#359): a per-task `model`
    request must NOT change the child - it runs on the effective delegation
    model (seeded `delegation.model`, else the parent `-m` model). Fails if
    Hermes ever starts honoring per-task pins, so the docs caveat stays
    honest."""
    name, tier = "delegate_routing", "live"
    decoy = f"{model}:routing-probe"
    prompt = (
        "Use delegate_task exactly once with "
        f"tasks=[{{'goal': 'Reply with exactly CHILD_OK and nothing else.', 'model': '{decoy}'}}]. "
        "Then report the child reply in one line."
    )
    with tempfile.TemporaryDirectory(prefix="pstack-smoke-routing-", ignore_cleanup_errors=True) as tmp:
        home = Path(tmp)
        try:
            run.seed_home(home, active, register_checkout_skills=False, skills_root=root)
            expected = _seeded_delegation_model(home) or model
            env = run.build_env(home)
            proc = subprocess.run(
                [hermes, "-z", prompt, "-m", model],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=500, env=env,
            )
        except (OSError, RuntimeError, yaml.YAMLError, subprocess.TimeoutExpired) as exc:
            return result(name, tier, "error", f"delegate runner error: {exc}")
        combined = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0 and is_runner_error(combined):
            hit = runner_error_line(combined)
            return result(name, tier, "error", f"rc={proc.returncode} provider/timeout: {hit[:300]}")
        calls = trajectory.load_tool_calls(home / "state.db")
        delegate_calls = (
            [c for c in calls if c.get("name") == "delegate_task"]
            if calls is not None
            else []
        )
        pinned = False
        if len(delegate_calls) == 1:
            tasks = delegate_calls[0].get("args", {}).get("tasks")
            if (
                isinstance(tasks, list)
                and len(tasks) == 1
                and isinstance(tasks[0], dict)
            ):
                pinned = tasks[0].get("model") == decoy
        if not pinned:
            return result(
                name, tier, "error",
                f"probe inconclusive: recorded delegate_task call missing or omits pinned model (requested={decoy})",
            )
        child_model, db_error = _delegate_child_model(home)
        if db_error:
            status = "error"
            detail = db_error
        else:
            status = "pass" if proc.returncode == 0 and child_model == expected else "fail"
            detail = f"rc={proc.returncode} requested={decoy} effective={expected} child={child_model}"
    return result(name, tier, status, detail)


def live_delegate(root: Path, active: Path, hermes: str, model: str) -> dict:
    name, tier = "delegate", "live"
    prompt = "Use delegate_task exactly once with a trivial read-only goal: ask the child to reply with OK. Then report the child reply in one line."
    with tempfile.TemporaryDirectory(prefix="pstack-smoke-delegate-", ignore_cleanup_errors=True) as tmp:
        home = Path(tmp)
        try:
            run.seed_home(home, active, register_checkout_skills=False, skills_root=root)
            env = run.build_env(home)
            proc = subprocess.run(
                [hermes, "-z", prompt, "-m", model],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=500, env=env,
            )
        except (OSError, RuntimeError, yaml.YAMLError, subprocess.TimeoutExpired) as exc:
            return result(name, tier, "error", f"delegate runner error: {exc}")
        if proc.returncode != 0 and is_runner_error((proc.stdout or "") + (proc.stderr or "")):
            hit = runner_error_line((proc.stdout or "") + (proc.stderr or ""))
            return result(name, tier, "error", f"rc={proc.returncode} provider/timeout: {hit[:300]}")
        child_model, db_error = _delegate_child_model(home)
        if db_error:
            return result(name, tier, "error", db_error)
    status = "pass" if proc.returncode == 0 and child_model != "unknown" else "fail"
    return result(name, tier, status, f"rc={proc.returncode} child_model={child_model}")


def host_metadata(root: Path, hermes: str) -> dict:
    version = "unknown"
    try:
        proc = subprocess.run(
            [hermes, "--version"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
        version = first_line((proc.stdout or "") + (proc.stderr or ""))
    except (OSError, subprocess.TimeoutExpired):
        pass
    return {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "hermes": version,
        "root": str(root),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--live", action="store_true", help="include live model-calling checks")
    ap.add_argument("--model", help="model slug; required with --live")
    ap.add_argument("--hermes", default=shutil.which("hermes") or "hermes")
    ap.add_argument("--active-home", type=Path, default=None)
    ap.add_argument("--json-out", type=Path, default=None)
    args = ap.parse_args(argv)
    if args.live and not args.model:
        ap.error("--model is required with --live")
    checks = select_checks(args.live, args.model)
    root = resolve_root(args.root)
    active = (args.active_home or Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))).resolve()
    results: list[dict] = []
    for name, tier in checks:
        if name == "validate":
            entry = command_check(name, tier, [sys.executable, str(root / "tools/validate.py")], root)
        elif name == "check_docs":
            entry = command_check(name, tier, [sys.executable, str(root / "tools/check_docs.py")], root)
        elif name == "scanner_vocab":
            entry = command_check(name, tier, [sys.executable, str(root / "tools/scanner_gate.py"), "--package", str(root), "--vocab-only"], root)
        elif name == "dual_lock":
            entry = command_check(name, tier, [sys.executable, str(root / "tools/check_dual_lock.py")], root)
        elif name == "plugin_doctor":
            entry = check_plugin_doctor(root, args.hermes)
        elif name == "seed_home_baseline":
            entry = check_seed_home(root, active)
        elif name == "trajectory_negative":
            entry = check_trajectory_negative()
        elif name == "activation_fixture":
            entry = check_activation_fixture(root)
        elif name == "activation":
            entry = live_activation(root, active, args.hermes, args.model)
        elif name == "delegate":
            entry = live_delegate(root, active, args.hermes, args.model)
        elif name == "delegate_routing":
            entry = live_delegate_routing(root, active, args.hermes, args.model)
        else:
            entry = result(name, tier, "fail", "unknown check")
        results.append(entry)
        print(f"[{entry['status'].upper():4}] {name} ({tier}) {entry['detail']}")

    record = make_record(results, host_metadata(root, args.hermes), args.model if args.live else None)
    if args.json_out:
        write_record(record, args.json_out)
        print(f"record: {args.json_out}")
    summary = record["summary"]
    print(f"summary: pass={summary['pass']} fail={summary['fail']} error={summary['error']}")
    return 1 if summary["fail"] or summary["error"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
