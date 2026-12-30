"""Skill description length gate: Hermes clips the prompt-index description at 60 chars."""

from pathlib import Path

import validate


def _write_skill(pkg: Path, name: str, frontmatter: str) -> None:
    skill = pkg / "skills" / name / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_bytes(f"---\n{frontmatter}\n---\n".encode())


def _minimal_pkg(tmp_path: Path) -> Path:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "README.md").write_text("# demo\n", encoding="utf-8")
    (pkg / "plugin.json").write_text("{}\n", encoding="utf-8")
    (pkg / "LICENSE").write_text("MIT\n", encoding="utf-8")
    return pkg


def test_check_skills_accepts_description_at_60_chars(tmp_path):
    pkg = _minimal_pkg(tmp_path)
    _write_skill(pkg, "demo", f"name: demo\ndescription: {'x' * 60}")

    rep = validate.Report()
    validate.check_skills(pkg, rep)

    assert not [m for m in rep.failed if "description" in m], rep.failed


def test_check_skills_rejects_description_over_60_chars(tmp_path):
    pkg = _minimal_pkg(tmp_path)
    _write_skill(pkg, "demo", f"name: demo\ndescription: {'x' * 61}")

    rep = validate.Report()
    validate.check_skills(pkg, rep)

    assert any(">60 chars" in message and "demo" in message for message in rep.failed), rep.failed


def test_check_skills_rejects_plain_scalar_folded_over_60(tmp_path):
    pkg = _minimal_pkg(tmp_path)
    _write_skill(pkg, "demo", f"name: demo\ndescription: {'a' * 40}\n  {'b' * 21}")

    rep = validate.Report()
    validate.check_skills(pkg, rep)

    assert any(">60 chars" in message and "demo" in message for message in rep.failed), rep.failed


def test_check_skills_accepts_60_chars_with_inline_comment(tmp_path):
    pkg = _minimal_pkg(tmp_path)
    _write_skill(pkg, "demo", f"name: demo\ndescription: {'x' * 60} # note")

    rep = validate.Report()
    validate.check_skills(pkg, rep)

    assert not [m for m in rep.failed if "description" in m], rep.failed


def test_parse_frontmatter_reports_yaml_constructor_valueerror():
    fm, err = validate.parse_frontmatter("---\ndescription: 2026-02-30\n---\n")

    assert fm is None
    assert err is not None and "frontmatter YAML parse failed" in err


def test_check_skills_accepts_quoted_date_description(tmp_path):
    pkg = _minimal_pkg(tmp_path)
    _write_skill(pkg, "demo", 'name: demo\ndescription: "2026-02-30"')

    rep = validate.Report()
    validate.check_skills(pkg, rep)

    assert not [m for m in rep.failed if "description" in m], rep.failed


def test_shipped_skill_descriptions_fit_the_prompt_index():
    repo = Path(__file__).resolve().parents[2]
    paths = sorted((repo / "skills").glob("*/SKILL.md"))
    assert paths, "No shipped skills found"
    bad = []
    for path in paths:
        fm, err = validate.parse_frontmatter(path.read_text(encoding="utf-8", errors="replace"))
        assert fm is not None, f"{path}: {err}"
        desc = fm.get("description", "")
        if not isinstance(desc, str) or not desc or len(desc) > 60:
            bad.append((path.parent.name, len(desc) if isinstance(desc, str) else type(desc).__name__))
    assert not bad, bad
