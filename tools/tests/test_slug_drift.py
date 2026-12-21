"""Slug drift: configured panel/config slugs vs the provider catalog ids."""

import json
from pathlib import Path

import slug_drift


def _catalog(tmp_path, ids):
    p = tmp_path / "catalog.json"
    p.write_text(json.dumps({"data": [{"id": i} for i in ids]}), encoding="utf-8")
    return p


def _roles_file(tmp_path, name, roles):
    p = tmp_path / name
    p.write_text(json.dumps({"roles": roles}), encoding="utf-8")
    return p


def test_missing_slug_reported_with_role_and_slug(tmp_path):
    panel = _roles_file(tmp_path, "panel.json", {"why synthesizer": "z-ai/glm-5.2"})
    ids = slug_drift.load_catalog_file(_catalog(tmp_path, ["other/vendor-1"]))

    findings, checked = slug_drift.check([panel], ids)

    assert checked == 1
    assert len(findings) == 1
    assert "why synthesizer" in findings[0] and "z-ai/glm-5.2" in findings[0]


def test_selectors_and_non_strings_are_skipped(tmp_path):
    panel = _roles_file(tmp_path, "panel.json",
                        {"r": "inherit-parent", "s": [42, None, "meta/m-1"]})
    ids = slug_drift.load_catalog_file(_catalog(tmp_path, ["meta/m-1"]))

    findings, checked = slug_drift.check([panel], ids)

    assert findings == []
    assert checked == 1  # only the one real slug


def test_variant_suffix_matches_catalog_id_exactly(tmp_path):
    panel = _roles_file(tmp_path, "panel.json", {"r": ["vendor/m:free"]})
    ids = slug_drift.load_catalog_file(_catalog(tmp_path, ["vendor/m:free"]))

    findings, _ = slug_drift.check([panel], ids)

    assert findings == []


def test_every_path_is_checked_and_missing_files_are_findings(tmp_path):
    panel = _roles_file(tmp_path, "panel.json", {"r": "vendor/m"})
    absent = tmp_path / "config.json"
    ids = slug_drift.load_catalog_file(_catalog(tmp_path, ["vendor/m"]))

    findings, _ = slug_drift.check([panel, absent], ids)

    assert len(findings) == 1
    assert "config.json" in findings[0]


def test_clean_panel_and_config_pass(tmp_path):
    panel = _roles_file(tmp_path, "panel.json",
                        {"a": "vendor/m", "b": ["vendor/m", "other/x:free"]})
    cfg = _roles_file(tmp_path, "config.json", {"a": "vendor/m", "b": "inherit-parent"})
    ids = slug_drift.load_catalog_file(
        _catalog(tmp_path, ["vendor/m", "other/x:free"]))

    findings, checked = slug_drift.check([panel, cfg], ids)

    assert findings == []
    assert checked == 4  # panel 3 real slugs + config 1 (its selector is skipped)


def test_empty_catalog_is_an_error_not_a_clean_bill():
    import pytest

    with pytest.raises(ValueError):
        slug_drift.catalog_ids({"data": []})


def test_prose_scan_finds_non_catalog_format_defaults(tmp_path):
    """Prose defaults that are not in OpenRouter vendor/model format are
    reported as informational findings; they do not fail the watch."""
    skills = tmp_path / "skills"
    (skills / "demo").mkdir(parents=True)
    (skills / "demo" / "SKILL.md").write_text(
        "Use `claude-fable-5-1-thinking-max` as the default.\n"
        "Also `claude-opus-5-thinking-xhigh` which is a prose-only default.\n",
        encoding="utf-8",
    )
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({"data": [{"id": "z-ai/glm-5.2"}]}), encoding="utf-8")
    ids = slug_drift.load_catalog_file(catalog)
    findings, checked = slug_drift.scan_prose(skills, ids)
    assert checked == 2
    assert len(findings) == 2
    assert all("not in OpenRouter vendor/model format" in f for f in findings)


def test_prose_scan_skips_tokens_without_a_version_component(tmp_path):
    """Tokens like `prompt` or `properties_json` are not model slugs and
    must not flood the drift alert."""
    skills = tmp_path / "skills"
    (skills / "demo").mkdir(parents=True)
    (skills / "demo" / "SKILL.md").write_text(
        "Use `prompt` and `properties_json` and `gpt-4`.\n",
        encoding="utf-8",
    )
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({"data": [{"id": "z-ai/glm-5.2"}]}), encoding="utf-8")
    ids = slug_drift.load_catalog_file(catalog)
    findings, checked = slug_drift.scan_prose(skills, ids)
    assert checked == 1  # only gpt-4 matches the slug regex
    assert len(findings) == 1
    assert "gpt-4" in findings[0]


def test_prose_scan_reports_vendor_model_slugs_missing_from_catalog(tmp_path):
    """A backtick-quoted vendor/model slug in prose that is not in the
    catalog is reported as a MISSING finding."""
    skills = tmp_path / "skills"
    (skills / "demo").mkdir(parents=True)
    (skills / "demo" / "SKILL.md").write_text(
        "Use `claude/missing-1.0` as the default.\n", encoding="utf-8")
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({"data": [{"id": "other/model"}]}), encoding="utf-8")
    ids = slug_drift.load_catalog_file(catalog)
    findings, checked = slug_drift.scan_prose(skills, ids)
    assert checked == 1
    assert len(findings) == 1
    assert "claude/missing-1.0" in findings[0]
    assert "not in the provider catalog" in findings[0]


