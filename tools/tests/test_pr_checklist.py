"""Regression tests for the PR checklist validator (standalone refactor, #156).

The provenance-block pin comparison died with the upstream converter; only
the checked-box evidence gate remains. These cover the evidence rules the
first live CI run exposed: a bare checked box is flagged, a fenced code
block counts as evidence, and boxes outside the Verification section are
scope declarations, not claims.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "pr_checklist", Path(__file__).resolve().parents[1] / "pr_checklist.py"
)
assert _SPEC and _SPEC.loader
pr_checklist = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(pr_checklist)


def _write(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "body.md"
    p.write_text(body, encoding="utf-8")
    return p


def test_checked_box_without_evidence_is_flagged(tmp_path: Path) -> None:
    body = _write(tmp_path, "## Verification\n- [x] `pytest -q`\n")
    assert pr_checklist.main([str(body)]) == 1


def test_fenced_block_counts_as_evidence(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- [x] `pytest -q`\n```\n40 passed\n```\n",
    )
    assert pr_checklist.main([str(body)]) == 0


def test_boxes_outside_verification_need_no_evidence(tmp_path: Path) -> None:
    """Scope declarations are not verification claims."""
    body = _write(
        tmp_path,
        "## Affected surface\n- [x] tooling\n- [x] docs\n"
        "## Verification\n"
        "- [x] `pytest -q`\n      ```\n      40 passed\n      ```\n",
    )
    assert pr_checklist.main([str(body)]) == 0


def test_all_boxes_checks_boxes_outside_verification(tmp_path: Path) -> None:
    """--all-boxes extends evidence checks to scope-declaration boxes."""
    body = _write(tmp_path, "## Affected surface\n- [x] tooling\n")
    assert pr_checklist.main([str(body)]) == 0
    assert pr_checklist.main(["--all-boxes", str(body)]) == 1


def test_html_comment_placeholders_are_ignored(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "<!--\n- [ ] `pytest -q`\n      ```\n      <output>\n      ```\n-->\n"
        "## Verification\n"
        "- [x] `pytest -q`\n      ```\n      40 passed\n      ```\n",
    )
    assert pr_checklist.main([str(body)]) == 0


def test_docs_only_pr_is_not_a_failure(tmp_path: Path) -> None:
    body = _write(tmp_path, "## What changed\njust prose\n")
    assert pr_checklist.main([str(body)]) == 0


def test_shipped_template_passes_its_own_validator() -> None:
    """The repo's own PR template must not fail the check it defines."""
    repo = Path(__file__).resolve().parents[2]
    template = repo / ".github" / "PULL_REQUEST_TEMPLATE.md"
    if not template.is_file():  # pragma: no cover - template always ships
        pytest.skip("template not present")
    assert pr_checklist.main([str(template)]) == 0


def test_template_placeholder_is_not_evidence(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- [x] `pytest -q`\n      ```\n      <output>\n      ```\n",
    )
    assert pr_checklist.main([str(body)]) == 1


def test_git_status_placeholder_is_not_evidence(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- [x] package validated\n      ```\n"
        '      <git status --porcelain output, or "n/a - no package change">\n'
        "      ```\n",
    )
    assert pr_checklist.main([str(body)]) == 1


def test_unrelated_angle_brackets_are_evidence(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- [x] `pytest -q`\n      ```\n      <generics> passed\n      ```\n",
    )
    assert pr_checklist.main([str(body)]) == 0


def test_output_file_is_not_a_template_placeholder(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- [x] `pytest -q`\n      ```\n"
        "      Validation of <output-file> passed\n      ```\n",
    )
    assert pr_checklist.main([str(body)]) == 0


def test_empty_fence_is_not_evidence(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- [x] `pytest -q`\n      ```\n      ```\n",
    )
    assert pr_checklist.main([str(body)]) == 1


def test_whitespace_only_fence_is_not_evidence(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- [x] `pytest -q`\n```\n   \n```\n",
    )
    assert pr_checklist.main([str(body)]) == 1


