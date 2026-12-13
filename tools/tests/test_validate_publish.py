"""F-publish exclusion regressions (validate.py publisher contract).

`automations/` (the upstream benny automations) and the loaded
`make-bot-ui` skill must fail validate: both are excluded by the
publisher contract because their installer / copy-instruction patterns
hard-block the community-source install scanner. These branches
(check_skills and check_layout) previously had no test.
"""

from pathlib import Path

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
