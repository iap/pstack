"""dependabot_batch: the maintainer-run Dependabot no-waiver remedy."""

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bans  # noqa: E402
import dependabot_batch  # noqa: E402
import pr_checklist  # noqa: E402

OID_267 = "a" * 40
OID_269 = "b" * 40
REPO = "iap/pstack"
ORIGINAL = "dependabot/uv/master/uv-minor-patch-def"

RAW = [
    {
        "number": 267,
        "title": "bump astral-sh/setup-uv in the actions group",
        "headRefName": "dependabot/github_actions/master/actions-minor-patch-abc",
        "headRefOid": OID_267,
        "url": "https://example/267",
        "baseRefName": "master",
        "author": "dependabot[bot]",
        "headRepo": REPO,
    },
    {
        "number": 269,
        "title": "bump pyyaml in the uv group",
        "headRefName": ORIGINAL,
        "headRefOid": OID_269,
        "url": "https://example/269",
        "baseRefName": "master",
        "author": "dependabot[bot]",
        "headRepo": REPO,
    },
    {
        "number": 100,
        "title": "a human change",
        "headRefName": "feature/thing",
        "headRefOid": "c" * 40,
        "url": "https://example/100",
        "author": "someone",
        "headRepo": REPO,
    },
    {
        "number": 101,
        "title": "fork with a dependabot-looking branch",
        "headRefName": "dependabot/uv/master/uv-minor-patch-xyz",
        "headRefOid": "d" * 40,
        "url": "https://example/101",
        "author": "dependabot[bot]",
        "headRepo": "evil/fork",
    },
    {
        "number": 102,
        "title": "spoofed author on an origin branch",
        "headRefName": "dependabot/uv/master/uv-minor-patch-spoof",
        "headRefOid": "e" * 40,
        "url": "https://example/102",
        "author": "trickster",
        "headRepo": REPO,
    },
]

BATCH_BODY = f"<!-- supersedes: #267@{OID_267} -->"
BATCH_COMMITS = [
    {
        "oid": "f" * 40,
        "messageHeadline": "chore(deps): weekly dependabot batch (1 update)",
        "messageBody": f"- #267@{OID_267} github_actions: bump x",
    }
]


def _batch_view(body=BATCH_BODY, **extra):
    view = {"body": body, "state": "MERGED", "mergedAt": "2026-12-08",
            "baseRefName": "master", "commits": BATCH_COMMITS}
    view.update(extra)
    return view


