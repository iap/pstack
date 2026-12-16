"""Hermes adaptation regressions that must not survive generated output."""

import json
from pathlib import Path

import validate


def _skill(pkg, rel, text):
    path = pkg / "skills" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_phase1_missing_poteto_skill_reports_failure_instead_of_crashing(tmp_path):
    rep = validate.Report()
    validate.check_phase1(tmp_path, rep)
    assert rep.failed
    assert any("poteto-mode" in message for message in rep.failed)


def test_adaptation_contract_catches_inert_personas_and_stale_runtime_claims(tmp_path):
    pkg = tmp_path / "pkg"
    _skill(
        pkg,
        "poteto-mode/SKILL.md",
        "Use `delegate_task` (role: `leaf`, persona: poteto-agent).\n"
        "Defaults: read-only delegates lose MCP access.\n",
    )
    _skill(pkg, "no-comments/SKILL.md", "delegate_task persona: Comment Sicko\n")

    rep = validate.Report()
    validate.check_hermes_adaptation_contract(pkg, rep)

    joined = "\n".join(rep.failed)
    assert "persona:" in joined
    assert "read-only delegates lose MCP access" in joined


def test_adaptation_contract_catches_cursor_tool_names_auto_and_transcript_paths(tmp_path):
    pkg = tmp_path / "pkg"
    _skill(pkg, "interrogate/SKILL.md", "If configured value is `inherit-parent` or `auto`.\n")
    _skill(pkg, "interrogate/references/rubric.md", "Use the tools available to you (Read, Grep, Glob).\n")
    _skill(pkg, "reflect/references/judgment-reviewer.md", "Read the active transcript at <ABSOLUTE_PATH>.\n")
    _skill(pkg, "swarm/SKILL.md", "Fan out N parallel cloud workers. Not the cloud concurrency limit.\n")

    rep = validate.Report()
    validate.check_hermes_adaptation_contract(pkg, rep)

    joined = "\n".join(rep.failed)
    assert "`auto`" in joined
    assert "Read, Grep, Glob" in joined
    assert "<ABSOLUTE_PATH>" in joined
    assert "cloud workers" in joined


def test_adaptation_contract_is_case_and_format_tolerant(tmp_path):
    # Literal case-sensitive matching let `persona:` lowercase and the
    # un-backticked `inherit-parent or auto` form slip through.
    pkg = tmp_path / "pkg"
    _skill(pkg, "no-comments/SKILL.md", "delegate_task persona: comment sicko\n")
    _skill(pkg, "interrogate/SKILL.md", "value is inherit-parent or auto.\n")

    rep = validate.Report()
    validate.check_hermes_adaptation_contract(pkg, rep)

    joined = "\n".join(rep.failed)
    assert "persona:" in joined
    assert "inherit-parent" in joined


def test_adaptation_contract_scans_scripts_readme_and_config(tmp_path):
    # The skills/**/*.md scope missed shipped scripts, README.md and config/.
    pkg = tmp_path / "pkg"
    _skill(pkg, "demo/scripts/helper.sh", "delegate_task persona: sneaky\n")
    (pkg / "README.md").write_text("Fan out parallel cloud workers.\n", encoding="utf-8")
    (pkg / "config").mkdir(parents=True)
    (pkg / "config" / "models.json").write_text(
        '{"roles": {"x": "parallel cloud workers"}}\n', encoding="utf-8"
    )

    rep = validate.Report()
    validate.check_hermes_adaptation_contract(pkg, rep)

    joined = "\n".join(rep.failed)
    assert "helper.sh" in joined
    assert "README.md" in joined
    assert "config" in joined and "models.json" in joined


def test_phase1_t8_t9_matching_is_case_tolerant(tmp_path):
    pkg = tmp_path / "pkg"
    _skill(pkg, "demo/SKILL.md", "Use Glob to find files. Run LS -T <name> here.\n")

    rep = validate.Report()
    validate.check_phase1(pkg, rep)

    joined = "\n".join(rep.failed)
    assert "Cursor tool name" in joined
    assert "ls -t <" in joined


