#!/usr/bin/env python3
"""Maintainer-run batch for Dependabot PRs under the no-waiver policy.

Dependabot PRs can fail to satisfy this repository's merge gate: their
``pull_request`` runs startup-fail when the repository Actions actor policy
does not allow ``dependabot[bot]``, and CodeRabbit has no review seat for
bot-authored PRs, so its check stays ``skipping``. The documented remedy
(docs/agent/bot-reviews.md) is to land the identical bumps in an ordinary
human-authored PR and close the bot PRs as superseded. This tool automates
that remedy on the maintainer's machine.

It is deliberately not a GitHub Actions workflow: a PR opened with
``GITHUB_TOKEN`` is authored by ``github-actions[bot]``, which CodeRabbit skips
again. Run it locally, authenticated as yourself.

Usage::

    python tools/dependabot_batch.py plan
    python tools/dependabot_batch.py prepare --date 2026-12-08
    python tools/dependabot_batch.py prepare --date 2026-12-08 --push
    python tools/dependabot_batch.py prepare --date 2026-12-08 --create-pr
    python tools/dependabot_batch.py close --batch-pr 300
    python tools/dependabot_batch.py close --batch-pr 300 --apply

Exit codes: 0 done; 1 nothing to do / conflict / gate failure / refused;
2 cannot run.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bans import is_git_env_override  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

# Marker written into the batch PR body so `close` can find the originals.
SUPERSEDES_RE = re.compile(r"<!--\s*supersedes:\s*([^>]*)-->")
DEPENDABOT_PREFIX = "dependabot/"
DEPENDABOT_AUTHORS = frozenset({"dependabot[bot]", "dependabot"})
# Renamed 2026-12-25: clones whose origin still uses the former slug (quite
# common until every clone runs `git remote set-url`) name the same repo.
_REPO_NAME_ALIASES = frozenset({"iap/pstack", "iap/pstack-hermes"})


def _same_repo(a: str, b: str) -> bool:
    """Case-insensitive repo equality, aliasing the pre-rename slug."""
    af, bf = a.casefold(), b.casefold()
    return af == bf or (af in _REPO_NAME_ALIASES and bf in _REPO_NAME_ALIASES)
POTETO_DIR = "skills/poteto-mode/scripts"
# Custom ref recording the tip this tool last generated on a batch branch.
OWNED_REF = "refs/dependabot-batch/"
# Bound every subprocess so a hung `gh`/`git` fails loudly instead of
# stalling the batch forever; 124 mirrors the conventional timeout code.
RUN_TIMEOUT_SECONDS = 120
# `validate.py` internally runs multiple 120s checks, so the gate invocation
# needs a larger budget than a single probe.
VALIDATE_GATE_TIMEOUT_SECONDS = 600

GATE_COMMANDS = [
    ("uv_lock", ["uv", "lock", "--check"], None),
    ("validate", ["uv", "run", "--frozen", "tools/validate.py"], None),
    ("pytest", ["uv", "run", "--frozen", "pytest", "-q"], None),
    ("ruff", ["uv", "run", "--frozen", "ruff", "check", "tools"], None),
    ("check_docs", ["uv", "run", "--frozen", "python", "tools/check_docs.py"], None),
    (
        "scanner",
        ["uv", "run", "--frozen", "python", "tools/scanner_gate.py", "--package", "."],
        None,
    ),
    ("actionlint", ["uv", "run", "--frozen", "actionlint"], None),
    (
        "action_inputs",
        ["uv", "run", "--frozen", "python", "tools/check_action_inputs.py"],
        None,
    ),
    (
        "action_shell",
        ["uv", "run", "--frozen", "python", "tools/check_action_shell.py"],
        None,
    ),
    ("pins", ["uv", "run", "--frozen", "python", "tools/check_pins.py"], None),
    ("dependabot", ["uv", "run", "--frozen", "python", "tools/check_dependabot.py"], None),
    (
        "dual_lock",
        ["uv", "run", "--frozen", "python", "tools/check_dual_lock.py"],
        None,
    ),
]


def _today() -> str:
    """UTC date, so the branch name matches the server-side day."""
    return dt.datetime.now(dt.UTC).date().isoformat()


def batch_branch(date: str) -> str:
    """Branch name for the weekly batch."""
    return f"chore/dependabot-batch-{date}"


def batch_title(prs: list[dict]) -> str:
    """One-line PR title for the batch."""
    count = len(prs)
    noun = "update" if count == 1 else "updates"
    return f"chore(deps): weekly dependabot batch ({count} {noun})"


def supersedes_marker(prs: list[dict]) -> str:
    """HTML marker enumerating the originals and their heads."""
    parts = []
    for pr in prs:
        oid = str(pr.get("headRefOid") or "")
        parts.append(f"#{int(pr['number'])}@{oid}" if oid else f"#{int(pr['number'])}")
    return f"<!-- supersedes: {' '.join(parts)} -->"


def superseded_from_body(body: str) -> list[tuple[int, str | None]]:
    """Recover (PR number, recorded head SHA) pairs from a batch PR body."""
    match = SUPERSEDES_RE.search(body or "")
    if match is None:
        return []
    items: list[tuple[int, str | None]] = []
    for token in match.group(1).split():
        number, _, oid = token.lstrip("#").partition("@")
        if number.isdigit():
            items.append((int(number), oid or None))
    return items


def parse_prs(payload: str | list, base_repo: str = "") -> list[dict]:
    """Keep only origin-hosted Dependabot PRs, sorted by number."""
    data = json.loads(payload) if isinstance(payload, str) else payload
    out: list[dict] = []
    for pr in data or []:
        if not isinstance(pr, dict):
            continue
        head = str(pr.get("headRefName") or "")
        if not head.startswith(DEPENDABOT_PREFIX):
            continue
        if base_repo:
            if str(pr.get("author") or "").casefold() not in DEPENDABOT_AUTHORS:
                continue
            if not _same_repo(str(pr.get("headRepo") or ""), base_repo):
                continue
        parts = head.split("/")
        out.append(
            {
                "number": int(pr["number"]),
                "title": str(pr.get("title") or ""),
                "headRefName": head,
                "headRefOid": str(pr.get("headRefOid") or ""),
                "baseRefName": str(pr.get("baseRefName") or ""),
                "url": str(pr.get("url") or ""),
                "ecosystem": parts[1] if len(parts) > 1 else "",
                "author": str(pr.get("author") or ""),
                "headRepo": str(pr.get("headRepo") or ""),
            }
        )
    return sorted(out, key=lambda item: item["number"])


def _select_prs(prs: list[dict], numbers: list[int]) -> tuple[list[dict], list[int]]:
    """Restrict to `numbers`; return the selection and any numbers not found."""
    if not numbers:
        return prs, []
    available = {pr["number"] for pr in prs}
    return (
        [pr for pr in prs if pr["number"] in set(numbers)],
        [number for number in numbers if number not in available],
    )


def tail(text: str, lines: int = 15) -> str:
    """Keep the last `lines` of command output for the PR body."""
    rows = (text or "").strip().splitlines()
    return "\n".join(rows[-lines:]) if rows else "n/a"


def _fenced(text: str) -> str:
    rows = (text or "n/a").strip().splitlines() or ["n/a"]
    body = "\n".join(f"      {row}" for row in rows)
    return f"      ```\n{body}\n      ```"


def _item(checked: bool, label: str, evidence: str) -> str:
    return f"- [{'x' if checked else ' '}] {label}\n{_fenced(evidence)}"


def batch_body(
    prs: list[dict],
    gates: dict[str, str],
    poteto_touched: bool,
    skipped: bool,
    package_touched: bool = False,
    tooling_touched: bool = True,
) -> str:
    """Render a PR body that reflects exactly which gates ran and paths changed."""
    numbers = ", ".join(f"#{pr['number']}" for pr in prs)
    listing = "\n".join(
        f"- #{pr['number']} `{pr['ecosystem']}` {pr['title']}" for pr in prs
    )
    unrun = "not run (--skip-gates)" if skipped else "n/a"

    items = [
        _item(
            "ruff" in gates,
            "`uv run --frozen ruff check tools`",
            gates.get("ruff") or unrun,
        ),
        _item(
            "pytest" in gates,
            "`uv run --frozen pytest -q`",
            gates.get("pytest") or unrun,
        ),
        _item(
            "validate" in gates,
            "static validation (`validate.py`) exits 0; real-loader gold runs in CI (`validate-gold`)",
            (gates.get("validate") or unrun) + "\nreal-loader gold validation: CI `validate-gold`",
        ),
        _item(
            False,
            "`hermes plugins doctor <pkg> --ci` exit 0, if install-relevant",
            "not run - package surface changed; run doctor before merge if install-relevant"
            if package_touched
            else "n/a - no manifest, skill, or package-layout change",
        ),
        _item(
            "scanner" in gates,
            "banned-construct scan clean (`tools/scanner_gate.py`)",
            gates.get("scanner") or unrun,
        ),
    ]
    poteto_label = (
        "poteto-mode scripts green (`bun run test` + `bun run typecheck` from "
        "`skills/poteto-mode/scripts/`)"
    )
    if poteto_touched:
        items.append(_item("poteto" in gates, poteto_label, gates.get("poteto") or unrun))
    else:
        items.append(_item(False, poteto_label + ", if touched", "n/a - no poteto-mode scripts touched"))
    verification = "\n".join(items)

    return f"""<!-- dependabot-batch -->
{supersedes_marker(prs)}
# Pull request

