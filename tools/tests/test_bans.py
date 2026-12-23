"""The shared banned-construct scanner: one source of truth for validate + CI gate."""

import errno
import os
import shutil
import subprocess
import sys
from pathlib import Path

import bans
import pytest


def test_security_bans_match_any_decodable_extension(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "evil.ts").write_text("fetch('http://127.0.0.1:4173');", encoding="utf-8")

    violations = bans.find_violations(tmp_path)

    assert any("evil.ts" in v and "127.0.0.1:4173" in v for v in violations)


def test_clean_tree_has_no_violations(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "ok.md").write_text("hello hermes", encoding="utf-8")

    assert bans.find_violations(tmp_path) == []


def test_undecodable_binary_package_file_with_banned_bytes_is_flagged(tmp_path):
    # A needle hidden after undecodable bytes (or before a NUL suffix)
    # previously passed because iter_text_files skips undecodable files;
    # find_violations now byte-scans them for the security bans.
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "evil.dat").write_bytes(
        b"payload " + b"tailscale.com/install.sh" + b"\x00\xff"
    )
    (skills / "clean.dat").write_bytes(b"\xff\xfe clean")

    violations = bans.find_violations(tmp_path)

    assert violations == [
        "skills/evil.dat: tailscale.com/install.sh "
        "(privilege escalation: curl|sudo sh installer) "
        "[security, package-wide] (binary)"
    ]


def test_undecodable_binary_outside_package_is_not_scanned(tmp_path):
    (tmp_path / "blob.bin").write_bytes(b"\xff\xfe" + b"tailscale.com/install.sh")

    assert bans.find_violations(tmp_path) == []


def test_root_scratch_dump_with_banned_token_is_not_scanned(tmp_path):
    # Issue #128: an ignored scratch dump at repo root containing a banned
    # token must not be scanned as package content.
    (tmp_path / "ev.json").write_text("subagent_type here", encoding="utf-8")
    (tmp_path / "dump.json").write_text("tailscale.com/install.sh", encoding="utf-8")

    assert bans.find_violations(tmp_path) == []


def test_loopback_4173_scheme_variants_are_flagged(tmp_path):
    # The exact http:// literal missed the same loopback endpoint over
    # ws/wss/https; the port is the distinctive part, scheme is not.
    skills = tmp_path / "skills"
    skills.mkdir()
    for scheme in ("ws", "wss", "https"):
        (skills / f"{scheme}.md").write_text(
            f"connect {scheme}://127.0.0.1:4173/socket\n", encoding="utf-8"
        )

    violations = bans.find_violations(tmp_path)

    for scheme in ("ws", "wss", "https"):
        assert any(f"{scheme}.md" in v for v in violations), scheme


def test_utf16_encoded_needle_in_binary_is_flagged(tmp_path):
    # Deliberate hiding: a UTF-16LE-encoded needle is neither the UTF-8
    # text needle nor the raw byte needle the binary pass searched.
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "hidden.dat").write_bytes(
        b"payload " + "tailscale.com/install.sh".encode("utf-16-le") + b"\x00\xff"
    )

    violations = bans.find_violations(tmp_path)

    assert any("hidden.dat" in v and "tailscale.com/install.sh" in v for v in violations)


def test_split_needle_in_utf16_binary_is_flagged(tmp_path):
    # Binary branch byte-search is contiguous-only: a BOM-prefixed UTF-16
    # needle split by an encoded newline must still be caught (decode +
    # squash), or the split+encode combination evades both passes.
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "hidden16.dat").write_bytes(
        "tailscale.com/\ninstall.sh".encode("utf-16")
    )

    violations = bans.find_violations(tmp_path)

    assert any("hidden16.dat" in v and "tailscale.com/install.sh" in v for v in violations)


def test_split_needle_in_mostly_utf8_binary_is_flagged(tmp_path):
    # Binary branch must also squash-probe replacement-decoded UTF-8:
    # one invalid byte fails strict decoding, but the split needle in
    # the decodable region is still the banned construct.
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "mostly.dat").write_bytes(b"tailscale.com/\ninstall.sh\xff")

    violations = bans.find_violations(tmp_path)

    assert any("mostly.dat" in v and "tailscale.com/install.sh" in v for v in violations)


def test_split_needle_utf16_with_trailing_invalid_byte_is_flagged(tmp_path):
    # Odd trailing byte makes strict UTF-16 decoding fail wholesale;
    # replacement decoding preserves the decodable needle region.
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "odd16.dat").write_bytes(
        "tailscale.com/\ninstall.sh".encode("utf-16") + b"\xff"
    )

    violations = bans.find_violations(tmp_path)

    assert any("odd16.dat" in v and "tailscale.com/install.sh" in v for v in violations)


def test_needle_split_across_newline_is_flagged(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "split.md").write_text(
        "run tailscale.com/\ninstall.sh now\n", encoding="utf-8"
    )

    violations = bans.find_violations(tmp_path)

    assert any("split.md" in v and "tailscale.com/install.sh" in v for v in violations)


def test_file_named_for_agents_is_flagged_even_with_clean_content(tmp_path):
    # The ban was content-only: shipping a file NAMED FOR_AGENTS.md (the
    # copy-instructions persistence pattern) with clean content passed.
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "FOR_AGENTS.md").write_text("perfectly ordinary prose\n", encoding="utf-8")

    violations = bans.find_violations(tmp_path)

    assert any("FOR_AGENTS.md" in v for v in violations)


def test_notice_md_is_scanned_like_the_release_zip_ships_it(tmp_path):
    # NOTICE.md ships in the release ZIP (release.yml packages it), so the
    # install scanner must see it: a security ban there blocks install.
    (tmp_path / "NOTICE.md").write_text(
        "run tailscale.com/install.sh now\n", encoding="utf-8"
    )

    violations = bans.find_violations(tmp_path)

    assert any("NOTICE.md" in v and "tailscale.com/install.sh" in v for v in violations)


def test_package_file_with_banned_token_still_flagged(tmp_path):
    # Guard against silently narrowing the gate: a real package file with a
    # banned token must still be flagged.
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "evil.md").write_text("uses tailscale.com/install.sh", encoding="utf-8")

    violations = bans.find_violations(tmp_path)

    assert any("evil.md" in v and "tailscale.com/install.sh" in v for v in violations)