def test_phase1_t8_use_glob_does_not_match_use_global(tmp_path):
    # Substring probing FP: "Use Global settings" contains "use glob".
    # Token probes require a left word boundary (and a right one when the
    # token ends alphanumeric), so ordinary prose survives.
    pkg = tmp_path / "pkg"
    _skill(pkg, "demo/SKILL.md", "Use Global settings for this.\n")

    rep = validate.Report()
    validate.check_phase1(pkg, rep)

    assert not any("Cursor tool name" in m for m in rep.failed)


def test_phase1_t9_flags_cursor_tokens_in_scripts_except_exempt_probe(tmp_path):
    # T9 previously scanned only .md files; a Cursor token in any other
    # shipped script escaped. The one legitimate non-md mention is the
    # worktree-audit.sh compatibility probe, exempted by exact path.
    pkg = tmp_path / "pkg"
    _skill(pkg, "demo/scripts/helper.sh", "run the create-skill flow\n")
    _skill(
        pkg,
        "poteto-mode/scripts/worktree-audit.sh",
        "# probe ~/.cursor/projects and agent-transcripts\n",
    )

    rep = validate.Report()
    validate.check_phase1(pkg, rep)

    joined = "\n".join(rep.failed)
    assert "helper.sh" in joined and "create-skill" in joined
    assert "worktree-audit.sh" not in joined


def test_phase1_f16_companion_missing_file_fails_loudly(tmp_path):
    # The companion check only ran when the file existed, so deleting
    # multi-phase-plan.md silently dropped the F16 lane-shape assertion.
    pkg = tmp_path / "pkg"
    cp = pkg / "skills" / "poteto-mode" / "scripts" / "check-plan.mjs"
    cp.parent.mkdir(parents=True, exist_ok=True)
    cp.write_text(
        "const LANES = /Ten lanes on `(?=[^`<>]*[^\\s`<>])[^`<>]+`"
        " at the PR head/;\n",
        encoding="utf-8",
    )

    rep = validate.Report()
    validate.check_phase1(pkg, rep)

    assert any("multi-phase-plan" in m and "missing" in m for m in rep.failed)


def test_model_panel_role_shapes_are_validated(tmp_path):
    payload = {
        "roles": {
            "reflect judgment, divergent, synthesizer": ["z-ai/glm-5.2"],
            "swarm workers": ["meituan/longcat-2.0"],
        }
    }
    asset = tmp_path / "panel.json"
    asset.write_text(json.dumps(payload), encoding="utf-8")
    pkg = tmp_path / "pkg"
    (pkg / "config").mkdir(parents=True)
    (pkg / "config" / "models.json").write_text(json.dumps(payload), encoding="utf-8")

    rep = validate.Report()
    validate.check_model_panel(pkg, rep, asset=asset)

    joined = "\n".join(rep.failed)
    assert "reflect judgment, divergent, synthesizer" in joined
    assert "swarm workers" in joined


def test_hermes_vocabulary_skill_teaches_user_typed_redirect():
    skill = (
        Path(__file__).resolve().parents[2]
        / "skills"
        / "hermes-agent"
        / "SKILL.md"
    ).read_text(encoding="utf-8")
    frontmatter, body = skill.split("---", 2)[1:3]
    redirects = [
        line
        for line in body.splitlines()
        if "subagent" in line.lower() and "agent swarm" in line.lower()
    ]
    assert redirects, "hermes-agent skill must teach the user-typed delegation redirect"
    assert "delegate_task" in redirects[0]
    assert "`subagent`" in frontmatter
    assert "`agent swarm`" in frontmatter
    desc_lines = frontmatter.split("description: >-", 1)[1].strip().splitlines()
    description = " ".join(line.strip() for line in desc_lines)
    assert "`subagent`" in description[:60]
    assert "`agent swarm`" in description[:60]