def _proc(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def _git_env(extra=None, hooks_path=None):
    """Fixture git env: env-level config (overrides global/local) disables
    commit signing and redirects hooksPath, so maintainer global config
    (e.g. commit.gpgsign=true with a bogus key, or a failing hook) cannot
    break real-git fixtures. Callers also pass matching `-c` flags, which
    outrank even the env config."""
    env = {**os.environ}
    env["GIT_CONFIG_COUNT"] = "2"
    env["GIT_CONFIG_KEY_0"] = "commit.gpgsign"
    env["GIT_CONFIG_VALUE_0"] = "false"
    env["GIT_CONFIG_KEY_1"] = "core.hooksPath"
    env["GIT_CONFIG_VALUE_1"] = str(hooks_path) if hooks_path else os.devnull
    if extra:
        env.update(extra)
    return env


_LS_TREE = "git ls-tree -r -t --full-tree --name-only -z HEAD"


def _listing(*paths):
    return (_LS_TREE, _proc(0, "".join(f"{p}\0" for p in paths), ""))


class FakeRunner:
    def __init__(self, mapping):
        self.mapping = mapping
        self.calls = []
        self.kwargs_calls = []

    def __call__(self, cmd, cwd=None, **kwargs):
        self.calls.append(cmd)
        self.kwargs_calls.append(kwargs)
        key = " ".join(cmd)
        for prefix, result in self.mapping:
            if key.startswith(prefix):
                if isinstance(result, list):
                    return result.pop(0)
                return result
        if key.startswith("git remote get-url"):
            return _proc(0, f"https://github.com/{REPO}.git\n", "")
        return _proc(0, "", "")


def _prs():
    return dependabot_batch.parse_prs(json.dumps(RAW), REPO)


def _verification(body):
    return body.split("## Verification", 1)[1].split("## Notes", 1)[0]


def _close_args(**kwargs):
    base = dict(batch_pr=0, prs=[], apply=True, repo=REPO, root=Path("."))
    base.update(kwargs)
    return SimpleNamespace(**base)


def _original(oid=OID_267, head=ORIGINAL, author="dependabot[bot]", repo=REPO, state="OPEN", base="master"):
    return {
        "headRefName": head,
        "state": state,
        "author": {"login": author},
        "headRepository": {"nameWithOwner": repo},
        "headRefOid": oid,
        "baseRefName": base,
    }


def _view_prefix(number=267):
    return f"gh pr view {number} --repo {REPO} --json headRefName,state,author,headRepository,headRefOid,baseRefName"


def _head_prefix(number=267):
    return f"gh pr view {number} --repo {REPO} --json headRefOid"


def _head_state_prefix(number=267):
    return f"gh pr view {number} --repo {REPO} --json state,headRefOid"


def _batch_prefix():
    return f"gh pr view 300 --repo {REPO} --json body,state,mergedAt,baseRefName,commits"


def test_batch_branch():
    assert dependabot_batch.batch_branch("2026-12-08") == "chore/dependabot-batch-2026-12-08"


def test_subprocess_env_binds_gh_to_github(monkeypatch):
    monkeypatch.setenv("GH_HOST", "enterprise.example")
    assert dependabot_batch._subprocess_env()["GH_HOST"] == "github.com"


def test_select_prs_restricts_and_reports_missing():
    prs = _prs()
    selected, missing = dependabot_batch._select_prs(prs, [269, 999])
    assert [pr["number"] for pr in selected] == [269]
    assert missing == [999]
    assert dependabot_batch._select_prs(prs, []) == (prs, [])


def test_parse_prs_keeps_only_genuine_origin_dependabot_prs():
    out = _prs()
    assert [pr["number"] for pr in out] == [267, 269]
    assert out[0]["ecosystem"] == "github_actions"
    assert out[1]["ecosystem"] == "uv"


def test_parse_prs_repo_match_is_case_insensitive():
    out = dependabot_batch.parse_prs(json.dumps(RAW), "IAP/PStack")
    assert [pr["number"] for pr in out] == [267, 269]


def test_parse_prs_accepts_former_repo_name():
    out = dependabot_batch.parse_prs(json.dumps(RAW), "iap/pstack-hermes")
    assert [pr["number"] for pr in out] == [267, 269]


def test_fetch_open_prs_parses_paginated_ndjson():
    ndjson = "\n".join(json.dumps(row) for row in RAW)
    runner = FakeRunner([("gh api --paginate", _proc(0, ndjson, ""))])
    out = dependabot_batch.fetch_open_prs(REPO, runner)
    assert [pr["number"] for pr in out] == [267, 269]


def test_fetch_open_prs_filters_base_branch():
    rows = [dict(RAW[0]), dict(RAW[1], baseRefName="release/0.16")]
    ndjson = "\n".join(json.dumps(row) for row in rows)
    runner = FakeRunner([("gh api --paginate", _proc(0, ndjson, ""))])
    out = dependabot_batch.fetch_open_prs(REPO, runner, base="master")
    assert [pr["number"] for pr in out] == [267]


def test_plan_reports_discovery_failure(capsys):
    runner = FakeRunner([("gh api --paginate", _proc(1, "", "boom"))])
    args = SimpleNamespace(repo=REPO, date="2026-12-08", branch="", base="master")
    assert dependabot_batch.cmd_plan(args, runner) == 2
    assert "boom" in capsys.readouterr().err


def test_prepare_reports_discovery_failure(capsys):
    runner = FakeRunner([("gh api --paginate", _proc(1, "", "boom"))])
    args = SimpleNamespace(
        repo=REPO, root=Path("."), date="2026-12-08", base="master",
        branch="", push=False, create_pr=False, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 2
    assert "boom" in capsys.readouterr().err


def test_supersedes_marker_records_heads():
    marker = dependabot_batch.supersedes_marker(_prs())
    assert dependabot_batch.superseded_from_body(marker) == [(267, OID_267), (269, OID_269)]
    assert dependabot_batch.superseded_from_body("nothing here") == []


def test_batch_title_pluralization():
    assert (
        dependabot_batch.batch_title(_prs())
        == "chore(deps): weekly dependabot batch (2 updates)"
    )
    assert (
        dependabot_batch.batch_title(_prs()[:1])
        == "chore(deps): weekly dependabot batch (1 update)"
    )


def test_tail_keeps_last_lines():
    assert dependabot_batch.tail("\n".join(str(i) for i in range(20)), 3) == "17\n18\n19"
    assert dependabot_batch.tail("", 3) == "n/a"


def test_batch_body_checks_only_gates_that_ran():
    body = dependabot_batch.batch_body(
        _prs(),
        {
            "ruff": "All checks passed!",
            "pytest": "502 passed",
            "validate": "static: PASS; gold manifest: PASS; gold load: PASS",
            "scanner": "scanner-clean invariants: OK",
        },
        poteto_touched=False,
        skipped=False,
    )
    assert "- [x] `uv run --frozen ruff check tools`" in body
    assert "- [x] `uv run --frozen pytest -q`" in body
    assert "#267" in body and "#269" in body
    assert dependabot_batch.superseded_from_body(body) == [(267, OID_267), (269, OID_269)]
    assert pr_checklist.check_box_evidence(_verification(body)) == []


def test_batch_body_marks_package_surface_and_doctor():
    body = dependabot_batch.batch_body(
        _prs(),
        {"ruff": "ok", "pytest": "ok", "validate": "ok", "scanner": "ok"},
        poteto_touched=True,
        skipped=False,
        package_touched=True,
        tooling_touched=False,
    )
    assert "- [x] package" in body
    assert "- [ ] tooling" in body
    assert "not run - package surface changed" in body


def test_batch_body_skip_gates_leaves_boxes_unchecked():
    body = dependabot_batch.batch_body(_prs(), {}, poteto_touched=False, skipped=True)
    assert "- [ ] `uv run --frozen ruff check tools`" in body
    assert "not run (--skip-gates)" in body
    assert "- [x] `uv run --frozen ruff check tools`" not in body


def _prepare_create_sequence(create_result):
    ndjson = "\n".join(json.dumps(row) for row in RAW)
    base = "1" * 40
    tip = "2" * 40
    gate_stubs = [(f"{' '.join(cmd)}", _proc(0, "ok", "")) for _name, cmd, _cwd in dependabot_batch.GATE_COMMANDS]
    return FakeRunner(
        [
            ("gh api --paginate", _proc(0, ndjson, "")),
            ("git status --porcelain", _proc(0, "", "")),
            ("git fetch origin --prune", _proc(0, "", "")),
            ("git fetch --no-prune --no-prune-tags origin dependabot/", _proc(0, "", "")),
            ("git rev-parse --verify --quiet refs/heads/", _proc(1, "", "")),
            ("git rev-parse --verify --quiet refs/remotes/origin/", _proc(1, "", "")),
            ("git switch -c ", _proc(0, "", "")),
            (
                "git rev-parse HEAD",
                [
                    _proc(0, base + "\n"),
                    _proc(0, base + "\n"),
                    _proc(0, tip + "\n"),
                    _proc(0, tip + "\n"),
                    _proc(0, tip + "\n"),
                    _proc(0, tip + "\n"),
                    _proc(0, tip + "\n"),
                ],
            ),
            ("git rev-parse FETCH_HEAD", [_proc(0, OID_267 + "\n"), _proc(0, OID_269 + "\n")]),
            ("git merge --squash ", _proc(0, "", "")),
            ("git diff --cached --quiet", _proc(1, "", "")),
            ("git commit -m temp: batch", _proc(0, "", "")),
            ("git update-ref ", _proc(0, "", "")),
            ("git reset --soft ", _proc(0, "", "")),
            ("git commit -m chore(deps): weekly dependabot batch", _proc(0, "", "")),
            ("git rev-parse HEAD", _proc(0, tip + "\n")),
            *gate_stubs,
            ("git rev-parse --git-path", _proc(0, ".git\n", "")),
            ("git push --no-follow-tags", _proc(0, "", "")),
            ("git branch --set-upstream-to", _proc(0, "", "")),
            ("gh pr create", create_result),
        ]
    ), base, tip


def test_prepare_create_pr_verifies_head_matches_gated_tip(capsys, tmp_path):
    runner, _base, tip = _prepare_create_sequence(
        _proc(0, f"https://github.com/{REPO}/pull/400\n", "")
    )
    runner.mapping.append(
        ("gh pr view 400 --repo", _proc(0, json.dumps({"headRefOid": "9" * 40}), ""))
    )
    args = SimpleNamespace(
        repo=REPO, root=tmp_path, date="2026-12-08", base="master",
        branch="", push=True, create_pr=True, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 1
    assert "!= gated" in capsys.readouterr().err


def test_prepare_create_pr_failure_prints_manual_command(capsys, tmp_path):
    runner, _base, _tip = _prepare_create_sequence(_proc(1, "", "boom"))
    args = SimpleNamespace(
        repo=REPO, root=tmp_path, date="2026-12-08", base="master",
        branch="", push=True, create_pr=True, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 2
    err = capsys.readouterr().err
    assert "push succeeded" in err
    assert "gh pr create" in err


def test_prepare_refuses_create_pr_with_skipped_gates():
    runner = FakeRunner([])
    args = SimpleNamespace(
        skip_gates=True, create_pr=True, repo=REPO, root=Path("."),
        date="2026-12-08", base="master", branch="", push=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 2
    assert runner.calls == []


def test_close_refuses_batch_when_body_swapped_after_merge():
    swapped = _batch_view(body=f"<!-- supersedes: #269@{'d' * 40} -->")
    runner = FakeRunner([(_batch_prefix(), _proc(0, json.dumps(swapped), ""))])

    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert not any("gh pr close" in line for line in joined)


def test_close_skips_retargeted_original():
    runner = FakeRunner(
        [
            (_batch_prefix(), _proc(0, json.dumps(_batch_view()), "")),
            (
                _view_prefix(),
                _proc(0, json.dumps(_original(base="release/1.x")), ""),
            ),
        ]
    )

    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert not any("gh pr close" in line for line in joined)
    assert not any("--delete" in line for line in joined)


def test_close_refuses_delete_when_pr_reopened():
    runner = FakeRunner(
        [
            (_batch_prefix(), _proc(0, json.dumps(_batch_view()), "")),
            (_view_prefix(), _proc(0, json.dumps(_original(state="OPEN")), "")),
            (f"gh pr close 267 --repo {REPO}", _proc(0, "", "")),
            (_head_prefix(), _proc(0, json.dumps({"headRefOid": OID_267}), "")),
            (
                _head_state_prefix(),
                _proc(0, json.dumps({"headRefOid": OID_267, "state": "OPEN"}), ""),
            ),
        ]
    )

    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert not any("--delete" in line for line in joined)


def test_repo_from_remote_rejects_lookalike_hosts():
    assert dependabot_batch._repo_from_remote(f"https://evilgithub.com/{REPO}.git") == ""
    assert dependabot_batch._repo_from_remote(f"https://evil.example/github.com/{REPO}") == ""
    assert dependabot_batch._repo_from_remote(f"ssh://git@github.com/{REPO}") == REPO


def test_subprocess_env_strips_terminal_overrides(monkeypatch):
    for var in ("GH_FORCE_TTY", "CLICOLOR_FORCE", "FORCE_COLOR", "CLICOLOR"):
        monkeypatch.setenv(var, "1")
    for var in bans._GIT_ENV_OVERRIDES:
        monkeypatch.setenv(var, "/elsewhere")
    for var in ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "GIT_CONFIG_PARAMETERS"):
        monkeypatch.setenv(var, "url.x.insteadOf")

    env = dependabot_batch._subprocess_env()

    for var in (
        "GH_FORCE_TTY", "CLICOLOR_FORCE", "FORCE_COLOR", "CLICOLOR",
        "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0",
        "GIT_CONFIG_PARAMETERS", *bans._GIT_ENV_OVERRIDES,
    ):
        assert var not in env
    assert env["NO_COLOR"] == "1"
    assert env["GH_PAGER"] == ""


def test_run_returns_124_on_timeout():
    # Probe/read-only policy (default): timeout is rc124 data, not an exception.
    assert dependabot_batch.RUN_TIMEOUT_SECONDS == 120
    cmd = [sys.executable, "-c", "import time; time.sleep(5)"]
    start = time.monotonic()
    proc = dependabot_batch.run(cmd, timeout=1)

    assert time.monotonic() - start < 4
    assert proc.returncode == 124
    assert proc.args == cmd
    assert proc.stdout == ""
    assert "timed out after 1s" in proc.stderr


def test_run_mutation_timeout_raises():
    cmd = [sys.executable, "-c", "import time; time.sleep(5)"]
    start = time.monotonic()
    with pytest.raises(dependabot_batch.RunTimeoutError) as excinfo:
        dependabot_batch.run_mutation(cmd, timeout=1)

    assert time.monotonic() - start < 4
    assert excinfo.value.cmd == cmd
    assert excinfo.value.timeout == 1
    assert "timed out after 1s" in str(excinfo.value)
    assert isinstance(excinfo.value, RuntimeError)


@pytest.mark.skipif(sys.platform == "win32", reason="process-group kill is POSIX-only")
def test_run_kills_grandchild_holding_stdout():
    # Grandchild inherits the capture pipe and outlives the direct child;
    # the timeout must kill the group and return instead of hanging on drain.
    code = (
        "import subprocess, sys, time; "
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)']); "
        "time.sleep(10)"
    )
    start = time.monotonic()
    proc = dependabot_batch.run([sys.executable, "-c", code], timeout=1)

    assert time.monotonic() - start < 8
    assert proc.returncode == 124


@pytest.mark.skipif(sys.platform != "win32", reason="taskkill tree termination is Windows-only")
def test_run_kills_windows_tree_holding_stdout():
    # Grandchild inherits the capture pipe; taskkill /T must end the whole
    # tree so run() returns rc124 instead of blocking on drain.
    code = (
        "import subprocess, sys, time; "
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)']); "
        "time.sleep(10)"
    )
    start = time.monotonic()
    proc = dependabot_batch.run([sys.executable, "-c", code], timeout=2)

    assert time.monotonic() - start < 12
    assert proc.returncode == 124


def test_run_still_works_without_timeout():
    proc = dependabot_batch.run([sys.executable, "-c", "print('ok')"])

    assert proc.returncode == 0
    assert proc.stdout.strip() == "ok"


@pytest.mark.skipif(sys.platform != "win32", reason="taskkill path is Windows-only")
def test_kill_process_tree_uses_absolute_system_taskkill(tmp_path, monkeypatch):
    # A checkout-supplied taskkill.exe must never be picked up via PATH/CWD:
    # only %SystemRoot%\System32\taskkill.exe is invoked.
    system32 = tmp_path / "System32"
    system32.mkdir()
    fake = system32 / "taskkill.exe"
    fake.write_bytes(b"")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    calls = []
    monkeypatch.setattr(
        dependabot_batch.subprocess,
        "run",
        lambda cmd, **kw: calls.append(cmd),
    )

    class FakeProc:
        pid = 424242

        def kill(self):
            pass  # direct kill is the documented fallback after taskkill

    dependabot_batch._kill_process_tree(FakeProc())

    assert calls and calls[0][0] == str(fake)
    assert calls[0][1:] == ["/PID", "424242", "/T", "/F"]


@pytest.mark.skipif(sys.platform != "win32", reason="taskkill path is Windows-only")
def test_kill_process_tree_skips_taskkill_when_system_binary_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("SystemRoot", str(tmp_path))  # no System32\taskkill.exe
    calls = []
    monkeypatch.setattr(
        dependabot_batch.subprocess,
        "run",
        lambda cmd, **kw: calls.append(cmd),
    )
    killed = []

    class FakeProc:
        pid = 424242

        def kill(self):
            killed.append(self.pid)

    dependabot_batch._kill_process_tree(FakeProc())

    assert calls == []
    assert killed == [424242]


@pytest.mark.skipif(sys.platform == "win32", reason="setsid is POSIX-only")
def test_run_posix_child_is_session_leader_with_own_group():
    # setsid + TIOCSCTTY steal: child leads its own session/group (killpg
    # targets exactly its tree) while retaining controlling-tty access
    # for interactive SSH passphrase prompts.
    code = (
        "import os; "
        "print(os.getpid()); print(os.getpgrp()); print(os.getsid(0))"
    )
    proc = dependabot_batch.run([sys.executable, "-c", code], timeout=10)
    pid, pgid, sid = (int(x) for x in proc.stdout.split())
    assert pgid == pid
    assert sid == pid


def test_sigint_handler_terminates_active_child_tree(monkeypatch):
    killed = []

    class FakeProc:
        pid = 424242

        def poll(self):
            return None

    monkeypatch.setattr(dependabot_batch, "_ACTIVE_PROC", FakeProc())
    monkeypatch.setattr(
        dependabot_batch, "_kill_process_tree", lambda p: killed.append(p.pid)
    )
    kills = []
    monkeypatch.setattr(
        dependabot_batch.os, "kill", lambda pid, sig: kills.append((pid, sig))
    )
    restored = []
    monkeypatch.setattr(
        dependabot_batch.signal,
        "signal",
        lambda sig, handler: restored.append((sig, handler)),
    )

    dependabot_batch._handle_sigint(signal.SIGINT, None)

    assert killed == [424242]
    assert restored == [(signal.SIGINT, signal.SIG_DFL)]
    assert kills == [(os.getpid(), signal.SIGINT)]


def test_run_registers_and_clears_active_proc():

    seen = []

    def probe():
        for _ in range(100):
            if dependabot_batch._ACTIVE_PROC is not None:
                seen.append(dependabot_batch._ACTIVE_PROC)
                return
            time.sleep(0.02)

    t = threading.Thread(target=probe)
    t.start()
    dependabot_batch.run([sys.executable, "-c", "import time; time.sleep(1)"], timeout=5)
    t.join(timeout=5)

    assert seen, "active proc was never registered during run()"
    assert dependabot_batch._ACTIVE_PROC is None



def test_close_refuses_unmerged_batch_before_any_action():
    body = {"body": BATCH_BODY, "state": "OPEN", "mergedAt": None}
    runner = FakeRunner(
        [
            (
                _batch_prefix(),
                _proc(0, json.dumps(body), ""),
            ),
        ]
    )
    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert not any("gh pr close" in line for line in joined)
    assert not any("--delete" in line for line in joined)


def test_close_after_merge_closes_and_deletes():
    batch = _batch_view()
    runner = FakeRunner(
        [
            (
                _batch_prefix(),
                _proc(0, json.dumps(batch), ""),
            ),
            (_view_prefix(), _proc(0, json.dumps(_original()), "")),
            (f"gh pr close 267 --repo {REPO}", _proc(0, "", "")),
            (_head_prefix(), _proc(0, json.dumps({"headRefOid": OID_267}), "")),
            (
                _head_state_prefix(),
                _proc(0, json.dumps({"headRefOid": OID_267, "state": "CLOSED"}), ""),
            ),
            (
                f"git push --no-follow-tags --force-with-lease=refs/heads/{ORIGINAL}:{OID_267} "
                f"origin --delete refs/heads/{ORIGINAL}",
                _proc(0, "", ""),
            ),
        ]
    )
    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 0
    joined = [" ".join(call) for call in runner.calls]
    assert any("gh pr close 267" in line for line in joined)
    assert any("--force-with-lease" in line and "--delete" in line for line in joined)


def test_close_reports_a_failed_delete():
    batch = _batch_view()
    runner = FakeRunner(
        [
            (
                _batch_prefix(),
                _proc(0, json.dumps(batch), ""),
            ),
            (_view_prefix(), _proc(0, json.dumps(_original()), "")),
            (f"gh pr close 267 --repo {REPO}", _proc(0, "", "")),
            (_head_prefix(), _proc(0, json.dumps({"headRefOid": OID_267}), "")),
            (
                _head_state_prefix(),
                _proc(0, json.dumps({"headRefOid": OID_267, "state": "CLOSED"}), ""),
            ),
            (
                f"git push --no-follow-tags --force-with-lease=refs/heads/{ORIGINAL}:{OID_267} "
                f"origin --delete refs/heads/{ORIGINAL}",
                _proc(1, "", "stale info"),
            ),
        ]
    )
    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 1


def test_identity_accepts_rest_and_gh_bot_logins():
    assert dependabot_batch._identity_ok(_original(author="dependabot[bot]"), REPO)
    assert dependabot_batch._identity_ok(_original(author="app/dependabot"), REPO)
    assert not dependabot_batch._identity_ok(_original(author="app/human"), REPO)
    # Cleanup alias: former-name metadata/argument names the same repo.
    assert dependabot_batch._identity_ok(_original(repo="iap/pstack-hermes"), REPO)
    assert dependabot_batch._identity_ok(_original(), "iap/pstack-hermes")
    assert not dependabot_batch._identity_ok(_original(repo="evil/fork"), REPO)


def test_repo_from_remote_parses_github_urls():
    assert dependabot_batch._repo_from_remote(f"https://github.com/{REPO}.git") == REPO
    assert dependabot_batch._repo_from_remote(f"git@github.com:{REPO}.git") == REPO
    assert dependabot_batch._repo_from_remote(f"ssh://git@github.com/{REPO}") == REPO
    assert dependabot_batch._repo_from_remote("https://example.com/x/y.git") == ""


def test_origin_mismatch_diagnostic_omits_credentials():
    runner = FakeRunner(
        [
            (
                "git remote get-url",
                _proc(0, "https://user:secret@github.com/other/repo.git\n", ""),
            ),
        ]
    )
    message = ""
    try:
        dependabot_batch._require_origin_repo(Path("."), REPO, runner)
    except RuntimeError as exc:
        message = str(exc)
    assert "secret" not in message
    assert "other/repo" in message


def test_origin_refuses_when_a_later_fetch_url_mismatches():
    # Regression: _all_match used to return repos[0] on mismatch, so a
    # multi-URL origin whose FIRST URL matched --repo passed while a later
    # fetch URL pointed at another repository.
    runner = FakeRunner(
        [
            (
                "git remote get-url",
                _proc(
                    0,
                    f"https://github.com/{REPO}.git\n"
                    "https://github.com/evil/repo.git\n",
                    "",
                ),
            ),
        ]
    )
    message = ""
    try:
        dependabot_batch._require_origin_repo(Path("."), REPO, runner)
    except RuntimeError as exc:
        message = str(exc)
    assert "origin does not match" in message
    assert "evil/repo" in message


def test_origin_refuses_when_a_later_push_url_mismatches():
    runner = FakeRunner(
        [
            (
                "git remote get-url --push",
                _proc(
                    0,
                    f"https://github.com/{REPO}.git\n"
                    "https://github.com/evil/repo.git\n",
                    "",
                ),
            ),
            ("git remote get-url", _proc(0, f"https://github.com/{REPO}.git\n", "")),
        ]
    )
    with pytest.raises(RuntimeError, match="origin does not match"):
        dependabot_batch._require_origin_repo(Path("."), REPO, runner)


def test_origin_accepts_repeated_matching_urls():
    runner = FakeRunner(
        [
            (
                "git remote get-url",
                _proc(
                    0,
                    f"https://github.com/{REPO}.git\n"
                    f"git@github.com:{REPO}.git\n",
                    "",
                ),
            ),
        ]
    )
    dependabot_batch._require_origin_repo(Path("."), REPO, runner)  # no raise


def test_origin_accepts_former_repo_name_remote():
    # Pre-rename clones keep origin=iap/pstack-hermes until migrated; the
    # alias must satisfy _require_origin_repo against the iap/pstack default.
    runner = FakeRunner(
        [
            (
                "git remote get-url",
                _proc(0, "https://github.com/iap/pstack-hermes.git\n", ""),
            ),
        ]
    )
    dependabot_batch._require_origin_repo(Path("."), REPO, runner)  # no raise


def test_prepare_refuses_a_mismatched_origin_remote(capsys):
    ndjson = "\n".join(json.dumps(row) for row in RAW)
    runner = FakeRunner(
        [
            ("gh api --paginate", _proc(0, ndjson, "")),
            ("git status --porcelain", _proc(0, "", "")),
            (
                "git remote get-url",
                _proc(0, "https://github.com/other/repo.git\n", ""),
            ),
        ]
    )
    args = SimpleNamespace(
        repo=REPO, root=Path("."), date="2026-12-08", base="master",
        branch="", push=False, create_pr=False, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 2
    assert "origin does not match" in capsys.readouterr().err
    assert not any("git fetch origin --prune" in " ".join(c) for c in runner.calls)


def test_main_reports_a_missing_executable(monkeypatch, capsys):
    def boom(args):
        raise FileNotFoundError("gh")

    monkeypatch.setattr(dependabot_batch, "cmd_plan", boom)
    assert dependabot_batch.main(["plan"]) == 2
    assert "cannot run" in capsys.readouterr().err


def test_close_reopens_when_the_head_moves_during_close(capsys):
    batch = _batch_view()
    moved = "f" * 40
    runner = FakeRunner(
        [
            (
                _batch_prefix(),
                _proc(0, json.dumps(batch), ""),
            ),
            (_view_prefix(), _proc(0, json.dumps(_original()), "")),
            (f"gh pr close 267 --repo {REPO}", _proc(0, "", "")),
            (_head_prefix(), _proc(0, json.dumps({"headRefOid": moved}), "")),
            (
                _head_state_prefix(),
                _proc(0, json.dumps({"headRefOid": moved, "state": "CLOSED"}), ""),
            ),
            (f"gh pr reopen 267 --repo {REPO}", _proc(0, "", "")),
        ]
    )
    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert any("gh pr reopen 267" in line for line in joined)
    assert not any("--delete" in line for line in joined)
    assert "reopened" in capsys.readouterr().err


def test_close_reports_an_unverifiable_head_after_close(capsys):
    batch = _batch_view()
    runner = FakeRunner(
        [
            (
                _batch_prefix(),
                _proc(0, json.dumps(batch), ""),
            ),
            (_view_prefix(), _proc(0, json.dumps(_original()), "")),
            (f"gh pr close 267 --repo {REPO}", _proc(0, "", "")),
            (_head_prefix(), _proc(1, "", "boom")),
            (_head_state_prefix(), _proc(1, "", "boom")),
        ]
    )
    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert not any("--delete" in line for line in joined)
    assert "unverifiable after close" in capsys.readouterr().err


def test_close_reopens_when_the_delete_lease_sees_a_late_change(capsys):
    batch = _batch_view()
    moved = "f" * 40
    runner = FakeRunner(
        [
            (
                _batch_prefix(),
                _proc(0, json.dumps(batch), ""),
            ),
            (_view_prefix(), _proc(0, json.dumps(_original()), "")),
            (f"gh pr close 267 --repo {REPO}", _proc(0, "", "")),
            (
                _head_prefix(),
                [
                    _proc(0, json.dumps({"headRefOid": OID_267}), ""),
                    _proc(0, json.dumps({"headRefOid": moved}), ""),
                ],
            ),
            (
                _head_state_prefix(),
                _proc(0, json.dumps({"headRefOid": OID_267, "state": "CLOSED"}), ""),
            ),
            (
                f"git push --no-follow-tags --force-with-lease=refs/heads/{ORIGINAL}:{OID_267} "
                f"origin --delete refs/heads/{ORIGINAL}",
                _proc(1, "", "stale info"),
            ),
            (f"gh pr reopen 267 --repo {REPO}", _proc(0, "", "")),
        ]
    )
    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert any("gh pr reopen 267" in line for line in joined)
    assert "PR reopened" in capsys.readouterr().err


def test_close_does_not_reopen_a_pr_closed_by_another_actor(capsys):
    batch = _batch_view()
    runner = FakeRunner(
        [
            (
                _batch_prefix(),
                _proc(0, json.dumps(batch), ""),
            ),
            (_view_prefix(), _proc(0, json.dumps(_original()), "")),
            (
                f"gh pr close 267 --repo {REPO}",
                _proc(0, "", "Pull request #267 is already closed\n"),
            ),
        ]
    )
    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert not any("gh pr reopen" in line for line in joined)
    assert not any("--delete" in line for line in joined)
    assert "another actor" in capsys.readouterr().err


def test_close_completes_an_already_closed_pr_with_an_absent_branch():
    batch = _batch_view()
    runner = FakeRunner(
        [
            (
                _batch_prefix(),
                _proc(0, json.dumps(batch), ""),
            ),
            (_view_prefix(), _proc(0, json.dumps(_original(state="CLOSED")), "")),
            (
                _head_state_prefix(),
                _proc(0, json.dumps({"headRefOid": OID_267, "state": "CLOSED"}), ""),
            ),
            (f"git ls-remote --heads origin {ORIGINAL}", _proc(0, "", "")),
        ]
    )
    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 0
    assert not any("--delete" in " ".join(call) for call in runner.calls)


def test_close_reports_a_failed_delete_for_an_already_closed_pr(capsys):
    batch = _batch_view()
    runner = FakeRunner(
        [
            (
                _batch_prefix(),
                _proc(0, json.dumps(batch), ""),
            ),
            (_view_prefix(), _proc(0, json.dumps(_original(state="CLOSED")), "")),
            (
                _head_state_prefix(),
                _proc(0, json.dumps({"headRefOid": OID_267, "state": "CLOSED"}), ""),
            ),
            (
                f"git ls-remote --heads origin {ORIGINAL}",
                _proc(0, f"abc\trefs/heads/{ORIGINAL}\n", ""),
            ),
            (
                f"git push --no-follow-tags --force-with-lease=refs/heads/{ORIGINAL}:{OID_267} "
                f"origin --delete refs/heads/{ORIGINAL}",
                _proc(1, "", "stale info"),
            ),
        ]
    )
    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert not any("gh pr close" in line for line in joined)
    assert "already closed" in capsys.readouterr().err


def test_close_reports_a_failed_lookup():
    batch = _batch_view()
    runner = FakeRunner(
        [
            (
                _batch_prefix(),
                _proc(0, json.dumps(batch), ""),
            ),
            (_view_prefix(), _proc(1, "", "not found")),
        ]
    )
    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 1


def test_close_apply_without_batch_is_refused():
    runner = FakeRunner([])
    assert dependabot_batch.cmd_close(_close_args(prs=[267]), runner) == 2
    assert runner.calls == []


def test_close_skips_a_non_origin_dependabot_pr():
    batch = _batch_view()
    fork = _original(repo="evil/fork")
    runner = FakeRunner(
        [
            (
                _batch_prefix(),
                _proc(0, json.dumps(batch), ""),
            ),
            (_view_prefix(), _proc(0, json.dumps(fork), "")),
        ]
    )
    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert not any("gh pr close" in line for line in joined)
    assert not any("--delete" in line for line in joined)


def test_close_leaves_a_moved_head_open():
    batch = _batch_view()
    moved = _original(oid="f" * 40)
    runner = FakeRunner(
        [
            (
                _batch_prefix(),
                _proc(0, json.dumps(batch), ""),
            ),
            (_view_prefix(), _proc(0, json.dumps(moved), "")),
        ]
    )
    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert not any("gh pr close" in line for line in joined)
    assert not any("--delete" in line for line in joined)


def test_close_rejects_prs_not_listed_by_the_batch():
    batch = _batch_view()
    runner = FakeRunner(
        [
            (
                _batch_prefix(),
                _proc(0, json.dumps(batch), ""),
            ),
        ]
    )
    assert dependabot_batch.cmd_close(_close_args(batch_pr=300, prs=[999]), runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert not any("gh pr close" in line for line in joined)


def test_prepare_refuses_discovery_without_head_oid(capsys):
    row = {
        "number": 267, "title": "x", "headRefName": "dependabot/uv/x",
        "headRefOid": "", "baseRefName": "master", "url": "u",
        "author": "dependabot[bot]", "headRepo": REPO,
    }
    runner = FakeRunner(
        [
            ("gh api --paginate", _proc(0, json.dumps(row), "")),
            ("git rev-parse --verify --quiet refs/heads/", _proc(1, "", "")),
            ("git rev-parse --verify --quiet refs/remotes/origin/", _proc(1, "", "")),
        ]
    )
    args = SimpleNamespace(
        repo=REPO, root=Path("."), date="2026-12-08", base="master",
        branch="", push=False, create_pr=False, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 1
    assert "has no head OID" in capsys.readouterr().err
    assert not any("git merge --squash" in " ".join(call) for call in runner.calls)
    assert not any("--hard" in " ".join(call) for call in runner.calls)


def test_prepare_refuses_a_published_branch_without_a_local_counterpart(capsys):
    ndjson = "\n".join(json.dumps(row) for row in RAW)
    runner = FakeRunner(
        [
            ("gh api --paginate", _proc(0, ndjson, "")),
            ("git status --porcelain", _proc(0, "", "")),
            ("git fetch origin --prune", _proc(0, "", "")),
            ("git rev-parse --verify --quiet refs/heads/", _proc(1, "", "")),
            ("git rev-parse --verify --quiet refs/remotes/origin/", _proc(0, "abc\n", "")),
        ]
    )
    args = SimpleNamespace(
        repo=REPO, root=Path("."), date="2026-12-08", base="master",
        branch="", push=False, create_pr=False, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 2
    assert "already pushed" in capsys.readouterr().err
    assert not any("git switch" in " ".join(call) for call in runner.calls)


def test_prepare_restores_the_owned_tip_when_the_final_commit_fails(capsys):
    ndjson = "\n".join(json.dumps(row) for row in RAW)
    branch = "chore/dependabot-batch-2026-12-08"
    base, tip1, tip2 = "1" * 40, "2" * 40, "3" * 40
    runner = FakeRunner(
        [
            ("gh api --paginate", _proc(0, ndjson, "")),
            ("git status --porcelain", _proc(0, "", "")),
            ("git fetch origin --prune", _proc(0, "", "")),
            ("git fetch --no-prune --no-prune-tags origin dependabot/", _proc(0, "", "")),
            ("git rev-parse --verify --quiet refs/heads/", _proc(1, "", "")),
            ("git rev-parse --verify --quiet refs/remotes/origin/", _proc(1, "", "")),
            ("git switch -c ", _proc(0, "", "")),
            (
                "git rev-parse HEAD",
                [
                    _proc(0, base + "\n"),
                    _proc(0, tip1 + "\n"),
                    _proc(0, tip2 + "\n"),
                    _proc(0, tip2 + "\n"),
                    _proc(0, tip2 + "\n"),
                ],
            ),
            (
                "git rev-parse FETCH_HEAD",
                [_proc(0, OID_267 + "\n"), _proc(0, OID_269 + "\n")],
            ),
            ("git merge --squash ", _proc(0, "", "")),
            ("git diff --cached --quiet", _proc(1, "", "")),
            ("git commit -m temp: batch", _proc(0, "", "")),
            (f"git reset --soft {base}", _proc(0, "", "")),
            (
                "git commit -m chore(deps): weekly dependabot batch",
                _proc(1, "", "hook failed"),
            ),
            ("git reset --soft " + tip2, _proc(0, "", "")),
        ]
    )
    args = SimpleNamespace(
        repo=REPO, root=Path("."), date="2026-12-08", base="master",
        branch="", push=False, create_pr=False, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert f"git reset --soft {base}" in joined
    assert f"git reset --soft {tip2}" in joined
    assert f"git update-ref refs/dependabot-batch/{branch} {tip2}" in joined
    assert "final batch commit failed" in capsys.readouterr().err


def test_prepare_cleans_up_when_a_temp_commit_fails(capsys):
    ndjson = "\n".join(json.dumps(row) for row in RAW)
    branch = "chore/dependabot-batch-2026-12-08"
    base = "1" * 40
    runner = FakeRunner(
        [
            ("gh api --paginate", _proc(0, ndjson, "")),
            ("git status --porcelain", _proc(0, "", "")),
            ("git fetch origin --prune", _proc(0, "", "")),
            ("git fetch --no-prune --no-prune-tags origin dependabot/", _proc(0, "", "")),
            ("git rev-parse --verify --quiet refs/heads/", _proc(1, "", "")),
            ("git rev-parse --verify --quiet refs/remotes/origin/", _proc(1, "", "")),
            ("git switch -c ", _proc(0, "", "")),
            (
                "git rev-parse HEAD",
                [_proc(0, base + "\n"), _proc(0, base + "\n")],
            ),
            ("git rev-parse FETCH_HEAD", _proc(0, OID_267 + "\n")),
            ("git merge --squash ", _proc(0, "", "")),
            ("git diff --cached --quiet", _proc(1, "", "")),
            ("git commit -m temp: batch #267", _proc(1, "", "hook failed")),
            ("git diff --cached --name-only -z --no-renames HEAD", _proc(0, "uv.lock\0", "")),
            _listing("uv.lock"),
        ]
    )
    args = SimpleNamespace(
        repo=REPO, root=Path("."), date="2026-12-08", base="master",
        branch="", push=False, create_pr=False, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    # The squash leftovers are restored to HEAD, then the clean tip recorded.
    assert "git reset" in joined
    assert "git checkout HEAD -- :(literal)uv.lock" in joined
    assert f"git update-ref refs/dependabot-batch/{branch} {base}" in joined
    assert not any("git reset --hard" in line for line in joined)
    assert "temp commit failed" in capsys.readouterr().err


def test_prepare_aborts_squash_on_conflict(capsys):
    ndjson = "\n".join(json.dumps(row) for row in RAW)
    base = "1" * 40
    runner = FakeRunner(
        [
            ("gh api --paginate", _proc(0, ndjson, "")),
            ("git status --porcelain", _proc(0, "", "")),
            ("git fetch origin --prune", _proc(0, "", "")),
            ("git fetch --no-prune --no-prune-tags origin dependabot/", _proc(0, "", "")),
            ("git rev-parse --verify --quiet refs/heads/", _proc(1, "", "")),
            ("git rev-parse --verify --quiet refs/remotes/origin/", _proc(1, "", "")),
            ("git switch -c ", _proc(0, "", "")),
            (
                "git rev-parse HEAD",
                [_proc(0, base + "\n"), _proc(0, base + "\n")],
            ),
            ("git rev-parse FETCH_HEAD", _proc(0, OID_267 + "\n")),
            ("git merge --squash ", _proc(1, "", "conflict")),
            ("git diff --name-only -z --no-renames HEAD", _proc(0, "uv.lock\0", "")),
            ("git reset ", _proc(0, "", "")),
            _listing("uv.lock"),
            ("git checkout HEAD -- :(literal)uv.lock", _proc(0, "", "")),
        ]
    )
    args = SimpleNamespace(
        repo=REPO, root=Path("."), date="2026-12-08", base="master",
        branch="", push=False, create_pr=False, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert "git checkout HEAD -- :(literal)uv.lock" in joined
    assert not any("--hard" in line or "--abort" in line for line in joined)
    assert "conflict applying #267" in capsys.readouterr().err


def test_prepare_reports_a_failed_squash_diff(capsys):
    ndjson = "\n".join(json.dumps(row) for row in RAW)
    base = "1" * 40
    runner = FakeRunner(
        [
            ("gh api --paginate", _proc(0, ndjson, "")),
            ("git status --porcelain", _proc(0, "", "")),
            ("git fetch origin --prune", _proc(0, "", "")),
            ("git fetch --no-prune --no-prune-tags origin dependabot/", _proc(0, "", "")),
            ("git rev-parse --verify --quiet refs/heads/", _proc(1, "", "")),
            ("git rev-parse --verify --quiet refs/remotes/origin/", _proc(1, "", "")),
            ("git switch -c ", _proc(0, "", "")),
            ("git rev-parse HEAD", [_proc(0, base + "\n"), _proc(0, base + "\n")]),
            ("git rev-parse FETCH_HEAD", _proc(0, OID_267 + "\n")),
            ("git merge --squash ", _proc(1, "", "conflict")),
            ("git diff --name-only -z --no-renames HEAD", _proc(1, "", "diff failed")),
        ]
    )
    args = SimpleNamespace(
        repo=REPO, root=Path("."), date="2026-12-08", base="master",
        branch="", push=False, create_pr=False, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    assert not any(line.startswith("git reset") for line in joined)
    # One update-ref (branch creation) - the cleanup did not record a tip.
    assert sum("git update-ref" in line for line in joined) == 1
    assert "could not read the squash result" in capsys.readouterr().err


def test_prepare_reports_a_failed_commit_cleanup(capsys):
    ndjson = "\n".join(json.dumps(row) for row in RAW)
    base = "1" * 40
    runner = FakeRunner(
        [
            ("gh api --paginate", _proc(0, ndjson, "")),
            ("git status --porcelain", _proc(0, "", "")),
            ("git fetch origin --prune", _proc(0, "", "")),
            ("git fetch --no-prune --no-prune-tags origin dependabot/", _proc(0, "", "")),
            ("git rev-parse --verify --quiet refs/heads/", _proc(1, "", "")),
            ("git rev-parse --verify --quiet refs/remotes/origin/", _proc(1, "", "")),
            ("git switch -c ", _proc(0, "", "")),
            ("git rev-parse HEAD", [_proc(0, base + "\n"), _proc(0, base + "\n")]),
            ("git rev-parse FETCH_HEAD", _proc(0, OID_267 + "\n")),
            ("git merge --squash ", _proc(0, "", "")),
            ("git diff --cached --quiet", _proc(1, "", "")),
            ("git commit -m temp: batch #267", _proc(1, "", "hook failed")),
            ("git diff --cached --name-only -z --no-renames HEAD", _proc(1, "", "diff failed")),
        ]
    )
    args = SimpleNamespace(
        repo=REPO, root=Path("."), date="2026-12-08", base="master",
        branch="", push=False, create_pr=False, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    # One update-ref (branch creation) - an unclean tree records no tip.
    assert sum("git update-ref" in line for line in joined) == 1
    assert "could not restore the tree" in capsys.readouterr().err


def test_prepare_conflict_cleanup_failure_does_not_record_tip(capsys):
    # Conflict path (cmd_prepare ~632): the squash fails and the cleanup
    # itself fails (dirty tree), so _discard returns False and the owned
    # tip must NOT be recorded a second time.
    ndjson = "\n".join(json.dumps(row) for row in RAW)
    base = "1" * 40
    runner = FakeRunner(
        [
            ("gh api --paginate", _proc(0, ndjson, "")),
            (
                "git status --porcelain",
                [_proc(0, "", ""), _proc(0, " M uv.lock\n", "")],
            ),
            ("git fetch origin --prune", _proc(0, "", "")),
            ("git fetch --no-prune --no-prune-tags origin dependabot/", _proc(0, "", "")),
            ("git rev-parse --verify --quiet refs/heads/", _proc(1, "", "")),
            ("git rev-parse --verify --quiet refs/remotes/origin/", _proc(1, "", "")),
            ("git switch -c ", _proc(0, "", "")),
            ("git rev-parse HEAD", [_proc(0, base + "\n"), _proc(0, base + "\n")]),
            ("git rev-parse FETCH_HEAD", _proc(0, OID_267 + "\n")),
            ("git merge --squash ", _proc(1, "", "conflict")),
            ("git diff --name-only -z --no-renames HEAD", _proc(0, "uv.lock\0", "")),
            ("git reset", _proc(0, "", "")),
            _listing("uv.lock"),
            ("git checkout HEAD -- :(literal)uv.lock", _proc(0, "", "")),
        ]
    )
    args = SimpleNamespace(
        repo=REPO, root=Path("."), date="2026-12-08", base="master",
        branch="", push=False, create_pr=False, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    # One update-ref (branch creation) - the failed cleanup records no tip.
    assert sum("git update-ref" in line for line in joined) == 1
    err = capsys.readouterr().err
    assert "still dirty" in err
    assert "branch tip was not recorded" in err
    assert "conflict applying #267" in err


def test_prepare_failed_commit_cleanup_failure_does_not_record_tip(capsys):
    # Commit-failure path (cmd_prepare ~664): the temp commit fails and the
    # cleanup itself fails (dirty tree), so _discard returns False and the
    # owned tip must NOT be recorded a second time.
    ndjson = "\n".join(json.dumps(row) for row in RAW)
    base = "1" * 40
    runner = FakeRunner(
        [
            ("gh api --paginate", _proc(0, ndjson, "")),
            (
                "git status --porcelain",
                [_proc(0, "", ""), _proc(0, " M uv.lock\n", "")],
            ),
            ("git fetch origin --prune", _proc(0, "", "")),
            ("git fetch --no-prune --no-prune-tags origin dependabot/", _proc(0, "", "")),
            ("git rev-parse --verify --quiet refs/heads/", _proc(1, "", "")),
            ("git rev-parse --verify --quiet refs/remotes/origin/", _proc(1, "", "")),
            ("git switch -c ", _proc(0, "", "")),
            ("git rev-parse HEAD", [_proc(0, base + "\n"), _proc(0, base + "\n")]),
            ("git rev-parse FETCH_HEAD", _proc(0, OID_267 + "\n")),
            ("git merge --squash ", _proc(0, "", "")),
            ("git diff --cached --quiet", _proc(1, "", "")),
            ("git commit -m temp: batch #267", _proc(1, "", "hook failed")),
            ("git diff --cached --name-only -z --no-renames HEAD", _proc(0, "uv.lock\0", "")),
            ("git reset", _proc(0, "", "")),
            _listing("uv.lock"),
            ("git checkout HEAD -- :(literal)uv.lock", _proc(0, "", "")),
        ]
    )
    args = SimpleNamespace(
        repo=REPO, root=Path("."), date="2026-12-08", base="master",
        branch="", push=False, create_pr=False, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 1
    joined = [" ".join(call) for call in runner.calls]
    # One update-ref (branch creation) - the failed cleanup records no tip.
    assert sum("git update-ref" in line for line in joined) == 1
    err = capsys.readouterr().err
    assert "still dirty" in err
    assert "could not restore the tree after the failed commit" in err
    assert "temp commit failed" in err


def test_prepare_conflict_removes_paths_added_by_the_squash(capsys, tmp_path):
    # `git reset` leaves paths the squash ADDED untracked, and
    # `git checkout HEAD --` rejects them; the next run would refuse the
    # dirty tree. The cleanup must unlink exactly those added paths.
    ndjson = "\n".join(json.dumps(row) for row in RAW)
    base = "1" * 40
    added = tmp_path / "newer.toml"
    added.write_text("x", encoding="utf-8")
    runner = FakeRunner(
        [
            ("gh api --paginate", _proc(0, ndjson, "")),
            ("git status --porcelain", _proc(0, "", "")),
            ("git fetch origin --prune", _proc(0, "", "")),
            ("git fetch --no-prune --no-prune-tags origin dependabot/", _proc(0, "", "")),
            ("git rev-parse --verify --quiet refs/heads/", _proc(1, "", "")),
            ("git rev-parse --verify --quiet refs/remotes/origin/", _proc(1, "", "")),
            ("git switch -c ", _proc(0, "", "")),
            ("git rev-parse HEAD", [_proc(0, base + "\n"), _proc(0, base + "\n")]),
            ("git rev-parse FETCH_HEAD", _proc(0, OID_267 + "\n")),
            ("git merge --squash ", _proc(1, "", "conflict")),
            (
                "git diff --name-only -z --no-renames HEAD",
                _proc(0, "uv.lock\0newer.toml\0", ""),
            ),
            ("git reset ", _proc(0, "", "")),
            _listing("uv.lock"),
            ("git checkout HEAD -- :(literal)uv.lock", _proc(0, "", "")),
        ]
    )
    args = SimpleNamespace(
        repo=REPO, root=tmp_path, date="2026-12-08", base="master",
        branch="", push=False, create_pr=False, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 1
    assert not added.exists()
    joined = [" ".join(call) for call in runner.calls]
    assert "git checkout HEAD -- :(literal)uv.lock" in joined
    assert not any(line.startswith("git checkout") and "newer.toml" in line for line in joined)
    assert "conflict applying #267" in capsys.readouterr().err


def test_conflict_cleanup_removes_additions_before_restoring_head(tmp_path):
    # The squash replaced a tracked symlink with a directory. If HEAD were
    # restored first, removing the former child would follow the symlink.
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "child"
    sentinel.write_text("keep", encoding="utf-8")
    link = tmp_path / "link"
    link.mkdir()
    (link / "child").write_text("added", encoding="utf-8")

    seen_child_at_checkout = []

    class RestoringRunner(FakeRunner):
        def __call__(self, cmd, cwd=None, **kwargs):
            if cmd[:4] == ["git", "checkout", "HEAD", "--"] and any("link" in arg for arg in cmd):
                seen_child_at_checkout.append((tmp_path / "link" / "child").exists())
                if (tmp_path / "link").is_dir():
                    (tmp_path / "link").rmdir()
                if not (tmp_path / "link").is_symlink():
                    try:
                        (tmp_path / "link").symlink_to(outside, target_is_directory=True)
                    except OSError:
                        pytest.skip("symlink creation not permitted on this host")
            return super().__call__(cmd, cwd)

    runner = RestoringRunner([_listing("link")])
    dependabot_batch._discard_squash_leftovers(tmp_path, ["link", "link/child"], runner)

    assert seen_child_at_checkout == [False]
    assert sentinel.exists()


def test_conflict_cleanup_refuses_symlinked_ancestor(tmp_path, tmp_path_factory, capsys):
    outside = tmp_path_factory.mktemp("outside")
    sentinel = outside / "child"
    sentinel.write_text("keep", encoding="utf-8")
    try:
        (tmp_path / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    runner = FakeRunner([_listing()])

    assert dependabot_batch._discard_squash_leftovers(tmp_path, ["link/child"], runner) is False

    assert sentinel.exists()
    assert "refusing to clean link/child" in capsys.readouterr().err


def test_conflict_cleanup_ignored_symlink_child_real_git(tmp_path, capsys):
    # Real-git regression: a squash-added symlink is git-ignored, so
    # `git status --porcelain` reports a clean tree even though the child
    # path through the symlink was refused and still exists outside.
    # _discard must fail closed (False) and name the path, never delete
    # the outside sentinel.
    if shutil.which("git") is None:
        pytest.skip("git not available on this host")
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "child"
    sentinel.write_text("keep", encoding="utf-8")

    empty_hooks = tmp_path / "empty-hooks"
    empty_hooks.mkdir()

    def git(*args):
        subprocess.run(
            [
                "git", "-c", "commit.gpgsign=false",
                "-c", f"core.hooksPath={empty_hooks}", *args,
            ],
            cwd=repo, check=True, capture_output=True, text=True,
            env=_git_env(hooks_path=empty_hooks),
        )

    git("init", "--quiet")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    (repo / ".gitignore").write_text("link\n", encoding="utf-8")
    git("add", ".gitignore")
    git("commit", "--quiet", "-m", "init")
    try:
        (repo / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")

    assert (
        dependabot_batch._discard_squash_leftovers(repo, ["link/child"], dependabot_batch.run)
        is False
    )

    assert sentinel.exists()
    assert sentinel.read_text(encoding="utf-8") == "keep"
    err = capsys.readouterr().err
    assert "link/child" in err
    assert "still present after cleanup" in err


def test_conflict_cleanup_keeps_tracked_submodule(tmp_path):
    # A submodule gitlink is in HEAD even when its commit object is absent
    # from the superproject, so membership must come from ls-tree.
    sub = tmp_path / "vendor" / "sub"
    sub.mkdir(parents=True)
    (sub / "local-only.txt").write_text("keep", encoding="utf-8")
    runner = FakeRunner([_listing("vendor/sub")])

    dependabot_batch._discard_squash_leftovers(tmp_path, ["vendor/sub"], runner)

    assert (sub / "local-only.txt").exists()
    assert "git checkout HEAD -- :(literal)vendor/sub" in [" ".join(c) for c in runner.calls]


def test_conflict_cleanup_reports_a_failed_reset(tmp_path, capsys):
    runner = FakeRunner([("git reset", _proc(1, "", "index.lock exists"))])

    assert dependabot_batch._discard_squash_leftovers(tmp_path, ["a.txt"], runner) is False

    assert "could not reset the index" in capsys.readouterr().err
    assert not any(cmd[:3] == ["git", "checkout", "HEAD"] for cmd in runner.calls)


def test_conflict_cleanup_reports_a_failed_restore(tmp_path, capsys):
    runner = FakeRunner(
        [
            _listing("a.txt"),
            ("git checkout HEAD -- :(literal)a.txt", _proc(1, "", "boom")),
        ]
    )

    assert dependabot_batch._discard_squash_leftovers(tmp_path, ["a.txt"], runner) is False

    assert "could not restore" in capsys.readouterr().err


def test_conflict_cleanup_reports_a_dirty_tree(tmp_path, capsys):
    runner = FakeRunner([("git status --porcelain", _proc(0, " M a.txt\n", ""))])

    assert dependabot_batch._discard_squash_leftovers(tmp_path, [], runner) is False

    assert "still dirty" in capsys.readouterr().err


def test_conflict_cleanup_reports_a_failed_status(tmp_path, capsys):
    # A status that cannot run is not a clean tree: fail closed.
    runner = FakeRunner([("git status --porcelain", _proc(1, "", "boom"))])

    assert dependabot_batch._discard_squash_leftovers(tmp_path, [], runner) is False

    assert "could not check the tree" in capsys.readouterr().err


def test_conflict_cleanup_aborts_when_head_listing_fails(tmp_path, capsys):
    # An inherited GIT_ICASE_PATHSPECS makes a pathspec ls-tree fatal. A failed
    # listing must never read as "added" and authorize deletion.
    tracked = tmp_path / "kept.toml"
    tracked.write_text("keep", encoding="utf-8")
    runner = FakeRunner(
        [(_LS_TREE, _proc(128, "", "fatal: ls-tree: pathspec magic not supported"))]
    )

    assert dependabot_batch._discard_squash_leftovers(tmp_path, ["kept.toml"], runner) is False

    assert tracked.exists()
    assert not any(cmd[:4] == ["git", "checkout", "HEAD", "--"] for cmd in runner.calls)
    assert "could not list HEAD" in capsys.readouterr().err


def test_close_rejects_unpinned_supersedes_entry():
    body = {"body": "<!-- supersedes: #267 -->", "state": "MERGED", "mergedAt": "2026-12-08"}
    runner = FakeRunner(
        [
            (
                _batch_prefix(),
                _proc(0, json.dumps(body), ""),
            ),
        ]
    )
    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), runner) == 1
    assert not any("gh pr close" in " ".join(call) for call in runner.calls)


def test_fixture_git_commit_ignores_global_gpgsign(tmp_path):
    # GIT_CONFIG_GLOBAL demands signing with a bogus key (and a hooksPath);
    # the fixture helper's -c/env overrides must still let the commit succeed.
    if shutil.which("git") is None:
        pytest.skip("git not available on this host")
    repo = tmp_path / "repo"
    repo.mkdir()
    empty_hooks = tmp_path / "empty-hooks"
    empty_hooks.mkdir()
    bad_hooks = tmp_path / "bad-hooks"
    bad_hooks.mkdir()
    (bad_hooks / "pre-commit").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    global_cfg = tmp_path / "global.gitconfig"
    global_cfg.write_text(
        "[commit]\n\tgpgsign = true\n[user]\n"
        "\tsigningkey = BOGUSKEY0123456789\n[core]\n"
        f"\thooksPath = {bad_hooks.as_posix()}\n",
        encoding="utf-8",
    )
    env = _git_env(
        {"GIT_CONFIG_GLOBAL": str(global_cfg)}, hooks_path=empty_hooks
    )

    def git(*args):
        subprocess.run(
            [
                "git", "-c", "commit.gpgsign=false",
                "-c", f"core.hooksPath={empty_hooks}", *args,
            ],
            cwd=repo, check=True, capture_output=True, text=True, env=env,
        )

    git("init", "--quiet")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    (repo / "file.txt").write_text("x", encoding="utf-8")
    git("add", "file.txt")
    git("commit", "--quiet", "-m", "init")

    out = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo,
        check=True, capture_output=True, text=True, env=env,
    )
    assert len(out.stdout.strip()) == 40


def test_validate_gate_uses_600s_budget(tmp_path):
    runner, _base, tip = _prepare_create_sequence(
        _proc(0, f"https://github.com/{REPO}/pull/400\n", "")
    )
    runner.mapping.append(
        ("gh pr view 400 --repo", _proc(0, json.dumps({"headRefOid": tip}), ""))
    )
    args = SimpleNamespace(
        repo=REPO, root=tmp_path, date="2026-12-08", base="master",
        branch="", push=True, create_pr=True, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 0

    assert dependabot_batch.VALIDATE_GATE_TIMEOUT_SECONDS == 600
    validate_cmd = next(
        cmd for name, cmd, _cwd in dependabot_batch.GATE_COMMANDS if name == "validate"
    )
    seen = [
        kwargs.get("timeout")
        for cmd, kwargs in zip(runner.calls, runner.kwargs_calls, strict=True)
        if cmd == validate_cmd
    ]
    assert seen == [600]


def test_prepare_push_timeout_reports_unknown_outcome(capsys, tmp_path):
    inner, _base, _tip = _prepare_create_sequence(_proc(0, "https://x/pull/400\n", ""))

    class PushTimeout:
        def __init__(self, wrapped):
            self.wrapped = wrapped
            self.calls = wrapped.calls

        def __call__(self, cmd, cwd=None, **kwargs):
            if cmd[:2] == ["git", "push"]:
                raise dependabot_batch.RunTimeoutError(cmd, 120)
            return self.wrapped(cmd, cwd, **kwargs)

    args = SimpleNamespace(
        repo=REPO, root=tmp_path, date="2026-12-08", base="master",
        branch="", push=True, create_pr=True, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, PushTimeout(inner)) == 2
    err = capsys.readouterr().err
    assert "push timed out" in err
    assert "outcome unknown" in err
    assert not any("gh pr create" in " ".join(c) for c in inner.calls)


def test_close_timeout_reports_unknown_and_leaves_branch(capsys):
    inner = FakeRunner(
        [
            (_batch_prefix(), _proc(0, json.dumps(_batch_view()), "")),
            (_view_prefix(), _proc(0, json.dumps(_original()), "")),
        ]
    )

    class CloseTimeout:
        def __init__(self, wrapped):
            self.wrapped = wrapped
            self.calls = wrapped.calls

        def __call__(self, cmd, cwd=None, **kwargs):
            if cmd[:3] == ["gh", "pr", "close"]:
                raise dependabot_batch.RunTimeoutError(cmd, 120)
            return self.wrapped(cmd, cwd, **kwargs)

    assert dependabot_batch.cmd_close(_close_args(batch_pr=300), CloseTimeout(inner)) == 1
    err = capsys.readouterr().err
    assert "close #267 timed out" in err
    assert "outcome unknown" in err
    assert not any("--delete" in " ".join(c) for c in inner.calls)


def test_prepare_conflict_surfaces_squash_stderr_first_line(capsys):
    ndjson = "\n".join(json.dumps(row) for row in RAW)
    base = "1" * 40
    runner = FakeRunner(
        [
            ("gh api --paginate", _proc(0, ndjson, "")),
            ("git status --porcelain", _proc(0, "", "")),
            ("git fetch origin --prune", _proc(0, "", "")),
            ("git fetch --no-prune --no-prune-tags origin dependabot/", _proc(0, "", "")),
            ("git rev-parse --verify --quiet refs/heads/", _proc(1, "", "")),
            ("git rev-parse --verify --quiet refs/remotes/origin/", _proc(1, "", "")),
            ("git switch -c ", _proc(0, "", "")),
            (
                "git rev-parse HEAD",
                [_proc(0, base + "\n"), _proc(0, base + "\n")],
            ),
            ("git rev-parse FETCH_HEAD", _proc(0, OID_267 + "\n")),
            (
                "git merge --squash ",
                _proc(1, "", "timed out after 120s: git merge --squash abc\nsecond line\n"),
            ),
            ("git diff --name-only -z --no-renames HEAD", _proc(0, "uv.lock\0", "")),
            ("git reset ", _proc(0, "", "")),
            _listing("uv.lock"),
            ("git checkout HEAD -- :(literal)uv.lock", _proc(0, "", "")),
        ]
    )
    args = SimpleNamespace(
        repo=REPO, root=Path("."), date="2026-12-08", base="master",
        branch="", push=False, create_pr=False, skip_gates=False,
    )
    assert dependabot_batch.cmd_prepare(args, runner) == 1
    err = capsys.readouterr().err
    assert "conflict applying #267" in err
    assert "timed out after 120s: git merge --squash abc" in err


def test_conflict_cleanup_refused_absent_child_still_fails(tmp_path, tmp_path_factory, capsys):
    # Symlink ancestor to an empty outside dir: child is absent, but the
    # refusal must not clear on absence alone - parent still resolves outside.
    outside = tmp_path_factory.mktemp("outside")
    try:
        (tmp_path / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    runner = FakeRunner([_listing("link")])

    assert dependabot_batch._discard_squash_leftovers(
        tmp_path, ["link", "link/child"], runner
    ) is False

    err = capsys.readouterr().err
    assert "link/child" in err
    assert "still resolves outside" in err


def test_conflict_cleanup_loud_lstat_permission_error(tmp_path, monkeypatch, capsys):
    added = tmp_path / "newer.toml"
    added.write_text("x", encoding="utf-8")
    runner = FakeRunner([_listing()])
    real_lstat = os.lstat

    def flaky_lstat(path, *args, **kwargs):
        if Path(path) == added:
            raise PermissionError("denied")
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", flaky_lstat)

    assert dependabot_batch._discard_squash_leftovers(tmp_path, ["newer.toml"], runner) is False

    assert added.exists()
    assert "newer.toml" in capsys.readouterr().err