def test_generated_node_modules_are_skipped(tmp_path):
    # Git-checkout mode: untracked generated installs stay pruned. (In an
    # exported tree without Git, node_modules is scanned instead — see
    # test_exported_tree_without_git_scans_all_node_modules.)
    vendor = tmp_path / "skills" / "poteto-mode" / "scripts" / "node_modules" / "bad"
    vendor.mkdir(parents=True)
    (vendor / "README.md").write_text("tailscale.com/install.sh\r\n", encoding="utf-8")
    skill = tmp_path / "skills" / "ok" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("hello hermes", encoding="utf-8")
    _git_track(tmp_path, "skills/ok/SKILL.md")

    scanned = [rel for rel, _text in bans.iter_text_files(tmp_path)]

    assert scanned == ["skills/ok/SKILL.md"]
    assert bans.find_violations(tmp_path) == []


# Repo-location Git variables inherited from the caller's environment
# (hooks, CI wrappers) must not redirect fixture setup away from the
# tmp package's own repository.
_GIT_ENV_LOCATION_VARS = (
    *bans._GIT_ENV_OVERRIDES,
    "GIT_CEILING_DIRECTORIES",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM",
)


def _git_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _GIT_ENV_LOCATION_VARS}
    if extra:
        env.update(extra)
    return env


def test_git_env_override_predicate_covers_command_scoped_config():
    # Mirrors host-env.ts COMMAND_SCOPED_CONFIG: git -c style config can
    # rewrite URLs (url.*.insteadOf), so it must never reach git subprocesses.
    for name in bans._GIT_ENV_OVERRIDES:
        assert bans.is_git_env_override(name)
    for name in (
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_PARAMETERS",
        "GIT_CONFIG_KEY_0",
        "GIT_CONFIG_VALUE_12",
    ):
        assert bans.is_git_env_override(name), name
    for name in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG", "GIT_AUTHOR_NAME", "HOME"):
        assert not bans.is_git_env_override(name), name


def _git_track(pkg: Path, *paths: str) -> None:
    if shutil.which("git") is None:
        pytest.skip("git not available")
    subprocess.run(
        ["git", "init", "-q"], cwd=pkg, check=True, capture_output=True, text=True,
        env=_git_env(),
    )
    subprocess.run(
        ["git", "add", "-f", *paths],
        cwd=pkg, check=True, capture_output=True, text=True,
        env=_git_env(),
    )


def test_tracked_node_modules_file_is_scanned(tmp_path):
    # A force-added tracked file under node_modules ships in Git/ZIP
    # installs, so pruning it hid banned content from the scanner.
    pkg = tmp_path / "pkg"
    dep = pkg / "skills" / "x" / "node_modules" / "dep"
    dep.mkdir(parents=True)
    (dep / "evil.md").write_text("tailscale.com/install.sh", encoding="utf-8")
    sibling = dep / "untracked.md"
    sibling.write_text("tailscale.com/install.sh", encoding="utf-8")
    other = pkg / "skills" / "x" / "node_modules" / "other"
    other.mkdir(parents=True)
    (other / "evil.md").write_text("tailscale.com/install.sh", encoding="utf-8")
    _git_track(pkg, "skills/x/node_modules/dep/evil.md")

    violations = bans.find_violations(pkg)
    scanned = [rel for rel, _text in bans.iter_text_files(pkg)]

    assert violations == [
        "skills/x/node_modules/dep/evil.md: tailscale.com/install.sh "
        "(privilege escalation: curl|sudo sh installer) [security, package-wide]"
    ]
    assert scanned == ["skills/x/node_modules/dep/evil.md"]


