"""Encoding checks ignore generated dependency installs inside the package tree."""

import os
import sys
from pathlib import Path

import pytest
import validate


def test_encoding_check_ignores_root_scratch_files(tmp_path):
    # Issue #128: ignored scratch dumps at repo root must not be scanned.
    (tmp_path / "ev.json").write_bytes(b"third-party dump\r\n")
    (tmp_path / "dump.json").write_bytes(b"subagent_type here\r\n")
    skill = tmp_path / "skills" / "demo" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(b"---\nname: demo\ndescription: demo\n---\n")

    rep = validate.Report()
    validate.check_encoding(tmp_path, rep)

    assert not rep.failed
    assert any("no CRLF" in message for message in rep.passed)


def test_admitted_files_prunes_scratch_and_generated_dirs(tmp_path, monkeypatch):
    # The pruned walk must select exactly what the per-file filter would.
    for rel, data in {
        "skills/demo/SKILL.md": "package file",
        "docs/agent.md": "handwritten doc",
        ".pytest-tmp/junk.md": "scratch",
        ".git/config": "vcs",
        "skills/demo/node_modules/z.js": "generated dependency",
    }.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")

    visited = []
    original = Path.iterdir

    def recording(self):
        visited.append(self)
        return original(self)

    monkeypatch.setattr(Path, "iterdir", recording)
    selected = sorted(
        p.relative_to(tmp_path).as_posix() for p in validate.admitted_files(tmp_path)
    )
    assert selected == ["docs/agent.md", "skills/demo/SKILL.md"]
    # Pruned before descending, not filtered after visiting.
    assert tmp_path / "skills" / "demo" / "node_modules" not in visited
    assert tmp_path / ".pytest-tmp" not in visited


def test_encoding_check_still_fails_on_package_file_crlf(tmp_path):
    # Guard against silently narrowing the gate: a real package file with
    # CRLF must still be flagged.
    skill = tmp_path / "skills" / "demo" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(b"---\nname: demo\ndescription: demo\n---\r\n")

    rep = validate.Report()
    validate.check_encoding(tmp_path, rep)

    assert rep.failed
    assert any("CRLF" in m for m in rep.failed)


def test_encoding_check_skips_generated_node_modules(tmp_path):
    vendor = tmp_path / "skills" / "poteto-mode" / "scripts" / "node_modules" / "pkg"
    vendor.mkdir(parents=True)
    # write_bytes, not write_text: text mode translates "\n" to os.linesep on Windows,
    # so the LF-only fixture below would be written as CRLF there and the assertion
    # would fail for a platform reason rather than a product reason. (The vendored
    # readme is deliberately CRLF -- it is the file that must be skipped.)
    (vendor / "README.md").write_bytes(b"third-party readme\r\n")
    skill = tmp_path / "skills" / "demo" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(b"---\nname: demo\ndescription: demo\n---\n")

    rep = validate.Report()
    validate.check_encoding(tmp_path, rep)

    assert not rep.failed
    assert any("no CRLF" in message and "1 text files" in message for message in rep.passed)


def _rep(tmp_path):
    rep = validate.Report()
    validate.check_encoding(tmp_path, rep)
    return rep


def test_encoding_flags_a_bom_in_a_workflow(tmp_path):
    """#208: CI files were outside the gate, so a BOM shipped silently."""
    wf = tmp_path / ".github" / "workflows" / "x.yml"
    wf.parent.mkdir(parents=True)
    wf.write_bytes(b"\xef\xbb\xbfname: x\n")

    rep = _rep(tmp_path)

    assert rep.failed
    expected = (Path(".github") / "workflows" / "x.yml").as_posix()
    assert any("BOM" in message and expected in message for message in rep.failed)


def test_encoding_flags_crlf_in_tools(tmp_path):
    tool = tmp_path / "tools" / "x.py"
    tool.parent.mkdir(parents=True)
    tool.write_bytes(b"x = 1\r\n")

    rep = _rep(tmp_path)

    assert rep.failed
    expected = (Path("tools") / "x.py").as_posix()
    assert any("CRLF" in message and expected in message for message in rep.failed)