## What and why
Weekly Dependabot batch: lands {len(prs)} grouped update(s) in one human-authored PR so the full
CI + bot-review gate runs. Dependabot PRs have no CodeRabbit bot seat, and their runs are blocked
when the repository Actions actor policy excludes dependabot[bot]; they are superseded here.

## Tracking
Supersedes {numbers}.

## Affected surface
- [{'x' if tooling_touched else ' '}] tooling (`tools/`, CI, docs, scripts)
- [{'x' if package_touched else ' '}] package (`plugin.json`, `skills/`, `config/`, `README.md`, `LICENSE`)

## Verification
{verification}

## Notes for reviewers
Generated by `tools/dependabot_batch.py prepare`. Review the bumped versions; the original
Dependabot PRs are closed after this merges.
Superseded updates:
{listing}

## Bot review (gate)
- [ ] Qodo [bot] findings triaged (fixed or answered with evidence) on this head
- [ ] Greptile findings triaged (fixed or answered with evidence) on this head
- [ ] CodeRabbit feedback triaged from the single standing review (ledger attests incremental vs full + run id, or documented exemption/disposition; automatic approval needs no attestation)
- [ ] All Bot A + Bot B review threads resolved (per-bot triggers fired; cross-repo-conflict dismissals closed by maintainer resolution; `@coderabbitai resolve` as a whole comment after every CodeRabbit finding is fixed/answered)
- [ ] Round ledger comment updated (round, head SHA, bot, open findings, action, status)
"""


def _subprocess_env() -> dict[str, str]:
    """Bind `gh` to github.com, matching the only origin URL this tool accepts.

    Inherited repo-local Git overrides, including command-scoped config
    (bans.is_git_env_override), are cleared so `--root` cannot be overridden
    by the caller's environment.
    Terminal/color forcing vars are stripped and NO_COLOR set so captured
    `gh` JSON stays parseable; the pager is disabled for the same reason.
    """
    env = {
        k: v for k, v in os.environ.items() if not is_git_env_override(k)
    }
    env["GH_HOST"] = "github.com"
    for var in ("GH_FORCE_TTY", "CLICOLOR_FORCE", "FORCE_COLOR", "CLICOLOR", "GH_ACCESSIBLE_COLORS"):
        env.pop(var, None)
    env["NO_COLOR"] = "1"
    env["GH_PAGER"] = ""
    return env


class RunTimeoutError(RuntimeError):
    """A remote mutation timed out; its server-side outcome is unknown.

    Carries the command and timeout so callers can tell the maintainer to
    verify the remote state (branch/PR) before retrying, instead of
    treating rc124 as an ordinary failure that safely skips verification.
    """

    def __init__(self, cmd: list[str], timeout: float):
        self.cmd = list(cmd)
        self.timeout = timeout
        super().__init__(
            f"timed out after {timeout}s: {' '.join(cmd)}; "
            "outcome unknown - verify remote state before retrying"
        )


def _path_exists_loud(path: Path) -> bool:
    """lexists via lstat: FileNotFoundError -> absent, other OSError raises.

    Callers in the cleanup path turn a raised OSError (e.g. PermissionError)
    into a loud failure naming the path, never a false "absent/clean".
    """
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    return True


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """Terminate *proc* and its descendants (POSIX group / Windows tree)."""
    if sys.platform == "win32":
        # Absolute system path only: shutil.which() searches the CWD first
        # on Windows, so a checkout-supplied taskkill.exe would execute.
        system_root = os.environ.get("SystemRoot", r"C:\Windows")
        taskkill = Path(system_root) / "System32" / "taskkill.exe"
        if taskkill.is_file():
            try:
                subprocess.run(
                    [str(taskkill), "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
        try:
            proc.kill()
        except OSError:
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass


_ACTIVE_PROC: subprocess.Popen | None = None


def _terminate_active_child() -> bool:
    """Kill the currently-running child tree, if any. Returns True if one ran.

    Attempts the kill even when the direct child already exited: a
    surviving grandchild (own group on POSIX, tree on Windows) can still
    hold pipes / complete a remote mutation after the leader dies.
    """
    proc = _ACTIVE_PROC
    if proc is None:
        return False
    print(
        "dependabot-batch: interrupted; terminating active child "
        "(remote outcome may be unknown - verify before retrying)",
        file=sys.stderr,
    )
    _kill_process_tree(proc)
    return True


def _handle_sigint(signum, frame) -> None:  # noqa: ANN001 - signal handler signature
    _terminate_active_child()
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    os.kill(os.getpid(), signal.SIGINT)


def _posix_preexec() -> None:
    """New session + controlling-tty foreground steal (best effort).

    Makes the child a session leader owning the terminal's foreground
    group when stdin is a tty, so interactive SSH passphrase reads do not
    SIGTTIN-stop. Without a tty (CI pipes) this degrades to plain setsid.
    """
    os.setsid()
    try:
        if os.isatty(0):
            import fcntl
            import termios

            fcntl.ioctl(0, termios.TIOCSCTTY, 0)
            os.tcsetpgrp(0, os.getpgrp())
    except OSError:
        pass


def run(
    cmd: list[str],
    cwd: Path | None = None,
    timeout: float = RUN_TIMEOUT_SECONDS,
    _on_timeout: str = "process",
) -> subprocess.CompletedProcess:
    """Run a command, capturing text output; never hangs on timeout.

    Timeout policy: ``_on_timeout="process"`` (default, probes/read-only and
    locally-recoverable callers) returns a CompletedProcess with rc124;
    ``"raise"`` (remote mutations via `run_mutation`) raises RunTimeoutError.

    POSIX uses Popen in a new session that acquires the controlling
    terminal as foreground group when stdin is a tty (`setsid` +
    TIOCSCTTY + tcsetpgrp in preexec; restored afterwards): a timeout can
    SIGKILL the group (pgid == pid) AND interactive SSH passphrase prompts
    can read from the tty (a merely background group would SIGTTIN-stop).
    Grandchildren inheriting the capture pipes would otherwise block the
    drain after the direct child dies. Windows uses
    CREATE_NEW_PROCESS_GROUP plus `taskkill /T /F` tree termination on
    timeout and file-backed capture (no pipes to drain), for the same reason.
    """
    if _on_timeout not in ("process", "raise"):
        raise ValueError(f"unknown _on_timeout policy: {_on_timeout!r}")

    def _timeout_result() -> subprocess.CompletedProcess:
        if _on_timeout == "raise":
            raise RunTimeoutError(cmd, timeout)
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=124,
            stdout="",
            stderr=f"timed out after {timeout}s: {' '.join(cmd)}",
        )

    global _ACTIVE_PROC
    prev_fg_pgid: int | None = None
    if sys.platform == "win32":
        # File-backed capture: no pipes for grandchildren to hold open, so
        # timeout drain cannot deadlock regardless of tree-kill success.
        import tempfile

        with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                env=_subprocess_env(),
                stdout=out_f,
                stderr=err_f,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )
            _ACTIVE_PROC = proc
            timed_out = False
            try:
                # Poll in short slices: a single long wait() blocks Windows
                # signal delivery, delaying the Ctrl-C handler past the
                # point where the child could still be stopped.
                deadline = time.monotonic() + timeout
                while True:
                    try:
                        proc.wait(timeout=0.1)
                        break
                    except subprocess.TimeoutExpired:
                        if time.monotonic() >= deadline:
                            timed_out = True
                            break
                if timed_out:
                    _kill_process_tree(proc)
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                if _ACTIVE_PROC is proc:
                    _ACTIVE_PROC = None
            if timed_out:
                return _timeout_result()
            out_f.seek(0)
            err_f.seek(0)
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=proc.returncode,
                stdout=out_f.read().decode("utf-8", "replace"),
                stderr=err_f.read().decode("utf-8", "replace"),
            )

    try:
        if sys.stdin is not None and sys.stdin.isatty():
            prev_fg_pgid = os.getpgrp()
    except OSError:
        prev_fg_pgid = None
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=_subprocess_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        preexec_fn=_posix_preexec,
    )
    _ACTIVE_PROC = proc
    try:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_process_tree(proc)
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                # Kill should have closed the pipes; do not hang on drain.
                # Only close streams once the child is actually dead —
                # closing from this thread while reader threads may still
                # be active can deadlock on Windows.
                if proc.poll() is not None:
                    for stream in (proc.stdout, proc.stderr):
                        try:
                            if stream is not None:
                                stream.close()
                        except OSError:
                            pass
            return _timeout_result()
        return subprocess.CompletedProcess(
            args=cmd, returncode=proc.returncode, stdout=stdout, stderr=stderr
        )
    finally:
        if _ACTIVE_PROC is proc:
            _ACTIVE_PROC = None
        if prev_fg_pgid is not None:
            try:
                os.tcsetpgrp(0, prev_fg_pgid)
            except OSError:
                pass


def run_mutation(
    cmd: list[str],
    cwd: Path | None = None,
    timeout: float = RUN_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess:
    """Run a remote mutation (push / PR create / close / branch delete).

    A timeout raises RunTimeoutError rather than returning rc124, because
    the mutation may have taken effect server-side despite the client
    timing out; callers must surface that ambiguity, not skip verification.
    Injected test doubles receive ``_on_timeout="raise"`` via `runner(...)`.
    """
    return run(cmd, cwd, timeout=timeout, _on_timeout="raise")


def _expect(proc: subprocess.CompletedProcess, what: str) -> None:
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"{what} failed: {detail[:500]}")


GITHUB_REMOTE_RE = re.compile(
    r"(?:https://(?:[^@/]+@)?github\.com/|ssh://(?:[^@/]+@)?github\.com/"
    r"|(?:[^@/]+@)?github\.com:)"
    r"(?P<repo>[^/\s]+/[^/\s]+?)(?:\.git)?/?$",
    re.IGNORECASE,
)


def _repo_from_remote(url: str) -> str:
    """Extract owner/name from a GitHub HTTPS or SSH remote URL.

    Anchored full-match only: a substring match would accept lookalike
    hosts (evilgithub.com, evil.example/github.com/...).
    """
    match = GITHUB_REMOTE_RE.fullmatch(url.strip())
    return match.group("repo") if match else ""


def _require_origin_repo(root: Path, repo: str, runner) -> None:
    """Refuse to mutate a checkout whose `origin` is not `--repo`.

    `--root` can point at a fork while `--repo` names upstream; deleting the
    branch from the fork's origin would report success and leave upstream's
    branch in place.
    """
    # Enumerate EVERY configured fetch/push URL (--all): git publishes to
    # all pushurls, so checking only the first would let a mirrored origin
    # pass while pushes/deletes land elsewhere.
    urls: dict[str, list[str]] = {}
    for extra in ([], ["--push"]):
        proc = runner(["git", "remote", "get-url", *extra, "--all", "origin"], root)
        if proc.returncode != 0:
            raise RuntimeError(f"cannot read origin remote: {(proc.stderr or '').strip()[:300]}")
        urls["push" if extra else "fetch"] = [
            line.strip() for line in proc.stdout.splitlines() if line.strip()
        ]
    expected = repo.casefold()

    def _all_match(kind: str) -> str:
        repos = [_repo_from_remote(u) for u in urls[kind]]
        if not repos:
            return "unsupported remote"
        # Return the first NON-matching repo, not repos[0]: returning the
        # first URL would pass a multi-URL origin whose first URL matches
        # --repo while a later fetch/push URL points elsewhere.
        for repo_name in repos:
            if not _same_repo(repo_name, repo):
                return repo_name
        return expected

    fetch_repo = _all_match("fetch")
    push_repo = _all_match("push")
    if fetch_repo != expected or push_repo != expected:
        # Never echo the URLs: an HTTPS remote can embed a credential.
        raise RuntimeError(
            f"origin does not match --repo {repo} "
            f"(fetch={fetch_repo or 'unsupported remote'}, "
            f"push={push_repo or 'unsupported remote'})"
        )


def fetch_open_prs(repo: str, runner=run, base: str = "") -> list[dict]:
    """Page through open PRs, keeping origin-hosted Dependabot ones.

    When `base` is set, only PRs targeting that branch are returned: batching a
    Dependabot PR for another release branch into a master batch would land the
    wrong update.
    """
    proc = runner(
        [
            "gh", "api", "--paginate",
            f"repos/{repo}/pulls?state=open&per_page=100",
            "--jq",
            ".[] | {number, title, headRefName: .head.ref, url: .html_url, "
            "headRefOid: (.head.sha // \"\"), baseRefName: .base.ref, "
            "author: .user.login, headRepo: (.head.repo.full_name // \"\")}",
        ]
    )
    _expect(proc, "gh api pulls")
    rows = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    prs = parse_prs(rows, repo)
    return [pr for pr in prs if not base or pr["baseRefName"] == base]


def poteto_gate(root: Path, runner=run) -> tuple[bool, str]:
    """Run the Bun checks that the requested-touched box promises."""
    outputs: list[str] = []
    for cmd in (["bun", "run", "test"], ["bun", "run", "typecheck"]):
        proc = runner(cmd, root / POTETO_DIR)
        outputs.append(f"$ {' '.join(cmd)}\n{(proc.stdout + proc.stderr).strip()}")
        if proc.returncode != 0:
            return False, "\n".join(outputs)
    return True, "\n".join(outputs)


def _git_path(root: Path, name: str, runner) -> Path:
    """Resolve a scratch file inside the (worktree-aware) git directory."""
    proc = runner(["git", "rev-parse", "--git-path", name], root)
    if proc.returncode != 0:
        raise RuntimeError("git rev-parse --git-path failed")
    path = Path(proc.stdout.strip())
    return path if path.is_absolute() else root / path


def _owned_tip(branch: str, root: Path, runner) -> str:
    proc = runner(["git", "rev-parse", "--verify", "--quiet", OWNED_REF + branch], root)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _set_owned_tip(branch: str, root: Path, runner) -> str:
    tip = runner(["git", "rev-parse", "HEAD"], root)
    if tip.returncode != 0:
        raise RuntimeError("git rev-parse HEAD failed")
    sha = tip.stdout.strip()
    _expect(runner(["git", "update-ref", OWNED_REF + branch, sha], root),
            "git update-ref")
    return sha


def _changed_paths(root: Path, base_rev: str, runner) -> set[str]:
    proc = runner(
        ["git", "diff", "--name-only", "-z", "--no-renames", f"{base_rev}..HEAD"], root
    )
    _expect(proc, "git diff --name-only")
    return {part for part in proc.stdout.split("\0") if part}


def cmd_plan(args, runner=run) -> int:
    """Print the open Dependabot PRs and the batch branch they would produce."""
    try:
        prs = fetch_open_prs(args.repo, runner, args.base)
    except RuntimeError as exc:
        print(f"dependabot-batch: {exc}", file=sys.stderr)
        return 2
    if not prs:
        print("dependabot-batch: no open Dependabot PRs")
        return 0
    print(f"dependabot-batch: {len(prs)} open PR(s) -> {args.branch or batch_branch(args.date)}")
    for pr in prs:
        print(f"  #{pr['number']:<4} {pr['ecosystem']:<14} {pr['headRefName']}")
        print(f"        {pr['title']}")
    return 0


def _prepare_branch(branch: str, base: str, root: Path, runner) -> str:
    """Create the batch branch, or reset a branch this tool provably wrote.

    Returns the base commit the branch started from. Callers must squash
    against this immutable OID: `origin/{base}` can advance during the run.
    """
    ref = f"refs/heads/{branch}"
    exists = runner(["git", "rev-parse", "--verify", "--quiet", ref], root)
    pushed = runner(
        ["git", "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}"], root
    )
    if pushed.returncode == 0:
        raise RuntimeError(f"branch {branch!r} is already pushed; delete it or pass --branch")
    if exists.returncode == 0:
        owned = _owned_tip(branch, root, runner)
        current = runner(["git", "rev-parse", ref], root).stdout.strip()
        if not owned or owned != current:
            raise RuntimeError(
                f"branch {branch!r} exists but is not an unmodified tool-generated branch; "
                "delete it or pass --branch"
            )
        _expect(runner(["git", "switch", branch], root), "git switch")
        _expect(runner(["git", "reset", "--keep", f"origin/{base}"], root), "git reset")
    else:
        _expect(runner(["git", "switch", "-c", branch, f"origin/{base}"], root), "git switch")
    return _set_owned_tip(branch, root, runner)


def _discard_squash_leftovers(root: Path, paths: list[str], runner) -> bool:
    """Undo a failed ``git merge --squash`` for exactly the touched paths.

    Squash merges write no MERGE_HEAD, so --abort cannot undo one. Paths
    present in HEAD are restored from it; paths the squash ADDED are absent
    from HEAD, so ``git checkout`` rejects them and they would stay untracked
    (blocking the next run's clean-tree check). Removals run BEFORE the
    restore so a restored symlink can never redirect them outside the
    checkout, and any path whose parent resolves outside is refused anyway.

    Returns True only when the tree is restored AND verified clean; on False
    the caller must not record the branch tip and must surface the state.
    """
    def fail(message: str) -> bool:
        print(f"dependabot-batch: {message}", file=sys.stderr)
        return False

    reset = runner(["git", "reset"], root)
    if reset.returncode != 0:
        return fail(
            "could not reset the index after the conflict: "
            f"{(reset.stderr or reset.stdout).strip()[:300]}"
        )
    # One whole-tree listing, no pathspec: per-path `ls-tree HEAD -- <path>`
    # interprets the path as a pathspec, which an inherited
    # GIT_ICASE_PATHSPECS makes fatal, and any failure must never read as
    # "added". -r -t also lists submodule gitlinks (present in HEAD even when
    # their commit object lives only in the submodule's own store).
    listing = runner(
        ["git", "ls-tree", "-r", "-t", "--full-tree", "--name-only", "-z", "HEAD"], root
    )
    if listing.returncode != 0:
        return fail(
            "could not list HEAD; leaving the squash result in place: "
            f"{(listing.stderr or listing.stdout).strip()[:300]}"
        )
    in_head_set = {p for p in listing.stdout.split("\0") if p}
    in_head = [p for p in paths if p in in_head_set]
    added = [p for p in paths if p not in in_head_set]
    root_real = root.resolve()
    # Track every added path we could not prove removed: a refused path
    # (parent outside the tree), a non-removable entry (exists but is
    # neither symlink, file, nor dir - e.g. a FIFO), or one still present
    # after its deletion attempt. `git status --porcelain` cannot vouch
    # for these (it ignores ignored files), so they fail honesty below.
    unremovable: list[str] = []
    refused: list[str] = []
    for p in added:
        target = root / p
        parent_real = target.parent.resolve()
        if parent_real != root_real and root_real not in parent_real.parents:
            print(
                f"dependabot-batch: refusing to clean {p}: it resolves outside {root_real}",
                file=sys.stderr,
            )
            refused.append(p)
            continue
        try:
            present = _path_exists_loud(target)
        except OSError as exc:
            return fail(
                f"could not verify {p} added by the squash: {exc}; "
                "inspect the tree before retrying"
            )
        if not present:
            continue
        if target.is_symlink() or target.is_file():
            try:
                target.unlink()
            except OSError as exc:
                return fail(
                    f"could not remove {p} added by the squash: {exc}; "
                    "partial deletion may have occurred - inspect the tree before retrying"
                )
        elif target.is_dir():
            try:
                shutil.rmtree(target)
            except OSError as exc:
                return fail(
                    f"could not remove {p} added by the squash: {exc}; "
                    "partial deletion may have occurred - inspect the tree before retrying"
                )
        else:
            unremovable.append(p)
            continue
        try:
            if _path_exists_loud(target):
                unremovable.append(p)
        except OSError as exc:
            return fail(
                f"could not verify {p} added by the squash: {exc}; "
                "inspect the tree before retrying"
            )
    if in_head:
        # :(literal) - paths came from a diff and may contain glob magic
        # (e.g. update[1].yml), which plain checkout would treat as a pattern
        # and could overwrite an unrelated file.
        checkout = runner(
            ["git", "checkout", "HEAD", "--", *(f":(literal){p}" for p in in_head)], root
        )
        if checkout.returncode != 0:
            return fail(
                f"could not restore {len(in_head)} path(s) from HEAD: "
                f"{(checkout.stderr or checkout.stdout).strip()[:300]}"
            )
    if unremovable:
        # Re-check after the restore: anything still present is a leftover
        # the porcelain check below cannot see (ignored files) - fail closed
        # and name it so the caller does not record the tip.
        remaining = []
        for p in unremovable:
            try:
                present = _path_exists_loud(root / p)
            except OSError as exc:
                return fail(
                    f"could not verify {p} after cleanup: {exc}; "
                    "inspect the tree before retrying"
                )
            if present:
                remaining.append(p)
        if remaining:
            return fail(
                "squash-added path(s) still present after cleanup: "
                f"{', '.join(remaining)}; inspect the tree before retrying"
            )
    if refused:
        # A refusal clears only if the restore brought the parent back
        # inside AND the path is absent; absence alone (e.g. a checkout
        # hook leaving an ignored symlink ancestor) is not proof of removal.
        still_present: list[str] = []
        still_outside: list[str] = []
        for p in refused:
            target = root / p
            try:
                parent_real = target.parent.resolve()
            except (OSError, RuntimeError):
                still_outside.append(p)
                continue
            inside = parent_real == root_real or root_real in parent_real.parents
            try:
                present = _path_exists_loud(target)
            except OSError as exc:
                return fail(
                    f"could not verify refused path {p}: {exc}; "
                    "inspect the tree before retrying"
                )
            if present:
                still_present.append(p)
            elif not inside:
                still_outside.append(p)
        if still_present or still_outside:
            parts = []
            if still_present:
                parts.append(
                    "squash-added path(s) still present after cleanup: "
                    + ", ".join(still_present)
                )
            if still_outside:
                parts.append(
                    "refused path(s) whose parent still resolves outside "
                    f"{root_real}: " + ", ".join(still_outside)
                )
            return fail("; ".join(parts) + "; inspect the tree before retrying")
    # The documented retry depends on a clean tree: verify, never assume.
    status = runner(["git", "status", "--porcelain", "--untracked-files=normal"], root)
    if status.returncode != 0:
        return fail(
            "could not check the tree after cleanup: "
            f"{(status.stderr or status.stdout).strip()[:300]}"
        )
    if status.stdout.strip():
        return fail(
            "the tree is still dirty after cleanup; inspect it before retrying:\n"
            f"{status.stdout.strip()[:1000]}"
        )
    return True


def cmd_prepare(args, runner=run) -> int:
    """Build and gate the batch branch; push/create only when asked."""
    if args.skip_gates and args.create_pr:
        print(
            "dependabot-batch: --create-pr cannot be combined with --skip-gates",
            file=sys.stderr,
        )
        return 2

    root = args.root
    try:
        prs = fetch_open_prs(args.repo, runner, args.base)
    except RuntimeError as exc:
        print(f"dependabot-batch: {exc}", file=sys.stderr)
        return 2
    if not prs:
        print("dependabot-batch: no open Dependabot PRs", file=sys.stderr)
        return 1
    prs, missing = _select_prs(prs, getattr(args, "prs", []))
    if missing:
        print(f"dependabot-batch: not open/targeting this base: {missing}", file=sys.stderr)
        return 1

    dirty = runner(["git", "status", "--porcelain", "--untracked-files=normal"], root)
    if dirty.returncode != 0:
        print(f"dependabot-batch: git status failed: {dirty.stderr.strip()[:300]}", file=sys.stderr)
        return 2
    if dirty.stdout.strip():
        print("dependabot-batch: working tree is dirty; commit or stash first", file=sys.stderr)
        return 1

    try:
        _require_origin_repo(root, args.repo, runner)
    except RuntimeError as exc:
        print(f"dependabot-batch: {exc}", file=sys.stderr)
        return 2

    branch = args.branch or batch_branch(args.date)
    try:
        _expect(
            runner(["git", "fetch", "origin", "--prune", "--no-prune-tags"], root),
            "git fetch",
        )
        base_sha = _prepare_branch(branch, args.base, root, runner)
        applied = 0
        for pr in prs:
            head = pr["headRefName"]
            recorded = str(pr.get("headRefOid") or "")
            if not recorded:
                print(
                    f"dependabot-batch: #{pr['number']} has no head OID from discovery; refusing",
                    file=sys.stderr,
                )
                return 1
            _expect(
                runner(["git", "fetch", "--no-prune", "--no-prune-tags", "origin", head], root),
                f"git fetch {head}",
            )
            fetched = runner(["git", "rev-parse", "FETCH_HEAD"], root).stdout.strip()
            if fetched != recorded:
                print(
                    f"dependabot-batch: #{pr['number']} moved during prepare "
                    f"({fetched[:7] or '?'} != {recorded[:7]}); rerun",
                    file=sys.stderr,
                )
                return 1
            merged = runner(["git", "merge", "--squash", fetched], root)
            if merged.returncode != 0:
                touched = runner(
                    ["git", "diff", "--name-only", "-z", "--no-renames", "HEAD"], root
                )
                if touched.returncode != 0:
                    print(
                        "dependabot-batch: could not read the squash result; "
                        "inspect the tree before retrying: "
                        f"{(touched.stderr or touched.stdout).strip()[:300]}",
                        file=sys.stderr,
                    )
                    return 1
                paths = [p for p in touched.stdout.split("\0") if p]
                if _discard_squash_leftovers(root, paths, runner):
                    _set_owned_tip(branch, root, runner)
                else:
                    print(
                        "dependabot-batch: the branch tip was not recorded; "
                        "the tree is not clean",
                        file=sys.stderr,
                    )
                squash_detail = (merged.stderr or "").strip().splitlines()
                detail_text = f": {squash_detail[0]}" if squash_detail else ""
                print(
                    f"dependabot-batch: conflict applying #{pr['number']} ({head})"
                    f"{detail_text}; "
                    f"branch {branch!r} keeps earlier updates - retry with "
                    f"--prs excluding #{pr['number']}",
                    file=sys.stderr,
                )
                return 1
            if runner(["git", "diff", "--cached", "--quiet"], root).returncode == 0:
                continue
            # Capture the squash's own paths BEFORE the commit: a failing
            # commit hook may touch other files, and cleanup must never treat
            # those as squash leftovers.
            touched = runner(
                ["git", "diff", "--cached", "--name-only", "-z", "--no-renames", "HEAD"], root
            )
            committed = runner(["git", "commit", "-m", f"temp: batch #{pr['number']}"], root)
            if committed.returncode != 0:
                # A failed commit leaves the squash staged AND in the
                # worktree; reuse the conflict cleanup (scoped to the paths
                # this squash touched) so the next run starts from a clean
                # tree at the owned tip.
                clean = False
                if touched.returncode == 0:
                    paths = [p for p in touched.stdout.split("\0") if p]
                    clean = _discard_squash_leftovers(root, paths, runner)
                if clean:
                    _set_owned_tip(branch, root, runner)
                else:
                    print(
                        "dependabot-batch: could not restore the tree after the "
                        "failed commit; inspect git status before retrying",
                        file=sys.stderr,
                    )
                detail = (committed.stderr or committed.stdout).strip()[:300]
                print(
                    f"dependabot-batch: temp commit failed for #{pr['number']} ({detail}); "
                    f"branch {branch!r} keeps earlier updates",
                    file=sys.stderr,
                )
                return 1
            _set_owned_tip(branch, root, runner)
            applied += 1
        if applied == 0:
            print("dependabot-batch: nothing to commit (updates already in base)", file=sys.stderr)
            return 1
        prev_tip = runner(["git", "rev-parse", "HEAD"], root)
        if prev_tip.returncode != 0:
            raise RuntimeError("git rev-parse HEAD failed")
        prev_tip_sha = prev_tip.stdout.strip()
        try:
            _expect(runner(["git", "reset", "--soft", base_sha], root), "git reset --soft")
            message = "\n".join(
                f"- #{pr['number']}@{pr['headRefOid']} {pr['ecosystem']}: {pr['title']}"
                for pr in prs
            )
            _expect(
                runner(["git", "commit", "-m", batch_title(prs), "-m", message], root),
                "git commit",
            )
        except RuntimeError as exc:
            # Soft-reset back to the pre-squash tip: preserves the worktree
            # (including any unrelated tracked edits) for a rerun.
            _expect(runner(["git", "reset", "--soft", prev_tip_sha], root), "git reset --soft")
            _set_owned_tip(branch, root, runner)
            print(
                f"dependabot-batch: final batch commit failed ({exc}); branch {branch!r} "
                "keeps earlier updates for a rerun",
                file=sys.stderr,
            )
            return 1
        _set_owned_tip(branch, root, runner)
    except RuntimeError as exc:
        print(f"dependabot-batch: {exc}", file=sys.stderr)
        return 2

    gates: dict[str, str] = {}
    changed = _changed_paths(root, base_sha, runner)
    poteto_touched = any(path.startswith(POTETO_DIR + "/") for path in changed)
    package_touched = any(
        path in {"plugin.json", "README.md", "LICENSE"}
        or path.startswith(("skills/", "config/"))
        for path in changed
    )
    tooling_touched = any(
        path.startswith(("tools/", ".github/"))
        or path in {
            "pyproject.toml", "uv.lock", ".python-version",
            ".coderabbit.yaml", ".gitattributes", ".gitignore",
        }
        for path in changed
    )
    bound = runner(["git", "rev-parse", "HEAD"], root)
    if bound.returncode != 0:
        print("dependabot-batch: git rev-parse HEAD failed", file=sys.stderr)
        return 2
    gated_tip = bound.stdout.strip()

    if not args.skip_gates:
        for name, cmd, cwd_rel in GATE_COMMANDS:
            cwd = root / cwd_rel if cwd_rel else root
            if name == "validate":
                proc = runner(cmd, cwd, timeout=VALIDATE_GATE_TIMEOUT_SECONDS)
            else:
                proc = runner(cmd, cwd)
            output = (proc.stdout + proc.stderr).strip()
            gates[name] = tail(output)
            if proc.returncode != 0:
                print(f"dependabot-batch: gate failed: {name}", file=sys.stderr)
                print(tail(output, 20), file=sys.stderr)
                return 1
        if poteto_touched:
            ok, output = poteto_gate(root, runner)
            gates["poteto"] = tail(output, 40)
            if not ok:
                print("dependabot-batch: gate failed: poteto", file=sys.stderr)
                print(tail(output, 20), file=sys.stderr)
                return 1

    # Re-read HEAD: refuse if the checkout moved while gates ran, so the
    # attested/pushed commit is the one the gates actually checked.
    gated = runner(["git", "rev-parse", "HEAD"], root)
    if gated.returncode != 0 or gated.stdout.strip() != gated_tip:
        print(
            f"dependabot-batch: HEAD moved during gates "
            f"({gated.stdout.strip()[:7] or '?'} != {gated_tip[:7]}); rerun",
            file=sys.stderr,
        )
        return 1

    try:
        body_file = _git_path(root, f"DEPENDABOT_BATCH_BODY-{gated_tip[:12]}.md", runner)
    except RuntimeError as exc:
        print(f"dependabot-batch: {exc}", file=sys.stderr)
        return 2
    body_file.write_text(
        batch_body(
            prs, gates, poteto_touched, args.skip_gates,
            package_touched, tooling_touched,
        ),
        encoding="utf-8",
    )

    if args.push or args.create_pr:
        try:
            # Push the exact gated commit; another prepare in this checkout
            # could otherwise move the branch between gating and pushing. The
            # empty expected OID means the remote branch must not exist yet.
            _expect(
                runner(
                    ["git", "push", "--no-follow-tags",
                     f"--force-with-lease=refs/heads/{branch}:",
                     "origin", f"{gated_tip}:refs/heads/{branch}"],
                    root,
                    _on_timeout="raise",
                ),
                "git push",
            )
            _expect(
                runner(["git", "branch", "--set-upstream-to", f"origin/{branch}", branch], root),
                "git branch --set-upstream-to",
            )
        except RunTimeoutError as exc:
            print(
                f"dependabot-batch: git push timed out; remote outcome unknown - "
                f"verify refs/heads/{branch} on origin before retrying: {exc}",
                file=sys.stderr,
            )
            return 2
        except RuntimeError as exc:
            print(f"dependabot-batch: {exc}", file=sys.stderr)
            return 2

    if args.create_pr:
        create_cmd = [
            "gh", "pr", "create", "--repo", args.repo, "--base", args.base,
            "--head", branch, "--title", batch_title(prs),
            "--body-file", str(body_file),
        ]
        try:
            created = runner(create_cmd, root, _on_timeout="raise")
            _expect(created, "gh pr create")
        except RunTimeoutError as exc:
            print(f"dependabot-batch: {exc}", file=sys.stderr)
            print(
                "dependabot-batch: PR creation timed out; a PR may already "
                f"exist for {branch!r} - check before creating a duplicate:\n"
                f"  {' '.join(shlex.quote(part) for part in create_cmd)}\n"
                f"  body: {body_file}",
                file=sys.stderr,
            )
            return 2
        except RuntimeError as exc:
            print(f"dependabot-batch: {exc}", file=sys.stderr)
            print(
                "dependabot-batch: push succeeded; finish PR creation manually:\n"
                f"  {' '.join(shlex.quote(part) for part in create_cmd)}\n"
                f"  body: {body_file}",
                file=sys.stderr,
            )
            return 2
        # gh prints the PR URL on success; verify its head is the gated tip
        # (a concurrent push between our push and create would otherwise
        # present ungated code with gated evidence).
        url = (created.stdout or "").strip().splitlines()[-1] if created.stdout.strip() else ""
        number = url.rstrip("/").rsplit("/", 1)[-1]
        live = _head_oid(int(number), args.repo, root, runner) if number.isdigit() else ""
        if live != gated_tip:
            print(
                f"dependabot-batch: created PR #{number} head {live[:7] or '?'} != gated "
                f"{gated_tip[:7]}; do not treat its body attestations as gated evidence",
                file=sys.stderr,
            )
            return 1
        print("dependabot-batch: batch PR created")
        return 0

    state = "gates skipped (--skip-gates)" if args.skip_gates else "gates passed"
    print(f"dependabot-batch: branch {branch!r} prepared; {state}")
    print(f"  body: {body_file}")
    print(f"  next: cd {shlex.quote(str(root))}")
    if not args.push:
        print(
            f"        git push --force-with-lease=refs/heads/{branch}: "
            f"origin {gated_tip}:refs/heads/{branch}"
        )
    print(
        f"        gh pr create --repo {shlex.quote(args.repo)} "
        f"--base {shlex.quote(args.base)} --head {shlex.quote(branch)} "
        f"--title {shlex.quote(batch_title(prs))} "
        f"--body-file {shlex.quote(str(body_file))}"
    )
    return 0


def _head_oid(number: int, repo: str, root: Path, runner) -> str:
    """Current PR head, or '' when the lookup fails or is unparseable."""
    proc = runner(
        ["gh", "pr", "view", str(number), "--repo", repo, "--json", "headRefOid"],
        root,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return ""
    try:
        return str(json.loads(proc.stdout).get("headRefOid") or "")
    except json.JSONDecodeError:
        return ""


def _head_state_oid(number: int, repo: str, root: Path, runner) -> tuple[str, str]:
    """(state, head OID), or ('', '') when the lookup fails or is unparseable."""
    proc = runner(
        ["gh", "pr", "view", str(number), "--repo", repo, "--json", "state,headRefOid"],
        root,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return "", ""
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return "", ""
    return str(data.get("state") or ""), str(data.get("headRefOid") or "")


def _merged_supersedes(data: dict) -> dict[int, str]:
    """Map PR number -> head OID from the merged batch's frozen commits.

    The batch commit message embeds `#<n>@<oid>` per original (prepare);
    server-side commits cannot be edited after merge, unlike the PR body.
    """
    merged: dict[int, str] = {}
    for commit in data.get("commits") or []:
        text = f"{commit.get('messageHeadline') or ''}\n{commit.get('messageBody') or ''}"
        for number, oid in re.findall(r"#(\d+)@([0-9a-f]{40})", text):
            merged[int(number)] = oid
    return merged


def _identity_ok(data: dict, repo: str) -> bool:
    # `gh pr view --json author` exports bot logins as `app/dependabot`; the
    # REST discovery path uses `dependabot[bot]`. Normalize the gh prefix.
    author = str((data.get("author") or {}).get("login") or "").removeprefix("app/")
    head_repo = str((data.get("headRepository") or {}).get("nameWithOwner") or "")
    return author.casefold() in DEPENDABOT_AUTHORS and head_repo.casefold() == repo.casefold()


def cmd_close(args, runner=run) -> int:
    """Close superseded Dependabot PRs only after the batch PR merged."""
    root = args.root
    expected: dict[int, str | None] = {}

    batch_base = ""
    if args.batch_pr:
        view = runner(
            ["gh", "pr", "view", str(args.batch_pr), "--repo", args.repo,
             "--json", "body,state,mergedAt,baseRefName,commits"],
            root,
        )
        if view.returncode != 0:
            print(f"dependabot-batch: {view.stderr.strip()[:300]}", file=sys.stderr)
            return 2
        try:
            data = json.loads(view.stdout)
        except json.JSONDecodeError:
            print("dependabot-batch: cannot parse batch PR view; refusing", file=sys.stderr)
            return 2
        if not data.get("mergedAt"):
            print(
                f"dependabot-batch: batch PR #{args.batch_pr} is not merged; "
                "refusing to close the originals",
                file=sys.stderr,
            )
            return 1
        batch_base = str(data.get("baseRefName") or "")
        pairs = superseded_from_body(data.get("body") or "")
        if not pairs:
            print("dependabot-batch: no supersedes marker in the batch PR body", file=sys.stderr)
            return 1
        unpinned = [number for number, oid in pairs if not oid]
        if unpinned:
            print(
                f"dependabot-batch: supersedes entries {unpinned} have no head OID; refusing",
                file=sys.stderr,
            )
            return 1
        # The merged commits are the authority: GitHub freezes them at merge,
        # while the PR body stays editable. A body edited after merge must
        # not redirect cleanup to a different PR.
        merged = _merged_supersedes(data)
        if not merged or merged != dict(pairs):
            print(
                "dependabot-batch: supersedes marker does not match the merged "
                f"commits of #{args.batch_pr}; refusing (legacy batches without "
                "commit-bound OIDs need manual close)",
                file=sys.stderr,
            )
            return 1
        expected = merged
        target = f"#{args.batch_pr}"
        if args.prs:
            extra = [number for number in args.prs if number not in expected]
            if extra:
                print(
                    f"dependabot-batch: {extra} not listed by batch PR #{args.batch_pr}; refusing",
                    file=sys.stderr,
                )
                return 1
            numbers = list(args.prs)
        else:
            numbers = [number for number, _ in pairs]
    else:
        if args.apply:
            print(
                "dependabot-batch: --apply requires --batch-pr so the merge gate is checked",
                file=sys.stderr,
            )
            return 2
        numbers = list(args.prs)
        target = "the batch PR"

    if not numbers:
        print("dependabot-batch: no superseded PR numbers found", file=sys.stderr)
        return 1

    try:
        _require_origin_repo(root, args.repo, runner)
    except RuntimeError as exc:
        print(f"dependabot-batch: {exc}", file=sys.stderr)
        return 2

    failures = 0
    for number in numbers:
        view = runner(
            ["gh", "pr", "view", str(number), "--repo", args.repo,
             "--json", "headRefName,state,author,headRepository,headRefOid,baseRefName"],
            root,
        )
        if view.returncode != 0:
            print(f"dependabot-batch: cannot read #{number}: {view.stderr.strip()[:200]}",
                  file=sys.stderr)
            failures += 1
            continue
        try:
            data = json.loads(view.stdout)
        except json.JSONDecodeError:
            print(f"dependabot-batch: cannot parse #{number} view; skipping", file=sys.stderr)
            failures += 1
            continue
        head = str(data.get("headRefName") or "")
        if not head.startswith(DEPENDABOT_PREFIX) or not _identity_ok(data, args.repo):
            print(f"dependabot-batch: skip #{number}: not an origin-hosted dependabot PR",
                  file=sys.stderr)
            failures += 1
            continue
        if batch_base and str(data.get("baseRefName") or "") != batch_base:
            print(
                f"dependabot-batch: skip #{number}: targets "
                f"{data.get('baseRefName') or '?'} not batch base {batch_base}; left open",
                file=sys.stderr,
            )
            failures += 1
            continue
        want = expected.get(number)
        got = str(data.get("headRefOid") or "")
        if want and got != want:
            print(
                f"dependabot-batch: skip #{number}: head moved to {got[:7] or '?'} "
                f"(batch merged {want[:7]}); left open",
                file=sys.stderr,
            )
            failures += 1
            continue
        if not args.apply:
            print(f"  would close #{number} and delete {head}")
            continue
        already_closed = data.get("state") == "CLOSED"
        if already_closed:
            # A retry after a partial run: the PR is closed; the branch is the
            # only remaining cleanup. If it is already absent, this original
            # is complete. Re-verify the closed state right before deleting:
            # a reopen-without-push must keep its branch.
            live_state, _ = _head_state_oid(number, args.repo, root, runner)
            if live_state != "CLOSED":
                print(
                    f"dependabot-batch: skip #{number}: PR is {live_state or 'unverifiable'} "
                    "at delete time; branch left in place",
                    file=sys.stderr,
                )
                failures += 1
                continue
            probe = runner(["git", "ls-remote", "--heads", "origin", head], root)
            if probe.returncode == 0 and not probe.stdout.strip():
                print(f"  already closed #{number}, branch {head} absent")
                continue
        closed_here = False
        if not already_closed:
            try:
                closed = runner(
                    ["gh", "pr", "close", str(number), "--repo", args.repo,
                     "--comment", f"Superseded by {target}."],
                    root,
                    _on_timeout="raise",
                )
            except RunTimeoutError as exc:
                print(f"dependabot-batch: close #{number} timed out; outcome unknown - "
                      f"verify PR state before retrying; branch {head} left in place: {exc}",
                      file=sys.stderr)
                failures += 1
                continue
            if closed.returncode != 0:
                print(f"dependabot-batch: close #{number} failed: "
                      f"{closed.stderr.strip()[:200]}", file=sys.stderr)
                failures += 1
                continue
            # gh exits 0 for an already-closed PR too. Only a close this
            # invocation performed is ours to reopen.
            if "already closed" in (closed.stdout + closed.stderr).lower():
                print(
                    f"dependabot-batch: skip #{number}: closed by another actor; "
                    f"leaving {head} alone",
                    file=sys.stderr,
                )
                failures += 1
                continue
            closed_here = True
            # `gh pr close` has no head precondition. If Dependabot pushed
            # between the head read and the close, reopen instead of leaving a
            # PR closed on a commit the batch never contained.
            after_oid = _head_oid(number, args.repo, root, runner)
            after_state, _ = _head_state_oid(number, args.repo, root, runner)
            if after_state != "CLOSED":
                print(
                    f"dependabot-batch: skip #{number}: PR is {after_state or 'unverifiable'} "
                    "after close; branch left in place",
                    file=sys.stderr,
                )
                failures += 1
                continue
            if not after_oid:
                print(
                    f"dependabot-batch: closed #{number} but could not verify its head; "
                    "branch left in place - reopen or retry manually",
                    file=sys.stderr,
                )
                failures += 1
                continue
            if want and after_oid != want:
                try:
                    reopened = runner(
                        ["gh", "pr", "reopen", str(number), "--repo", args.repo],
                        root,
                        _on_timeout="raise",
                    )
                    outcome = "reopened" if reopened.returncode == 0 else "reopen FAILED"
                except RunTimeoutError:
                    outcome = "reopen outcome unknown (timed out - verify before retrying)"
                print(
                    f"dependabot-batch: skip #{number}: head moved during close "
                    f"({after_oid[:7]} != {want[:7]}); {outcome}",
                    file=sys.stderr,
                )
                failures += 1
                continue
        try:
            deleted = runner(
                ["git", "push", "--no-follow-tags",
                 f"--force-with-lease=refs/heads/{head}:{want}",
                 "origin", "--delete", f"refs/heads/{head}"],
                root,
                _on_timeout="raise",
            )
        except RunTimeoutError as exc:
            outcome = "already closed" if already_closed else "closed"
            print(f"dependabot-batch: #{number} {outcome}, but git push --delete timed out; "
                  f"branch {head} may already be deleted - verify with ls-remote "
                  f"before retrying: {exc}",
                  file=sys.stderr)
            failures += 1
            continue
        if deleted.returncode != 0:
            outcome = "already closed" if already_closed else "closed"
            if closed_here:
                live = _head_oid(number, args.repo, root, runner)
                if live and want and live != want:
                    try:
                        reopened = runner(
                            ["gh", "pr", "reopen", str(number), "--repo", args.repo],
                            root,
                            _on_timeout="raise",
                        )
                        outcome += (
                            "; PR reopened" if reopened.returncode == 0
                            else "; PR reopen FAILED"
                        )
                    except RunTimeoutError:
                        outcome += "; PR reopen outcome unknown (timed out - verify)"
            print(
                f"dependabot-batch: #{number} {outcome}, but {head} moved or could not "
                f"be deleted; left the branch in place: {deleted.stderr.strip()[:200]}",
                file=sys.stderr,
            )
            failures += 1
            continue
        outcome = "already closed" if already_closed else "closed"
        print(f"  {outcome} #{number}, deleted {head}")

    if failures:
        print(f"dependabot-batch: {failures} action(s) failed", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    try:
        signal.signal(signal.SIGINT, _handle_sigint)
    except (ValueError, OSError):
        pass  # not main thread / unsupported: Ctrl-C then has default behavior
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repo", default="iap/pstack", help="owner/name")
    common.add_argument("--root", type=Path, default=ROOT, help="repository root")

    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    plan = sub.add_parser("plan", parents=[common], help="list open Dependabot PRs")
    plan.add_argument("--date", default=_today())
    plan.add_argument("--branch", default="")
    plan.add_argument("--base", default="master", help="only PRs targeting this base ('' = all)")

    prepare = sub.add_parser("prepare", parents=[common], help="build and gate the batch branch")
    prepare.add_argument("--date", default=_today())
    prepare.add_argument("--base", default="master")
    prepare.add_argument("--branch", default="")
    prepare.add_argument(
        "--prs", type=int, nargs="+", default=[],
        help="restrict the batch to these Dependabot PR numbers",
    )
    prepare.add_argument("--push", action="store_true", help="push the batch branch")
    prepare.add_argument("--create-pr", action="store_true", help="push and open the batch PR")
    prepare.add_argument("--skip-gates", action="store_true", help="skip the local gate run")

    close = sub.add_parser("close", parents=[common], help="close superseded Dependabot PRs")
    close.add_argument("--batch-pr", type=int, default=0, help="merged batch PR listing originals")
    close.add_argument(
        "--prs", type=int, nargs="+", default=[],
        help="restrict to these originals (requires --batch-pr for --apply)",
    )
    close.add_argument("--apply", action="store_true", help="actually close/delete (default: dry run)")

    args = ap.parse_args(argv)
    args.root = args.root.resolve()
    try:
        if args.cmd == "plan":
            return cmd_plan(args)
        if args.cmd == "prepare":
            return cmd_prepare(args)
        return cmd_close(args)
    except OSError as exc:
        print(f"dependabot-batch: cannot run: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