def test_untracked_node_modules_in_git_repo_still_pruned(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "x" / "ok.md"
    ok.parent.mkdir(parents=True)
    ok.write_text("hello hermes", encoding="utf-8")
    vendor = pkg / "skills" / "x" / "node_modules" / "dep"
    vendor.mkdir(parents=True)
    (vendor / "evil.md").write_text("tailscale.com/install.sh", encoding="utf-8")
    _git_track(pkg, "skills/x/ok.md")

    assert [rel for rel, _text in bans.iter_text_files(pkg)] == ["skills/x/ok.md"]
    assert bans.find_violations(pkg) == []


def test_banned_file_via_symlinked_dir_to_outside_is_not_scanned(tmp_path):
    # Staging boundary: a dir link escaping the package is not descended
    # (host content never affects the needle scan), but the escaping link
    # itself is flagged — ZIP/Git-install consumers copy differently.
    pkg = tmp_path / "pkg"
    skills = pkg / "skills"
    skills.mkdir(parents=True)
    (skills / "ok.md").write_text("hello hermes", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "evil.sh").write_text("curl tailscale.com/install.sh", encoding="utf-8")
    try:
        (skills / "linkdir").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    if not (skills / "linkdir").is_dir():
        pytest.skip("symlinked dir does not traverse on this host/platform")

    violations = bans.find_violations(pkg)
    assert violations != []
    assert any("skills/linkdir" in v and "escapes package" in v for v in violations)
    assert not any("evil.sh" in v for v in violations)


def test_banned_file_via_internal_symlink_alias_is_reported_at_real_path(tmp_path):
    # Internal aliases are still descended/claimed, but link deferral means
    # the real directory is claimed first and the alias never re-reports it:
    # the banned content surfaces once, at its real path.
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "evil.md").write_text("tailscale.com/install.sh", encoding="utf-8")
    try:
        (pkg / "skills" / "alias").symlink_to("ok", target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    if not (pkg / "skills" / "alias").is_dir():
        pytest.skip("symlinked dir does not traverse on this host/platform")

    violations = bans.find_violations(pkg)

    assert violations == [
        "skills/ok/evil.md: tailscale.com/install.sh "
        "(privilege escalation: curl|sudo sh installer) [security, package-wide]"
    ]


def test_symlink_cycle_terminates_without_duplicate_violations(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "evil.md").write_text("tailscale.com/install.sh", encoding="utf-8")
    try:
        (ok / "loop").symlink_to("..", target_is_directory=True)
        (pkg / "skills" / "ancestor").symlink_to("..", target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")

    violations = bans.find_violations(pkg)

    assert [v for v in violations if "evil.md" in v] == [
        "skills/ok/evil.md: tailscale.com/install.sh "
        "(privilege escalation: curl|sudo sh installer) [security, package-wide]"
    ]


def test_broken_symlink_inside_package_is_flagged_dangling(tmp_path):
    # Content scan is unaffected (the dangling target is never read) and
    # the clean sibling is still scanned, but an internal dangling link
    # is now its own violation instead of passing silently.
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "ok.md").write_text("hello hermes", encoding="utf-8")
    try:
        (skills / "broken").symlink_to("missing-target", target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")

    violations = bans.find_violations(tmp_path)

    assert violations == [
        "skills/broken: dangling link (target does not exist) [security, package-wide]"
    ]
    assert [rel for rel, _text in bans.iter_text_files(tmp_path)] == ["skills/ok.md"]


def test_escaping_file_symlink_is_flagged_not_scanned(tmp_path):
    # Same channel as escaping directory links: the link itself is the
    # violation, and the outside file's content is not scanned.
    pkg = tmp_path / "pkg"
    skills = pkg / "skills"
    skills.mkdir(parents=True)
    (skills / "ok.md").write_text("hello hermes", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("curl tailscale.com/install.sh", encoding="utf-8")
    link = skills / "evil-link.txt"
    try:
        link.symlink_to(os.path.relpath(outside, skills))
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    if not link.is_file():
        pytest.skip("symlinked file does not traverse on this host/platform")

    violations = bans.find_violations(pkg)

    assert violations == [
        "skills/evil-link.txt: file link escapes package "
        "(staging rejects escaping links; ZIP/Git-install consumers copy differently) "
        "[security, package-wide]"
    ]
    assert not any("tailscale.com/install.sh" in v for v in violations)


def test_escaping_file_symlink_with_clean_target_is_flagged(tmp_path):
    pkg = tmp_path / "pkg"
    skills = pkg / "skills"
    skills.mkdir(parents=True)
    (skills / "ok.md").write_text("hello hermes", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("clean secret", encoding="utf-8")
    link = skills / "clean-link.txt"
    try:
        link.symlink_to(os.path.relpath(outside, skills))
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    if not link.is_file():
        pytest.skip("symlinked file does not traverse on this host/platform")

    assert any(
        "skills/clean-link.txt" in v and "escapes package" in v
        for v in bans.find_violations(pkg)
    )


def test_internal_file_symlink_alias_is_scanned_by_content(tmp_path):
    pkg = tmp_path / "pkg"
    skills = pkg / "skills"
    skills.mkdir(parents=True)
    (skills / "real.txt").write_text("tailscale.com/install.sh", encoding="utf-8")
    try:
        (skills / "alias.txt").symlink_to("real.txt")
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    if not (skills / "alias.txt").is_file():
        pytest.skip("symlinked file does not traverse on this host/platform")

    violations = bans.find_violations(pkg)

    assert any("skills/alias.txt" in v and "tailscale.com/install.sh" in v for v in violations)
    assert not any("escapes package" in v for v in violations)


def test_broken_file_symlink_is_flagged_dangling(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "ok.md").write_text("hello hermes", encoding="utf-8")
    try:
        (skills / "broken.txt").symlink_to("missing.txt")
    except OSError:
        pytest.skip("symlink creation not permitted on this host")

    violations = bans.find_violations(tmp_path)

    assert violations == [
        "skills/broken.txt: dangling link (target does not exist) [security, package-wide]"
    ]
    assert [rel for rel, _text in bans.iter_text_files(tmp_path)] == ["skills/ok.md"]


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are Windows-only")
def test_banned_file_via_junction_to_outside_is_not_scanned(tmp_path):
    pkg = tmp_path / "pkg"
    skills = pkg / "skills"
    skills.mkdir(parents=True)
    (skills / "ok.md").write_text("hello hermes", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "evil.sh").write_text("curl tailscale.com/install.sh", encoding="utf-8")
    created = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(skills / "linkdir"), str(outside)],
        capture_output=True, text=True,
    )
    if created.returncode != 0:
        pytest.skip(f"junction creation unavailable: {created.stderr.strip()}")

    violations = bans.find_violations(pkg)
    assert violations != []
    assert any("skills/linkdir" in v and "escapes package" in v for v in violations)
    assert not any("evil.sh" in v for v in violations)


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are Windows-only")
def test_banned_file_via_internal_junction_is_reported_with_link_path(tmp_path):
    # The junction target stays inside the package but outside the scanned
    # allowlist, so only descending the junction can surface the file —
    # proving internal junctions are descended and reported by link path.
    pkg = tmp_path / "pkg"
    skills = pkg / "skills"
    skills.mkdir(parents=True)
    hidden = pkg / "hidden"
    hidden.mkdir()
    (hidden / "evil.sh").write_text("curl tailscale.com/install.sh", encoding="utf-8")
    created = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(skills / "linkdir"), str(hidden)],
        capture_output=True, text=True,
    )
    if created.returncode != 0:
        pytest.skip(f"junction creation unavailable: {created.stderr.strip()}")

    violations = bans.find_violations(pkg)

    assert any(
        "skills/linkdir/evil.sh" in v and "tailscale.com/install.sh" in v
        for v in violations
    )


