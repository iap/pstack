import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
AUDIT = ROOT / "skills" / "poteto-mode" / "scripts" / "worktree-audit.sh"


def _bash_available() -> bool:
    """Probe bash functionally, the way the tests actually invoke it.

    A bare `bash -c "exit 0"` passes under a Windows WSL launcher, but WSL
    bash receives a Windows path (`C:\\...`) verbatim as an argument and
    cannot open it, so every script invocation fails with a mangled path.
    Require bash to read the audit script through a path argv, exactly as
    `_audit` passes it: Git Bash/MSYS and native POSIX bash can, WSL cannot
    (those tests run on the POSIX CI lane; here they skip instead of failing).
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


# Every test executes the bash script; skip the module where bash is absent.
# The needs_bash mark deselects the module on the Windows lane, where a Git Bash
# launcher may exist but the POSIX script is covered on Ubuntu.
pytestmark = [
    pytest.mark.needs_bash,
    pytest.mark.skipif(
        not _bash_available(),
        reason="bash cannot run the audit script via a path argument (WSL launcher on Windows?)",
    ),
]


def _audit(tmp_path, trunk: str, remote: str = "origin"):
    repo = tmp_path / f"{remote}-{trunk}"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    if remote != "origin":
        subprocess.run(
            ["git", "-C", str(repo), "remote", "add", remote, str(tmp_path / "upstream.git")],
            check=True,
        )
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "symbolic-ref",
            f"refs/remotes/{remote}/HEAD",
            f"refs/remotes/{remote}/{trunk}",
        ],
        check=True,
    )
    return subprocess.run(
        ["bash", str(AUDIT), str(repo)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_audit_uses_remote_default_master(tmp_path):
    result = _audit(tmp_path, "master")
    assert "could not fetch origin; merged and pushed columns may be stale" in result.stderr
    assert "origin/main" not in result.stderr
    assert result.stdout.startswith("SIZE\tAGE\tMERGED")


def test_audit_keeps_remote_default_main(tmp_path):
    result = _audit(tmp_path, "main")
    assert "could not fetch origin; merged and pushed columns may be stale" in result.stderr
    assert result.stdout.startswith("SIZE\tAGE\tMERGED")


def test_audit_uses_named_remote(tmp_path):
    result = _audit(tmp_path, "trunk", "upstream")
    assert "could not fetch upstream; merged and pushed columns may be stale" in result.stderr
    assert "origin" not in result.stderr
    assert result.stdout.startswith("SIZE\tAGE\tMERGED")


def test_audit_reports_unknown_without_remote_default(tmp_path):
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "file.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "file.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "worktree", "add", "-q", "-b", "feature", str(tmp_path / "feature-wt")],
        check=True,
    )
    result = subprocess.run(
        ["bash", str(AUDIT), str(repo)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert "remote default branch unknown" in result.stderr
    rows = [line for line in result.stdout.splitlines() if "feature-wt" in line]
    assert rows and "unknown" in rows[0]


def _fork_tree(tmp_path):
    repo = tmp_path / "fork-repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "file.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "file.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "upstream", str(tmp_path / "upstream.git")], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(tmp_path / "origin.git")], check=True)
    trunk_branch = subprocess.check_output(
        ["git", "-C", str(repo), "symbolic-ref", "--short", "HEAD"], text=True
    ).strip()
    subprocess.run(["git", "-C", str(repo), "config", f"branch.{trunk_branch}.remote", "upstream"], check=True)
    wt = tmp_path / "feature-wt"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "feature", str(wt)], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "symbolic-ref", "refs/remotes/upstream/HEAD", "refs/remotes/upstream/main"],
        check=True,
    )
    return repo, wt


def test_audit_preserves_slash_named_remote(tmp_path):
    repo = tmp_path / "slash-repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "team/upstream", str(tmp_path / "upstream.git")], check=True)
    branch = subprocess.check_output(
        ["git", "-C", str(repo), "symbolic-ref", "--short", "HEAD"], text=True
    ).strip()
    subprocess.run(["git", "-C", str(repo), "config", f"branch.{branch}.remote", "team/upstream"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "symbolic-ref", "refs/remotes/team/upstream/HEAD", "refs/remotes/team/upstream/trunk"],
        check=True,
    )
    result = subprocess.run(["bash", str(AUDIT), str(repo)], capture_output=True, text=True, check=False)

    assert "trunk remote discovery failed; merged column unavailable" in result.stderr


def test_audit_invoked_from_linked_worktree_uses_main_upstream(tmp_path):
    repo, wt = _fork_tree(tmp_path)
    subprocess.run(["git", "-C", str(wt), "config", "branch.feature.remote", "origin"], check=True)

    result = subprocess.run(["bash", str(AUDIT), str(wt)], capture_output=True, text=True, check=False)

    assert "trunk remote discovery failed; merged column unavailable" in result.stderr


def test_audit_checks_feature_push_remote_separately(tmp_path):
    repo, wt = _fork_tree(tmp_path)
    subprocess.run(["git", "-C", str(wt), "config", "branch.feature.remote", "origin"], check=True)
    feature_sha = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "HEAD"], text=True).strip()
    subprocess.run(["git", "-C", str(repo), "update-ref", "refs/remotes/origin/feature", feature_sha], check=True)

    result = subprocess.run(["bash", str(AUDIT), str(repo)], capture_output=True, text=True, check=False)

    rows = [line for line in result.stdout.splitlines() if "feature-wt" in line]
    assert rows and "\tpushed\t" in rows[0]


def test_audit_checks_feature_on_trunk_remote(tmp_path):
    repo, wt = _fork_tree(tmp_path)
    subprocess.run(["git", "-C", str(wt), "config", "branch.feature.remote", "upstream"], check=True)
    feature_sha = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "HEAD"], text=True).strip()
    subprocess.run(["git", "-C", str(repo), "update-ref", "refs/remotes/upstream/feature", feature_sha], check=True)

    result = subprocess.run(["bash", str(AUDIT), str(repo)], capture_output=True, text=True, check=False)

    rows = [line for line in result.stdout.splitlines() if "feature-wt" in line]
    assert rows and "\tpushed\t" in rows[0]


def test_audit_handles_remote_name_with_hash(tmp_path):
    repo = tmp_path / "hash-repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "team#upstream", str(tmp_path / "upstream.git")], check=True)
    branch = subprocess.check_output(
        ["git", "-C", str(repo), "symbolic-ref", "--short", "HEAD"], text=True
    ).strip()
    subprocess.run(["git", "-C", str(repo), "config", f"branch.{branch}.remote", "team#upstream"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "symbolic-ref", "refs/remotes/team#upstream/HEAD", "refs/remotes/team#upstream/trunk"],
        check=True,
    )

    result = subprocess.run(["bash", str(AUDIT), str(repo)], capture_output=True, text=True, check=False)

    assert "trunk remote discovery failed; merged column unavailable" in result.stderr


def test_audit_handles_detached_main_worktree(tmp_path):
    repo = tmp_path / "detached-repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "file.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "file.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "--detach", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(tmp_path / "origin.git")], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/master"],
        check=True,
    )

    result = subprocess.run(["bash", str(AUDIT), str(repo)], capture_output=True, text=True, check=False)

    assert result.stdout.startswith("SIZE\tAGE\tMERGED")
    assert "unbound variable" not in result.stderr


def test_audit_uses_configured_upstream_ref_name(tmp_path):
    repo, wt = _fork_tree(tmp_path)
    subprocess.run(["git", "-C", str(wt), "config", "branch.feature.remote", "upstream"], check=True)
    subprocess.run(
        ["git", "-C", str(wt), "config", "branch.feature.merge", "refs/heads/review-feature"],
        check=True,
    )
    feature_sha = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "HEAD"], text=True).strip()
    subprocess.run(
        ["git", "-C", str(repo), "update-ref", "refs/remotes/upstream/review-feature", feature_sha],
        check=True,
    )

    result = subprocess.run(["bash", str(AUDIT), str(repo)], capture_output=True, text=True, check=False)

    rows = [line for line in result.stdout.splitlines() if "feature-wt" in line]
    assert rows and "\tpushed\t" in rows[0]


def test_audit_skips_local_upstream_as_trunk_remote(tmp_path):
    repo = tmp_path / "local-upstream-repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(tmp_path / "origin.git")], check=True)
    branch = subprocess.check_output(
        ["git", "-C", str(repo), "symbolic-ref", "--short", "HEAD"], text=True
    ).strip()
    subprocess.run(["git", "-C", str(repo), "config", f"branch.{branch}.remote", "."], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/master"],
        check=True,
    )

    result = subprocess.run(["bash", str(AUDIT), str(repo)], capture_output=True, text=True, check=False)

    assert "could not fetch origin; merged and pushed columns may be stale" in result.stderr
    assert result.stdout.startswith("SIZE\tAGE\tMERGED")


def _discoverable_tree(tmp_path, default_branch):
    seed = tmp_path / f"seed-{default_branch}"
    subprocess.run(["git", "init", "-q", str(seed)], check=True)
    subprocess.run(["git", "-C", str(seed), "symbolic-ref", "HEAD", f"refs/heads/{default_branch}"], check=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.name", "Test"], check=True)
    (seed / "file.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "file.txt"], check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-qm", "init"], check=True)
    remote = tmp_path / f"remote-{default_branch}.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(seed), str(remote)], check=True)
    subprocess.run(["git", "--git-dir=" + str(remote), "symbolic-ref", "HEAD", f"refs/heads/{default_branch}"], check=True)
    repo = tmp_path / f"repo-{default_branch}"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(remote)], check=True)
    subprocess.run(["git", "-C", str(repo), "fetch", "-q", "origin"], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "set-head", "origin", "--auto"], check=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "-b", default_branch, f"origin/{default_branch}"], check=True)
    wt = tmp_path / f"wt-{default_branch}"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "feature", str(wt)], check=True)
    return repo, wt


def test_audit_discovers_master_default_from_bare_remote(tmp_path):
    repo, wt = _discoverable_tree(tmp_path, "master")

    result = subprocess.run(["bash", str(AUDIT), str(repo)], capture_output=True, text=True, check=False)

    assert "remote default branch unknown" not in result.stderr
    rows = [line for line in result.stdout.splitlines() if str(wt) in line]
    assert rows and "\tYES\t" in rows[0]


def test_audit_discovers_main_default_from_bare_remote(tmp_path):
    repo, wt = _discoverable_tree(tmp_path, "main")

    result = subprocess.run(["bash", str(AUDIT), str(repo)], capture_output=True, text=True, check=False)

    assert "remote default branch unknown" not in result.stderr
    rows = [line for line in result.stdout.splitlines() if str(wt) in line]
    assert rows and "\tYES\t" in rows[0]


def test_audit_ignores_local_branch_shadowing_remote(tmp_path):
    repo, wt = _fork_tree(tmp_path)
    subprocess.run(["git", "-C", str(wt), "config", "branch.feature.remote", "upstream"], check=True)
    subprocess.run(
        ["git", "-C", str(wt), "config", "branch.feature.merge", "refs/heads/review-feature"],
        check=True,
    )
    (wt / "next.txt").write_text("y", encoding="utf-8")
    subprocess.run(["git", "-C", str(wt), "add", "next.txt"], check=True)
    subprocess.run(["git", "-C", str(wt), "-c", "user.email=t@e", "-c", "user.name=T", "commit", "-qm", "next"], check=True)
    head_sha = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "HEAD"], text=True).strip()
    parent_sha = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "HEAD^"], text=True).strip()
    subprocess.run(
        ["git", "-C", str(repo), "update-ref", "refs/remotes/upstream/review-feature", parent_sha],
        check=True,
    )
    subprocess.run(["git", "-C", str(repo), "branch", "upstream/review-feature", head_sha], check=True)

    result = subprocess.run(["bash", str(AUDIT), str(repo)], capture_output=True, text=True, check=False)

    rows = [line for line in result.stdout.splitlines() if "feature-wt" in line]
    assert rows and "\tahead1\t" in rows[0]


def test_audit_keeps_publication_fallback_when_trunk_discovery_fails(tmp_path):
    repo = tmp_path / "pub-fallback-repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "file.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "file.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True)
    main_branch = subprocess.check_output(
        ["git", "-C", str(repo), "symbolic-ref", "--short", "HEAD"], text=True
    ).strip()
    subprocess.run(["git", "-C", str(repo), "config", f"branch.{main_branch}.remote", "origin"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", f"branch.{main_branch}.merge", "refs/heads/main"], check=True)
    wt = tmp_path / "pub-fallback-wt"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "feature", str(wt)], check=True)
    feature_sha = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "HEAD"], text=True).strip()
    subprocess.run(["git", "-C", str(repo), "update-ref", "refs/remotes/origin/feature", feature_sha], check=True)

    result = subprocess.run(["bash", str(AUDIT), str(repo)], capture_output=True, text=True, check=False)

    rows = [line for line in result.stdout.splitlines() if "pub-fallback-wt" in line]
    assert rows and "\tpushed\t" in rows[0]
    assert "unknown" in rows[0]


def test_audit_reports_unmerged_descendant(tmp_path):
    """A feature commit ahead of trunk must not be reported as merged."""
    upstream = tmp_path / "pin-upstream.git"
    repo = tmp_path / "pin-repo"
    subprocess.run(["git", "init", "-q", "--bare", str(upstream)], check=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "symbolic-ref", "HEAD", "refs/heads/trunk"], check=True)
    (repo / "file.txt").write_text("base", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "file.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "base"], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(upstream)], check=True)
    subprocess.run(["git", "-C", str(repo), "push", "-q", "origin", "trunk"], check=True)
    subprocess.run(
        ["git", "--git-dir=" + str(upstream), "symbolic-ref", "HEAD", "refs/heads/trunk"],
        check=True,
    )
    subprocess.run(["git", "-C", str(repo), "config", "branch.trunk.remote", "origin"], check=True)

    # A linked worktree with one commit beyond the trunk.
    wt = tmp_path / "pin-wt"
    subprocess.run(
        ["git", "-C", str(repo), "worktree", "add", "-q", "-b", "feature", str(wt), "trunk"],
        check=True,
    )
    (wt / "other.txt").write_text("unrelated", encoding="utf-8")
    subprocess.run(["git", "-C", str(wt), "add", "other.txt"], check=True)
    subprocess.run(
        ["git", "-C", str(wt), "-c", "user.email=t@e", "-c", "user.name=T", "commit", "-qm", "unrelated"],
        check=True,
    )
    # This simple ancestry control does not exercise a tracking-ref overwrite.
    unrelated = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "HEAD"], text=True).strip()
    pinned = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "refs/remotes/origin/trunk"], text=True).strip()

    result = subprocess.run(["bash", str(AUDIT), str(repo)], capture_output=True, text=True, check=False)

    rows = [line for line in result.stdout.splitlines() if "pin-wt" in line]
    assert unrelated != pinned
    assert rows, result.stdout
    # The feature commit is not an ancestor of the pinned trunk commit.
    assert "\tno\t" in rows[0], rows[0]


def test_audit_fetches_without_pruning(tmp_path):
    """The audit must not delete refs when the user enables fetch pruning."""
    upstream = tmp_path / "prune-upstream.git"
    repo = tmp_path / "prune-repo"
    subprocess.run(["git", "init", "-q", "--bare", str(upstream)], check=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "file.txt").write_text("base", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "file.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "base"], check=True)
    branch = subprocess.check_output(
        ["git", "-C", str(repo), "symbolic-ref", "--short", "HEAD"], text=True
    ).strip()
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(upstream)], check=True)
    subprocess.run(["git", "-C", str(repo), "push", "-q", "origin", branch], check=True)
    subprocess.run(
        ["git", "--git-dir=" + str(upstream), "symbolic-ref", "HEAD", f"refs/heads/{branch}"],
        check=True,
    )
    subprocess.run(["git", "-C", str(repo), "config", f"branch.{branch}.remote", "origin"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "config", f"branch.{branch}.merge", f"refs/heads/{branch}"],
        check=True,
    )
    subprocess.run(["git", "-C", str(repo), "update-ref", "refs/remotes/origin/stale", "HEAD"], check=True)
    subprocess.run(["git", "-C", str(repo), "tag", "local-only"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "fetch.prune", "true"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "fetch.pruneTags", "true"], check=True)

    result = subprocess.run(["bash", str(AUDIT), str(repo)], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr
    refs = subprocess.check_output(["git", "-C", str(repo), "show-ref"], text=True)
    assert "refs/remotes/origin/stale" in refs
    assert "refs/tags/local-only" in refs


def _fake_bin(tmp_path, name, body):
    bindir = tmp_path / "fakebin"
    bindir.mkdir(exist_ok=True)
    script = bindir / name
    script.write_text(body, encoding="utf-8")
    script.chmod(0o755)
    return bindir


def _fake_rg(tmp_path):
    """Deterministic rg stand-in (grep-backed): CI runners may lack rg or
    apply ignore rules the local dev machine does not, either of which
    silently turns these transcript tests into rg-missing cases."""
    return _fake_bin(
        tmp_path,
        "rg",
        "#!/bin/bash\n"
        "pats=(); dir=''\n"
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in\n'
        "    -F|-l) shift ;;\n"
        '    -e) pats+=("$2"); shift 2 ;;\n'
        '    *) dir="$1"; shift ;;\n'
        "  esac\n"
        "done\n"
        "args=(-rlF)\n"
        'for p in "${pats[@]}"; do args+=(-e "$p"); done\n'
        'exec grep "${args[@]}" "$dir"\n',
    )


def _env_with_bin(bindir, **extra):
    env = dict(os.environ)
    env["PATH"] = f"{bindir}:{env['PATH']}"
    env.update(extra)
    return env


def _row_for(result, wt):
    rows = [line for line in result.stdout.splitlines() if str(wt) in line]
    assert rows, result.stdout
    return rows[0].split("\t")


def test_transcripts_dir_without_argument_is_usage_error(tmp_path):
    result = subprocess.run(
        ["bash", str(AUDIT), "--transcripts-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "requires a directory argument" in result.stderr
    assert "unbound variable" not in result.stderr


def test_empty_transcript_search_is_not_a_scan_failure(tmp_path):
    repo, wt = _discoverable_tree(tmp_path, "master")
    empty = tmp_path / "empty-transcripts"
    empty.mkdir()
    marker = tmp_path / "rg-called"
    bindir = _fake_bin(
        tmp_path, "rg", f'#!/bin/bash\ntouch "{marker}"\nexit 1\n'
    )

    result = subprocess.run(
        ["bash", str(AUDIT), str(repo), "--transcripts-dir", str(empty)],
        capture_output=True,
        text=True,
        check=False,
        env=_env_with_bin(bindir),
    )

    # rg exit 1 (no matches) is a successful empty scan, not a failure; the
    # merged worktree still lands in review via the have_chat rule. The
    # marker proves the search actually invoked rg on this lane.
    assert marker.exists()
    assert "rg not found" not in result.stderr
    assert "rg scan failed" not in result.stderr
    assert _row_for(result, wt)[-2] == "review"


def test_unreadable_transcript_timestamp_voids_recency(tmp_path):
    repo, wt = _discoverable_tree(tmp_path, "master")
    store = tmp_path / "chatstore"
    store.mkdir()
    (store / "chat.jsonl").write_text(f"{wt}/\n", encoding="utf-8")
    real_stat = shutil.which("stat")
    bindir = _fake_bin(
        tmp_path,
        "stat",
        '#!/bin/bash\n'
        'for a in "$@"; do case "$a" in *chatstore*) touch "$STAT_MARKER"; exit 1;; esac; done\n'
        f'exec {real_stat} "$@"\n',
    )
    # PR lookup must succeed so ONLY the timestamp failure can void recency.
    _fake_bin(tmp_path, "gh", "#!/bin/bash\necho '[]'\n")
    bindir = _fake_rg(tmp_path)
    marker = tmp_path / "stat-called"

    result = subprocess.run(
        ["bash", str(AUDIT), str(repo), "--transcripts-dir", str(store)],
        capture_output=True,
        text=True,
        check=False,
        env=_env_with_bin(bindir, STAT_MARKER=str(marker)),
    )

    # A matched transcript whose mtime cannot be read must void recency:
    # never "safe" from an unverified scan (the failure used to die in a
    # pipeline subshell). Assert the shim actually ran, the warning fired,
    # and only then the review bucket.
    assert marker.exists()
    assert "transcript timestamp lookup failed" in result.stderr
    assert _row_for(result, wt)[-2] == "review"


def test_gh_failure_reports_pr_unknown(tmp_path):
    repo, wt = _discoverable_tree(tmp_path, "master")
    bindir = _fake_bin(tmp_path, "gh", "#!/bin/bash\nexit 1\n")

    result = subprocess.run(
        ["bash", str(AUDIT), str(repo)],
        capture_output=True,
        text=True,
        check=False,
        env=_env_with_bin(bindir),
    )

    cols = _row_for(result, wt)
    assert cols[5] == "pr-unknown"  # PR column
    assert cols[-2] == "review"


def test_failed_transcript_search_cleans_temp_files(tmp_path):
    repo, wt = _discoverable_tree(tmp_path, "master")
    store = tmp_path / "chatstore"
    store.mkdir()
    bindir = _fake_bin(tmp_path, "rg", "#!/bin/bash\nexit 2\n")
    audittmp = tmp_path / "audittmp"
    audittmp.mkdir()

    result = subprocess.run(
        ["bash", str(AUDIT), str(repo), "--transcripts-dir", str(store)],
        capture_output=True,
        text=True,
        check=False,
        env=_env_with_bin(bindir, TMPDIR=str(audittmp)),
    )

    assert "rg scan failed" in result.stderr
    assert list(audittmp.iterdir()) == []


def test_relative_transcripts_dir_resolves_from_caller_cwd(tmp_path):
    repo, wt = _discoverable_tree(tmp_path, "master")
    caller = tmp_path / "caller"
    relstore = caller / "relstore"
    relstore.mkdir(parents=True)
    (relstore / "chat.jsonl").write_text(f"{wt}/\n", encoding="utf-8")
    bindir = _fake_rg(tmp_path)

    result = subprocess.run(
        ["bash", str(AUDIT), str(repo), "--transcripts-dir", "relstore"],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(caller),
        env=_env_with_bin(bindir),
    )

    # The relative store resolves against the caller's cwd (before the
    # script cd's to the repo), so the chat is found.
    assert result.returncode == 0, result.stderr
    assert "rg scan failed" not in result.stderr
    assert _row_for(result, wt)[6] != "-"


def test_nonexistent_transcripts_dir_is_argument_error(tmp_path):
    result = subprocess.run(
        ["bash", str(AUDIT), "--transcripts-dir", str(tmp_path / "missing")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "is not a directory" in result.stderr


def test_empty_explicit_transcripts_dir_rejected(tmp_path):
    for argv in (["--transcripts-dir", ""], ["--transcripts-dir="]):
        result = subprocess.run(
            ["bash", str(AUDIT), *argv],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 2, argv
        assert "non-empty" in result.stderr, argv


def test_recent_chat_signal_survives_gh_failure(tmp_path):
    repo, wt = _discoverable_tree(tmp_path, "master")
    store = tmp_path / "chatstore"
    store.mkdir()
    (store / "chat.jsonl").write_text(f"{wt}/\n", encoding="utf-8")
    bindir = _fake_bin(tmp_path, "gh", "#!/bin/bash\nexit 1\n")
    _fake_rg(tmp_path)

    result = subprocess.run(
        ["bash", str(AUDIT), str(repo), "--transcripts-dir", str(store)],
        capture_output=True,
        text=True,
        check=False,
        env=_env_with_bin(bindir),
    )

    # Known recent chat keeps its explicit verify-recent-chat signal even
    # when PR lookup fails (never safe, but the playbook trigger survives).
    cols = _row_for(result, wt)
    assert cols[5] == "pr-unknown"
    assert cols[6] != "-"
    assert cols[-2] == "verify-recent-chat"


def test_alternate_store_old_chat_is_not_safe(tmp_path):
    repo, wt = _discoverable_tree(tmp_path, "master")
    store = tmp_path / "chatstore"
    store.mkdir()
    chat = store / "chat.jsonl"
    chat.write_text(f"{wt}/\n", encoding="utf-8")
    old = chat.stat().st_mtime - 10 * 86400
    os.utime(chat, (old, old))
    bindir = _fake_bin(tmp_path, "gh", "#!/bin/bash\necho '[]'\n")
    _fake_rg(tmp_path)

    result = subprocess.run(
        ["bash", str(AUDIT), str(repo), "--transcripts-dir", str(store)],
        capture_output=True,
        text=True,
        check=False,
        env=_env_with_bin(bindir),
    )

    # An alternate store's old chat is partial evidence: merged + chat from
    # an explicit store routes to verify-recent-chat, never safe.
    cols = _row_for(result, wt)
    assert cols[2] == "YES"
    assert cols[-2] == "verify-recent-chat"
