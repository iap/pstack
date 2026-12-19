#!/usr/bin/env python3
"""Golden-task eval runner (#194).

Runs each tools/evals/golden/*.json prompt via `hermes -z` with the case's
skill preloaded (--skills), in an isolated HERMES_HOME seeded from the
active home's config.yaml/.env (provider access), with skills.external_dirs
pointing at a per-run snapshot of this checkout's skills/, and cwd in an
empty temp project so live runs cannot write to the checkout. Rubric-scores
the final response:
every must_mention must appear, no must_not_mention may appear, every gate
concept must appear. A non-zero hermes exit or timeout is a runner failure
(exit 2), never a rubric pass. Exit 0 = all pass; 1 = any rubric failure.

Arms (#212): `--arm skill` (default, unchanged) preloads the case skill and
registers a per-run snapshot of this checkout's skills; `--arm baseline` does neither, so the same
prompt runs without the method; `--arm both` runs each case in both arms and
prints the delta. `--reps N` repeats each case and reports pass counts, because
a single rep cannot separate a rubric failure from run-to-run variance.

Scoring is unit-tested without hermes (tools/tests/test_evals.py).
Live runs are weekly/manual (cost + latency), never a per-PR gate.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

# Loaded both as a script (tools/evals on sys.path) and via importlib in tests.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from trajectory import (
    KNOWN_GATES,
    load_all_tool_calls,
    load_tool_calls,
    validate_tool_discipline_spec,
)
from trajectory import grade as grade_trajectory

ROOT = Path(__file__).resolve().parents[2]
GOLDEN_DIR = Path(__file__).resolve().parent / "golden"
PACKS_DIR = Path(__file__).resolve().parent / "packs"
ARMS = ("skill", "baseline")
OFFLINE_ARM = "offline"
ALL_ARMS = ARMS + (OFFLINE_ARM,)
RESTRICTED_TOOLSETS = "file,todo,clarify"
CHECKOUT_SKILLS = str(ROOT / "skills")
SKILL_SNAPSHOT = "eval-skills"
PROJECT_TOKEN = "{PROJECT}"
# The grading snapshot must be a real, killable OS process. SQLite's backup
# API cannot be aborted from the same process: sqlite3_backup_step ignores both
# the progress callback's return value and Connection.interrupt() (probed on
# 3.11). Tests stub subprocess.run for the hermes child, so capture the real
# one at import time.
_REAL_SUBPROCESS_RUN = subprocess.run
_REAL_TIMEOUT_EXPIRED = subprocess.TimeoutExpired
_BACKUP_TIMEOUT_S = 30
_BACKUP_SNIPPET = (
    "import sqlite3, sys\n"
    "src = sqlite3.connect(sys.argv[1], uri=True, timeout=5)\n"
    "dst = sqlite3.connect(sys.argv[2])\n"
    "try:\n"
    "    src.backup(dst)\n"
    "finally:\n"
    "    dst.close()\n"
    "    src.close()\n"
)
# Only OS/runtime and locale variables cross into an evaluated run. The agent
# under test (and any prompt-injected pack case) must not inherit the
# operator's ambient credentials: provider secrets come from the seeded home
# (config.yaml/.env/auth.json), which seed_home copies.
ENV_ALLOWLIST = frozenset(
    {
        "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
        "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
        "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES",
        "PROGRAMFILES(X86)", "COMMONPROGRAMFILES", "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE", "OS",
        "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "LC_MESSAGES", "TZ", "TERM",
        "SHELL", "USER", "LOGNAME", "PWD", "NO_COLOR", "CI",
        "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
        "NODE_EXTRA_CA_CERTS",
        # Provider transport reads these; values may carry proxy credentials,
        # which are infrastructure config the operator already controls.
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    }
)


def case_runs_on_arm(case: dict, arm: str) -> bool:
    """A case may restrict itself to arms that enforce its tool boundary."""
    if "arms" not in case:
        return True
    allowed = case["arms"]
    return isinstance(allowed, list) and arm in allowed


def validate_case_arms(case: dict) -> str | None:
    """Return an error message for a malformed ``arms`` restriction, else None."""
    if "arms" not in case:
        return None
    allowed = case["arms"]
    name = case.get("id", "<unknown>")
    if not isinstance(allowed, list) or not allowed:
        return f"{name}: arms must be a non-empty list of known arms"
    unknown = [arm for arm in allowed if arm not in ALL_ARMS]
    if unknown:
        return f"{name}: unknown arm(s): {', '.join(str(arm) for arm in unknown)}"
    return None


def load_golden(directory: Path = GOLDEN_DIR) -> list[dict]:
    cases = []
    for path in sorted(directory.glob("*.json")):
        cases.append(json.loads(path.read_text(encoding="utf-8")))
    return cases


def load_pack_cases(pack_dir: Path) -> list[dict]:
    """Load cases from a pack's cases/ directory (opt-in via --pack).

    main() hash-verifies the pack before calling this; the containment
    re-check here keeps direct callers honest too (a symlinked cases/
    directory is refused instead of followed outside the pack).
    """
    cases_dir = pack_dir / "cases"
    if cases_dir.is_symlink() or not cases_dir.is_dir():
        raise ValueError(f"pack cases directory missing or symlinked: {cases_dir}")
    cases = []
    for path in sorted(cases_dir.glob("*.json")):
        if path.is_symlink() or not path.resolve().is_relative_to(pack_dir.resolve()):
            raise ValueError(f"pack case {path} escapes the pack")
        cases.append(json.loads(path.read_text(encoding="utf-8")))
    return cases


def validate_case(case: dict) -> str | None:
    """Return an error message for a structurally invalid case, else None.

    Shared by the runner and pack verification so a pack case is checked
    before any live run, not discovered mid-sweep. Fixture keys must be
    project-relative paths (the seeding layer re-checks escapes).
    """
    if not isinstance(case, dict):
        return "case is not a JSON object"
    name = case.get("id", "<unknown>")
    case_id = case.get("id")
    if not isinstance(case_id, str) or not case_id:
        return f"{name}: id must be a non-empty string"
    prompt = case.get("prompt")
    if not isinstance(prompt, str) or not prompt:
        return f"{case_id}: prompt must be a non-empty string"
    skill_value = case.get("skill")
    if skill_value is not None and not isinstance(skill_value, str):
        return f"{case_id}: skill must be a string"
    expect = case.get("expect")
    if not isinstance(expect, dict):
        return f"{case_id}: expect must be an object"
    arms_problem = validate_case_arms(case)
    if arms_problem:
        return arms_problem
    fixtures = case.get("fixtures", {})
    if fixtures is None:
        fixtures = {}
    if not isinstance(fixtures, dict):
        return f"{case_id}: fixtures must be an object"
    for key, content in fixtures.items():
        if not isinstance(key, str) or not key or Path(key).is_absolute():
            return f"{case_id}: fixture key {key!r} is not a relative path"
        if ".." in Path(key).parts:
            return f"{case_id}: fixture key {key!r} escapes the project"
        if not isinstance(content, str):
            return f"{case_id}: fixture {key!r} content must be a string"
    if "files_changed" in case:
        return f"{case_id}: files_changed belongs under expect"
    listed = case.get("verify_tests")
    if listed is not None:
        if not isinstance(listed, list):
            return f"{case_id}: verify_tests must be a list"
        for item in listed:
            if not isinstance(item, str):
                return f"{case_id}: verify_tests entry {item!r} is not a string"
            if item not in fixtures:
                return f"{case_id}: verify_tests entry {item!r} is not in fixtures"
    allowed_expect = {
        "must_mention", "must_not_mention", "must_not_match", "gates",
        "files_changed", "file_contains",
    }
    unknown_expect = sorted(str(key) for key in set(expect) - allowed_expect)
    if unknown_expect:
        return f"{case_id}: unknown expect key(s): {', '.join(unknown_expect)}"
    for field in ("must_mention", "must_not_mention", "must_not_match", "gates"):
        if field not in expect:
            continue
        value = expect[field]
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            return f"{case_id}: expect.{field} must be a list of non-empty strings"
        if field in ("must_mention", "must_not_mention"):
            for entry in value:
                if not any(part.strip() for part in entry.split("|")):
                    return f"{case_id}: expect.{field} entry {entry!r} has no effective alternative"
        if field == "must_not_match":
            for pattern in value:
                try:
                    re.compile(pattern)
                except (re.error, OverflowError) as exc:
                    return (
                        f"{case_id}: expect.must_not_match pattern {pattern!r} "
                        f"is not a valid regex: {exc}"
                    )
    if "files_changed" in expect:
        changed = expect["files_changed"]
        if not isinstance(changed, list):
            return f"{case_id}: expect.files_changed must be a list"
        for item in changed:
            if not isinstance(item, str):
                return f"{case_id}: expect.files_changed entry {item!r} is not a string"
            if item not in fixtures:
                return f"{case_id}: expect.files_changed entry {item!r} is not in fixtures"
    if "file_contains" in expect:
        contains = expect["file_contains"]
        if not isinstance(contains, list):
            return f"{case_id}: expect.file_contains must be a list"
        for item in contains:
            if not isinstance(item, dict) or set(item) != {"path", "text"}:
                return f"{case_id}: expect.file_contains entries must be objects with path and text"
            if not isinstance(item["path"], str) or not item["path"]:
                return f"{case_id}: expect.file_contains path must be a non-empty string"
            if not isinstance(item["text"], str) or not item["text"]:
                return f"{case_id}: expect.file_contains text must be a non-empty string"
            if Path(item["path"]).is_absolute() or ".." in Path(item["path"]).parts:
                return f"{case_id}: expect.file_contains path {item['path']!r} escapes the project"
    process = case.get("process")
    if process is not None:
        if not isinstance(process, dict):
            return f"{case_id}: process must be an object"
        gates = process.get("gates", [])
        if not isinstance(gates, list) or not all(isinstance(g, str) for g in gates):
            return f"{case_id}: process.gates must be a list of strings"
        unknown_gates = [g for g in gates if g not in KNOWN_GATES]
        if unknown_gates:
            return f"{case_id}: unknown process gate(s): {', '.join(unknown_gates)}"
        # A spec without its gate (or the reverse) is dead configuration:
        # refuse it at validation instead of silently never grading.
        if ("tool_discipline" in process) != ("tool_discipline" in gates):
            return f"{case_id}: tool_discipline spec and gate must be declared together"
        if "tool_discipline" in gates:
            problem = validate_tool_discipline_spec(process.get("tool_discipline"))
            if problem:
                return f"{case_id}: {problem}"
    has_rubric = any(
        expect.get(field)
        for field in (
            "must_mention", "must_not_mention", "must_not_match", "gates",
            "files_changed", "file_contains",
        )
    )
    has_process = bool(process and process.get("gates"))
    if not has_rubric and not has_process and not case.get("verify_tests"):
        return f"{case_id}: case declares no rubric, process gate or verify_tests (it can never fail)"
    return None


def _phrase_present(text: str, phrase: str) -> bool:
    """Match a forbidden phrase at word boundaries, not inside a longer word."""
    pattern = re.escape(phrase)
    if phrase[:1].isalnum():
        pattern = r"(?<!\w)" + pattern
    if phrase[-1:].isalnum():
        pattern = pattern + r"(?!\w)"
    return re.search(pattern, text) is not None


def score(case: dict, response: str) -> tuple[bool, list[str]]:
    expect = case.get("expect", {})
    failures: list[str] = []
    lowered = response.lower()
    for term in expect.get("must_mention", []):
        # `a|b` accepts any alternate: a rubric must not demand one phrasing.
        alternatives = [part.strip().lower() for part in term.split("|") if part.strip()]
        if not any(alt in lowered for alt in alternatives):
            failures.append(f"missing must_mention: {term}")
    for term in expect.get("must_not_mention", []):
        forbidden = [part.strip().lower() for part in term.split("|") if part.strip()]
        if any(_phrase_present(lowered, alt) for alt in forbidden):
            failures.append(f"forbidden present: {term}")
    for pattern in expect.get("must_not_match", []):
        # Match the response as written, case-insensitively: matching a
        # lowercased copy silently broke any pattern with uppercase text or
        # a case-sensitive character class.
        if re.search(pattern, response, re.IGNORECASE):
            failures.append(f"forbidden match: {pattern}")
    for gate in expect.get("gates", []):
        if gate.lower() not in lowered:
            failures.append(f"missing gate concept: {gate}")
    return (not failures), failures


def build_argv(
    case: dict,
    hermes: str = "hermes",
    arm: str = "skill",
    model: str = "",
    project: Path | None = None,
) -> list[str]:
    """Command for one run. The baseline arm must not preload a skill.

    ``model`` pins the run to one provider model so a sweep is comparable; an
    empty value leaves the host's configured default in place. ``project``
    resolves the ``{PROJECT}`` token so prompts can name absolute fixture paths.
    """
    prompt = case["prompt"]
    if project is not None:
        prompt = prompt.replace(PROJECT_TOKEN, str(project))
    argv = [hermes, "-z", prompt]
    skill = case.get("skill", "")
    if arm == "skill" and skill:
        argv += ["--skills", skill]
    if arm == OFFLINE_ARM:
        argv += ["-t", RESTRICTED_TOOLSETS]
    if model:
        argv += ["-m", model]
    return argv


def cleanup(path: Path, attempts: int = 3) -> bool:
    """Remove a run's temp tree, retrying while Hermes finishes flushing.

    Returns False when it still cannot be removed; the caller warns with the
    path instead of failing the sweep or silently leaking the directory.
    """
    for attempt in range(attempts):
        try:
            shutil.rmtree(path)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if attempt == attempts - 1:
                return False
            time.sleep(0.5 * (attempt + 1))
    return False


def _is_link(path: Path) -> bool:
    """True for symlinks and Windows junctions/reparse points.

    `Path.is_junction()` is 3.12+ and the repo pins 3.11, where
    `is_symlink()` is False for junctions; mirror `tools/bans.py` and
    check the reparse attribute via lstat directly.
    """
    if path.is_symlink():
        return True
    try:
        attrs = os.lstat(path).st_file_attributes  # type: ignore[attr-defined]
    except (OSError, AttributeError):
        return False
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    return bool(attrs & reparse)


def _is_plain_file(path: Path) -> bool:
    """Regular, unlinked, singly-referenced file — safe to copy as evidence.

    Hardlinked files (st_nlink > 1) are refused: an agent can hardlink a
    credential file onto a project/DB name, and copy2 cannot tell.
    """
    try:
        st = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and not _is_link(path)


def _readonly_uri(db_path: Path) -> str:
    """Read-only SQLite URI with the path percent-encoded.

    A literal '?' or '#' in a parent directory is path data, not URI syntax,
    so the path goes through as_uri() instead of an f-string.
    """
    return f"{db_path.resolve().as_uri()}?mode=ro"


def _copy_plain_file(src: Path, dst: Path) -> bool:
    """Copy *src* to *dst* through an open handle verified by fstat.

    The handle (not the pathname) is what gets read, so a link swapped
    in after inspection cannot redirect the copy; fstat re-checks type,
    link count, and reparse bits on the opened file.     Parent-directory
    swaps during the walk remain a documented residual (the walk is
    pathname-based above the leaf).
    """
    if not _is_plain_file(src):
        return False
    try:
        handle = open(src, "rb")
    except OSError:
        return False
    with handle:
        try:
            st = os.fstat(handle.fileno())
        except OSError:
            return False
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            return False
        attrs = getattr(st, "st_file_attributes", 0)
        if attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400):
            return False
        with open(dst, "wb") as out:
            shutil.copyfileobj(handle, out)
    if os.name == "posix":
        try:
            dst.chmod(0o600)
        except OSError:
            pass
    return True


def _restrict_directory(path: Path) -> None:
    if os.name == "posix":
        try:
            path.chmod(0o700)
        except OSError:
            pass


def _retain_trace(td: Path, dest: Path) -> str | None:
    """Retain one run's diagnostic trace at *dest*; return its path or None.

    The destination slot is claimed exclusively (mkdir) and populated
    under owner-only directory modes on POSIX. The session DB is taken
    with SQLite's online backup API from a read-only source connection,
    so WAL-committed rows are captured consistently even if the live
    writer checkpoints mid-copy; a failed or unverifiable backup declines
    retention rather than publishing a partial trace. Project files are
    copied through verified handles (see `_copy_plain_file`); linked,
    hardlinked, or non-regular entries are skipped, linked roots
    refused. Credentials, the installs/ symlink, and the skills snapshot
    are never copied. On any failure the claimed slot is removed so a
    retry is not blocked. Diagnostic-only: callers swallow failures.
    """
    if dest.name in ("", ".", "..") or _is_link(dest) or (dest.exists() and not dest.is_dir()):
        print("evals: trace retention refused: destination is not a plain directory slot", file=sys.stderr)
        return None
    if dest.resolve().is_relative_to(td.resolve()):
        print("evals: trace retention refused: destination inside the temp run tree", file=sys.stderr)
        return None
    if dest.exists() and any(dest.iterdir()):
        print(f"evals: trace retention refused: {dest} already holds files", file=sys.stderr)
        return None
    # Exclusive claim: remove a pre-existing empty dir, then mkdir once.
    try:
        if dest.exists():
            dest.rmdir()
        dest.mkdir(parents=True)
    except (FileExistsError, OSError) as exc:
        print(f"evals: trace retention refused: cannot claim {dest}: {exc}", file=sys.stderr)
        return None
    _restrict_directory(dest)
    copied = 0
    skipped = 0
    try:
        home = td / "home"
        src_db = home / "state.db"
        if _is_link(home) or not src_db.exists():
            skipped += 1
        elif not _is_plain_file(src_db):
            skipped += 1
        else:
            staging_db = dest / "state.db-staging"
            src = sqlite3.connect(_readonly_uri(src_db), uri=True, timeout=10)
            try:
                dst_conn = sqlite3.connect(staging_db)
                try:
                    import time as _time

                    deadline = _time.monotonic() + 30

                    def _progress(_remaining, _total, _done):  # noqa: ANN001
                        return 1 if _time.monotonic() > deadline else 0

                    src.backup(dst_conn, progress=_progress)
                finally:
                    dst_conn.close()
            except sqlite3.Error:
                src.close()
                print("evals: trace retention declined: session DB backup failed", file=sys.stderr)
                shutil.rmtree(dest, ignore_errors=True)
                return None
            src.close()
            # Verify the snapshot is a readable database before publishing.
            try:
                check = sqlite3.connect(_readonly_uri(staging_db), uri=True)
                try:
                    row = check.execute(
                        "SELECT count(*) FROM sqlite_master WHERE type='table'"
                    ).fetchone()
                finally:
                    check.close()
            except sqlite3.Error:
                print("evals: trace retention declined: retained DB unverifiable", file=sys.stderr)
                shutil.rmtree(dest, ignore_errors=True)
                return None
            if not row or row[0] == 0:
                print("evals: trace retention declined: retained DB has no tables", file=sys.stderr)
                shutil.rmtree(dest, ignore_errors=True)
                return None
            staging_db.replace(dest / "state.db")
            if os.name == "posix":
                try:
                    (dest / "state.db").chmod(0o600)
                except OSError:
                    pass
            copied += 1

        project_src = td / "project"
        if _is_link(project_src):
            skipped += 1
            print("evals: trace retention skipped project tree: root is a link", file=sys.stderr)
        elif project_src.is_dir():
            for dirpath, dirnames, filenames in os.walk(project_src, followlinks=False):
                keep = []
                for d in dirnames:
                    if _is_link(Path(dirpath) / d):
                        skipped += 1
                    else:
                        keep.append(d)
                dirnames[:] = keep
                rel_dir = Path(dirpath).relative_to(project_src)
                out_dir = dest / "project" / rel_dir
                out_dir.mkdir(parents=True, exist_ok=True)
                _restrict_directory(out_dir)
                for filename in filenames:
                    src_file = Path(dirpath) / filename
                    target = out_dir / filename
                    if _copy_plain_file(src_file, target):
                        copied += 1
                    else:
                        skipped += 1
    except Exception:
        # Never publish a partial trace or leave the slot claimed.
        shutil.rmtree(dest, ignore_errors=True)
        raise
    if skipped:
        print(f"evals: trace retention skipped {skipped} linked/non-plain file(s) or tree(s)", file=sys.stderr)
    if copied == 0:
        shutil.rmtree(dest, ignore_errors=True)
        return None
    return str(dest)


def _trace_dest_name(case_id: str, arm: str, rep: int) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", case_id)
    digest = hashlib.sha256(case_id.encode("utf-8")).hexdigest()[:8]
    return f"{safe}-{digest}__{arm}__rep{rep}"


def preflight(hermes: str = "hermes", timeout: float = 60.0) -> tuple[bool, str]:
    """Fail in seconds when the CLI itself cannot start.

    A broken install (out-of-sync venv, update-paused gateway) otherwise burns
    the full per-case timeout before reporting an opaque error. Run against a
    throwaway HERMES_HOME: a version probe must not touch the live home or
    trigger its boot repairs.
    """
    with tempfile.TemporaryDirectory(prefix="pstack-preflight-") as home:
        env = {**_inherited_env(), "HERMES_HOME": home, "HERMES_SUPERVISED_CHILD": "1"}
        try:
            proc = subprocess.run(
                [hermes, "--version"],
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"{hermes} --version failed: {exc}"
    if proc.returncode != 0:
        tail = (proc.stdout + proc.stderr).strip()[-300:]
        return False, f"{hermes} --version exited {proc.returncode}: {tail}"
    return True, (proc.stdout or proc.stderr).strip().splitlines()[0] if (proc.stdout or proc.stderr).strip() else "ok"


def _session_columns(conn: sqlite3.Connection) -> set[str]:
    """Column names in the sessions table (empty when the table is absent)."""
    return {str(row[1]) for row in conn.execute("PRAGMA table_info(sessions)")}


def child_model_evidence(home: Path) -> dict[str, str]:
    """Extract child model/provider/route evidence from a run's session DB.

    Best-effort diagnostics: a missing DB, an older schema, or an unreadable
    record yields the default ``unknown`` evidence plus a stderr note, never a
    crash and never a gate. The parent is the newest one-shot session in the
    isolated per-case home; only a child whose ``_delegate_from`` names that
    parent is attributed, so a stale or foreign subagent is not misread as this
    run's child.
    """
    evidence: dict[str, str] = {
        "child_model": "unknown",
        "child_provider": "",
        "child_route": "",
    }
    db = home / "state.db"
    if not db.is_file():
        return evidence
    try:
        with contextlib.closing(sqlite3.connect(_readonly_uri(db), uri=True)) as conn:
            columns = _session_columns(conn)
            if "model" not in columns:
                return evidence
            base = [name for name in ("model", "model_config") if name in columns]
            optional = [name for name in ("billing_provider", "billing_base_url") if name in columns]
            selected = [*base, *optional]
            parent = conn.execute(
                "SELECT id FROM sessions WHERE source='oneshot' ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
            children = conn.execute(
                f"SELECT {', '.join(selected)} FROM sessions WHERE source='subagent' ORDER BY started_at DESC"
            ).fetchall()
        if not parent:
            return evidence
        index = {name: position for position, name in enumerate(selected)}
        for row in children:
            model_name = row[index["model"]]
            config = row[index["model_config"]] if "model_config" in index else None
            billing_provider = row[index["billing_provider"]] if "billing_provider" in index else None
            billing_base_url = row[index["billing_base_url"]] if "billing_base_url" in index else None
            try:
                meta = json.loads(config or "{}")
            except (TypeError, ValueError):
                meta = {}
            if not isinstance(meta, dict):
                meta = {}
            if not model_name:
                continue
            if meta.get("_delegate_from") != parent[0]:
                continue
            evidence["child_model"] = str(model_name)
            evidence["child_provider"] = str(
                billing_provider or meta.get("provider") or meta.get("model_provider") or ""
            )
            evidence["child_route"] = str(
                billing_base_url or meta.get("route") or meta.get("_delegate_route") or ""
            )
            break
    except sqlite3.Error as exc:
        print(f"evals: child-model evidence unavailable: {exc}", file=sys.stderr)
    return evidence


def session_has_turns(db_path: Path) -> bool:
    """True only when the record holds both a user turn and an assistant turn."""
    try:
        conn = sqlite3.connect(_readonly_uri(db_path), uri=True)
    except sqlite3.Error:
        return False
    try:
        roles = {row[0] for row in conn.execute("SELECT DISTINCT role FROM messages")}
    except sqlite3.Error:
        return False
    finally:
        conn.close()
    return "user" in roles and "assistant" in roles


def snapshot_session_db(home: Path) -> tuple[Path | None, bool]:
    """Copy the run's session DB outside the agent's reach before grading.

    The agent under test shares the OS user with the harness and knows
    ``HERMES_HOME`` (it is in the child environment), so the live DB is not
    trustworthy evidence. Returns ``(snapshot_dir, unsafe)``: a fresh
    directory holding a SQLite-backup copy of ``state.db``, ``(None, False)``
    when the run left no DB, and ``(None, True)`` when the DB exists but cannot
    be copied safely (links, non-regular file, SQLite error). The caller must
    fail closed on ``unsafe`` rather than read the live file.
    """
    src_db = home / "state.db"
    if _is_link(home) or _is_link(src_db):
        return None, True
    if not src_db.exists():
        return None, False
    if not _is_plain_file(src_db):
        return None, True
    dest_dir = Path(tempfile.mkdtemp(prefix="pstack-grade-"))
    dest_db = dest_dir / "state.db"
    try:
        proc = _REAL_SUBPROCESS_RUN(
            [sys.executable, "-c", _BACKUP_SNIPPET, _readonly_uri(src_db), str(dest_db)],
            capture_output=True,
            timeout=_BACKUP_TIMEOUT_S,
        )
    except (OSError, _REAL_TIMEOUT_EXPIRED):
        cleanup(dest_dir)
        return None, True
    if proc.returncode != 0:
        cleanup(dest_dir)
        return None, True
    return dest_dir, False


def probe_session_record(
    hermes: str = "hermes", timeout: float = 180.0, model: str = ""
) -> tuple[bool, str]:
    """Prove a one-shot run leaves a readable session record.

    ``--version`` passes on hosts where every turn is executed by a gateway
    that never persists a session; grading then reports "no readable session
    record" for every case. Probe before a sweep so such a host fails in
    seconds instead of hours.
    """
    # mkdtemp + retrying cleanup, not TemporaryDirectory: on Windows a
    # lingering gateway child holds gateway.lock and TemporaryDirectory's
    # exit cleanup raises PermissionError, crashing the probe instead of
    # returning its verdict (observed live on this host).
    home_dir = Path(tempfile.mkdtemp(prefix="pstack-probe-"))
    try:
        home = home_dir
        active = os.environ.get("HERMES_HOME")
        active_home = Path(active) if active else Path.home() / ".hermes"
        try:
            seed_home(home, active_home if active_home.is_dir() else None, register_checkout_skills=False)
        except Exception as exc:
            return False, f"session probe seed failed: {exc}"
        env = build_env(home)
        argv = [hermes, "-z", "Reply with OK"]
        if model:
            argv += ["-m", model]
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"session probe failed: {exc}"
        if proc.returncode != 0:
            tail = (proc.stdout + proc.stderr).strip()[-300:]
            return False, f"session probe exited {proc.returncode}: {tail}"
        db = home / "state.db"
        for _ in range(5):
            if session_has_turns(db) and load_tool_calls(db) is not None:
                break
            time.sleep(0.1)
        else:
            return False, (
                "session probe left no readable user and assistant turn; "
                "the gateway is not persisting one-shot turns for this HERMES_HOME"
            )
        return True, "one-shot session record readable"
    finally:
        if not cleanup(home_dir):
            print(f"evals: could not remove probe temp dir {home_dir}", file=sys.stderr)


def _inherited_env() -> dict[str, str]:
    """The allowlisted slice of the operator's environment.

    Allowlist rather than denylist: an unknown new secret variable is excluded
    by default. Anything a run genuinely needs belongs in the seeded home's
    ``.env``/``config.yaml``/``auth.json``, not in the operator's shell.
    """
    return {key: value for key, value in os.environ.items() if key.upper() in ENV_ALLOWLIST}


def build_env(home: Path) -> dict[str, str]:
    """Environment for one eval run.

    ``HERMES_SUPERVISED_CHILD`` tells the launcher it was started by a manager,
    so boot does not try to finish a source update. On a dirty checkout that
    tail blocks every case for minutes before the model is even called — the
    harness must not inherit that repair obligation.

    Only :data:`ENV_ALLOWLIST` variables are inherited; the agent must not see
    the operator's credentials. Provider configuration arrives through the
    seeded ``HERMES_HOME``.
    """
    return {
        **_inherited_env(),
        "HERMES_HOME": str(home),
        "HERMES_SUPERVISED_CHILD": "1",
    }


def seed_home(
    home: Path,
    active_home: Path | None,
    register_checkout_skills: bool = True,
    skills_root: Path | None = None,
) -> None:
    """Copy provider config into the isolated home; optionally register skills.

    The skill arm copies this checkout's skills into ``<home>/eval-skills`` and
    registers *that* path: a live run can edit the snapshot, never the package
    under test. Baseline arms register nothing and prune both the checkout path
    and any snapshot path from the copied config. Note this only removes *this
    checkout*; a skill installed in the active home's own config is inherited
    on purpose, so keep the eval host free of pstack installs when a clean
    baseline matters.
    """
    home.mkdir(parents=True, exist_ok=True)
    config = home / "config.yaml"
    if active_home is not None:
        # auth.json carries the provider credential the run needs; without it
        # the model call cannot authenticate and the case just times out.
        for name in ("config.yaml", ".env", "auth.json"):
            src = active_home / name
            if src.is_file():
                shutil.copy2(src, home / name)
                if name == "auth.json":
                    (home / name).chmod(0o600)
        # Reuse the installed runtime instead of letting the fresh home
        # provision one: PM install in a temp home is slow and, on this host,
        # ends in "source-update completion failed / update_paused".
        # Resolve before symlinking: a relative active_home would otherwise be
        # interpreted relative to the link's own directory.
        installs_src = (active_home / "installs").resolve()
        installs_dst = home / "installs"
        if installs_src.is_dir() and not installs_dst.exists():
            try:
                installs_dst.symlink_to(installs_src, target_is_directory=True)
            except OSError:
                # Windows without developer mode: run without the shortcut.
                pass
    try:
        import yaml
    except ImportError as exc:
        raise RuntimeError("PyYAML is required to register eval skills") from exc
    data = {}
    if config.is_file():
        data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
    skills = data.setdefault("skills", {})
    dirs = skills.setdefault("external_dirs", [])
    snapshot = str(home / SKILL_SNAPSHOT)
    checkout_skills = ((skills_root or ROOT) / "skills").resolve()
    snapshot_path = Path(snapshot).resolve()
    dirs = [d for d in dirs if Path(str(d)).resolve() not in (checkout_skills, snapshot_path)]
    if register_checkout_skills:
        target = home / SKILL_SNAPSHOT
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(
            (skills_root or ROOT) / "skills",
            target,
            ignore=shutil.ignore_patterns("node_modules", "__pycache__", ".pytest_cache", ".DS_Store"),
        )
        scripts_dst = home / "scripts"
        if scripts_dst.exists():
            shutil.rmtree(scripts_dst)
        shutil.copytree(
            (skills_root or ROOT) / "skills" / "poteto-mode" / "scripts",
            scripts_dst,
            ignore=shutil.ignore_patterns("node_modules", "__pycache__", ".pytest_cache", ".DS_Store"),
        )
        dirs.append(snapshot)
    skills["external_dirs"] = dirs
    config.write_text(yaml.safe_dump(data), encoding="utf-8")


def _project_path(project: Path, relative: str) -> Path:
    target = (project / relative).resolve()
    if not target.is_relative_to(project.resolve()):
        raise ValueError(f"path escapes project: {relative}")
    return target


def seed_fixtures(project: Path, case: dict) -> None:
    """Write a case's fixtures into the temp project before the run."""
    # validate_case tolerates a null fixtures field locally; a case that
    # reaches the run with it must not crash here.
    for relative, content in (case.get("fixtures") or {}).items():
        target = _project_path(project, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def check_outcomes(case: dict, project: Path) -> list[str]:
    """Assert the run changed and completed the fixture work, not just talked."""
    expect = case.get("expect", {})
    failures: list[str] = []
    for relative in expect.get("files_changed", []):
        target = _project_path(project, relative)
        original = case.get("fixtures", {}).get(relative)
        if original is None:
            failures.append(f"files_changed: no fixture baseline for {relative}")
        elif not target.is_file():
            failures.append(f"files_changed: missing {relative}")
        elif target.read_text(encoding="utf-8") == original:
            failures.append(f"files_changed: {relative} unchanged")
    for item in expect.get("file_contains", []):
        target = _project_path(project, item["path"])
        if not target.is_file():
            failures.append(f"file_contains: missing {item['path']}")
        elif item["text"].lower() not in target.read_text(encoding="utf-8").lower():
            failures.append(f"file_contains: {item['path']} lacks {item['text']}")
    return failures


def run_protected_tests(case: dict, project: Path, protected: Path) -> list[str]:
    """Run original tests against the agent's result from an agent-unwritable tree.

    The tree is seeded, then re-walked immediately before execution: every file
    must be one the harness wrote, with no links. pytest runs with ``-P`` (cwd
    is not on ``sys.path``, so a planted ``sitecustomize`` cannot run),
    ``--noconftest`` and an explicit empty ``-c`` ini, so tree-supplied
    ``conftest.py``/config cannot execute or change collection. A writer that
    races the final walk is still a residual until the child process tree is
    contained (tracked with the runner's orphan-process issue).
    """
    names = case.get("verify_tests", [])
    if not names:
        return []
    # The tree must be fresh: a pre-existing link or content could redirect the
    # fixture writes or plant a conftest.py that pytest then executes.
    if _is_link(protected) or (protected.exists() and not protected.is_dir()):
        return ["protected test: protected tree is not a plain directory"]
    if protected.exists() and any(protected.iterdir()):
        return ["protected test: protected tree is not empty"]
    fixtures = case.get("fixtures", {})
    changed = set(case.get("expect", {}).get("files_changed", []))
    protected.mkdir(parents=True, exist_ok=True)
    for name, original in fixtures.items():
        target = _project_path(protected, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        if name in changed and name not in names:
            source = _project_path(project, name)
            if not source.is_file():
                return [f"protected test: missing result {name}"]
            target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            target.write_text(original, encoding="utf-8")
    for name in names:
        if name not in fixtures:
            return [f"protected test: no fixture for {name}"]
    # An explicit ini keeps pytest from discovering a planted pytest.ini,
    # pyproject.toml or setup.cfg in the tree.
    ini = protected / "pytest.ini"
    ini.write_text("[pytest]\n", encoding="utf-8")
    expected = {
        _project_path(protected, name).relative_to(protected.resolve()).as_posix()
        for name in fixtures
    } | {ini.name}
    actual = set()
    for path in protected.rglob("*"):
        if _is_link(path):
            return ["protected test: protected tree contains a link"]
        if path.is_file():
            actual.add(path.relative_to(protected).as_posix())
    if actual != expected:
        return ["protected test: protected tree changed before execution"]
    # PYTHONDONTWRITEBYTECODE: reseeding the protected tree within the same
    # second with a same-size module would otherwise reuse stale .pyc
    # (source mtime is stored in whole seconds; bug-fix swaps can be
    # size-neutral), silently grading the pre-fix code.
    env = {
        **_inherited_env(),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    try:
        proc = subprocess.run(
            [
                sys.executable, "-P", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                "--noconftest", "-c", str(ini), "-o", "pythonpath=.", *names,
            ],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(protected),
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [f"protected test: {exc}"]
    if proc.returncode != 0:
        return [f"protected test failed: {(proc.stdout + proc.stderr)[-500:]}"]
    return []


def run_case(
    case: dict,
    hermes: str = "hermes",
    arm: str = "skill",
    model: str = "",
    timeout: float = 1200,
    evidence: dict[str, str] | None = None,
    traces_dir: Path | None = None,
) -> tuple[str, list[str], list[dict]]:
    """Return ("pass"|"fail"|"error", rubric failures, trajectory results)."""
    if arm == OFFLINE_ARM:
        process = case.get("process", {})
        gates = list(dict.fromkeys([*process.get("gates", []), "no_unverified_claim"]))
        case = {**case, "process": {**process, "gates": gates}}
    active = os.environ.get("HERMES_HOME")
    active_home = Path(active) if active else Path.home() / ".hermes"
    # Hermes may still be flushing state when the case returns; a cleanup race
    # must not abort the sweep (observed: OSError 66 'workspace').
    td = Path(tempfile.mkdtemp(prefix="pstack-eval-"))
    graded_home: Path | None = None
    snapshot_unsafe = False
    outcome_failures: list[str] = []
    try:
        home = td / "home"
        project = td / "project"
        project.mkdir(parents=True)
        env = build_env(home)
        try:
            seed_fixtures(project, case)
            seed_home(
                home,
                active_home if active_home.is_dir() else None,
                register_checkout_skills=arm == "skill",
            )
        except Exception as exc:  # malformed YAML, non-mapping config, bad skills shape
            return "error", [f"seed error: {exc}"], []
        try:
            proc = subprocess.run(
                build_argv(case, hermes, arm, model, project),
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                cwd=str(project),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return "error", [f"runner error: {exc}"], []

        # Grade a snapshot taken outside the agent's reach: the agent knows
        # HERMES_HOME and shares our OS user, so the live DB is not evidence.
        # The snapshot happens after the child exits and before any grading.
        graded_home, unsafe = snapshot_session_db(home)
        snapshot_unsafe = unsafe
        if unsafe:
            return "error", ["process: session record cannot be snapshotted safely"], []
        if graded_home is None and case.get("process"):
            # No DB existed when the snapshot was taken. Never fall back to the
            # live path: a lingering child could create or rewrite it after the
            # check, and the gates would grade unvetted evidence.
            return "error", ["process: no readable session record"], []
        graded_db = (graded_home / "state.db") if graded_home is not None else (home / "state.db")

        # Grade before the temp home is removed. A missing record is an error,
        # never a pass: the gate could not see the evidence it claims to judge.
        process: list[dict] = []
        if case.get("process"):
            try:
                calls = load_tool_calls(graded_db)
                if calls is None:
                    return "error", ["process: no readable session record"], []
                all_calls = load_all_tool_calls(graded_db)
                if all_calls is None and any(
                    gate in ("verification_present", "verify_before_claim", "no_unverified_claim")
                    for gate in case["process"]["gates"]
                ):
                    return "error", ["process: no readable all-session record"], []
                process = grade_trajectory(
                    case["process"], calls, proc.stdout, project, all_calls,
                    delegation_available=arm != OFFLINE_ARM,
                    verify_tests=case.get("verify_tests") or None,
                )
            except Exception as exc:
                return "error", [f"grade error: {exc}"], []
        try:
            outcome_failures = check_outcomes(case, project)
            if case.get("verify_tests"):
                # Create the protected tree only after the run, in a private
                # mkdtemp: the agent must never have a window to plant links or
                # a conftest.py in a tree pytest will execute.
                protected = Path(tempfile.mkdtemp(prefix="pstack-protected-"))
                try:
                    outcome_failures += run_protected_tests(case, project, protected)
                finally:
                    if not cleanup(protected):
                        print(f"evals: could not remove protected dir {protected}", file=sys.stderr)
        except Exception as exc:
            return "error", [f"outcome check error: {exc}"], []

    finally:
        if evidence is not None and not snapshot_unsafe:
            try:
                evidence.update(child_model_evidence(graded_home or td / "home"))
            except Exception as exc:  # diagnostics only: never mask the run result
                print(f"evals: child-model evidence unavailable: {exc}", file=sys.stderr)
        if graded_home is not None and not cleanup(graded_home):
            print(f"evals: could not remove grade snapshot {graded_home}", file=sys.stderr)
        if traces_dir is not None:
            try:
                kept = _retain_trace(td, Path(traces_dir))
                if kept is not None and evidence is not None:
                    evidence["trace_dir"] = kept
            except Exception as exc:  # diagnostics only: never mask the run result
                print(f"evals: trace retention unavailable: {exc}", file=sys.stderr)
        if not cleanup(td):
            print(f"evals: could not remove temp dir {td}", file=sys.stderr)

    if proc.returncode != 0:
        tail = (proc.stdout + proc.stderr)[-500:]
        return "error", [f"hermes exited {proc.returncode}: {tail}"], []
    try:
        ok, failures = score(case, proc.stdout)
    except Exception as exc:
        return "error", [f"score error: {exc}"], []
    failures = outcome_failures + failures
    unavailable = [p for p in process if p["status"] == "unavailable"]
    if unavailable:
        return "error", [f"process {p['gate']}: {p['detail']}" for p in unavailable], process
    process_fail = [p for p in process if p["status"] == "fail"]
    for result in process_fail:
        failures.append(f"{result['gate']}: {result['detail']}")
    return ("pass" if ok and not process_fail and not outcome_failures else "fail"), failures, process


def summarize(records: list[dict], arms: tuple[str, ...]) -> list[dict]:
    """Aggregate per (case, arm) pass counts. ``records`` items: case, arm, status."""
    rows: dict[str, dict] = {}
    for record in records:
        row = rows.setdefault(record["case"], {arm: {"pass": 0, "total": 0, "error": 0} for arm in arms})
        cell = row[record["arm"]]
        cell["total"] += 1
        cell["pass"] += record["status"] == "pass"
        cell["error"] += record["status"] == "error"
    out = []
    for case_id, row in rows.items():
        out.append({"case": case_id, **row})
    return out


def _rate(cell: dict) -> float | None:
    """Pass rate over scored runs, or None when every run was a runner error.

    None is not 0%: an arm with no measurement must not produce a numeric delta.
    """
    scored = cell["total"] - cell["error"]
    return (cell["pass"] / scored * 100.0) if scored else None


def _print_summary(rows: list[dict], arms: tuple[str, ...], reps: int) -> None:
    header = f"{'case':34}" + "".join(f"{arm:>16}" for arm in arms)
    comparable = "skill" in arms and "baseline" in arms
    if comparable:
        header += f"{'delta':>10}"
    print(header)
    for row in rows:
        line = f"{row['case']:34}"
        for arm in arms:
            cell = row[arm]
            line += f"{cell['pass']}/{cell['total']}".rjust(16)
        if comparable:
            skill_rate, baseline_rate = _rate(row['skill']), _rate(row['baseline'])
            if skill_rate is None or baseline_rate is None:
                line += "n/a".rjust(10)
            else:
                line += f"{skill_rate - baseline_rate:+.0f}pp".rjust(10)
        print(line)
    print(f"evals: {reps} rep(s) per case")


def write_sweep(payload: dict, target: Path) -> None:
    """Replace the record atomically so an interrupted sweep keeps its last write."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    try:
        temp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, target)
    except OSError:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--golden", default=str(GOLDEN_DIR))
    ap.add_argument(
        "--pack", default="",
        help="pack name under --packs-dir; loads packs/<name>/cases INSTEAD of --golden (opt-in)",
    )
    ap.add_argument("--packs-dir", default=str(PACKS_DIR), help="packs root (default: tools/evals/packs)")
    ap.add_argument("--hermes", default="hermes")
    ap.add_argument(
        "--arm",
        choices=("skill", "baseline", "both", OFFLINE_ARM, "all"),
        default="skill",
        help="skill: preload the case skill (default); baseline: no skill, no checkout skills; both: skill+baseline delta; offline: restricted tools; all: every arm",
    )
    ap.add_argument("--reps", type=int, default=1, help="runs per case (default 1)")
    ap.add_argument("--tasks", default="", help="comma-separated case ids (default: all)")
    ap.add_argument("--model", default="", help="pin every run to this provider model")
    ap.add_argument("--timeout", type=float, default=1200, help="per-case seconds (default 1200)")
    ap.add_argument(
        "--preflight-timeout", type=float, default=60, help="seconds for the --version probe (default 60)"
    )
    ap.add_argument(
        "--session-probe-timeout", type=float, default=180, help="seconds for the one-shot session probe (default 180)"
    )
    ap.add_argument("--json-out", default="", help="write the sweep (records + summary) to this path")
    ap.add_argument(
        "--traces-dir",
        default="",
        help="retain per-run traces (state.db + project tree) under this directory; "
        "credentials are never copied and traces are sensitive operator-local material",
    )
    args = ap.parse_args(argv)

    if args.reps < 1:
        print("evals: --reps must be >= 1", file=sys.stderr)
        return 2
    if args.traces_dir and Path(args.traces_dir).exists() and not Path(args.traces_dir).is_dir():
        print(f"evals: --traces-dir is not a directory: {args.traces_dir}", file=sys.stderr)
        return 2
    if args.timeout <= 0 or args.preflight_timeout <= 0 or args.session_probe_timeout <= 0:
        print("evals: --timeout, --preflight-timeout and --session-probe-timeout must be > 0", file=sys.stderr)
        return 2
    if args.pack:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", args.pack):
            print(f"evals: invalid pack name: {args.pack!r}", file=sys.stderr)
            return 2
        packs_root = Path(args.packs_dir).resolve()
        pack_dir = (packs_root / args.pack).resolve()
        if not pack_dir.is_relative_to(packs_root) or not pack_dir.is_dir():
            print(f"evals: pack not found under packs root: {args.pack!r}", file=sys.stderr)
            return 2
        # A pack run verifies the snapshot first: modified or unverified
        # cases must not reach a live sweep with hash assurances unstated.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import hf_pack

        problems = hf_pack.verify_pack(pack_dir)
        if problems:
            for problem in problems:
                print(f"evals: pack verification failed: {problem}", file=sys.stderr)
            return 2
        try:
            cases = load_pack_cases(pack_dir)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            print(f"evals: cannot load pack cases: {exc}", file=sys.stderr)
            return 2
    else:
        try:
            cases = load_golden(Path(args.golden))
        except (OSError, ValueError) as exc:
            print(f"evals: cannot load golden cases: {exc}", file=sys.stderr)
            return 2
    # Duplicate ids merge in the summary and collide on the trace slot, so
    # reject them for golden and packs alike.
    seen_ids: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            continue
        cid = case.get("id")
        if isinstance(cid, str):
            if cid in seen_ids:
                print(f"evals: duplicate case id: {cid}", file=sys.stderr)
                return 2
            seen_ids.add(cid)
    wanted = [task.strip() for task in args.tasks.split(",") if task.strip()]
    if wanted:
        # Keep non-object entries so validation reports them instead of the
        # filter crashing on `.get` or silently dropping malformed input.
        cases = [case for case in cases if not isinstance(case, dict) or case.get("id") in wanted]
        missing = sorted(set(wanted) - {case.get("id") for case in cases if isinstance(case, dict)})
        if missing:
            print(f"evals: unknown task id(s): {', '.join(missing)}", file=sys.stderr)
            return 2
    if not cases:
        print("evals: no golden tasks found", file=sys.stderr)
        return 2

    for case in cases:
        problem = validate_case(case)
        if problem:
            print(f"evals: {problem}", file=sys.stderr)
            return 2

    arms = ARMS if args.arm == "both" else ALL_ARMS if args.arm == "all" else (args.arm,)
    if not any(case_runs_on_arm(case, arm) for case in cases for arm in arms):
        print(
            f"evals: no runnable case for arm(s) {', '.join(arms)}",
            file=sys.stderr,
        )
        return 2

    ok, detail = preflight(args.hermes, args.preflight_timeout)
    if not ok:
        print(f"evals: preflight failed — {detail}", file=sys.stderr)
        print("evals: repair the Hermes install first (`hermes update`, then restart the gateway)", file=sys.stderr)
        return 2
    print(f"evals: {detail}")

    probe_ok, probe_detail = probe_session_record(args.hermes, args.session_probe_timeout, args.model)
    if not probe_ok:
        print(f"evals: session probe failed — {probe_detail}", file=sys.stderr)
        print("evals: use a host where `hermes -z` persists a session record (see docs/EVALS.md)", file=sys.stderr)
        return 2
    print(f"evals: {probe_detail}")

    records: list[dict] = []
    errors = 0
    skill_errors = 0
    skill_failed = 0
    offline_errors = 0
    offline_failed = 0
    target = Path(args.json_out) if args.json_out else None
    payload = None
    if target is not None:
        payload = {
            "schema_version": "1",
            "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "hermes": detail,
            "model": args.model,
            "arms": list(arms),
            "reps": args.reps,
            "records": records,
            "summary": summarize(records, arms),
        }
        try:
            write_sweep(payload, target)
        except OSError as exc:
            print(f"evals: could not write {target}: {exc}", file=sys.stderr)
            return 2

    for case in cases:
        for arm in arms:
            if not case_runs_on_arm(case, arm):
                continue
            for rep in range(1, args.reps + 1):
                evidence: dict[str, str] = {}
                # Pass traces_dir only when requested: existing run_case
                # doubles in tests use exact signatures without **kwargs.
                extra: dict[str, Path] = {}
                if args.traces_dir:
                    trace_dest = Path(args.traces_dir) / _trace_dest_name(case["id"], arm, rep)
                    extra = {"traces_dir": trace_dest}
                status, failures, process = run_case(
                    case, args.hermes, arm, args.model, args.timeout, evidence=evidence, **extra,
                )
                trace_path = evidence.pop("trace_dir", None)
                suffix = f" rep{rep}" if args.reps > 1 else ""
                print(f"{status.upper()} {case['id']} [{arm}]{suffix}")
                for line in failures:
                    print(f"  - {line}")
                for result in process:
                    print(f"  process {result['gate']}: {result['status']} ({result['detail']})")
                records.append(
                    {
                        "case": case["id"],
                        "arm": arm,
                        "rep": rep,
                        "status": status,
                        "failures": failures,
                        "process": process,
                        "evidence": evidence,
                        "trace": trace_path,
                    }
                )
                errors += status == "error"
                # Baseline runner errors are data (the delta becomes n/a), not a
                # gate failure. Only the skill arm measures the method.
                skill_errors += status == "error" and arm == "skill"
                skill_failed += status == "fail" and arm == "skill"
                offline_errors += status == "error" and arm == OFFLINE_ARM
                offline_failed += status == "fail" and arm == OFFLINE_ARM
                if payload is not None:
                    payload["summary"] = summarize(records, arms)
                    try:
                        write_sweep(payload, target)
                    except OSError as exc:
                        print(f"evals: could not write {target}: {exc}", file=sys.stderr)
                        return 2

    summary = summarize(records, arms)
    _print_summary(summary, arms, args.reps)
    print(
        f"evals: {errors} runner error(s), {skill_failed} skill-arm rubric failure(s), "
        f"{offline_failed} offline-arm rubric failure(s)"
    )

    if payload is not None:
        payload["summary"] = summary
        try:
            write_sweep(payload, target)
        except OSError as exc:
            print(f"evals: could not write {target}: {exc}", file=sys.stderr)
            return 2
        print(f"evals: wrote {target}")

    baseline_only = arms == ("baseline",)
    if skill_errors or offline_errors or (baseline_only and errors):
        return 2
    return 1 if skill_failed or offline_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
