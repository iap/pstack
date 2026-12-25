"""Behavioral regressions for the portability review; no hosted services used."""

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
AUDIT = ROOT / "skills" / "poteto-mode" / "scripts" / "worktree-audit.sh"
spec = importlib.util.spec_from_file_location("review_check_docs", ROOT / "tools/check_docs.py")
check_docs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_docs)


def _bash_available() -> bool:
    """Probe bash functionally, the way the tests actually invoke it.

    A bare `bash -c "exit 0"` passes under a Windows WSL launcher, but WSL
    bash receives a Windows path (`C:\\...`) verbatim as an argument and
    cannot open it, so every script invocation fails with a mangled path.
    Require bash to read the audit script through a path argv, exactly as
    `run_audit` passes it: Git Bash/MSYS and native POSIX bash can, WSL
    cannot (those tests run on the POSIX CI lane; here they skip).
    """
    if sys.platform == "win32":
        # The Windows lane deselects needs_bash (Git Bash can hang); never
        # launch probe subprocesses at collection time on Windows.
        return False
    try:
        proc = subprocess.run(
            ["bash", "-c", "exit 0"], capture_output=True, timeout=10
        )
        if proc.returncode != 0:
            return False
        proc = subprocess.run(
            ["bash", "-c", 'test -r "$1"', "bash-probe", str(AUDIT)],
            capture_output=True, timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


needs_bash = pytest.mark.skipif(
    not _bash_available(),
    reason="bash cannot run the audit script via a path argument (WSL launcher on Windows?)",
)


@pytest.mark.parametrize("command", [
    "git  switch main", "git\tswitch\tmain", "git  show  main:file",
    "git switch \\\n  main", "git \\\n  switch \\\n  main", "git swit\\\nch main",
])
def test_shell_token_variants_rejected(tmp_path, command):
    path = tmp_path / "skills/x/playbooks/p.md"
    path.parent.mkdir(parents=True)
    path.write_text("```sh\n" + command + "\n```\n", encoding="utf-8")
    problems = check_docs.check_portable_trunk_refs(tmp_path)
    assert problems and all(":2:" in p for p in problems), problems


@pytest.mark.parametrize("command", [
    'git  switch "$trunk"', 'git\tshow\t"$trunk":file',
    'git switch \\\n  "$trunk"', 'git diff "$trunk" -- "main file"',
])
def test_resolved_shell_token_variants_allowed(tmp_path, command):
    path = tmp_path / "skills/x/playbooks/p.md"
    path.parent.mkdir(parents=True)
    path.write_text("```sh\n" + command + "\n```\n", encoding="utf-8")
    assert check_docs.check_portable_trunk_refs(tmp_path) == []


def test_fetch_repository_operand_not_branch(tmp_path):
    """`git fetch main "$trunk"` uses main as repo, not a hardcoded branch."""
    path = tmp_path / "skills/x/playbooks/p.md"
    path.parent.mkdir(parents=True)
    path.write_text(
        '- [ ] `git fetch main "$trunk"`\n'
        '- [ ] `git fetch upstream main`\n',
        encoding="utf-8",
    )
    problems = check_docs.check_portable_trunk_refs(tmp_path)
    # The repo operand is stripped before matching, so the rejected snippet is
    # reported as `git fetch main` on line 2.
    assert any(":2:" in p and "git fetch main" in p for p in problems), problems
    assert not any(":1:" in p for p in problems), problems


@pytest.mark.parametrize("command,rejected", [
    ("git pull origin main", True),
    # `main` alone is the repository operand; no branch refspec follows it.
    ("git pull main", False),
    ('git pull "$remote" "$trunk"', False),
])
def test_pull_literal_trunk_operand(tmp_path, command, rejected):
    path = tmp_path / "skills/x/playbooks/p.md"
    path.parent.mkdir(parents=True)
    path.write_text("`" + command + "`\n", encoding="utf-8")
    problems = check_docs.check_portable_trunk_refs(tmp_path)
    assert (len(problems) > 0) is rejected, (command, problems)


def test_recommendation_uses_fresh_discovery(tmp_path):
    path = tmp_path / "skills/x/playbooks/p.md"
    path.parent.mkdir(parents=True)
    path.write_text("`git switch main`\n", encoding="utf-8")
    problems = check_docs.check_portable_trunk_refs(tmp_path)
    assert problems
    assert "origin/HEAD" not in problems[0]
    assert "discover the current default" in problems[0]


@pytest.mark.parametrize("command,rejected", [
    ("git fetch $remote main --prune", True),
    ("git fetch main \"$trunk\"", False),
    ("git fetch upstream main", True),
])
def test_fetch_repo_operand_before_variable_expansion(tmp_path, command, rejected):
    path = tmp_path / "skills/x/playbooks/p.md"
    path.parent.mkdir(parents=True)
    path.write_text("`" + command + "`\n", encoding="utf-8")
    problems = check_docs.check_portable_trunk_refs(tmp_path)
    assert (len(problems) > 0) is rejected, (command, problems)


def git(repo, *args):
    result = subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        check=True, capture_output=True, text=True,
    )
    return result.stdout.strip()