def test_encoding_flags_a_bom_in_root_readme(tmp_path):
    (tmp_path / "README.md").write_bytes(b"\xef\xbb\xbf# title\n")

    rep = _rep(tmp_path)

    assert rep.failed
    assert any("BOM" in message and "README.md" in message for message in rep.failed)


def test_encoding_still_ignores_unlisted_root_scratch_files(tmp_path):
    (tmp_path / "scratch.json").write_bytes(b"\xef\xbb\xbf{}\r\n")

    rep = _rep(tmp_path)

    assert not rep.failed


def test_encoding_skips_untracked_files_under_admitted_dirs(tmp_path):
    """A clean checkout must pass even when an editor left scratch behind."""
    tool = tmp_path / "tools" / "scratch.py"
    tool.parent.mkdir(parents=True)
    tool.write_bytes(b"x = 1" + bytes([13, 10]))

    rep = validate.Report()
    validate.check_encoding(tmp_path, rep, tracked={"tools/kept.py"})

    assert not rep.failed


def test_encoding_still_fails_a_tracked_file_under_admitted_dirs(tmp_path):
    tool = tmp_path / "tools" / "kept.py"
    tool.parent.mkdir(parents=True)
    tool.write_bytes(b"x = 1" + bytes([13, 10]))

    rep = validate.Report()
    validate.check_encoding(tmp_path, rep, tracked={"tools/kept.py"})

    assert rep.failed
    assert any("CRLF" in message for message in rep.failed)


BOM = bytes([239, 187, 191])
CR = bytes([13])
LF = bytes([10])


def test_encoding_rejects_invalid_utf8(tmp_path):
    (tmp_path / "NOTICE.md").write_bytes(bytes([255]) + LF)

    rep = _rep(tmp_path)

    assert rep.failed
    assert any("not valid UTF-8" in m for m in rep.failed)


def test_encoding_rejects_a_bare_cr(tmp_path):
    tool = tmp_path / "tools" / "demo.py"
    tool.parent.mkdir(parents=True)
    tool.write_bytes(b"print('x')" + CR)

    rep = _rep(tmp_path)

    assert rep.failed
    assert any("bare CR" in m for m in rep.failed)


def test_encoding_covers_root_pyproject(tmp_path):
    (tmp_path / "pyproject.toml").write_bytes(b"[project]" + CR + LF)

    rep = _rep(tmp_path)

    assert rep.failed
    assert any("pyproject.toml" in m for m in rep.failed)


def test_encoding_covers_root_gitignore(tmp_path):
    (tmp_path / ".gitignore").write_bytes(BOM + b"*.pyc" + LF)

    rep = _rep(tmp_path)

    assert rep.failed
    assert any(".gitignore" in m for m in rep.failed)


def test_encoding_flags_crlf_in_license(tmp_path):
    (tmp_path / "LICENSE").write_bytes(b"MIT License\r\n")

    rep = _rep(tmp_path)

    assert rep.failed
    assert any("CRLF" in m and "LICENSE" in m for m in rep.failed)


def test_encoding_flags_crlf_in_gitattributes(tmp_path):
    (tmp_path / ".gitattributes").write_bytes(b"* text=auto eol=lf\r\n")

    rep = _rep(tmp_path)

    assert rep.failed
    assert any("CRLF" in m and ".gitattributes" in m for m in rep.failed)


def test_encoding_flags_crlf_in_extensionless_launcher(tmp_path):
    launcher = tmp_path / "skills" / "demo" / "scripts" / "demo-launcher"
    launcher.parent.mkdir(parents=True)
    launcher.write_bytes(b"#!/bin/sh\r\necho hi\r\n")

    rep = _rep(tmp_path)

    assert rep.failed
    expected = (Path("skills") / "demo" / "scripts" / "demo-launcher").as_posix()
    assert any("CRLF" in m and expected in m for m in rep.failed)


def test_encoding_skips_extensionless_binary(tmp_path):
    # The NUL sniff (dist_checkout_check.is_text_file) keeps a binary blob
    # with CRLF bytes out of the text gate.
    blob = tmp_path / "skills" / "demo" / "scripts" / "blob"
    blob.parent.mkdir(parents=True)
    blob.write_bytes(b"a\x00b\r\n")

    rep = _rep(tmp_path)

    assert not rep.failed