def test_evidence_label_with_text_counts(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- [x] `pytest -q`\n  Evidence: 749 passed, 6 skipped\n",
    )
    assert pr_checklist.main([str(body)]) == 0


def test_compact_bullets_without_boxes_are_flagged(tmp_path: Path, capsys) -> None:
    """The bullet format merged PRs used must not read as a silent pass."""
    body = _write(
        tmp_path,
        "## Verification\n"
        "- `uv run --frozen pytest -q` -> 749 passed\n"
        "- `uv run --frozen tools/validate.py` -> PASS\n",
    )
    assert pr_checklist.main([str(body)]) == 1
    out = capsys.readouterr().out
    assert "checked=0" in out
    assert "unrecognized-bullets=2" in out


def test_orphan_evidence_without_checked_box_is_flagged(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- [ ] `pytest -q`\n```\n749 passed\n```\n",
    )
    assert pr_checklist.main([str(body)]) == 1


def test_missing_section_reports_zero_recognized_checks(tmp_path: Path, capsys) -> None:
    """No Verification section stays advisory, but never silently 'validates'."""
    body = _write(tmp_path, "## What changed\njust prose\n")
    assert pr_checklist.main([str(body)]) == 0
    out = capsys.readouterr().out
    assert "checked=0" in out
    assert "no '## Verification' section" in out


def test_summary_counts_checked_and_unchecked(tmp_path: Path, capsys) -> None:
    body = _write(
        tmp_path,
        "## Verification\n"
        "- [x] `pytest -q`\n      ```\n      749 passed\n      ```\n"
        "- [ ] `hermes plugins doctor <pkg> --ci`, if install-relevant\n"
        "      ```\n      <output, or leave unchecked>\n      ```\n",
    )
    assert pr_checklist.main([str(body)]) == 0
    out = capsys.readouterr().out
    assert "checked=1" in out
    assert "unchecked=1" in out


def test_shipped_template_has_every_required_token() -> None:
    repo = Path(__file__).resolve().parents[2]
    template = repo / ".github" / "PULL_REQUEST_TEMPLATE.md"
    if not template.is_file():  # pragma: no cover - template always ships
        pytest.skip("template not present")
    assert pr_checklist.missing_template_tokens(template.read_text(encoding="utf-8")) == []


def test_missing_template_token_is_drift() -> None:
    text = "## Verification\n- [ ] `uv run --frozen ruff check tools`\n"
    missing = pr_checklist.missing_template_tokens(text)
    assert "check_docs.py" in missing
    assert "tools/validate.py" in missing
    assert "ruff check" not in missing


def test_leftover_placeholder_with_real_output_is_flagged(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- [x] `pytest -q`\n```\n<output>\n749 passed\n```\n",
    )
    assert pr_checklist.main([str(body)]) == 1


def test_checked_box_plus_compact_bullet_is_flagged(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n"
        "- [x] `uv run --frozen pytest -q`\n      ```\n      749 passed\n      ```\n"
        "- `uv run --frozen ruff check tools` -> All checks passed!\n",
    )
    assert pr_checklist.main([str(body)]) == 1


def test_fence_starting_with_comment_line_is_evidence(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- [x] `pytest -q`\n```\n# full-suite run\n749 passed\n```\n",
    )
    assert pr_checklist.main([str(body)]) == 0


def test_skip_explanation_fences_are_not_orphans(tmp_path: Path) -> None:
    """Dependabot-batch style bodies explain skips inside unchecked fences."""
    body = _write(
        tmp_path,
        "## Verification\n"
        "- [ ] `hermes plugins doctor <pkg> --ci`, if install-relevant\n"
        "  ```\n  n/a - no manifest, skill, or package-layout change\n  ```\n"
        "- [ ] poteto-mode scripts green, if touched\n"
        "  ```\n  n/a - no poteto-mode scripts touched\n  ```\n",
    )
    assert pr_checklist.main([str(body)]) == 0


def test_evidence_label_without_box_is_flagged(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- [ ] `pytest -q`\n  Evidence: 749 passed\n",
    )
    assert pr_checklist.main([str(body)]) == 1