def fixture_repo(tmp_path):
    remote, repo = tmp_path / "remote.git", tmp_path / "repo"
    remote.mkdir()
    repo.mkdir()
    git(remote, "init", "--bare", "-q")
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "symbolic-ref", "HEAD", "refs/heads/local-trunk")
    git(repo, "commit", "--allow-empty", "-qm", "base")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "remote", "add", "team/upstream", str(remote))
    git(repo, "push", "-q", "team/upstream", "HEAD:refs/heads/main")
    git(remote, "symbolic-ref", "HEAD", "refs/heads/main")
    git(repo, "config", "branch.local-trunk.remote", "team/upstream")
    git(repo, "config", "branch.local-trunk.merge", "refs/heads/main")
    git(repo, "commit", "--allow-empty", "-qm", "unmerged")
    tip = git(repo, "rev-parse", "HEAD")
    return repo, remote, base, tip


def run_audit(repo, tmp_path, monkeypatch):
    # Do not query the user's real GitHub account or chat transcripts.
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text("#!/bin/sh\nprintf '[]\\n'\n", encoding="utf-8")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    result = subprocess.run(
        ["bash", str(AUDIT), str(repo)], capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return {row.split("\t")[-1]: row.split("\t") for row in result.stdout.splitlines()[1:]}


@pytest.mark.needs_bash
@needs_bash
def test_refresh_cache_distinguishes_source_branch(tmp_path, monkeypatch):
    repo, remote, base, tip = fixture_repo(tmp_path)
    # Recent git rejects overlapping names in remote-add, but existing configs
    # can still contain them and fetch honors their explicit refspecs.
    git(repo, "config", "remote.team.url", str(remote))
    git(repo, "config", "remote.team.fetch", "+refs/heads/*:refs/remotes/team/*")
    git(repo, "push", "-q", "team", "HEAD:refs/heads/upstream/main")
    wt = tmp_path / "feature"
    git(repo, "worktree", "add", "-q", "-b", "feature", str(wt), tip)
    git(repo, "config", "branch.feature.remote", "team")
    git(repo, "config", "branch.feature.merge", "refs/heads/upstream/main")
    rows = run_audit(repo, tmp_path, monkeypatch)
    row = rows[str(wt)]
    assert row[2] == "no", row
    assert row[4] == "pushed", row
    assert git(repo, "rev-parse", "refs/remotes/team/upstream/main") == tip
    assert base != tip


@pytest.mark.needs_bash
@needs_bash
def test_pinned_trunk_survives_publication_ref_overwrite(tmp_path, monkeypatch):
    repo, remote, base, tip = fixture_repo(tmp_path)
    other = tmp_path / "other.git"
    other.mkdir()
    git(other, "init", "--bare", "-q")
    git(repo, "push", "-q", str(other), "HEAD:refs/heads/main")
    git(repo, "config", "extensions.worktreeConfig", "true")
    # remote.*.url is multivalued: move it out of common config, otherwise the
    # common URL remains first and remote get-url never sees the fixture URL.
    git(repo, "config", "--unset-all", "remote.team/upstream.url")
    git(repo, "config", "--worktree", "remote.team/upstream.url", str(remote))
    first, later = tmp_path / "a-publisher", tmp_path / "z-target"
    git(repo, "worktree", "add", "-q", "-b", "publisher", str(first), base)
    git(repo, "worktree", "add", "-q", "-b", "target", str(later), tip)
    git(first, "config", "--worktree", "remote.team/upstream.url", str(other))
    git(later, "config", "--worktree", "remote.team/upstream.url", str(remote))
    git(repo, "config", "branch.publisher.remote", "team/upstream")
    git(repo, "config", "branch.publisher.merge", "refs/heads/main")
    assert git(repo, "remote", "get-url", "team/upstream") == str(remote)
    assert git(first, "remote", "get-url", "team/upstream") == str(other)
    order = git(repo, "worktree", "list", "--porcelain")
    assert order.index(str(first)) < order.index(str(later)), order
    rows = run_audit(repo, tmp_path, monkeypatch)
    # Prove the destructive-to-evidence overwrite actually happened.
    assert git(repo, "rev-parse", "refs/remotes/team/upstream/main") == tip
    assert rows[str(later)][2] == "no", rows[str(later)]
    assert rows[str(later)][7] == "review", rows[str(later)]


@pytest.mark.needs_bash
@needs_bash
@pytest.mark.parametrize("playbook", ["autopilot-full", "autopilot-stack", "multi-phase-plan"])
def test_documented_trunk_reads_use_installed_package_and_fetched_named_ref(tmp_path, playbook):
    text = (ROOT / f"skills/poteto-mode/playbooks/{playbook}.md").read_text()
    assert "incomplete verdict if discovery or fetch fails" in text
    fetch = re.search(r"`(git fetch <trunk-remote> [^`]+)`", text).group(1)
    # The target repo's trunk does not contain the pstack package: the
    # playbook re-reads itself from the installed package, never via
    # `git show ...:skills/`.
    assert re.search(r"`git show [^`]*:skills/", text) is None
    assert "<skill dir>/playbooks/" in text
    assert "refs/remotes/<trunk-remote>/HEAD:" not in text
    pin = None
    if playbook == "multi-phase-plan":
        pin = re.search(r"`(git rev-parse --verify refs/remotes/<trunk-remote>/<branch>\^\{commit\})`", text).group(1)
    repo, remote, base, tip = fixture_repo(tmp_path)
    git(repo, "push", "-q", "team/upstream", "HEAD:refs/heads/release")
    git(remote, "symbolic-ref", "HEAD", "refs/heads/release")
    # The cached HEAD alias is stale and a local tag shadows the short ref.
    git(repo, "symbolic-ref", "refs/remotes/team/upstream/HEAD", "refs/remotes/team/upstream/main")
    git(repo, "tag", "team/upstream/release", base)
    replacements = {"<trunk-remote>": "team/upstream", "<branch>": "release"}
    for key, value in replacements.items():
        fetch = fetch.replace(key, value)
    git(repo, *fetch.split()[1:])
    assert git(repo, "rev-parse", "refs/remotes/team/upstream/release") == tip
    command = fetch
    if pin is not None:
        pin_cmd = pin
        for key, value in replacements.items():
            pin_cmd = pin_cmd.replace(key, value)
        assert git(repo, *pin_cmd.split()[1:]) == tip
        command = fetch + " && " + pin_cmd
    # A failed fetch cannot reach the read, even with a usable cached ref.
    git(repo, "remote", "set-url", "team/upstream", str(tmp_path / "absent.git"))
    failed = subprocess.run(["bash", "-c", command], cwd=repo,
                            capture_output=True, text=True)
    assert failed.returncode != 0 and failed.stdout == ""
    assert git(repo, "rev-parse", "refs/remotes/team/upstream/HEAD") == base
    assert git(repo, "rev-parse", "refs/remotes/team/upstream/release") == tip
    assert tip != base


def test_documented_feature_fetch_uses_configured_upstream(tmp_path):
    text = (ROOT / "skills/poteto-mode/playbooks/opening-a-pr.md").read_text()
    assert "branch.<branch>.remote" in text and "branch.<branch>.merge" in text
    assert "without resetting" in text and "only on success reset" in text
    fetch = re.search(r"`(git fetch <upstream-remote> [^`]+)`", text).group(1)
    repo, remote, base, tip = fixture_repo(tmp_path)
    git(repo, "config", "branch.local-trunk.merge", "refs/heads/review-branch")
    git(repo, "push", "-q", "team/upstream", "HEAD:refs/heads/review-branch")
    git(repo, "update-ref", "refs/remotes/origin/local-trunk", base)
    git(repo, "tag", "team/upstream/review-branch", base)
    name = git(repo, "config", "branch.local-trunk.remote")
    source = git(repo, "config", "branch.local-trunk.merge").removeprefix("refs/heads/")
    fetch = fetch.replace("<upstream-remote>", name).replace("<upstream-branch>", source)
    git(repo, *fetch.split()[1:])
    target = "refs/remotes/" + name + "/" + source
    git(repo, "reset", "--hard", target)
    assert git(repo, "rev-parse", "HEAD") == tip
    assert "origin" not in git(repo, "remote").splitlines()