def test_encoding_flags_utf16_at_required_launcher_path(tmp_path):
    # A BOM-less UTF-16 save of a shipped launcher (NUL bytes everywhere)
    # must fail, not sniff as binary and skip.
    launcher = tmp_path / "skills" / "poteto-mode" / "scripts" / "watch-pr" / "watch-pr"
    launcher.parent.mkdir(parents=True)
    launcher.write_bytes("#!/bin/sh\necho hi\n".encode("utf-16-le"))

    rep = _rep(tmp_path)

    assert rep.failed
    assert any("watch-pr" in m for m in rep.failed)


def test_encoding_flags_crlf_in_unlisted_text_suffix(tmp_path):
    # Shipped .tla/.mmd/.dot/... files carry no allowlisted suffix, so a
    # suffix allowlist silently exempted them from the encoding contract.
    # Unknown suffixes are NUL-sniffed as text instead (binary still skips).
    tla = tmp_path / "skills" / "demo" / "Counter.tla"
    tla.parent.mkdir(parents=True)
    tla.write_bytes(b"---- MODULE Counter ----\r\n")

    rep = _rep(tmp_path)

    assert rep.failed
    assert any("CRLF" in m and "Counter.tla" in m for m in rep.failed)


def test_encoding_flags_bom_in_unlisted_text_suffix(tmp_path):
    mmd = tmp_path / "skills" / "demo" / "graph.mmd"
    mmd.parent.mkdir(parents=True)
    mmd.write_bytes(BOM + b"graph TD\n")

    rep = _rep(tmp_path)

    assert rep.failed
    assert any("BOM" in m and "graph.mmd" in m for m in rep.failed)


def test_encoding_skips_unlisted_binary_by_nul_sniff(tmp_path):
    blob = tmp_path / "assets" / "blob.dat"
    blob.parent.mkdir(parents=True)
    blob.write_bytes(b"a\x00b\r\n")

    rep = _rep(tmp_path)

    assert not rep.failed


def test_expected_count_missing_skills_dir_is_zero(tmp_path):
    # A package without skills/ must report 0, not crash the gold-load
    # comparison with FileNotFoundError after check_skills already failed.
    assert validate.expected_count(tmp_path) == 0


def test_path_length_gate_flags_overlong_package_path(tmp_path):
    deep = tmp_path / "skills" / "demo" / ("a" * 95)
    deep.mkdir(parents=True)
    (deep / "SKILL.md").write_text("---\nname: demo\ndescription: demo\n---\n")

    rep = validate.Report()
    validate.check_path_lengths(tmp_path, rep)

    assert rep.failed
    assert any("MAX_PATH" in m for m in rep.failed)


def test_path_length_gate_passes_short_paths_and_ignores_generated_deps(tmp_path):
    skill = tmp_path / "skills" / "demo" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: demo\ndescription: demo\n---\n")
    generated = tmp_path / "skills" / "poteto-mode" / "scripts" / "node_modules" / ("b" * 100)
    generated.mkdir(parents=True)
    (generated / "x.md").write_text("generated\n")

    rep = validate.Report()
    validate.check_path_lengths(tmp_path, rep)

    assert not rep.failed
    assert any("longest path" in m for m in rep.passed)


def test_path_length_gate_reports_directory_limit_separately(tmp_path):
    # A directory can exceed MAX_DIR_PATH while the file under it still fits
    # MAX_PACKAGE_PATH, so the failure must name the limit that was hit.
    rel_dir = "skills/" + "d" * (validate.MAX_DIR_PATH + 1 - len("skills/"))
    deep = tmp_path / rel_dir
    deep.mkdir(parents=True)
    (deep / "f.txt").write_text("x\n")
    assert len(rel_dir + "/f.txt") <= validate.MAX_PACKAGE_PATH

    rep = validate.Report()
    validate.check_path_lengths(tmp_path, rep)

    assert rep.failed
    assert any(rel_dir + "/" in m and str(validate.MAX_DIR_PATH) in m for m in rep.failed)
    assert not any(str(validate.MAX_PACKAGE_PATH) in m for m in rep.failed)


