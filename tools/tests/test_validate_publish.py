"""F-publish exclusion regressions (validate.py publisher contract).

`automations/` (the upstream benny automations) and the loaded
`make-bot-ui` skill must fail validate: both are excluded by the
publisher contract because their installer / copy-instruction patterns
hard-block the community-source install scanner. These branches
(check_skills and check_layout) previously had no test.
"""

import os
import subprocess
from pathlib import Path

import pytest
import validate


def _write_skill(pkg: Path, rel: str, name: str) -> None:
    skill = pkg / rel
    skill.parent.mkdir(parents=True, exist_ok=True)
    # Bytes, not write_text: parse_frontmatter requires LF after the
    # opening fence, and text mode would translate to CRLF on Windows.
    skill.write_bytes(
        f"---\nname: {name}\ndescription: demo skill\n---\n".encode()
    )


def _minimal_pkg(tmp_path: Path) -> Path:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "README.md").write_text("# demo\n", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}\n", encoding="utf-8")
    (pkg / "LICENSE").write_text("MIT\n", encoding="utf-8")
    return pkg


def test_check_skills_fails_when_automations_benny_present(tmp_path):
    pkg = _minimal_pkg(tmp_path)
    _write_skill(pkg, "skills/demo/SKILL.md", "demo")
    _write_skill(pkg, "automations/benny/SKILL.md", "benny")

    rep = validate.Report()
    validate.check_skills(pkg, rep)

    assert any(
        "F-publish" in message and "automations" in message
        for message in rep.failed
    ), rep.failed


def test_check_layout_fails_when_automations_present(tmp_path):
    pkg = _minimal_pkg(tmp_path)
    _write_skill(pkg, "automations/benny/SKILL.md", "benny")

    rep = validate.Report()
    validate.check_layout(pkg, rep)

    assert any(
        "F-publish" in message and "automations" in message
        for message in rep.failed
    ), rep.failed


def test_check_skills_fails_when_make_bot_ui_loaded(tmp_path):
    pkg = _minimal_pkg(tmp_path)
    _write_skill(pkg, "skills/make-bot-ui/SKILL.md", "make-bot-ui")

    rep = validate.Report()
    validate.check_skills(pkg, rep)

    assert any(
        "F-publish" in message and "make-bot-ui" in message
        for message in rep.failed
    ), rep.failed


@pytest.mark.parametrize("depth", [2, 3])
def test_check_skills_fails_on_nested_skill_at_any_depth(tmp_path, depth):
    # The loader only sees immediate children of skills/. A SKILL.md one
    # level down was already rejected; three or more levels down was not,
    # because the check used the depth-limited glob "*/*/SKILL.md".
    pkg = _minimal_pkg(tmp_path)
    _write_skill(pkg, "skills/demo/SKILL.md", "demo")
    levels = "/".join(f"level{i}" for i in range(1, depth))
    _write_skill(pkg, f"skills/demo/{levels}/SKILL.md", "deep")

    rep = validate.Report()
    validate.check_skills(pkg, rep)

    assert any(
        "nested SKILL.md" in message and "level1" in message
        for message in rep.failed
    ), rep.failed


def _git_track(pkg: Path, *paths: str) -> None:
    # Strip repo-location overrides inherited from the caller (hooks, CI).
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        subprocess.run(["git", "init", "-q"], cwd=pkg, check=True, capture_output=True, env=env)
    except FileNotFoundError:
        pytest.skip("git not available")
    subprocess.run(["git", "add", "-f", *paths], cwd=pkg, check=True, capture_output=True, env=env)


def test_check_skills_ignores_untracked_generated_dependency_dirs(tmp_path):
    # A local Bun install under a skill is staged out of the package; its
    # third-party tree must not fail validation as a "nested skill".
    pkg = _minimal_pkg(tmp_path)
    _write_skill(pkg, "skills/demo/SKILL.md", "demo")
    _write_skill(pkg, "skills/demo/scripts/node_modules/dep/SKILL.md", "dep")
    _git_track(pkg, "skills/demo/SKILL.md")

    rep = validate.Report()
    validate.check_skills(pkg, rep)

    assert not any("nested SKILL.md" in message for message in rep.failed), rep.failed


def test_check_skills_flags_tracked_nested_skill_under_node_modules(tmp_path):
    # A force-added file under node_modules ships in Git/ZIP installs, so it
    # must not be hidden from the nested-skill check.
    pkg = _minimal_pkg(tmp_path)
    _write_skill(pkg, "skills/demo/SKILL.md", "demo")
    _write_skill(pkg, "skills/demo/scripts/node_modules/dep/SKILL.md", "dep")
    _git_track(pkg, "skills/demo/SKILL.md", "skills/demo/scripts/node_modules/dep/SKILL.md")

    rep = validate.Report()
    validate.check_skills(pkg, rep)

    assert any(
        "nested SKILL.md" in message and "node_modules/dep/SKILL.md" in message
        for message in rep.failed
    ), rep.failed


def test_check_skills_prunes_case_variant_node_modules_on_win32(tmp_path, monkeypatch):
    # Staging folds case on Windows, so NODE_MODULES is generated there too.
    monkeypatch.setattr("sys.platform", "win32")
    pkg = _minimal_pkg(tmp_path)
    _write_skill(pkg, "skills/demo/SKILL.md", "demo")
    _write_skill(pkg, "skills/demo/scripts/NODE_MODULES/dep/SKILL.md", "dep")
    _git_track(pkg, "skills/demo/SKILL.md")

    rep = validate.Report()
    validate.check_skills(pkg, rep)

    assert not any("nested SKILL.md" in message for message in rep.failed), rep.failed


def test_check_skills_folds_tracked_case_on_win32(tmp_path, monkeypatch):
    # The Git index keeps the original spelling; on Windows a case-only
    # rename on disk must not make a tracked file look untracked.
    monkeypatch.setattr("sys.platform", "win32")
    pkg = _minimal_pkg(tmp_path)
    _write_skill(pkg, "skills/demo/SKILL.md", "demo")
    _write_skill(pkg, "skills/demo/scripts/NODE_MODULES/dep/SKILL.md", "dep")
    monkeypatch.setattr(
        validate,
        "tracked_files",
        lambda _pkg: {
            "skills/demo/SKILL.md",
            "skills/demo/scripts/node_modules/dep/SKILL.md",
        },
    )

    rep = validate.Report()
    validate.check_skills(pkg, rep)

    assert any(
        "nested SKILL.md" in message and "NODE_MODULES" in message
        for message in rep.failed
    ), rep.failed


def test_check_skills_flags_nested_skill_when_package_lives_under_node_modules(tmp_path):
    # Only paths inside the package count: an ancestor named node_modules
    # must not hide every nested skill.
    pkg = tmp_path / "node_modules" / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "README.md").write_text("# demo\n", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}\n", encoding="utf-8")
    (pkg / "LICENSE").write_text("MIT\n", encoding="utf-8")
    _write_skill(pkg, "skills/demo/SKILL.md", "demo")
    _write_skill(pkg, "skills/demo/deeper/SKILL.md", "deep")

    rep = validate.Report()
    validate.check_skills(pkg, rep)

    assert any("nested SKILL.md" in message for message in rep.failed), rep.failed