def test_evidence_label_skip_explanation_is_not_orphan(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- [ ] `pytest -q`\n  Evidence: n/a - no code change\n",
    )
    assert pr_checklist.main([str(body)]) == 0


def test_windows_pytest_variant_box_with_output_passes(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n"
        '- [x] `uv run --frozen pytest -q -m "not needs_bash"`\n'
        "      ```\n      749 passed, 6 skipped\n      ```\n",
    )
    assert pr_checklist.main([str(body)]) == 0


def test_all_boxes_flags_compact_bullets(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- `uv run --frozen pytest -q` -> 749 passed\n",
    )
    assert pr_checklist.main(["--all-boxes", str(body)]) == 1


def test_token_only_in_comment_is_drift() -> None:
    text = (
        "## Verification\n"
        "<!-- pytest needs_bash -->\n"
        "- [ ] `uv run --frozen ruff check tools`\n"
    )
    missing = pr_checklist.missing_template_tokens(text)
    assert "pytest" in missing
    assert "needs_bash" in missing


def test_checkbox_lines_in_fenced_output_do_not_inflate_counts(
    tmp_path: Path, capsys
) -> None:
    body = _write(
        tmp_path,
        "## Verification\n"
        "- [x] `pytest -q`\n"
        "      ```\n"
        "      749 passed\n"
        "      - [ ] follow-up\n"
        "      ```\n",
    )
    assert pr_checklist.main([str(body)]) == 0
    out = capsys.readouterr().out
    assert "checked=1" in out
    assert "unchecked=0" in out


def test_checked_looking_line_in_fenced_output_is_not_a_box_claim(
    tmp_path: Path,
) -> None:
    body = _write(
        tmp_path,
        "## Verification\n"
        "- [x] `pytest -q`\n"
        "      ```\n"
        "      - [x] completed\n"
        "      749 passed\n"
        "      ```\n",
    )
    assert pr_checklist.main([str(body)]) == 0


def test_fenced_checkbox_does_not_cover_token() -> None:
    text = (
        "## Verification\n"
        "- [ ] `uv run --frozen ruff check tools`\n"
        "  ```\n"
        "  - [ ] `pytest -q`\n"
        "  ```\n"
    )
    assert "pytest" in pr_checklist.missing_template_tokens(text)


def test_actions_token_required_when_box_removed() -> None:
    text = "## Verification\n- [ ] `uv run --frozen ruff check tools`\n"
    assert "ci.yml" in pr_checklist.missing_template_tokens(text)


def test_compact_actionlint_bullet_is_flagged(tmp_path: Path) -> None:
    body = _write(
        tmp_path,
        "## Verification\n- `uv run actionlint` -> PASS\n",
    )
    assert pr_checklist.main([str(body)]) == 1


def test_evidence_label_placeholder_with_real_fence_is_flagged(
    tmp_path: Path,
) -> None:
    body = _write(
        tmp_path,
        "## Verification\n"
        "- [x] `pytest -q`\n"
        "  Evidence: <output>\n"
        "  ```\n"
        "  749 passed\n"
        "  ```\n",
    )
    assert pr_checklist.main([str(body)]) == 1


def test_nested_four_backtick_fence_holds_shorter_fence_lines(
    tmp_path: Path,
) -> None:
    body = _write(
        tmp_path,
        "## Verification\n"
        "- [x] `pytest -q`\n"
        "````\n"
        "```\n"
        "- `pytest` -> PASS\n"
        "749 passed\n"
        "````\n",
    )
    assert pr_checklist.main([str(body)]) == 0


def test_unchecked_box_placeholder_does_not_taint_previous_checked_box(
    tmp_path: Path,
) -> None:
    body = _write(
        tmp_path,
        "## Verification\n"
        "- [x] `ruff`\n"
        "      ```\n"
        "      All checks passed!\n"
        "      ```\n"
        "- [ ] `pytest`\n"
        "      ```\n"
        "      <output>\n"
        "      ```\n",
    )
    assert pr_checklist.main([str(body)]) == 0