def test_path_length_gate_tracked_branch_and_boundary():
    # Tracked branch (the CI shape): shallow path, exactly at the limit
    # passes, one over fails (deep fixtures belong to the ancestor test).
    def rel_of_len(n):
        filler = n - len("skills/") - len(".txt")
        return f"skills/{'a' * filler}.txt"

    at = rel_of_len(validate.MAX_PACKAGE_PATH)
    assert len(at) == validate.MAX_PACKAGE_PATH
    rep = validate.Report()
    validate.check_path_lengths(Path("."), rep, tracked={at})
    assert not rep.failed

    over = rel_of_len(validate.MAX_PACKAGE_PATH + 1)
    rep = validate.Report()
    validate.check_path_lengths(Path("."), rep, tracked={over})
    assert rep.failed
    assert any(over in m for m in rep.failed)


def test_path_length_gate_counts_utf16_units_not_code_points():
    # 59 supplementary-plane chars: 72 code points but 131 UTF-16 units.
    rel = "assets/" + ("\U0001f600" * 59) + ".txt"
    assert len(rel) <= validate.MAX_PACKAGE_PATH
    rep = validate.Report()
    validate.check_path_lengths(Path("."), rep, tracked={rel})
    assert rep.failed
    assert any("assets/" in m for m in rep.failed)


def test_path_length_gate_flags_untracked_zip_root_file(tmp_path):
    deep = tmp_path / "config" / ("c" * 95)
    deep.mkdir(parents=True)
    (deep / "f.txt").write_text("x\n")

    rep = validate.Report()
    validate.check_path_lengths(tmp_path, rep, tracked=set())

    assert rep.failed
    assert any("config/" in m for m in rep.failed)


def test_path_length_gate_covers_tracked_docs_paths():
    rel = "docs/" + ("d" * 90) + ".md"
    rep = validate.Report()
    validate.check_path_lengths(Path("."), rep, tracked={rel})
    assert rep.failed
    assert any(rel in m for m in rep.failed)


def test_path_length_gate_checks_directory_ancestors():
    # File within the 88 budget, but its ancestor dir exceeds the
    # lower legacy directory-creation budget.
    over_dir = "skills/" + ("a" * 71)  # 78 units > MAX_DIR_PATH
    rel = over_dir + "/f.txt"
    assert len(rel) <= validate.MAX_PACKAGE_PATH
    rep = validate.Report()
    validate.check_path_lengths(Path("."), rep, tracked={rel})
    assert rep.failed
    assert any(over_dir + "/" in m for m in rep.failed)

    at_dir = "skills/" + ("a" * 70)  # exactly MAX_DIR_PATH
    rep = validate.Report()
    validate.check_path_lengths(Path("."), rep, tracked={at_dir + "/f.txt"})
    assert not rep.failed


def test_untracked_generated_dependency_stays_skipped_with_tracked_set(tmp_path):
    vendor = tmp_path / "skills" / "poteto-mode" / "scripts" / "node_modules" / "pkg"
    vendor.mkdir(parents=True)
    (vendor / "README.md").write_bytes(b"third-party readme\r\n")
    skill = tmp_path / "skills" / "demo" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(b"---\nname: demo\ndescription: demo\n---\n")
    tracked = {"skills/demo/SKILL.md"}

    rep = validate.Report()
    validate.check_encoding(tmp_path, rep, tracked=tracked)
    assert not rep.failed

    rep = validate.Report()
    validate.check_conflict_markers(tmp_path, rep, tracked=tracked)
    assert not rep.failed


def test_tracked_generated_dependency_encoding_is_checked(tmp_path):
    vendor = tmp_path / "skills" / "poteto-mode" / "scripts" / "node_modules" / "pkg"
    vendor.mkdir(parents=True)
    rel = (vendor / "README.md").relative_to(tmp_path).as_posix()
    (vendor / "README.md").write_bytes(b"force-added readme\r\n")

    rep = validate.Report()
    validate.check_encoding(tmp_path, rep, tracked={rel})

    assert rep.failed
    assert any("CRLF" in message and rel in message for message in rep.failed)