def test_prose_scan_skips_installed_dependency_trees(tmp_path):
    """node_modules READMEs are not skill content: their backticked package
    ids must not inflate the scan count or the informational findings."""
    skills = tmp_path / "skills"
    (skills / "demo").mkdir(parents=True)
    (skills / "demo" / "SKILL.md").write_text(
        "Use `claude-fable-5-1-thinking-max` as the default.\n", encoding="utf-8")
    vendor = skills / "demo" / "scripts" / "node_modules" / "pkg"
    vendor.mkdir(parents=True)
    (vendor / "README.md").write_text(
        "See `wooorm/bcp-47-match` and `gpt-4o`.\n", encoding="utf-8")
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({"data": [{"id": "z-ai/glm-5.2"}]}), encoding="utf-8")
    ids = slug_drift.load_catalog_file(catalog)

    findings, checked = slug_drift.scan_prose(skills, ids)

    assert checked == 1
    assert len(findings) == 1
    assert str(Path("demo") / "SKILL.md") in findings[0]


def test_prose_scan_reads_skills_under_a_node_modules_ancestor(tmp_path):
    """Only the path below skills_dir decides: a checkout vendored under a
    node_modules directory must still be scanned."""
    skills = tmp_path / "node_modules" / "repo" / "skills"
    (skills / "demo").mkdir(parents=True)
    (skills / "demo" / "SKILL.md").write_text(
        "Use `claude-fable-5-1-thinking-max` as the default.\n", encoding="utf-8")
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({"data": [{"id": "z-ai/glm-5.2"}]}), encoding="utf-8")
    ids = slug_drift.load_catalog_file(catalog)

    findings, checked = slug_drift.scan_prose(skills, ids)

    assert checked == 1
    assert len(findings) == 1


UPSTREAM_TEXT = """
# Setup pstack

Defaults: `claude-opus-5-5-xhigh-fast` for code, `claude-fable-5-2-high` and
`gemini-4-neon-xhigh` in the panel. A budget change writes
`claude-opus-5-5-medium-fast` or `gemini-4-neon-high`; aliases
`inherit-parent` and `auto` are not slugs.
"""

MODELS_DOC = """
# Model mapping

Intro mentions `claude-opus-5-5-xhigh-fast` but this is outside the mapping section.

## Upstream name → hermes-side default

| Upstream name in the method text | Roles it defaults | Hermes-side default, for now |
|---|---|---|
| `claude-opus-5-5-xhigh-fast` | code | `anthropic/claude-opus-5.5` |
| `claude-fable-5-2-high` | panels | `anthropic/claude-fable-5.2` |
| `gemini-4-neon-xhigh` | panels | `google/gemini-4-neon` |

## The shipped panel

| Role | Default |
|---|---|
| bug-fix | `anthropic/claude-opus-5.5` |
"""


def test_upstream_check_clean_when_all_families_mapped():
    findings, checked = slug_drift.check_upstream(UPSTREAM_TEXT, MODELS_DOC)
    assert findings == []
    assert checked == 3  # opus-5-5, fable-5-2, gemini-4-neon; effort variants collapse


def test_upstream_check_reports_unmapped_family():
    upstream = UPSTREAM_TEXT + "\nAlso `claude-opus-6-xhigh` is now the default.\n"
    findings, checked = slug_drift.check_upstream(upstream, MODELS_DOC)
    assert checked == 4
    assert len(findings) == 1
    assert "claude-opus-6" in findings[0]
    assert "docs/MODELS.md" in findings[0]


def test_mapped_upstream_families_ignores_hermes_side_slugs():
    mapped = slug_drift.mapped_upstream_families(MODELS_DOC)
    assert "claude-opus-5-5" in mapped
    assert all("/" not in family for family in mapped)


def test_upstream_mode_unreadable_source_is_a_tool_error(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "sys.argv",
        ["slug_drift.py", "--upstream", "--upstream-file", str(tmp_path / "absent.md")],
    )
    assert slug_drift.main() == 2


def test_upstream_check_excludes_provider_qualified_ids():
    upstream = UPSTREAM_TEXT + "\nOpenRouter id `deepseek/deepseek-v3` is not an upstream name.\n"
    findings, checked = slug_drift.check_upstream(upstream, MODELS_DOC)
    assert findings == []
    assert checked == 3


def test_upstream_check_empty_input_is_an_error():
    import pytest

    with pytest.raises(ValueError):
        slug_drift.check_upstream("", MODELS_DOC)


def test_upstream_check_keeps_markdown_emphasized_names():
    upstream = UPSTREAM_TEXT + "\nNow **claude-opus-6-xhigh** is emphasized.\n"
    findings, _ = slug_drift.check_upstream(upstream, MODELS_DOC)
    assert any("claude-opus-6" in f for f in findings)


def test_upstream_glob_prefixes_are_still_dropped():
    upstream = UPSTREAM_TEXT + "\nOld glob `gemini-4-*` is not a model.\n"
    families = slug_drift.upstream_families(upstream)
    assert "gemini-4" not in families


def test_mapped_families_come_only_from_table_rows():
    doc = MODELS_DOC.replace(
        "## The shipped panel",
        "Not yet mapped: `claude-opus-6-xhigh`.\n\n## The shipped panel",
    )
    mapped = slug_drift.mapped_upstream_families(doc)
    assert "claude-opus-6" not in mapped


def test_upstream_single_star_globs_are_dropped_without_a_dash():
    upstream = UPSTREAM_TEXT + "\nAlso `gemini-4*` and `gemini-4-*` are globs.\n"
    families = slug_drift.upstream_families(upstream)
    assert "gemini-4" not in families


def test_upstream_check_keeps_single_star_emphasis():
    upstream = UPSTREAM_TEXT + "\nAnd *claude-opus-6-xhigh* is italic emphasis.\n"
    findings, _ = slug_drift.check_upstream(upstream, MODELS_DOC)
    assert any("claude-opus-6" in f for f in findings)