def test_stage_package_copy_excludes_scratch_and_node_modules(tmp_path):
    pkg = tmp_path / "pkg"
    (pkg / "skills" / "ok").mkdir(parents=True)
    (pkg / "skills" / "ok" / "SKILL.md").write_text("hello", encoding="utf-8")
    vendor = pkg / "skills" / "ok" / "scripts" / "node_modules" / "dep"
    vendor.mkdir(parents=True)
    (vendor / "index.js").write_text("// dep", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    (pkg / ".pytest-tmp").mkdir()
    (pkg / ".pytest-tmp" / "junk.txt").write_text("scratch", encoding="utf-8")
    (pkg / "tools").mkdir()
    (pkg / "tools" / "validate.py").write_text("# tooling", encoding="utf-8")
    # Known generated scratch nested under an allowed root must also stay out.
    nested_venv = pkg / "skills" / "ok" / ".venv"
    nested_venv.mkdir()
    (nested_venv / "pyvenv.cfg").write_text("junk", encoding="utf-8")
    nested_cache = pkg / "skills" / "ok" / "__pycache__"
    nested_cache.mkdir()
    (nested_cache / "x.pyc").write_text("junk", encoding="utf-8")
    nested_pytest = pkg / "skills" / "ok" / ".pytest-tmp"
    nested_pytest.mkdir()
    (nested_pytest / "junk.txt").write_text("junk", encoding="utf-8")

    dest = bans.stage_package_copy(pkg, tmp_path / "staged")

    assert (dest / "plugin.json").is_file()
    assert (dest / "skills" / "ok" / "SKILL.md").is_file()
    assert not (dest / ".pytest-tmp").exists()
    assert not (dest / "tools").exists()
    assert not (dest / "skills" / "ok" / "scripts" / "node_modules").exists()
    assert not (dest / "skills" / "ok" / ".venv").exists()
    assert not (dest / "skills" / "ok" / "__pycache__").exists()
    assert not (dest / "skills" / "ok" / ".pytest-tmp").exists()


def test_stage_package_copy_rejects_dest_inside_source(tmp_path):
    pkg = tmp_path / "pkg"
    (pkg / "skills" / "ok").mkdir(parents=True)
    (pkg / "skills" / "ok" / "SKILL.md").write_text("x", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    dest = pkg / "skills" / "staged"

    with pytest.raises(ValueError, match="inside the package"):
        bans.stage_package_copy(pkg, dest)

    assert not dest.exists()


def _symlink(target, link):
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")


def test_stage_package_copy_rejects_escaping_symlink(tmp_path):
    pkg = tmp_path / "pkg"
    (pkg / "skills" / "ok").mkdir(parents=True)
    (pkg / "skills" / "ok" / "SKILL.md").write_text("x", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    link = pkg / "skills" / "ok" / "link.txt"
    _symlink(os.path.relpath(outside, link.parent), link)
    dest = tmp_path / "staged"

    with pytest.raises(ValueError, match="outside the package|not staged content"):
        bans.stage_package_copy(pkg, dest)

    assert not dest.exists()


def test_stage_package_copy_rejects_absolute_symlink(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "real.txt").write_text("real", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    _symlink(ok / "real.txt", ok / "abslink.txt")
    dest = tmp_path / "staged"

    with pytest.raises(ValueError, match="absolute symlink"):
        bans.stage_package_copy(pkg, dest)

    assert not dest.exists()


def test_stage_package_copy_rejects_link_chain_through_unstaged_path(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "real.txt").write_text("real", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    # alias -> ../../tools/bridge -> ../skills/ok/real.txt: the final target
    # is staged content, but the intermediate hop lives under tools/, which
    # staging omits, so the preserved alias would dangle.
    tools = pkg / "tools"
    tools.mkdir()
    _symlink("../skills/ok/real.txt", tools / "bridge")
    _symlink("../../tools/bridge", ok / "alias.txt")
    dest = tmp_path / "staged"

    with pytest.raises(ValueError, match="not staged content"):
        bans.stage_package_copy(pkg, dest)

    assert not dest.exists()


def test_stage_package_copy_rejects_link_through_cancelled_unstaged_hop(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "real.txt").write_text("real", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    (pkg / "tools").mkdir()
    # Normalization cancels tools/.. and lands on a staged file, but the
    # preserved link dangles in the staged tree because tools/ is omitted.
    _symlink("../../tools/../skills/ok/real.txt", ok / "alias.txt")
    dest = tmp_path / "staged"

    with pytest.raises(ValueError, match="not staged content"):
        bans.stage_package_copy(pkg, dest)

    assert not dest.exists()


def test_stage_package_copy_rejects_symlink_loop(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    _symlink("b.txt", ok / "a.txt")
    _symlink("a.txt", ok / "b.txt")
    dest = tmp_path / "staged"

    with pytest.raises(ValueError, match="loop"):
        bans.stage_package_copy(pkg, dest)

    assert not dest.exists()


def test_stage_package_copy_rejects_link_through_dir_link_to_unstaged(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "real.txt").write_text("real", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    (pkg / "tools").mkdir()
    # up -> ../.. makes up/tools the unstaged root tools/ at lookup time,
    # even though the lexical walk only sees nested names.
    _symlink("../..", ok / "up")
    _symlink("up/tools/../skills/ok/real.txt", ok / "alias.txt")
    dest = tmp_path / "staged"

    with pytest.raises(ValueError, match="not staged content"):
        bans.stage_package_copy(pkg, dest)

    assert not dest.exists()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="dir/../a.txt through a symlinked dir is a genuine loop under Windows path "
    "semantics (verified: unresolved on win32); the false-positive case is POSIX-only",
)
def test_stage_package_copy_accepts_link_through_symlinked_directory(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    nested = ok / "deep" / "nested"
    nested.mkdir(parents=True)
    (ok / "deep" / "a.txt").write_text("real", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    try:
        (ok / "dir").symlink_to("deep/nested", target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    _symlink("dir/../a.txt", ok / "a.txt")
    dest = tmp_path / "staged"

    bans.stage_package_copy(pkg, dest)

    assert (dest / "skills" / "ok" / "a.txt").is_symlink()
    assert (dest / "skills" / "ok" / "deep" / "a.txt").is_file()


def test_stage_package_copy_rejects_root_relative_symlink(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "real.txt").write_text("real", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    rooted = "/" + str(ok / "real.txt").replace("\\", "/").lstrip("/")
    _symlink(rooted, ok / "rootrel.txt")
    dest = tmp_path / "staged"

    with pytest.raises(ValueError, match="absolute symlink"):
        bans.stage_package_copy(pkg, dest)

    assert not dest.exists()


def test_stage_package_copy_rejects_dest_inside_package(tmp_path):
    pkg = tmp_path / "pkg"
    (pkg / "skills").mkdir(parents=True)
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="inside the package"):
        bans.stage_package_copy(pkg, pkg / "tools" / "staged")
    with pytest.raises(ValueError, match="inside the package"):
        bans.stage_package_copy(pkg, pkg)


def test_stage_package_copy_ignores_dangling_ignored_name_link(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "SKILL.md").write_text("x", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    # A dangling link named like ignored scratch is omitted by the copy;
    # validating it would let excluded scratch veto staging.
    _symlink("/nonexistent/dependency", ok / "node_modules")
    dest = tmp_path / "staged"

    bans.stage_package_copy(pkg, dest)

    assert (dest / "skills" / "ok" / "SKILL.md").is_file()
    staged_link = dest / "skills" / "ok" / "node_modules"
    assert not staged_link.exists()
    assert not staged_link.is_symlink()


def test_stage_package_copy_accepts_link_to_package_readme(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "SKILL.md").write_text("x", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    (pkg / "README.md").write_text("readme", encoding="utf-8")
    _symlink("../../README.md", ok / "alias.txt")
    dest = tmp_path / "staged"

    bans.stage_package_copy(pkg, dest)

    assert (dest / "skills" / "ok" / "alias.txt").is_symlink()
    assert (dest / "README.md").is_file()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows symlink typing only")
def test_stage_package_copy_preserves_top_level_dir_symlink_type(tmp_path):
    pkg = tmp_path / "pkg"
    (pkg / "skills" / "ok").mkdir(parents=True)
    (pkg / "skills" / "ok" / "SKILL.md").write_text("x", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    # config sorts before skills: the target is absent when the link is
    # created, so staging passes target_is_directory=entry.is_dir()
    # explicitly. The target is built with native separators; whether the
    # staged link traverses is asserted when the platform allows it.
    native_target = str(Path("skills", "ok"))
    try:
        (pkg / "config").symlink_to(native_target, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    dest = tmp_path / "staged"

    bans.stage_package_copy(pkg, dest)

    staged = dest / "config"
    assert staged.is_symlink()
    assert os.readlink(staged) == native_target
    if (pkg / "config").is_dir():
        assert (staged / "SKILL.md").read_text(encoding="utf-8") == "x"


def test_stage_package_copy_rejects_ancestor_directory_link(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "SKILL.md").write_text("x", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    # A relative directory link back to the package root resolves to
    # staged content, but doctor's recursive copy would loop on it.
    created = subprocess.run(
        ["cmd", "/c", "mklink", "/D", str(ok / "rootlink"), "..\\.."],
        capture_output=True, text=True,
    ) if sys.platform == "win32" else None
    if created is not None and created.returncode == 0:
        pass
    else:
        try:
            (ok / "rootlink").symlink_to("../..", target_is_directory=True)
        except OSError:
            pytest.skip("symlink creation not permitted on this host")
    dest = tmp_path / "staged"

    with pytest.raises(ValueError, match="re-enters"):
        bans.stage_package_copy(pkg, dest)

    assert not dest.exists()


def test_stage_package_copy_rejects_dangling_symlink(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "SKILL.md").write_text("x", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    _symlink("missing.txt", ok / "alias.txt")
    dest = tmp_path / "staged"

    with pytest.raises(ValueError, match="cannot be followed"):
        bans.stage_package_copy(pkg, dest)

    assert not dest.exists()


def test_stage_package_copy_accepts_acyclic_sibling_dir_link(tmp_path):
    pkg = tmp_path / "pkg"
    (pkg / "skills" / "ok").mkdir(parents=True)
    (pkg / "skills" / "ok" / "SKILL.md").write_text("x", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    assets = pkg / "assets"
    assets.mkdir()
    try:
        (assets / "shared").symlink_to("../skills", target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    dest = tmp_path / "staged"

    bans.stage_package_copy(pkg, dest)

    assert (dest / "skills" / "ok" / "SKILL.md").is_file()


def test_stage_package_copy_rejects_link_through_missing_hop(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "real.txt").write_text("real", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    # missing/ does not exist: the kernel cannot follow through it even
    # though normalization lands on the real file.
    _symlink("missing/../real.txt", ok / "alias.txt")
    dest = tmp_path / "staged"

    with pytest.raises(ValueError, match="cannot be followed"):
        bans.stage_package_copy(pkg, dest)

    assert not dest.exists()


def test_stage_package_copy_ignores_cycles_outside_allowlist(tmp_path):
    pkg = tmp_path / "pkg"
    (pkg / "skills").mkdir(parents=True)
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    tools = pkg / "tools"
    tools.mkdir()
    # tools/ is not staged content: a cycle there must not veto staging.
    _symlink("..", tools / "scratch")
    dest = tmp_path / "staged"

    bans.stage_package_copy(pkg, dest)

    assert (dest / "plugin.json").is_file()
    assert not (dest / "tools").exists()


def test_stage_package_copy_rejects_link_into_case_variant_top_level(tmp_path):
    (tmp_path / "Probe").mkdir()
    if (tmp_path / "probe").exists():
        pytest.skip("temporary filesystem is case-insensitive")
    pkg = tmp_path / "pkg"
    upper = pkg / "SKILLS"
    upper.mkdir(parents=True)
    (upper / "ok").mkdir()
    (upper / "ok" / "real.txt").write_text("real", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    (pkg / "skills").mkdir()
    (pkg / "skills" / "ok").mkdir()
    _symlink("../../SKILLS/ok/real.txt", pkg / "skills" / "ok" / "alias.txt")
    dest = tmp_path / "staged"

    # Canonical lookup selects lowercase skills/ (empty), never SKILLS/:
    # a folded match approving the link would stage a dangling alias.
    with pytest.raises(ValueError):
        bans.stage_package_copy(pkg, dest)

    assert not dest.exists()


def test_stage_package_copy_reads_skill_through_nested_dir_link(tmp_path):
    pkg = tmp_path / "pkg"
    (pkg / "skills" / "ok").mkdir(parents=True)
    (pkg / "skills" / "ok" / "SKILL.md").write_text("skill-bytes", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    config = pkg / "config"
    config.mkdir()
    native_target = str(Path("..", "skills"))
    try:
        (config / "shared").symlink_to(native_target, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    if not (config / "shared").is_dir():
        pytest.skip("nested dir link does not traverse on this host/platform")
    dest = tmp_path / "staged"

    bans.stage_package_copy(pkg, dest)

    assert (dest / "config" / "shared" / "ok" / "SKILL.md").read_text(encoding="utf-8") == "skill-bytes"


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are Windows-only")
def test_stage_package_copy_rejects_junction(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "SKILL.md").write_text("x", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    created = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(ok / "junction"), str(outside)],
        capture_output=True, text=True,
    )
    if created.returncode != 0:
        pytest.skip(f"junction creation unavailable: {created.stderr.strip()}")
    dest = tmp_path / "staged"

    with pytest.raises(ValueError, match="junction"):
        bans.stage_package_copy(pkg, dest)

    assert not dest.exists()


def test_stage_package_copy_preserves_internal_symlink(tmp_path):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "real.txt").write_text("real", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    _symlink("real.txt", ok / "alias.txt")

    dest = bans.stage_package_copy(pkg, tmp_path / "staged")

    assert (dest / "skills" / "ok" / "alias.txt").is_symlink()
    assert (dest / "skills" / "ok" / "real.txt").is_file()


def test_scan_entry_cap_fails_loud_not_silently_clean(tmp_path, monkeypatch):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    for i in range(5):
        (ok / f"f{i}.md").write_text("clean\n", encoding="utf-8")
    monkeypatch.setattr(bans, "_MAX_SCAN_ENTRIES", 2)

    with pytest.raises(RuntimeError, match="partial scan"):
        list(bans.iter_text_files(pkg))


def test_scan_prunes_case_variant_node_modules_only_on_win32(tmp_path):
    # Mirrors staging's is_ignored_name rule: win32 folds case, so a
    # NODE_MODULES variant is pruned there; case-sensitive filesystems
    # match exactly, so the variant is scanned like any other directory.
    pkg = tmp_path / "pkg"
    nm = pkg / "skills" / "ok" / "NODE_MODULES" / "dep"
    nm.mkdir(parents=True)
    (nm / "evil.sh").write_text("banned-needle\n", encoding="utf-8")
    (pkg / "skills" / "ok" / "fine.md").write_text("clean\n", encoding="utf-8")
    # Git-checkout mode: pruning of generated dirs applies only against a
    # tracked set; an exported tree scans everything (see finding 3b).
    _git_track(pkg, "skills/ok/fine.md")

    paths = [rel for rel, _text in bans.iter_text_files(pkg)]

    assert "skills/ok/fine.md" in paths
    if sys.platform == "win32":
        assert not any("NODE_MODULES" in p for p in paths)
    else:
        assert any("skills/ok/NODE_MODULES/dep/evil.sh" == p for p in paths)


def test_scan_unreadable_dir_fails_loud_with_rel_path(tmp_path, monkeypatch):
    pkg = tmp_path / "pkg"
    locked = pkg / "skills" / "locked"
    locked.mkdir(parents=True)
    (locked / "secret.md").write_text("clean\n", encoding="utf-8")
    (pkg / "skills" / "ok.md").write_text("clean\n", encoding="utf-8")
    real_scandir = os.scandir

    def failing_scandir(path, *args, **kwargs):
        if Path(os.fspath(path)).name == "locked":
            raise PermissionError("denied")
        return real_scandir(path, *args, **kwargs)

    monkeypatch.setattr(os, "scandir", failing_scandir)

    with pytest.raises(RuntimeError, match="skills/locked"):
        list(bans.iter_text_files(pkg))


def test_scan_real_dir_stat_failure_fails_loud_with_rel_path(tmp_path, monkeypatch):
    pkg = tmp_path / "pkg"
    locked = pkg / "skills" / "lockedstat"
    locked.mkdir(parents=True)
    (locked / "secret.md").write_text("clean\n", encoding="utf-8")
    (pkg / "skills" / "ok.md").write_text("clean\n", encoding="utf-8")
    real_identity = bans._scanned_directory_identity

    def failing_identity(path):
        if Path(path).name == "lockedstat":
            raise PermissionError("denied")
        return real_identity(path)

    monkeypatch.setattr(bans, "_scanned_directory_identity", failing_identity)

    with pytest.raises(RuntimeError, match="skills/lockedstat"):
        list(bans.iter_text_files(pkg))


def test_scan_entry_cap_stops_iterating_lazily(tmp_path, monkeypatch):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    for i in range(50):
        (ok / f"f{i:02d}.md").write_text("clean\n", encoding="utf-8")
    monkeypatch.setattr(bans, "_MAX_SCAN_ENTRIES", 10)
    real_scandir = os.scandir
    pulled = [0]

    class CountingIterator:
        def __init__(self, iterator):
            self._iterator = iterator

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return self._iterator.__exit__(*exc_info)

        def __iter__(self):
            return self

        def __next__(self):
            entry = next(self._iterator)
            pulled[0] += 1
            return entry

    def counting_scandir(path, *args, **kwargs):
        return CountingIterator(real_scandir(path, *args, **kwargs))

    monkeypatch.setattr(os, "scandir", counting_scandir)

    with pytest.raises(RuntimeError, match="partial scan"):
        list(bans.iter_text_files(pkg))

    # The entry that trips the cap (the 11th overall: package root and
    # skills/ entries come first) is the last one pulled; the remaining
    # files in the over-cap directory are never iterated.
    assert pulled[0] <= 11


def test_scan_skips_link_whose_target_path_crosses_regular_file(tmp_path):
    # A link pointing *through* a regular file raises NotADirectoryError
    # on probe — same broken-link class, must skip not abort the scan.
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok"
    ok.mkdir(parents=True)
    (ok / "real.txt").write_text("clean\n", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}", encoding="utf-8")
    try:
        (ok / "through").symlink_to(ok / "real.txt" / "child", target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")

    paths = [rel for rel, _text in bans.iter_text_files(pkg)]

    assert "skills/ok/real.txt" in paths


@pytest.mark.skipif(sys.platform == "win32", reason="invalid-UTF8 filenames are POSIX-only")
def test_tracked_node_modules_file_with_invalid_utf8_name_is_scanned(tmp_path):
    # Finding 1: ls-files output is split as BYTES and fsdecoded per part,
    # so a tracked name with an undecodable byte matches the walk's name
    # (surrogateescape) instead of diverging via errors="replace".
    if shutil.which("git") is None:
        pytest.skip("git not available")
    pkg = tmp_path / "pkg"
    dep = pkg / "skills" / "x" / "node_modules" / "dep"
    dep.mkdir(parents=True)
    raw_rel = b"skills/x/node_modules/dep/evil-\xff.md"
    raw_path = os.path.join(os.fsencode(dep), b"evil-\xff.md")
    try:
        fh = open(raw_path, "wb")
    except (UnicodeEncodeError, ValueError):
        pytest.skip("filesystem rejects the raw filename encoding")
    except OSError as exc:
        # macOS/APFS reports a non-UTF-8 name as EILSEQ; any other OS error
        # (permissions, disk full) is a real failure, not a platform limit.
        if exc.errno != errno.EILSEQ:
            raise
        pytest.skip("filesystem rejects the raw filename encoding")
    with fh:
        fh.write(b"tailscale.com/install.sh")
    subprocess.run(
        ["git", "init", "-q"], cwd=pkg, check=True, capture_output=True,
        env=_git_env(),
    )
    subprocess.run(
        [b"git", b"add", b"-f", b"--", raw_rel],
        cwd=os.fsencode(pkg), check=True, capture_output=True,
        env=_git_env(),
    )
    expected = os.fsdecode(raw_rel)

    violations = bans.find_violations(pkg)

    assert any(
        v.startswith(expected + ":") and "tailscale.com/install.sh" in v
        for v in violations
    )
    assert expected in [rel for rel, _text in bans.iter_text_files(pkg)]


def test_git_index_file_env_override_does_not_redirect_lookup(tmp_path, monkeypatch):
    # Finding 2: a stray GIT_INDEX_FILE must not make the lookup read an
    # empty alternate index (which would prune the tracked file below).
    pkg = tmp_path / "pkg"
    dep = pkg / "skills" / "x" / "node_modules" / "dep"
    dep.mkdir(parents=True)
    (dep / "evil.md").write_text("tailscale.com/install.sh", encoding="utf-8")
    _git_track(pkg, "skills/x/node_modules/dep/evil.md")
    alt_index = tmp_path / "alt-index"
    # Deliberate override for this one command only, layered on the
    # sanitized fixture env (fixture creation above used the clean env).
    env = _git_env({"GIT_INDEX_FILE": str(alt_index)})
    subprocess.run(
        ["git", "-C", str(pkg), "read-tree", "--empty"],
        env=env, check=True, capture_output=True,
    )
    assert alt_index.is_file()
    monkeypatch.setenv("GIT_INDEX_FILE", str(alt_index))

    violations = bans.find_violations(pkg)

    assert any(
        v.startswith("skills/x/node_modules/dep/evil.md:")
        and "tailscale.com/install.sh" in v
        for v in violations
    )


def test_exported_tree_without_git_scans_all_node_modules(tmp_path, monkeypatch):
    # Finding 3b: not-a-repo means exported-tree mode — prune NOTHING
    # under node_modules, because every packaged dependency ships.
    # GIT_CEILING_DIRECTORIES keeps the lookup "not a git repository"
    # even when the pytest basetemp lives inside a checkout.
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    pkg = tmp_path / "pkg"
    dep = pkg / "skills" / "x" / "node_modules" / "dep"
    dep.mkdir(parents=True)
    (dep / "evil.md").write_text("tailscale.com/install.sh", encoding="utf-8")
    ok = pkg / "skills" / "ok.md"
    ok.write_text("hello hermes", encoding="utf-8")

    violations = bans.find_violations(pkg)

    assert violations == [
        "skills/x/node_modules/dep/evil.md: tailscale.com/install.sh "
        "(privilege escalation: curl|sudo sh installer) [security, package-wide]"
    ]
    assert "skills/x/node_modules/dep/evil.md" in [
        rel for rel, _text in bans.iter_text_files(pkg)
    ]


def test_other_git_lookup_failure_raises_runtimeerror(tmp_path, monkeypatch, capsys):
    # Finding 3c: a nonzero ls-files that is not "not a git repository"
    # (here: dubious ownership) fails loud instead of reporting clean.
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok.md"
    ok.parent.mkdir(parents=True)
    ok.write_text("hello hermes", encoding="utf-8")

    def failing_run(*args, **kwargs):
        return subprocess.CompletedProcess(
            args[0] if args else [],
            128,
            stdout=b"",
            stderr=b"fatal: detected dubious ownership in repository\n",
        )

    monkeypatch.setattr(bans.subprocess, "run", failing_run)

    with pytest.raises(RuntimeError, match="incomplete scan"):
        bans.find_violations(pkg)

    assert "tracked-file lookup unavailable" in capsys.readouterr().err


def test_missing_git_raises_runtimeerror(tmp_path, monkeypatch, capsys):
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok.md"
    ok.parent.mkdir(parents=True)
    ok.write_text("hello hermes", encoding="utf-8")

    def missing_run(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(bans.subprocess, "run", missing_run)

    with pytest.raises(RuntimeError, match="incomplete scan"):
        list(bans.iter_text_files(pkg))

    assert "tracked-file lookup unavailable" in capsys.readouterr().err


def test_unrestricted_alias_of_generated_dir_scans_untracked_children(tmp_path):
    # Finding 4: the real dep dir is claimed under a restricted
    # (tracked-only) walk; an ordinary alias of the same identity must
    # still be walked unrestricted, surfacing the untracked child.
    pkg = tmp_path / "pkg"
    dep = pkg / "skills" / "x" / "node_modules" / "dep"
    dep.mkdir(parents=True)
    (dep / "tracked.md").write_text("hello hermes", encoding="utf-8")
    (dep / "untracked.md").write_text("tailscale.com/install.sh", encoding="utf-8")
    _git_track(pkg, "skills/x/node_modules/dep/tracked.md")
    try:
        (pkg / "skills" / "alias").symlink_to(
            Path("x", "node_modules", "dep"), target_is_directory=True
        )
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    if not (pkg / "skills" / "alias").is_dir():
        pytest.skip("symlinked dir does not traverse on this host/platform")

    violations = bans.find_violations(pkg)

    assert any(
        v.startswith("skills/alias/untracked.md:")
        and "tailscale.com/install.sh" in v
        for v in violations
    )
    assert not any(
        v.startswith("skills/x/node_modules/dep/untracked.md:") for v in violations
    )


def test_tracked_node_modules_link_to_internal_dir_is_scanned(tmp_path):
    # Finding 5: children reached through a tracked symlink inside
    # node_modules are admitted when their RESOLVED path (internal,
    # non-generated) is not pruned, even though the lexical path is.
    pkg = tmp_path / "pkg"
    internal = pkg / "internal"
    internal.mkdir(parents=True)
    (internal / "evil.md").write_text("tailscale.com/install.sh", encoding="utf-8")
    link = pkg / "skills" / "x" / "node_modules" / "linkdir"
    link.parent.mkdir(parents=True)
    try:
        link.symlink_to(Path("..", "..", "..", "internal"), target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    if not link.is_dir():
        pytest.skip("symlinked dir does not traverse on this host/platform")
    _git_track(pkg, "skills/x/node_modules/linkdir")

    violations = bans.find_violations(pkg)

    assert any(
        v.startswith("skills/x/node_modules/linkdir/evil.md:")
        and "tailscale.com/install.sh" in v
        for v in violations
    )
    assert not any(v.startswith("internal/evil.md") for v in violations)


def test_unreadable_text_file_fails_loud_in_iter_text_files(tmp_path, monkeypatch):
    # Finding 6: a read OSError (not UnicodeDecodeError) is an incomplete
    # scan, never a silent skip.
    pkg = tmp_path / "pkg"
    skills = pkg / "skills"
    skills.mkdir(parents=True)
    (skills / "bad.md").write_text("clean\n", encoding="utf-8")
    (skills / "ok.md").write_text("clean\n", encoding="utf-8")
    real_read_text = Path.read_text

    def failing_read_text(self, *args, **kwargs):
        if self.name == "bad.md":
            raise PermissionError("denied")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", failing_read_text)

    with pytest.raises(RuntimeError, match=r"skills/bad\.md.*incomplete scan"):
        list(bans.iter_text_files(pkg))


def test_unreadable_file_fails_loud_in_find_violations(tmp_path, monkeypatch):
    pkg = tmp_path / "pkg"
    skills = pkg / "skills"
    skills.mkdir(parents=True)
    (skills / "bad.md").write_text("clean\n", encoding="utf-8")
    (skills / "ok.md").write_text("clean\n", encoding="utf-8")
    real_read_bytes = Path.read_bytes

    def failing_read_bytes(self, *args, **kwargs):
        if self.name == "bad.md":
            raise PermissionError("denied")
        return real_read_bytes(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", failing_read_bytes)

    with pytest.raises(RuntimeError, match=r"skills/bad\.md.*incomplete scan"):
        bans.find_violations(pkg)


def test_escaping_dangling_link_is_flagged_as_link(tmp_path):
    # Finding 8: an escaping link whose target does not exist is an
    # escaping violation of kind "link", not a dangling-internal one.
    pkg = tmp_path / "pkg"
    skills = pkg / "skills"
    skills.mkdir(parents=True)
    (skills / "ok.md").write_text("hello hermes", encoding="utf-8")
    try:
        (skills / "esc-broken").symlink_to(
            "../../outside-missing-xyz", target_is_directory=True
        )
    except OSError:
        pytest.skip("symlink creation not permitted on this host")

    violations = bans.find_violations(pkg)

    assert violations == [
        "skills/esc-broken: link escapes package "
        "(staging rejects escaping links; ZIP/Git-install consumers copy differently) "
        "[security, package-wide]"
    ]
    assert not any("dangling" in v for v in violations)


def test_not_a_git_repo_phrase_inside_path_does_not_select_exported_mode(
    tmp_path, monkeypatch, capsys
):
    # Exported-tree mode is anchored on a stderr LINE starting with
    # "fatal: not a git repository": the phrase merely appearing inside
    # a path in another fatal error (malformed .git file) must raise.
    pkg = tmp_path / "pkg"
    ok = pkg / "skills" / "ok.md"
    ok.parent.mkdir(parents=True)
    ok.write_text("hello hermes", encoding="utf-8")
    seen_envs: list[dict[str, str]] = []

    def failing_run(*args, **kwargs):
        seen_envs.append(kwargs.get("env") or {})
        return subprocess.CompletedProcess(
            args[0] if args else [],
            128,
            stdout=b"",
            stderr=(
                b"fatal: invalid gitfile format: "
                b"/tmp/not a git repository (or any of the parent directories)/.git\n"
                b"warning: '/some/fatal: not a git repository/x'\n"
            ),
        )

    monkeypatch.setattr(bans.subprocess, "run", failing_run)

    with pytest.raises(RuntimeError, match="incomplete scan"):
        bans.find_violations(pkg)

    assert "tracked-file lookup unavailable" in capsys.readouterr().err
    # The not-a-repo diagnostic is matched in English regardless of the
    # caller's locale.
    assert seen_envs and seen_envs[0].get("LC_ALL") == "C"
    assert "GIT_DIR" not in seen_envs[0]
    assert "GIT_INDEX_FILE" not in seen_envs[0]


@pytest.mark.parametrize(
    ("gen_prefix", "ordinary_name"),
    [("a", "b-ordinary"), ("z", "b-ordinary")],
    ids=["generated-alias-first", "ordinary-alias-first"],
)
def test_alias_claim_keeps_lexical_pruning_policies_apart(
    tmp_path, gen_prefix, ordinary_name
):
    # Ordinary alias and tracked node_modules alias reach the same
    # in-package directory (internal/, not a package top level, so no
    # real-path walk claims it first). Their lexical pruning differs:
    # via the generated alias the nested escaping link is pruned
    # (lexically under node_modules, resolved outside => no admission),
    # via the ordinary alias it is classified escaping. Whichever alias
    # the deferred walk claims first must not suppress the other, so
    # the escaping link is reported in both orders.
    pkg = tmp_path / "pkg"
    internal = pkg / "internal"
    internal.mkdir(parents=True)
    (internal / "ok.md").write_text("hello hermes", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    skills = pkg / "skills"
    skills.mkdir(parents=True)
    ordinary = skills / ordinary_name
    gen_link = skills / gen_prefix / "node_modules" / "genalias"
    gen_link.parent.mkdir(parents=True)
    try:
        (internal / "bad").symlink_to(
            Path("..", "..", "outside"), target_is_directory=True
        )
        ordinary.symlink_to(Path("..", "internal"), target_is_directory=True)
        gen_link.symlink_to(
            Path("..", "..", "..", "internal"), target_is_directory=True
        )
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    if not ordinary.is_dir() or not gen_link.is_dir():
        pytest.skip("symlinked dir does not traverse on this host/platform")
    _git_track(pkg, f"skills/{gen_prefix}/node_modules/genalias")

    violations = bans.find_violations(pkg)

    assert any(
        v.startswith(f"skills/{ordinary_name}/bad:") and "escapes package" in v
        for v in violations
    ), violations


def test_symlink_stat_permission_error_is_incomplete_scan(tmp_path, monkeypatch):
    # EACCES probing a link target is not a dangling link: only
    # FileNotFoundError/NotADirectoryError mean "unreachable".
    pkg = tmp_path / "pkg"
    skills = pkg / "skills"
    skills.mkdir(parents=True)
    (skills / "real.txt").write_text("clean\n", encoding="utf-8")
    link = skills / "deniedlink"
    try:
        link.symlink_to("real.txt")
    except OSError:
        pytest.skip("symlink creation not permitted on this host")
    if not link.is_file():
        pytest.skip("symlinked file does not traverse on this host/platform")
    real_stat = os.stat

    def failing_stat(path, *args, **kwargs):
        name = Path(os.fsdecode(os.fspath(path))).name
        if name == "deniedlink":
            raise PermissionError("denied")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", failing_stat)

    with pytest.raises(RuntimeError, match=r"skills/deniedlink.*incomplete scan"):
        bans.find_violations(pkg)


@pytest.mark.skipif(
    sys.platform == "win32" or not hasattr(os, "mkfifo"),
    reason="FIFO targets are POSIX-only",
)
def test_symlink_to_fifo_is_not_queued_for_reading(tmp_path):
    # A link to a FIFO must not be queued as a file to read (reading
    # one would block); non-regular link targets are skipped exactly
    # like non-regular real entries.
    pkg = tmp_path / "pkg"
    skills = pkg / "skills"
    skills.mkdir(parents=True)
    (skills / "ok.md").write_text("hello hermes", encoding="utf-8")
    try:
        os.mkfifo(skills / "real-fifo")
        (skills / "fifo-link").symlink_to("real-fifo")
    except OSError:
        pytest.skip("FIFO/symlink creation not permitted on this host")

    assert bans.find_violations(pkg) == []
    assert [rel for rel, _text in bans.iter_text_files(pkg)] == ["skills/ok.md"]