def test_tracked_generated_dependency_conflict_marker_is_checked(tmp_path):
    vendor = tmp_path / "skills" / "poteto-mode" / "scripts" / "node_modules" / "pkg"
    vendor.mkdir(parents=True)
    rel = (vendor / "README.md").relative_to(tmp_path).as_posix()
    (vendor / "README.md").write_text("<<<<<<< HEAD\nvendored\n", encoding="utf-8")

    rep = validate.Report()
    validate.check_conflict_markers(tmp_path, rep, tracked={rel})

    assert rep.failed
    assert any("conflict markers" in message and rel in message for message in rep.failed)


def test_tracked_generated_dependency_path_length_is_checked(tmp_path):
    rel = "skills/poteto-mode/scripts/node_modules/" + ("n" * 90) + "/index.js"
    assert len(rel) > validate.MAX_PACKAGE_PATH

    rep = validate.Report()
    validate.check_path_lengths(tmp_path, rep, tracked={rel})

    assert rep.failed
    assert any("node_modules" in message for message in rep.failed)


def test_tracked_files_preserves_non_utf8_paths_on_posix(tmp_path, monkeypatch):
    if sys.platform == "win32":
        return

    class Proc:
        returncode = 0
        stdout = b"skills/bad-\xff/SKILL.md\0skills/ok/SKILL.md\0"

    monkeypatch.setattr(validate.subprocess, "run", lambda *args, **kwargs: Proc())

    tracked = validate.tracked_files(tmp_path)

    weird = os.fsdecode(b"bad-\xff")
    assert tracked is not None
    assert f"skills/{weird}/SKILL.md" in tracked
    assert "skills/ok/SKILL.md" in tracked


def test_tracked_files_strips_repo_location_overrides(tmp_path, monkeypatch):
    # A caller's GIT_INDEX_FILE must not redirect the lookup away from the
    # package's own index (same rule as the scanner).
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "alternate-index"))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "url.https://evil.invalid/.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "https://example.invalid/")
    monkeypatch.setenv("KEEP_ME", "kept")
    seen = {}

    class Proc:
        returncode = 0
        stdout = b"skills/ok/SKILL.md\0"

    def fake_run(args, **kwargs):
        seen.update(kwargs.get("env") or {})
        return Proc()

    monkeypatch.setattr(validate.subprocess, "run", fake_run)

    assert validate.tracked_files(tmp_path) == {"skills/ok/SKILL.md"}
    assert "GIT_INDEX_FILE" not in seen
    assert "GIT_CONFIG_COUNT" not in seen
    assert "GIT_CONFIG_KEY_0" not in seen
    assert "GIT_CONFIG_VALUE_0" not in seen
    assert seen.get("KEEP_ME") == "kept"
    # The exported-tree diagnostic must be English under any caller locale.
    assert seen.get("LC_ALL") == "C"


def test_tracked_files_returns_none_outside_git_checkout(tmp_path, monkeypatch):
    class Proc:
        returncode = 128
        stdout = b""
        stderr = b"fatal: not a git repository (or any of the parent directories): .git\n"

    monkeypatch.setattr(validate.subprocess, "run", lambda *a, **k: Proc())
    assert validate.tracked_files(tmp_path) is None


def test_tracked_files_raises_on_real_git_failure(tmp_path, monkeypatch):
    class Proc:
        returncode = 128
        stdout = b""
        stderr = b"fatal: detected dubious ownership in repository\n"

    monkeypatch.setattr(validate.subprocess, "run", lambda *a, **k: Proc())
    with pytest.raises(RuntimeError, match="refusing to widen the scan"):
        validate.tracked_files(tmp_path)


def test_tracked_files_rejects_undecodable_names_on_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(validate.sys, "platform", "win32")

    class Proc:
        returncode = 0
        stdout = b"skills/\xff/SKILL.md\0"

    monkeypatch.setattr(validate.subprocess, "run", lambda *args, **kwargs: Proc())

    with pytest.raises(RuntimeError, match="cannot decode tracked files"):
        validate.tracked_files(tmp_path)
