"""Tests for the pre-merge bot-review gate (tools/pr_merge_gate.py).

Pure-function tests: no `gh`, no network. The CLI half is exercised by hand
before a merge; these tests pin the verdict logic the gate depends on, including
the four ways a naive name-only check could be fooled.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("pr_merge_gate", ROOT / "tools" / "pr_merge_gate.py")
assert SPEC and SPEC.loader
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


def run(name, conclusion, *, status="completed", app="coderabbitai"):
    return {
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "app": {"slug": app} if app else None,
    }


BODY_CLEAN = """# Pull request

## Verification
- [x] things

## Bot review (gate)
- [x] Qodo [bot] findings triaged (fixed or answered with evidence) on this head
- [x] Greptile findings triaged (fixed or answered with evidence) on this head
- [x] CodeRabbit feedback triaged when a review ran (owner-optional)
- [x] All Bot 1 + Bot 2 review threads resolved
- [x] Round ledger comment updated
"""

CR_CLEAN = run("CodeRabbit", "success")
GREPTILE_OK = run("Greptile Review", "success", app="greptile-apps")
BUILD_OK = run("build (ubuntu-latest)", "success", app="github-actions")
QODO_OK = run("Qodo Merge", "success", app="qodo-ai")


def test_clean_rollup_and_body_pass():
    head = "a" * 40
    assert gate.evaluate(
        [BUILD_OK, QODO_OK, GREPTILE_OK, CR_CLEAN], BODY_CLEAN,
        head_sha=head, ledger_head=head, qodo_commit=head,
    ) == []


def test_coderabbit_skipping_blocks_a_known_head():
    # A skipped/no-verdict CodeRabbit run on a real head blocks: the standing
    # review did not certify the head. (Previously this passed - the blind spot.)
    head = "a" * 40
    problems = gate.evaluate(
        [CR_CLEAN | {"conclusion": "skipped"}], BODY_CLEAN,
        head_sha=head, ledger_head=head, qodo_commit=head, greptile_no_review=True,
    )
    assert any("no successful CodeRabbit review" in p for p in problems)


def test_failed_coderabbit_blocks():
    problems = gate.evaluate([CR_CLEAN | {"conclusion": "failure"}], BODY_CLEAN)
    assert any("check failed: CodeRabbit" in p for p in problems)


def test_missing_coderabbit_check_blocks_a_known_head():
    # No CodeRabbit run at all on a real head blocks (previously passed).
    head = "a" * 40
    problems = gate.evaluate(
        [BUILD_OK], BODY_CLEAN,
        head_sha=head, ledger_head=head, qodo_commit=head, greptile_no_review=True,
    )
    assert any("no successful CodeRabbit review" in p for p in problems)


def test_forged_coderabbit_name_blocks():
    forged = run("CodeRabbit", "success", app="evil-workflow")
    problems = gate.evaluate([forged], BODY_CLEAN)
    assert any("not 'coderabbitai'" in p for p in problems)


def test_unfinished_check_blocks():
    problems = gate.evaluate([CR_CLEAN, run("ci", "", status="in_progress", app="github-actions")], BODY_CLEAN)
    assert any("not finished: ci" in p for p in problems)


def test_failed_check_blocks():
    problems = gate.evaluate([CR_CLEAN, run("ci", "failure", app="github-actions")], BODY_CLEAN)
    assert any("check failed: ci" in p for p in problems)


def test_unchecked_bot_box_blocks():
    body = BODY_CLEAN.replace("- [x] CodeRabbit feedback triaged", "- [ ] CodeRabbit feedback triaged")
    problems = gate.evaluate([CR_CLEAN], body)
    assert any("bot-review box unchecked" in p for p in problems)


def test_missing_bot_section_blocks():
    body = "# Pull request\n\n## Verification\n- [x] things\n"
    problems = gate.evaluate([CR_CLEAN], body)
    assert any("no '## Bot review (gate)' section" in p for p in problems)


def test_boxes_outside_the_bot_section_are_ignored():
    body = BODY_CLEAN.replace("## Verification\n- [x] things", "## Verification\n- [ ] unrelated")
    assert gate.evaluate([CR_CLEAN], body) == []


def test_legacy_status_context_shape_is_accepted():
    rollup = [{"context": "CodeRabbit", "state": "success"}]
    problems = gate.evaluate(rollup, BODY_CLEAN)
    # No app provenance on a status context: treated as unverifiable, not clean.
    assert any("no app provenance" in p for p in problems)

def test_empty_bot_section_blocks():
    body = "# Pull request\n\n## Bot review (gate)\n\n"
    problems = gate.evaluate([CR_CLEAN], body)
    assert any("no '## Bot review (gate)' section" in p for p in problems)


def test_legacy_status_pending_blocks():
    problems = gate.evaluate([CR_CLEAN, {"context": "external-ci", "state": "pending"}], BODY_CLEAN)
    assert any("not finished: external-ci" in p for p in problems)


def test_legacy_status_failure_blocks():
    problems = gate.evaluate([CR_CLEAN, {"context": "external-ci", "state": "failure"}], BODY_CLEAN)
    assert any("check failed: external-ci" in p for p in problems)


def test_stale_coderabbit_conclusion_blocks():
    problems = gate.evaluate([CR_CLEAN | {"conclusion": "stale"}], BODY_CLEAN)
    assert any("check failed: CodeRabbit (STALE)" in p for p in problems)


def test_coderabbit_neutral_blocks_a_known_head():
    # A neutral CodeRabbit conclusion is not a clean verdict on a real head.
    head = "a" * 40
    problems = gate.evaluate(
        [CR_CLEAN | {"conclusion": "neutral"}], BODY_CLEAN,
        head_sha=head, ledger_head=head, qodo_commit=head, greptile_no_review=True,
    )
    assert any("no successful CodeRabbit review" in p for p in problems)

def test_missing_attestation_box_blocks():
    body = BODY_CLEAN.replace(
        "- [x] Qodo [bot] findings triaged (fixed or answered with evidence) on this head\n", ""
    )
    problems = gate.evaluate([CR_CLEAN], body)
    assert any("attestation missing: Qodo findings triaged" in p for p in problems)


def test_combined_status_context_blocks():
    problems = gate.evaluate(
        [CR_CLEAN, {"context": "combined status", "state": "failure"}], BODY_CLEAN
    )
    assert any("check failed: combined status" in p for p in problems)

def test_empty_commit_status_is_not_pending():
    # GitHub returns state=pending with no contexts when nothing ever reported.
    pages = [{"state": "pending", "total_count": 0, "statuses": []}]
    assert gate.status_entries(pages) == []


def test_paginated_statuses_are_merged():
    pages = [
        {"state": "failure", "statuses": [{"context": "ci", "state": "failure"}]},
        {"state": "success", "statuses": [{"context": "lint", "state": "success"}]},
    ]
    entries = gate.status_entries(pages)
    assert [e["context"] for e in entries] == ["ci", "lint"]


def test_unexplained_combined_state_is_surfaced():
    pages = [{"state": "failure", "statuses": [{"context": "ci", "state": "success"}]}]
    entries = gate.status_entries(pages)
    assert any(e["context"] == "combined status" and e["state"] == "FAILURE" for e in entries)


def test_superseded_skipped_run_does_not_block_latest_success():
    old = CR_CLEAN | {"conclusion": "skipped", "started_at": "2026-01-01T00:00:00Z", "id": 1}
    new = CR_CLEAN | {"started_at": "2026-01-01T01:00:00Z", "id": 2}
    assert gate.evaluate([old, new], BODY_CLEAN) == []


def test_later_skipped_run_supersedes_earlier_success_without_blocking():
    old = CR_CLEAN | {"started_at": "2026-01-01T00:00:00Z", "id": 1}
    new = CR_CLEAN | {"conclusion": "skipped", "started_at": "2026-01-01T01:00:00Z", "id": 2}
    assert gate.evaluate([old, new], BODY_CLEAN) == []


def test_coderabbit_premerge_success_does_not_clear_review_failure():
    review_failure = run("CodeRabbit", "failure") | {"id": 1}
    premerge_success = run("CodeRabbit: pre-merge checks", "success") | {"id": 2}
    problems = gate.evaluate([review_failure, premerge_success], BODY_CLEAN)
    assert any("check failed: CodeRabbit" in p for p in problems)


def test_check_runs_query_requests_full_history():
    url = gate._check_runs_url("iap/pstack", "a" * 40)
    assert "filter=all" in url
    assert url.startswith("repos/iap/pstack/commits/")


def test_pr_association_distinguishes_mismatch_from_unknown():
    entry = {"pull_requests": [{"number": 380}]}
    assert gate._pr_association(entry, 380) is True
    assert gate._pr_association(entry, 379) is False
    assert gate._pr_association({}, 380) is None
    assert gate._pr_association({"pull_requests": None}, 380) is None
    assert gate._pr_association({"pull_requests": []}, 380) is None


def test_pr_association_falls_back_to_details_link():
    run_ = {"pull_requests": [], "details_url": "https://app.coderabbit.ai/change-stack/o/r/pull/380"}
    assert gate._pr_association(run_, 380) is True
    assert gate._pr_association(run_, 379) is False
    assert gate._pr_association({"pull_requests": []}, 380) is None


def test_ambiguous_coderabbit_success_does_not_clear_failure():
    bad = run("CodeRabbit", "failure") | {"id": 1}
    ambiguous = run("CodeRabbit", "success") | {"id": 2, "_pr_ambiguous": True}
    problems = gate.evaluate([bad, ambiguous], BODY_CLEAN)
    assert any("check failed: CodeRabbit" in p for p in problems)
    assert not gate._coderabbit_verdict_present([ambiguous])


def test_skipped_retry_does_not_hide_pending_run():
    pending = run("CodeRabbit", "", status="in_progress") | {"id": 1}
    skipped = run("CodeRabbit", "skipped") | {"id": 2}
    problems = gate.evaluate([pending, skipped], BODY_CLEAN)
    assert any("check not finished: CodeRabbit" in p for p in problems)


def test_ambiguous_success_does_not_hide_pending_run():
    pending = run("CodeRabbit", "", status="in_progress") | {"id": 1}
    ambiguous = run("CodeRabbit", "success") | {"id": 2, "_pr_ambiguous": True}
    problems = gate.evaluate([pending, ambiguous], BODY_CLEAN)
    assert any("check not finished: CodeRabbit" in p for p in problems)


def test_closed_or_merged_pr_blocks():
    problems = gate.evaluate([CR_CLEAN], BODY_CLEAN, pr_state="MERGED")
    assert any("not open" in p for p in problems), problems


def test_draft_pr_blocks():
    problems = gate.evaluate([CR_CLEAN], BODY_CLEAN, pr_state="OPEN", is_draft=True)
    assert any("draft" in p for p in problems), problems


def test_open_non_draft_pr_state_passes():
    problems = gate.evaluate([CR_CLEAN], BODY_CLEAN, pr_state="OPEN", is_draft=False)
    assert not any("not open" in p or "draft" in p for p in problems), problems


def test_noop_regex_ignores_skipped_file_mentions():
    assert gate._coderabbit_noop({"output": {"title": "Review skipped"}})
    assert gate._coderabbit_noop({"output": {"summary": "Result: Skipped - rate limit"}})
    assert gate._coderabbit_noop({"output": {"title": "Review failed"}})
    assert gate._coderabbit_noop({"output": {"title": "Summary could not be published"}})
    assert not gate._coderabbit_noop(
        {"output": {"summary": "Reviewed 10 files; 2 skipped as generated"}}
    )


def test_quoted_header_phrase_does_not_hide_the_real_header():
    a = "a" * 40
    body = (
        "<h3>Code Review by Qodo</h3>\n"
        f'Review updated until commit <a href="https://github.com/o/r/commit/{a}">{a[:7]}</a>\n'
        "Earlier finding quoted: Review updated until commit\n"
    )
    assert gate._reviewed_head_of(body) == a


def test_plain_qodo_login_is_not_trusted():
    head = "a" * 40
    comment = {
        "id": 1, "user": {"login": "qodo-code-review"}, "created_at": "2026-01-01",
        "body": "<h3>Code Review by Qodo</h3> https://github.com/o/r/commit/" + head,
    }
    assert gate._latest_qodo_commit([comment]) is None


def test_foreign_reviewed_head_link_is_non_certifying():
    a, b = "a" * 40, "b" * 40
    body = (
        "<h3>Code Review by Qodo</h3>\n"
        f'Review updated until commit <a href="https://github.com/other/repo/commit/{a}">{a[:7]}</a>\n'
    )
    assert gate._reviewed_head_of(body, "iap/pstack") is None
    # The fallback never promotes an earlier local mention over a foreign footer.
    fallback = (
        "<h3>Code Review by Qodo</h3>\n"
        f"mention https://github.com/iap/pstack/commit/{a}\n"
        f"footer https://github.com/other/repo/commit/{b}\n"
    )
    assert gate._reviewed_head_of(fallback, "iap/pstack") is None


def test_bot_section_takes_the_last_complete_heading():
    first = "## Bot review (gate)\n\n## Bot Review (gate)\n- [x] Qodo [bot] findings triaged\n"
    assert gate.bot_section(first) == (["Qodo [bot] findings triaged"], [])
    empty_then_full = (
        "## Bot review (gate)\n\n"
        "## Bot review (gate)\n- [x] Qodo [bot] findings triaged\n"
    )
    assert gate.bot_section(empty_then_full) == (["Qodo [bot] findings triaged"], [])


def test_negated_attestation_box_does_not_satisfy():
    body = (
        "## Bot review (gate)\n"
        "- [x] Qodo [bot] findings triaged NOT done, pending\n"
        "- [x] CodeRabbit approval not requested\n"
        "- [x] All Bot A + Bot B review threads resolved NOT; still open\n"
        "- [x] Round ledger comment updated\n"
    )
    problems = gate.evaluate([CR_CLEAN], body)
    for label in (
        "Qodo findings triaged",
        "CodeRabbit feedback triaged",
        "all Bot A + Bot B threads resolved",
    ):
        assert any(f"attestation missing: {label}" in p for p in problems), label
    # `no` is an outcome note, not a denial.
    affirmative = body.replace(
        "- [x] Qodo [bot] findings triaged NOT done, pending",
        "- [x] Qodo [bot] findings triaged: no open findings",
    )
    problems = gate.evaluate([CR_CLEAN], affirmative)
    assert not any("Qodo findings triaged" in p for p in problems)


def test_attestation_needle_needs_word_boundary():
    # "doctorate" must not satisfy a "doctor" needle via substring.
    assert not gate._box_satisfies("qodo [bot] findings doctorate triaged", "doctor")
    assert gate._box_satisfies("qodo findings triaged: no open findings", "qodo findings triaged")


def test_hidden_checked_example_cannot_replace_visible_boxes():
    body = (
        "## Bot review (gate)\n"
        "- [ ] Qodo [bot] findings triaged (fixed or answered with evidence) on this head\n"
        "- [x] CodeRabbit feedback triaged when a review ran (owner-optional)\n"
        "- [x] All Bot 1 + Bot 2 review threads resolved\n"
        "- [x] Round ledger comment updated\n"
        "\n```\n## Bot review (gate)\n- [x] Qodo [bot] findings triaged\n```\n"
        "<!--\n## Bot review (gate)\n- [x] Qodo [bot] findings triaged\n-->\n"
    )
    problems = gate.evaluate([CR_CLEAN], body)
    assert any("bot-review box unchecked" in p and "Qodo" in p for p in problems)


def test_nested_fenced_example_cannot_replace_visible_boxes():
    body = (
        "## Bot review (gate)\n"
        "- [ ] Qodo [bot] findings triaged (fixed or answered with evidence) on this head\n"
        "- [x] CodeRabbit feedback triaged when a review ran\n"
        "- [x] All Bot 1 + Bot 2 review threads resolved\n"
        "- [x] Round ledger comment updated\n"
        "\n````\n```\n## Bot review (gate)\n- [x] Qodo [bot] findings triaged\n```\n````\n"
    )
    problems = gate.evaluate([CR_CLEAN], body)
    assert any("bot-review box unchecked" in p and "Qodo" in p for p in problems)


def test_verdict_present_uses_the_newest_run():
    success = run("CodeRabbit", "success") | {"id": 1}
    skipped = run("CodeRabbit", "skipped") | {"id": 2}
    assert gate._coderabbit_verdict_present([success])
    assert not gate._coderabbit_verdict_present([success, skipped])


def test_empty_check_runs_block_a_known_head():
    head = "a" * 40
    problems = gate.evaluate(
        [], BODY_CLEAN, head_sha=head, ledger_head=head, qodo_commit=head,
        greptile_no_review=True,
    )
    assert any("no check runs on this head" in p for p in problems)


def test_coderabbit_skipped_does_not_clear_earlier_failure():
    bad = run("CodeRabbit", "failure") | {"id": 1}
    skipped = run("CodeRabbit: pre-merge checks", "skipped") | {"id": 2}
    problems = gate.evaluate([bad, skipped], BODY_CLEAN)
    assert any("check failed: CodeRabbit" in p for p in problems)


def test_coderabbit_noop_success_is_not_a_verdict():
    bad = run("CodeRabbit", "failure") | {"id": 1}
    noop = run("CodeRabbit", "success") | {
        "id": 2,
        "output": {"title": "Review skipped", "summary": "automatic reviews are disabled"},
    }
    problems = gate.evaluate([bad, noop], BODY_CLEAN)
    assert any("check failed: CodeRabbit" in p for p in problems)
    assert not gate._coderabbit_verdict_present([noop])


def _cr_stale_ledger_comment(head, manual_lines):
    body = (
        "<!-- round-ledger -->\n## Round ledger\n"
        "<!-- round-ledger:auto:start -->\n"
        f"- head: `{head}`\n- CI checks: 14 passed\n"
        "<!-- round-ledger:auto:end -->\n### Triage\n"
        "<!-- round-ledger:manual -->\n" + "\n".join(manual_lines)
    )
    return {"user": {"login": "github-actions[bot]"}, "body": body}


def test_stale_coderabbit_blocks_without_override():
    head = "b" * 40
    problems = gate.evaluate(
        [CR_CLEAN | {"conclusion": "skipped"}], BODY_CLEAN,
        head_sha=head, ledger_head=head, qodo_commit=head, greptile_no_review=True,
    )
    assert any("no successful CodeRabbit review" in p for p in problems)


def test_stale_coderabbit_passes_with_override():
    head = "b" * 40
    assert gate.evaluate(
        [CR_CLEAN | {"conclusion": "skipped"}], BODY_CLEAN,
        head_sha=head, ledger_head=head, qodo_commit=head, greptile_no_review=True,
        cr_stale_accepted=True,
    ) == []


def test_bot_authored_pr_skips_coderabbit_leg():
    head = "c" * 40
    assert gate.evaluate(
        [BUILD_OK], BODY_CLEAN,
        head_sha=head, ledger_head=head, qodo_commit=head, greptile_no_review=True,
        bot_authored=True,
    ) == []


def test_ledger_cr_stale_requires_the_documented_disposition():
    head = "d" * 40
    reviewed = "e" + "0" * 39
    stale = _cr_stale_ledger_comment(head, [
        f"- Bot B verdict stale for current head {head} (reviewed `{reviewed}`), findings drained, no re-trigger",
    ])
    assert gate._ledger_cr_stale(head, [stale])
    # A plain "no review" waiver is NOT the stale disposition for Bot B.
    assert not gate._ledger_cr_stale(head, [_cr_stale_ledger_comment(head, [
        "- CodeRabbit: no review on " + head,
    ])])
    # A ledger naming a different head does not supply the disposition.
    assert not gate._ledger_cr_stale(head, [_cr_stale_ledger_comment("e" * 40, [
        f"- Bot B verdict stale for current head {'e' * 40} (reviewed `{reviewed}`), findings drained, no re-trigger",
    ])])
    # CodeRabbit finding 2: a disposition bound to a different current head
    # must not leak to this head after a ledger refresh changes only the
    # generated head (the line names `head` but binds current sha != head).
    assert not gate._ledger_cr_stale(head, [_cr_stale_ledger_comment(head, [
        f"- Bot B verdict stale for current head {'e' * 40} (reviewed `{reviewed}`), findings drained, no re-trigger",
    ])])
    # Greptile P1 / Qodo #1: history is preserved in the manual section, so
    # an older disposition line above a valid current-head line must not
    # block the fresh attestation (first match must not win).
    assert gate._ledger_cr_stale(head, [_cr_stale_ledger_comment(head, [
        f"- Bot B verdict stale for current head {'e' * 40} (reviewed `{reviewed}`), findings drained, no re-trigger",
        f"- Bot B verdict stale for current head {head} (reviewed `{reviewed}`), findings drained, no re-trigger",
    ])])

def test_forged_success_does_not_supersede_real_skipped():
    forged = run("CodeRabbit", "success", app="evil-workflow") | {
        "started_at": "2026-01-01T02:00:00Z",
        "id": 3,
    }
    real_skipped = CR_CLEAN | {
        "conclusion": "skipped",
        "started_at": "2026-01-01T00:00:00Z",
        "id": 1,
    }
    problems = gate.evaluate([forged, real_skipped], BODY_CLEAN)
    assert any("not 'coderabbitai'" in p for p in problems)


def test_asterisk_unchecked_box_blocks():
    body = BODY_CLEAN.replace("- [x] Qodo [bot] findings triaged", "* [ ] Qodo [bot] findings triaged")
    problems = gate.evaluate([CR_CLEAN], body)
    assert any("bot-review box unchecked" in p for p in problems)


def test_unresolved_threads_block_when_reported():
    problems = gate.evaluate([CR_CLEAN], BODY_CLEAN, unresolved_threads=2)
    assert any("unresolved review threads: 2" in p for p in problems)
    assert gate.evaluate([CR_CLEAN], BODY_CLEAN, unresolved_threads=0) == []


def test_ledger_head_mismatch_blocks_and_match_passes():
    head = "a" * 40
    assert gate.evaluate(
        [CR_CLEAN, GREPTILE_OK], BODY_CLEAN, ledger_head=head, head_sha=head, qodo_commit=head
    ) == []
    problems = gate.evaluate(
        [CR_CLEAN, GREPTILE_OK], BODY_CLEAN, ledger_head="b" * 40, head_sha=head
    )
    assert any("round-ledger head" in p for p in problems)
    problems = gate.evaluate(
        [CR_CLEAN, GREPTILE_OK], BODY_CLEAN, ledger_head=None, head_sha=head
    )
    assert any("no round-ledger comment" in p for p in problems)


def test_qodo_review_must_be_on_the_head():
    head = "a" * 40
    problems = gate.evaluate(
        [CR_CLEAN, GREPTILE_OK], BODY_CLEAN, head_sha=head,
        qodo_commit="b" * 40,
    )
    assert any("Qodo review is on" in p for p in problems)
    assert gate.evaluate(
        [CR_CLEAN, GREPTILE_OK], BODY_CLEAN, head_sha=head, ledger_head=head,
        qodo_commit="b" * 40, qodo_no_review=True,
    ) == []


def test_ledger_no_qodo_is_head_specific_and_manual_only():
    head = "a" * 40
    body = (
        "<!-- round-ledger -->\n<!-- round-ledger:auto:start -->\n"
        f"- head: `{head}`\n- Qodo: no review on " + head + "\n<!-- round-ledger:auto:end -->\n"
        "<!-- round-ledger:manual -->\n- Qodo: no review on " + head + "\n"
    )
    assert gate._ledger_no_review("Qodo", head, [_ledger_comment(body)])
    assert not gate._ledger_no_review("Qodo", "b" * 40, [_ledger_comment(body)])
    auto_only = body.replace("<!-- round-ledger:manual -->\n", "")
    assert not gate._ledger_no_review("Qodo", head, [_ledger_comment(auto_only)])


def _ledger_body(head, manual):
    return (
        "<!-- round-ledger -->\n<!-- round-ledger:auto:start -->\n"
        f"- head: `{head}`\n<!-- round-ledger:auto:end -->\n"
        "<!-- round-ledger:manual -->\n" + manual
    )


def test_ledger_waiver_must_be_a_standalone_line():
    head = "a" * 40
    for manual in (
        f"- triage row: an earlier note said Qodo: no review on {head}\n",
        f"> Qodo: no review on {head}\n",
        f"    - Qodo: no review on {head}\n",
        f"    Qodo: no review on {head}\n",
        f"```\n- Qodo: no review on {head}\n```\n",
        f"- Qodo: no review on\n  {head}\n",
    ):
        assert not gate._ledger_no_review("Qodo", head, [_ledger_comment(_ledger_body(head, manual))])
    assert gate._ledger_no_review("Qodo", head, [_ledger_comment(_ledger_body(head, f"- Qodo: no review on {head}\n"))])


def test_ledger_waiver_comes_from_the_comment_that_names_the_head():
    a, b = "a" * 40, "b" * 40
    selected = _ledger_comment(_ledger_body(a, ""))
    stale_duplicate = _ledger_comment(_ledger_body(b, f"- Qodo: no review on {a}\n"))
    assert not gate._ledger_no_review("Qodo", a, [selected, stale_duplicate])


def test_fork_pr_ignores_ledger_but_checks_qodo_head():
    head = "a" * 40
    # Ledger mismatch is not checked for forks ...
    assert gate.evaluate(
        [CR_CLEAN, GREPTILE_OK], BODY_CLEAN, head_sha=head, ledger_required=False,
        ledger_head="b" * 40, qodo_commit=head,
    ) == []
    # ... but Qodo coverage of the current head still is.
    problems = gate.evaluate(
        [CR_CLEAN, GREPTILE_OK], BODY_CLEAN, head_sha=head, ledger_required=False,
        qodo_commit="b" * 40,
    )
    assert any("Qodo review is on" in p for p in problems)

def test_contradictory_duplicate_box_is_reported():
    body = BODY_CLEAN.replace(
        "- [x] Qodo [bot] findings triaged (fixed or answered with evidence) on this head",
        "- [x] Qodo [bot] findings triaged (fixed or answered with evidence) on this head\n"
        "- [ ] Qodo [bot] findings triaged (duplicate)",
    )
    problems = gate.evaluate([CR_CLEAN], body)
    assert any("bot-review box unchecked" in p for p in problems)


def test_required_box_needle_must_match_its_own_checked_box():
    body = BODY_CLEAN.replace(
        "- [x] Qodo [bot] findings triaged (fixed or answered with evidence) on this head",
        "- [x] qodo",
    )
    problems = gate.evaluate([CR_CLEAN], body)
    assert any("attestation missing: Qodo findings triaged" in p for p in problems)


def test_latest_qodo_commit_helper():
    comments = [
        {"id": 1, "user": {"login": "qodo-code-review[bot]"}, "created_at": "2026-01-01",
         "body": "<h3>Code Review by Qodo</h3> https://github.com/o/r/commit/" + "a" * 40},
        {"id": 2, "user": {"login": "qodo-code-review[bot]"}, "created_at": "2026-01-02",
         "body": "<h3>Code Review by Qodo</h3> old https://github.com/o/r/commit/" + "a" * 40
                 + " new https://github.com/o/r/commit/" + "b" * 40},
        {"id": 3, "user": {"login": "someone"}, "created_at": "2026-01-03",
         "body": "https://github.com/o/r/commit/" + "c" * 40},
        {"id": 4, "user": {"login": "qodo-user"}, "created_at": "2026-01-04",
         "body": "https://github.com/o/r/commit/" + "d" * 40},
    ]
    assert gate._latest_qodo_commit(comments) == "b" * 40


def test_reviewed_head_prefers_review_updated_line():
    a, b = "a" * 40, "b" * 40
    body = (
        "<h3>Code Review by Qodo</h3>\n"
        f'Review updated until commit <a href="https://github.com/o/r/commit/{a}">{a[:7]}</a>\n'
        f"Resolving commit: https://github.com/o/r/commit/{b}\n"
    )
    assert gate._reviewed_head_of(body) == a


def test_qodo_coverage_requires_review_marker():
    head = "a" * 40
    ack = {
        "id": 1, "user": {"login": "qodo-code-review[bot]"}, "created_at": "2026-01-01",
        "body": "Working on https://github.com/o/r/commit/" + head + " (billing notice)",
    }
    assert gate._latest_qodo_commit([ack]) is None


def test_qodo_commit_link_is_repo_scoped():
    head = "a" * 40
    other = {
        "id": 1, "user": {"login": "qodo-code-review[bot]"}, "created_at": "2026-01-01",
        "body": "<h3>Code Review by Qodo</h3> https://github.com/other/repo/commit/" + head,
    }
    assert gate._latest_qodo_commit([other], "iap/pstack") is None
    own = other | {
        "body": "<h3>Code Review by Qodo</h3> https://github.com/iap/pstack/commit/" + head,
    }
    assert gate._latest_qodo_commit([own], "iap/pstack") == head
    former = other | {
        "body": "<h3>Code Review by Qodo</h3> https://github.com/iap/pstack-hermes/commit/" + head,
    }
    assert gate._latest_qodo_commit([former], "iap/pstack") == head

def test_late_completion_does_not_supersede_newer_started_run():
    old = CR_CLEAN | {
        "started_at": "2026-01-01T00:00:00Z",
        "completed_at": "2026-01-01T03:00:00Z",
        "id": 1,
    }
    new = CR_CLEAN | {
        "conclusion": "failure",
        "started_at": "2026-01-01T01:00:00Z",
        "completed_at": "2026-01-01T01:30:00Z",
        "id": 2,
    }
    problems = gate.evaluate([old, new], BODY_CLEAN)
    assert any("check failed: CodeRabbit" in p for p in problems)


def _threads_page(nodes, *, has_next=False, cursor=None):
    return {
        "data": {
            "repository": {
                "pullRequest": {
                    "reviewThreads": {
                        "nodes": nodes,
                        "pageInfo": {"hasNextPage": has_next, "endCursor": cursor},
                    }
                }
            }
        }
    }


def test_threads_page_counts_and_validates():
    import pytest

    count, nxt = gate._threads_page(
        _threads_page([{"isResolved": True}, {"isResolved": False}]), set()
    )
    assert (count, nxt) == (1, None)
    seen: set[str] = set()
    count, nxt = gate._threads_page(
        _threads_page([], has_next=True, cursor="c1"), seen
    )
    assert (count, nxt) == (0, "c1")
    with pytest.raises(RuntimeError):
        gate._threads_page(_threads_page([], has_next=True, cursor="c1"), seen)
    with pytest.raises(RuntimeError):
        gate._threads_page(_threads_page([], has_next=True, cursor=None), set())
    with pytest.raises(RuntimeError):
        gate._threads_page(_threads_page([{"isResolved": "yes"}]), set())
    with pytest.raises(RuntimeError):
        gate._threads_page({"data": {}}, set())


def _ledger_comment(body, login="github-actions[bot]"):
    return {"user": {"login": login}, "body": body}


def test_ledger_head_reads_only_the_generated_block_of_first_marked_comment():
    head = "a" * 40
    good = (
        "<!-- round-ledger -->\n<!-- round-ledger:auto:start -->\n"
        f"- head: `{head}`\n<!-- round-ledger:auto:end -->\n"
        "<!-- round-ledger:manual -->\n- triage\n"
    )
    assert gate._ledger_head([_ledger_comment(good)]) == head
    stray_manual = (
        "<!-- round-ledger -->\n<!-- round-ledger:auto:start -->\n"
        "- CI checks: x\n<!-- round-ledger:auto:end -->\n"
        f"<!-- round-ledger:manual -->\n- head: `{head}`\n"
    )
    assert gate._ledger_head([_ledger_comment(stray_manual)]) is None
    later_duplicate = _ledger_comment(good)
    assert gate._ledger_head([_ledger_comment(stray_manual), later_duplicate]) == head
    assert gate._ledger_head([_ledger_comment(good, login="someone-else")]) is None
    assert gate._ledger_head([]) is None


def test_ledger_applies_only_to_same_repo_prs():
    assert gate._ledger_applies("iap/pstack", "iap/pstack")
    assert gate._ledger_applies("IAP/Pstack", "iap/pstack")
    assert gate._ledger_applies("iap/pstack-hermes", "iap/pstack")
    assert not gate._ledger_applies("fork/pstack", "iap/pstack")
    assert not gate._ledger_applies(None, "iap/pstack")


def test_offline_mode_fails_closed_unless_allowed(tmp_path, capsys):
    runs = tmp_path / "runs.json"
    body = tmp_path / "body.md"
    runs.write_text(gate.json.dumps([CR_CLEAN]), encoding="utf-8")
    body.write_text(BODY_CLEAN, encoding="utf-8")
    assert gate.main(["1", "--json", str(runs), "--body-file", str(body)]) == 1
    assert "offline mode" in capsys.readouterr().err
    assert gate.main(
        ["1", "--json", str(runs), "--body-file", str(body), "--allow-incomplete"]
    ) == 0
    assert gate.main(["1", "--json", str(runs)]) == 2


def test_offline_json_must_be_a_check_run_list(tmp_path, capsys):
    runs = tmp_path / "runs.json"
    body = tmp_path / "body.md"
    runs.write_text(gate.json.dumps({"check_runs": []}), encoding="utf-8")
    body.write_text(BODY_CLEAN, encoding="utf-8")
    assert gate.main(["1", "--json", str(runs), "--body-file", str(body)]) == 2
    assert "JSON array" in capsys.readouterr().err


def test_fetch_timeout_is_gate_could_not_run_not_blocked(monkeypatch, capsys):
    def boom(pr, repo, cr_reviewed_sha=""):
        raise subprocess.TimeoutExpired(cmd=["gh"], timeout=120)

    monkeypatch.setattr(gate, "fetch", boom)
    assert gate.main(["1"]) == 2
    assert "cannot read PR #1" in capsys.readouterr().err


def test_queued_newer_run_without_start_time_supersedes_older_success():
    old = CR_CLEAN | {"started_at": "2026-01-01T00:00:00Z", "id": 1}
    queued = CR_CLEAN | {
        "conclusion": "",
        "status": "queued",
        "started_at": None,
        "id": 2,
    }
    problems = gate.evaluate([old, queued], BODY_CLEAN)
    assert any("not finished: CodeRabbit" in p for p in problems)


def test_synthetic_combined_failure_survives_same_named_real_context():
    real = {
        "context": "combined status",
        "state": "success",
        "id": 5,
        "created_at": "2026-01-01T00:00:00Z",
    }
    synthetic = {"context": "combined status", "state": "failure", "_synthetic": True}
    problems = gate.evaluate([CR_CLEAN, real, synthetic], BODY_CLEAN)
    assert any("check failed: combined status (FAILURE)" in p for p in problems)


def _comment(login, body, created="2026-01-01T00:00:00Z"):
    return {"user": {"login": login}, "body": body, "created_at": created}


def test_reviewed_head_uses_footer_not_first_link():
    a, b = "a" * 40, "b" * 40
    comments = [
        _comment(
            "qodo-code-review[bot]",
            "<h3>Code Review by Qodo</h3> mentions github.com/x/y/commit/" + a
            + " then footer github.com/x/y/commit/" + b,
            "2026-01-01T01:00:00Z",
        )
    ]
    # Only the footer names the reviewed head; the earlier mention does not.
    assert gate._reviewed_head_of(comments[0]["body"]) == b
    assert gate._latest_qodo_commit(comments) == b


def test_absent_qodo_coverage_blocks_without_waiver():
    head = "a" * 40
    problems = gate.evaluate(
        [CR_CLEAN, GREPTILE_OK], BODY_CLEAN, head_sha=head, ledger_head=head,
    )
    assert any("Qodo review is on none" in p for p in problems)
    # A head-specific waiver (ledger timeout or fork override) passes.
    assert gate.evaluate(
        [CR_CLEAN, GREPTILE_OK], BODY_CLEAN, head_sha=head, ledger_head=head,
        qodo_no_review=True,
    ) == []


def test_legacy_template_body_no_longer_attests():
    # Legacy needles were dropped once no open PR used the old template:
    # an old-format body must now fail the attestation leg explicitly.
    legacy = BODY_CLEAN.replace(
        "- [x] CodeRabbit feedback triaged when a review ran (owner-optional)",
        "- [x] CodeRabbit requested (`@coderabbitai full review` / `review`) and clean on this head\n"
        "- [x] No `skipping` / `pending` CodeRabbit check",
    )
    problems = gate.evaluate([CR_CLEAN], legacy)
    assert any("CodeRabbit feedback triaged" in p for p in problems)


def test_fence_recognition_matches_github_ascii_rules():
    # GitHub/CommonMark fences allow ASCII space/tab indentation only:
    # an NBSP-indented fence is plain text on both GitHub and the gate,
    # so example boxes inside it are visible in both - consistent, and
    # never a hidden false-pass. ASCII-indented fences hide as before.
    body = (
        "## Bot review (gate)\n"
        "```\n"
        "- [x] Qodo [bot] findings triaged (fixed or answered with evidence) on this head\n"
        "```\n"
        "- [x] real box\n"
    )
    visible = gate._outside_fenced_blocks(body)
    assert "Qodo [bot] findings triaged" not in visible
    assert "real box" in visible


def _eval_ledger(tmp_path, pages, *, pr=1):
    payload = tmp_path / "check-runs.json"
    payload.write_text(json.dumps(pages), encoding="utf-8")
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "pr_merge_gate.py"),
            str(pr),
            "--check-runs-line",
            str(payload),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _cr_run(
    name="CodeRabbit",
    conclusion="success",
    *,
    run_id=1,
    app="coderabbitai",
    status="completed",
    pull_requests=None,
    started_at="2026-01-01T00:00:00Z",
    details_url=None,
    output=None,
):
    entry = {
        "id": run_id,
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "app": {"slug": app} if app else None,
        "started_at": started_at,
    }
    if pull_requests is not None:
        entry["pull_requests"] = pull_requests
    if details_url is not None:
        entry["details_url"] = details_url
    if output is not None:
        entry["output"] = output
    return entry


def _page(*runs):
    return [{"total_count": len(runs), "check_runs": list(runs)}]


def test_ledger_evaluator_absent_without_coderabbit_run(tmp_path):
    assert _eval_ledger(tmp_path, _page()) == "not present"
    assert _eval_ledger(tmp_path, _page(BUILD_OK)) == "not present"


def test_ledger_evaluator_passes_real_coderabbit_success(tmp_path):
    run = _cr_run(pull_requests=[{"number": 1}])
    assert _eval_ledger(tmp_path, _page(run)) == "pass"


def test_ledger_evaluator_rejects_forged_coderabbit_name(tmp_path):
    forged = _cr_run("CodeRabbit", "success", app="evil-workflow")
    assert _eval_ledger(tmp_path, _page(forged)).startswith("fail (")


def test_ledger_evaluator_checks_app_not_only_check_name(tmp_path):
    # The coderabbitai app owns its verdict even when the check name differs
    # from the historical exact "CodeRabbit" match.
    run = _cr_run(
        "CodeRabbit merge gate", "success", pull_requests=[{"number": 1}]
    )
    assert _eval_ledger(tmp_path, _page(run)) == "pass"


def test_ledger_evaluator_noop_success_is_not_a_clean_verdict(tmp_path):
    noop = _cr_run(
        "CodeRabbit",
        "success",
        output={"title": "Review skipped", "summary": "Review was skipped"},
    )
    assert _eval_ledger(tmp_path, _page(noop)).startswith("no clean verdict (")


def test_ledger_evaluator_neutral_is_not_a_clean_verdict(tmp_path):
    neutral = _cr_run("CodeRabbit", "neutral")
    assert _eval_ledger(tmp_path, _page(neutral)).startswith("no clean verdict (")


def test_ledger_evaluator_pending_is_pending(tmp_path):
    queued = _cr_run("CodeRabbit", "", status="in_progress")
    assert _eval_ledger(tmp_path, _page(queued)).startswith("pending (")


def test_ledger_evaluator_keeps_failure_when_another_name_succeeds(tmp_path):
    failed = _cr_run("CodeRabbit", "failure", run_id=1)
    other = _cr_run("CodeRabbit pre-merge checks", "success", run_id=2)
    assert _eval_ledger(tmp_path, _page(failed, other)).startswith("fail (")


def test_ledger_evaluator_later_same_name_success_clears_failure(tmp_path):
    failed = _cr_run(
        "CodeRabbit", "failure", run_id=1, pull_requests=[{"number": 1}]
    )
    newer = _cr_run(
        "CodeRabbit", "success", run_id=2, pull_requests=[{"number": 1}]
    )
    assert _eval_ledger(tmp_path, _page(failed, newer)) == "pass"


def test_ledger_evaluator_ambiguous_association_is_not_clean(tmp_path):
    ambiguous = _cr_run("CodeRabbit", "success")
    assert _eval_ledger(tmp_path, _page(ambiguous)).startswith("no clean verdict (")


def test_ledger_evaluator_drops_other_pr_association(tmp_path):
    other_pr = _cr_run("CodeRabbit", "success", pull_requests=[{"number": 2}])
    assert _eval_ledger(tmp_path, _page(other_pr)) == "not present"


def test_ledger_evaluator_accepts_matching_details_url(tmp_path):
    matched = _cr_run(
        "CodeRabbit",
        "success",
        details_url="https://github.com/iap/pstack/pull/7/checks",
    )
    assert _eval_ledger(tmp_path, _page(matched), pr=7) == "pass"


def test_ledger_evaluator_rejects_malformed_pages(tmp_path):
    for payload in (
        {"runs": []},
        [{"check_runs": "not-a-list"}],
        [{"check_runs": ["not-a-run"]}],
    ):
        path = tmp_path / "bad.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "pr_merge_gate.py"), "1",
             "--check-runs-line", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 2, payload


def test_greptile_coverage_blocks_without_waiver():
    head = "a" * 40
    problems = gate.evaluate(
        [CR_CLEAN], BODY_CLEAN, head_sha=head, ledger_head=head, qodo_commit=head,
    )
    assert any("Greptile Review" in p for p in problems)
    assert gate.evaluate(
        [CR_CLEAN, GREPTILE_OK], BODY_CLEAN, head_sha=head, ledger_head=head,
        qodo_commit=head,
    ) == []


def test_greptile_waiver_is_provider_specific():
    head = "a" * 40
    comments = [_ledger_comment(_ledger_body(head, f"- Greptile: no review on {head}\n"))]
    assert gate._ledger_no_review("Greptile", head, comments)
    assert not gate._ledger_no_review("Qodo", head, comments)
    assert gate.evaluate(
        [CR_CLEAN], BODY_CLEAN, head_sha=head, ledger_head=head,
        qodo_commit=head, greptile_no_review=True,
    ) == []


def test_greptile_check_must_come_from_its_app():
    forged = run("Greptile Review", "success", app="github-actions")
    problems = gate.evaluate([CR_CLEAN, forged], BODY_CLEAN)
    assert any("not 'greptile-apps'" in p for p in problems)


def test_more_than_one_coderabbit_trigger_blocks():
    head = "a" * 40
    problems = gate.evaluate(
        [CR_CLEAN, GREPTILE_OK], BODY_CLEAN, head_sha=head, ledger_head=head,
        qodo_commit=head, cr_triggers=2,
    )
    assert any("CodeRabbit requested 2 times" in p for p in problems)
    assert gate.evaluate(
        [CR_CLEAN, GREPTILE_OK], BODY_CLEAN, head_sha=head, ledger_head=head,
        qodo_commit=head, cr_triggers=1,
    ) == []


def test_bot_authored_pr_exempts_greptile_coverage():
    # Greptile does not review bot-authored PRs (no run on dependabot PRs);
    # Qodo still covers them.
    head = "a" * 40
    assert gate.evaluate(
        [CR_CLEAN], BODY_CLEAN, head_sha=head, ledger_head=head,
        qodo_commit=head, bot_authored=True,
    ) == []


def test_trigger_count_reads_whole_comment_requests_only():
    def comment(login, body, created, cid):
        return {"id": cid, "user": {"login": login}, "body": body, "created_at": created}

    quoted = comment("iap", "The command is `@coderabbitai review` - see docs.", "2026-01-01", 1)
    fenced = comment("iap", "```\n@coderabbitai review\n```", "2026-01-02", 2)
    bot_copy = comment("coderabbitai[bot]", "@coderabbitai review", "2026-01-03", 3)
    real = comment("iap", "@coderabbitai review\n", "2026-01-04", 4)
    assert gate._trigger_state([quoted, fenced, bot_copy, real]) == (1, 1)


def test_trigger_count_counts_two_human_requests_and_discounts_rate_limit():
    def comment(login, body, created, cid):
        return {"id": cid, "user": {"login": login}, "body": body, "created_at": created}

    first = comment("iap", "@coderabbitai review", "2026-01-01", 1)
    second = comment("other-maintainer", "@coderabbitai review", "2026-01-02", 2)
    assert gate._trigger_state([first, second]) == (2, 2)

    limit = comment(
        "coderabbitai[bot]",
        "## Review limit reached\nNext included review available in 60 minutes",
        "2026-01-01T12:00",
        3,
    )
    retry = comment("iap", "@coderabbitai review", "2026-01-02", 4)
    assert gate._trigger_state([first, limit, retry]) == (2, 1)

    lookalike = comment("coderabbit-helper", "rate limit reached", "2026-01-01T12:00", 5)
    assert gate._trigger_state([first, lookalike, retry]) == (2, 2)


def test_rate_limit_reply_with_summary_marker_still_discounts_the_request():
    # CodeRabbit posts its quota reply in summary shape, carrying both the
    # summary and the rate-limited markers. It did reject the request, so the
    # documented retry must not count as a second spent trigger.
    def comment(login, body, created, cid):
        return {"id": cid, "user": {"login": login}, "body": body, "created_at": created}

    first = comment("iap", "@coderabbitai review", "2026-01-01", 1)
    notice = comment(
        "coderabbitai[bot]",
        "<!-- This is an auto-generated comment: summarize by coderabbit.ai -->\n"
        "<!-- This is an auto-generated comment: rate limited by coderabbit.ai -->\n"
        "> [!WARNING]\n> ## Review limit reached\n"
        "> Next included review available in 18 minutes.",
        "2026-01-01T12:00",
        2,
    )
    retry = comment("iap", "@coderabbitai review", "2026-01-02", 3)
    assert gate._trigger_state([first, notice, retry]) == (2, 1)


def test_summary_quoting_the_rate_limit_marker_does_not_discount():
    # A summary that quotes the marker while discussing it (here in a fence)
    # is not a quota reply: the request stays spent.
    def comment(login, body, created, cid):
        return {"id": cid, "user": {"login": login}, "body": body, "created_at": created}

    first = comment("iap", "@coderabbitai review", "2026-01-01", 1)
    summary = comment(
        "coderabbitai[bot]",
        "<!-- This is an auto-generated comment: summarize by coderabbit.ai -->\n"
        "```\n<!-- This is an auto-generated comment: rate limited by coderabbit.ai -->\n```\n"
        "The gate treats that marker as a quota reply.",
        "2026-01-01T12:00",
        2,
    )
    retry = comment("iap", "@coderabbitai review", "2026-01-02", 3)
    assert gate._trigger_state([first, summary, retry]) == (2, 2)


def test_three_coderabbit_attempts_block_even_when_rate_limited():
    head = "a" * 40
    problems = gate.evaluate(
        [CR_CLEAN, GREPTILE_OK], BODY_CLEAN, head_sha=head, ledger_head=head,
        qodo_commit=head, cr_triggers=1, cr_attempts=3,
    )
    assert any("one trigger plus at most one retry" in p for p in problems)


def test_trigger_state_counts_every_attempt_beyond_the_retry():
    def comment(login, body, created, cid):
        return {"id": cid, "user": {"login": login}, "body": body, "created_at": created}

    first = comment("iap", "@coderabbitai review", "2026-01-01", 1)
    limit = comment(
        "coderabbitai[bot]",
        "## Review limit reached\nNext included review available in 60 minutes",
        "2026-01-02",
        2,
    )
    retry = comment("iap", "@coderabbitai review", "2026-01-03", 3)
    limit_again = comment(
        "coderabbitai[bot]",
        "## Review limit reached\nNext included review available in 60 minutes",
        "2026-01-04",
        4,
    )
    third = comment("iap", "@coderabbitai review", "2026-01-05", 5)
    # Two rate-limited attempts still count as attempts: a third command is
    # never allowed, even though only one review was spent.
    assert gate._trigger_state([first, limit, retry, limit_again, third]) == (3, 1)


def test_trigger_state_does_not_discount_across_a_human_probe():
    def comment(login, body, created, cid):
        return {"id": cid, "user": {"login": login}, "body": body, "created_at": created}

    first = comment("iap", "@coderabbitai review", "2026-01-01", 1)
    probe = comment("iap", "@coderabbitai rate limit", "2026-01-02", 2)
    quota = comment(
        "coderabbitai[bot]", "Review limit reached: 0 remaining", "2026-01-03", 3
    )
    second = comment("iap", "@coderabbitai review", "2026-01-04", 4)
    # The quota reply follows the probe, not the first request: it proves
    # nothing about that request, so both requests stay spent.
    assert gate._trigger_state([first, probe, quota, second]) == (2, 2)

    ack = comment("coderabbitai[bot]", "Review in progress", "2026-01-05", 5)
    retry = comment("iap", "@coderabbitai review", "2026-01-06", 6)
    # Bot chatter does not break attribution: the notice still precedes the
    # next human command.
    assert gate._trigger_state([first, ack, quota, retry]) == (2, 1)


def test_trigger_state_ignores_rate_limit_prose_in_a_review_summary():
    def comment(login, body, created, cid):
        return {"id": cid, "user": {"login": login}, "body": body, "created_at": created}

    trigger = comment("iap", "@coderabbitai review", "2026-01-01", 1)
    notice = "Review limit reached; next included review available in 60 minutes."
    summary = comment(
        "coderabbitai[bot]",
        "<!-- This is an auto-generated comment: summarize by coderabbit.ai -->\n" + notice,
        "2026-01-02",
        2,
    )
    # A review summary that talks about rate limits is not a quota rejection.
    assert gate._trigger_state([trigger, summary]) == (1, 1)
    # The same reply without the summary marker does count as a notice, so the
    # assertion above binds to the marker guard.
    reply = comment("coderabbitai[bot]", notice, "2026-01-02", 3)
    assert gate._trigger_state([trigger, reply]) == (1, 0)

    retry = comment("iap", "@coderabbitai review", "2026-01-03", 4)
    assert gate._trigger_state([trigger, summary, retry]) == (2, 2)


def test_trigger_state_discounts_a_skipped_walkthrough_reply():
    def comment(login, body, created, cid):
        return {"id": cid, "user": {"login": login}, "body": body, "created_at": created}

    first = comment("iap", "@coderabbitai review", "2026-01-01", 1)
    skipped = comment(
        "coderabbitai[bot]",
        "<!-- This is an auto-generated comment: summarize by coderabbit.ai -->\n"
        "<!-- This is an auto-generated comment: skip review by coderabbit.ai -->\n"
        "> ## Review skipped\n>\n"
        "> We couldn't safely recover the incremental review.\n\n"
        "## Walkthrough\nSome text.\n",
        "2026-01-01T12:00",
        2,
    )
    # The walkthrough shape carries both markers; the exact skip marker wins,
    # so the skipped attempt consumed no review.
    assert gate._trigger_state([first, skipped]) == (1, 0)
    retry = comment("iap", "@coderabbitai review", "2026-01-02", 3)
    assert gate._trigger_state([first, skipped, retry]) == (2, 1)

    lookalike = comment(
        "coderabbit-helper",
        "<!-- This is an auto-generated comment: skip review by coderabbit.ai -->\n"
        "Incremental review skipped.",
        "2026-01-01T12:00",
        4,
    )
    assert gate._trigger_state([first, lookalike, retry]) == (2, 2)


def test_trigger_state_discounts_a_short_skip_reply():
    def comment(login, body, created, cid):
        return {"id": cid, "user": {"login": login}, "body": body, "created_at": created}

    first = comment("iap", "@coderabbitai review", "2026-01-01", 1)
    skipped = comment(
        "coderabbitai[bot]",
        "<!-- coderabbit-ai-generated:v1 -->\n\n"
        "<!-- This is an auto-generated reply by CodeRabbit -->\n"
        "Incremental review skipped.",
        "2026-01-01T12:00",
        2,
    )
    assert gate._trigger_state([first, skipped]) == (1, 0)
    retry = comment("iap", "@coderabbitai review", "2026-01-02", 3)
    assert gate._trigger_state([first, skipped, retry]) == (2, 1)


def test_trigger_state_ignores_skip_prose_in_a_review_summary():
    def comment(login, body, created, cid):
        return {"id": cid, "user": {"login": login}, "body": body, "created_at": created}

    first = comment("iap", "@coderabbitai review", "2026-01-01", 1)
    prose = comment(
        "coderabbitai[bot]",
        "<!-- This is an auto-generated comment: summarize by coderabbit.ai -->\n"
        "Review skipped in the last run; findings below.",
        "2026-01-01T12:00",
        2,
    )
    assert gate._trigger_state([first, prose]) == (1, 1)

    fenced = comment(
        "coderabbitai[bot]",
        "<!-- This is an auto-generated comment: summarize by coderabbit.ai -->\n"
        "```\n<!-- This is an auto-generated comment: skip review by coderabbit.ai -->\n```\n"
        "Walkthrough follows.",
        "2026-01-01T12:00",
        3,
    )
    assert gate._trigger_state([first, fenced]) == (1, 1)

    retry = comment("iap", "@coderabbitai review", "2026-01-02", 4)
    assert gate._trigger_state([first, prose, retry]) == (2, 2)
    assert gate._trigger_state([first, fenced, retry]) == (2, 2)


def test_trigger_state_counts_two_skipped_attempts_as_unspent_but_counts_attempts():
    def comment(login, body, created, cid):
        return {"id": cid, "user": {"login": login}, "body": body, "created_at": created}

    skip = "<!-- This is an auto-generated reply by CodeRabbit -->\nIncremental review skipped."
    first = comment("iap", "@coderabbitai review", "2026-01-01", 1)
    skip1 = comment("coderabbitai[bot]", skip, "2026-01-01T12:00", 2)
    retry = comment("iap", "@coderabbitai review", "2026-01-02", 3)
    skip2 = comment("coderabbitai[bot]", skip, "2026-01-02T12:00", 4)
    third = comment("iap", "@coderabbitai review", "2026-01-03", 5)
    # Two skipped attempts consumed nothing, but both count as attempts: a
    # third command is never allowed even though no review was spent.
    assert gate._trigger_state([first, skip1, retry, skip2]) == (2, 0)
    assert gate._trigger_state([first, skip1, retry, skip2, third]) == (3, 1)


def test_trigger_state_does_not_discount_a_skip_notice_across_a_human_probe():
    def comment(login, body, created, cid):
        return {"id": cid, "user": {"login": login}, "body": body, "created_at": created}

    first = comment("iap", "@coderabbitai review", "2026-01-01", 1)
    probe = comment("iap", "@coderabbitai rate limit", "2026-01-02", 2)
    skip = comment(
        "coderabbitai[bot]",
        "<!-- This is an auto-generated reply by CodeRabbit -->\nIncremental review skipped.",
        "2026-01-03",
        3,
    )
    second = comment("iap", "@coderabbitai review", "2026-01-04", 4)
    # The skip notice follows the probe, not the first request, so it proves
    # nothing about that request and both requests stay spent.
    assert gate._trigger_state([first, probe, skip, second]) == (2, 2)


def _edited_cr_comment(body, earliest=None, *, unreadable=False):
    comment = {
        "id": 8260952801,
        "user": {"login": "coderabbitai[bot]"},
        "body": body,
        "created_at": "2026-01-01T00:05:00Z",
        "updated_at": "2026-01-01T02:00:00Z",
        "node_id": "IC_kwDOUNLugM8AAAAB7GQi4Q",
    }
    if earliest is not None:
        comment["_earliest_body"] = earliest
    if unreadable:
        comment["_edit_history_unreadable"] = True
    return comment


_RATE_LIMIT_NOTICE_BODY = (
    "<!-- This is an auto-generated comment: rate limited by coderabbit.ai -->\n"
    "## Review limit reached\n"
    "Next included review available in 18 minutes."
)
_SKIP_NOTICE_BODY = (
    "<!-- This is an auto-generated comment: skip review by coderabbit.ai -->\n"
    "Incremental review skipped."
)
_SUCCESS_SUMMARY_BODY = (
    "<!-- This is an auto-generated comment: summarize by coderabbit.ai -->\n"
    "## Walkthrough\nReviewed the changed files; no findings."
)


def _trigger(login, body, created, cid):
    return {"id": cid, "user": {"login": login}, "body": body, "created_at": created}


def test_trigger_state_discounts_an_edited_away_rate_limit_notice():
    # #612 / #610 timeline: the quota reply was overwritten by the successful
    # summary on the same comment, so only its earliest body still proves the
    # first attempt consumed no review.
    comments = [
        _trigger("iap", "@coderabbitai review", "2026-01-01T00:00:00Z", 8260949664),
        _edited_cr_comment(_SUCCESS_SUMMARY_BODY, earliest=_RATE_LIMIT_NOTICE_BODY),
        _trigger("iap", "@coderabbitai review", "2026-01-01T00:10:00Z", 8261434527),
    ]
    attempts, spent = gate._trigger_state(comments)
    assert (attempts, spent) == (2, 1)
    head = "a" * 40
    assert gate.evaluate(
        [CR_CLEAN, GREPTILE_OK], BODY_CLEAN, head_sha=head, ledger_head=head,
        qodo_commit=head, cr_triggers=spent, cr_attempts=attempts,
    ) == []


def test_trigger_state_discounts_an_edited_away_skip_notice():
    comments = [
        _trigger("iap", "@coderabbitai review", "2026-01-01", 1),
        _edited_cr_comment(_SUCCESS_SUMMARY_BODY, earliest=_SKIP_NOTICE_BODY),
        _trigger("iap", "@coderabbitai review", "2026-01-02", 4),
    ]
    assert gate._trigger_state(comments) == (2, 1)


def test_trigger_state_does_not_discount_an_edited_notice_across_a_human_probe():
    # The probe still breaks attribution: the edited-away notice follows the
    # probe, not the first request, so neither request is discounted.
    edited = _edited_cr_comment(_SUCCESS_SUMMARY_BODY, earliest=_RATE_LIMIT_NOTICE_BODY)
    edited["created_at"] = "2026-01-03T00:00:00Z"
    edited["updated_at"] = "2026-01-05T00:00:00Z"
    comments = [
        _trigger("iap", "@coderabbitai review", "2026-01-01", 1),
        _trigger("iap", "@coderabbitai rate limit", "2026-01-02", 2),
        edited,
        _trigger("iap", "@coderabbitai review", "2026-01-06", 4),
    ]
    assert gate._trigger_state(comments) == (2, 2)


def test_trigger_state_fails_closed_when_edit_history_is_unreadable():
    # An edited CodeRabbit reply whose history could not be read must not be
    # guessed into a discount, nor silently counted spent: the matcher
    # raises so main reports could-not-run (exit 2).
    import pytest

    comments = [
        _trigger("iap", "@coderabbitai review", "2026-01-01", 1),
        _edited_cr_comment(_SUCCESS_SUMMARY_BODY, unreadable=True),
        _trigger("iap", "@coderabbitai review", "2026-01-04", 4),
    ]
    with pytest.raises(RuntimeError, match="edit history is unreadable"):
        gate._trigger_state(comments)


def _edits_payload(database_id, created_at, includes_created, nodes, *, has_next=False, cursor=None):
    return {
        "data": {
            "node": {
                "fullDatabaseId": str(database_id),
                "createdAt": created_at,
                "includesCreatedEdit": includes_created,
                "userContentEdits": {
                    "nodes": nodes,
                    "pageInfo": {"hasNextPage": has_next, "endCursor": cursor},
                },
            }
        }
    }


def _edit_node(edited_at, diff):
    return {"editedAt": edited_at, "diff": diff, "deletedAt": None}


def test_trigger_state_unreadable_edit_does_not_hide_a_later_valid_notice():
    # An unreadable edited reply must not mask a verified refusal later in
    # the same attribution window: the valid notice still discounts.
    valid = _trigger(
        "coderabbitai[bot]", _RATE_LIMIT_NOTICE_BODY, "2026-01-03T00:00:00Z", 3
    )
    comments = [
        _trigger("iap", "@coderabbitai review", "2026-01-01", 1),
        _edited_cr_comment(_SUCCESS_SUMMARY_BODY, unreadable=True),
        valid,
    ]
    assert gate._trigger_state(comments) == (1, 0)


def test_trigger_state_unreadable_edit_still_fails_closed_at_window_end():
    # No verified notice before the human break: the deferred unreadable
    # history still fails closed instead of counting the attempt spent.
    import pytest

    edited = _edited_cr_comment(_SUCCESS_SUMMARY_BODY, unreadable=True)
    edited["created_at"] = "2026-01-02T00:00:00Z"
    comments = [
        _trigger("iap", "@coderabbitai review", "2026-01-01", 1),
        edited,
        _trigger("iap", "@coderabbitai rate limit", "2026-01-03", 3),
    ]
    with pytest.raises(RuntimeError, match="edit history is unreadable"):
        gate._trigger_state(comments)


def test_annotate_cr_edit_history_reads_the_earliest_body():
    # Connection order is newest-first; the creation node's diff (editedAt ==
    # the comment's createdAt) is the original body, here the quota reply.
    payload = _edits_payload(
        8260952801,
        "2026-01-01T00:05:00Z",
        True,
        [
            _edit_node("2026-01-01T02:00:00Z", _SUCCESS_SUMMARY_BODY),
            _edit_node("2026-01-01T00:05:00Z", _RATE_LIMIT_NOTICE_BODY),
        ],
    )
    calls = []

    def fake_gh_json(args):
        calls.append(args)
        return payload

    annotated = gate._annotate_cr_edit_history(
        [_edited_cr_comment(_SUCCESS_SUMMARY_BODY)], fake_gh_json
    )
    assert len(calls) == 1
    assert annotated[0]["_earliest_body"] == _RATE_LIMIT_NOTICE_BODY
    assert "_edit_history_unreadable" not in annotated[0]
    comments = [
        _trigger("iap", "@coderabbitai review", "2026-01-01T00:00:00Z", 1),
        annotated[0],
        _trigger("iap", "@coderabbitai review", "2026-01-01T03:00:00Z", 2),
    ]
    assert gate._trigger_state(comments) == (2, 1)


def test_annotate_cr_edit_history_paginates_to_the_earliest_edit():
    page1 = _edits_payload(
        8260952801, "2026-01-01T00:05:00Z", True,
        [_edit_node("2026-01-01T02:00:00Z", _SUCCESS_SUMMARY_BODY)],
        has_next=True, cursor="c1",
    )
    page2 = _edits_payload(
        8260952801, "2026-01-01T00:05:00Z", True,
        [_edit_node("2026-01-01T00:05:00Z", _RATE_LIMIT_NOTICE_BODY)],
    )

    def fake_gh_json(args):
        return page2 if "cursor=c1" in args else page1

    annotated = gate._annotate_cr_edit_history(
        [_edited_cr_comment(_SUCCESS_SUMMARY_BODY)], fake_gh_json
    )
    assert annotated[0]["_earliest_body"] == _RATE_LIMIT_NOTICE_BODY


def test_annotate_cr_edit_history_marks_unreadable_without_creation_edit():
    # includesCreatedEdit false: the oldest snapshot is only the body after
    # the first edit, so the original refusal cannot be proven.
    payload = _edits_payload(
        8260952801, "2026-01-01T00:05:00Z", False,
        [_edit_node("2026-01-01T01:00:00Z", _RATE_LIMIT_NOTICE_BODY)],
    )
    annotated = gate._annotate_cr_edit_history(
        [_edited_cr_comment(_SUCCESS_SUMMARY_BODY)], lambda args: payload
    )
    assert annotated[0]["_edit_history_unreadable"] is True
    assert "_earliest_body" not in annotated[0]


def test_annotate_cr_edit_history_marks_unreadable_on_fetch_failure():
    def failing_gh_json(args):
        raise RuntimeError("gh graphQL boom")

    annotated = gate._annotate_cr_edit_history(
        [_edited_cr_comment(_SUCCESS_SUMMARY_BODY)], failing_gh_json
    )
    assert annotated[0]["_edit_history_unreadable"] is True


def test_annotate_cr_edit_history_marks_unreadable_on_timeout():
    # A slow lookup raises TimeoutExpired (a SubprocessError), not
    # RuntimeError; it must degrade to the unreadable marker, not abort the
    # whole gate for a reply that may be outside every trigger window.
    def timing_out_gh_json(args):
        raise subprocess.TimeoutExpired(cmd="gh", timeout=120)

    annotated = gate._annotate_cr_edit_history(
        [_edited_cr_comment(_SUCCESS_SUMMARY_BODY)], timing_out_gh_json
    )
    assert annotated[0]["_edit_history_unreadable"] is True


def test_annotate_cr_edit_history_skips_comments_needing_no_history():
    calls = []

    def counting_gh_json(args):
        calls.append(args)
        raise AssertionError("must not fetch edit history")

    current_notice = _edited_cr_comment(_RATE_LIMIT_NOTICE_BODY)
    unedited = _edited_cr_comment(_SUCCESS_SUMMARY_BODY)
    unedited["updated_at"] = unedited["created_at"]
    human_edited = _trigger("iap", "@coderabbitai review", "2026-01-01", 9)
    human_edited["updated_at"] = "2026-01-02"
    human_edited["node_id"] = "IC_x"
    annotated = gate._annotate_cr_edit_history(
        [current_notice, unedited, human_edited], counting_gh_json
    )
    assert calls == []
    assert all("_edit_history_unreadable" not in c for c in annotated)


def test_unclosed_html_comment_hides_the_rest_of_the_body():
    labels = (
        "Qodo [bot] findings triaged",
        "Greptile findings triaged",
        "CodeRabbit feedback triaged",
        "All Bot 1 + Bot 2 review threads resolved",
        "Round ledger comment updated",
    )
    unchecked = "\n".join(f"- [ ] {label}" for label in labels)
    checked = unchecked.replace("[ ]", "[x]")
    body = (
        f"## Bot review (gate)\n{unchecked}\n\n"
        f"<!-- old revision kept for reference\n## Bot review (gate)\n{checked}"
    )
    # GitHub renders everything after the unterminated comment as hidden, so
    # the checked copy must not satisfy the attestation.
    assert gate.bot_section(body) == ([], list(labels))


def test_unclosed_comment_inside_a_fence_stays_visible():
    head = "a" * 40
    fenced = "```\n<!-- example opener\n```\n"
    labels = (
        "Qodo [bot] findings triaged",
        "Greptile findings triaged",
        "CodeRabbit feedback triaged",
        "All Bot 1 + Bot 2 review threads resolved",
        "Round ledger comment updated",
    )
    checked = "\n".join(f"- [x] {label}" for label in labels)
    assert gate.bot_section(f"{fenced}## Bot review (gate)\n{checked}\n") == (
        list(labels),
        [],
    )

    ledger = _ledger_body(head, f"{fenced}- Qodo: no review on {head}\n")
    assert gate._ledger_no_review("Qodo", head, [_ledger_comment(ledger)])

    trigger = {
        "id": 1,
        "user": {"login": "iap"},
        "body": f"{fenced}@coderabbitai review",
        "created_at": "2026-01-01",
    }
    assert gate._trigger_state([trigger]) == (1, 1)


def test_list_nested_fence_and_inline_code_keep_visible_text():
    labels = (
        "Qodo [bot] findings triaged",
        "Greptile findings triaged",
        "CodeRabbit feedback triaged",
        "All Bot 1 + Bot 2 review threads resolved",
        "Round ledger comment updated",
    )
    checked = "\n".join(f"- [x] {label}" for label in labels)

    # A fence nested in a list item is real code even at four spaces.
    body = (
        "- example\n\n    ```\n    <!-- nested example\n    ```\n\n"
        "## Bot review (gate)\n" + checked
    )
    assert gate.bot_section(body) == (list(labels), [])

    # An opener inside an inline code span is literal, not a comment.
    inline = (
        "The parser truncates at an unclosed `<!--` in a body.\n"
        "## Bot review (gate)\n" + checked
    )
    assert gate.bot_section(inline) == (list(labels), [])


def test_invalid_fence_info_stray_backtick_and_stale_list_do_not_hide_boxes():
    labels = (
        "Qodo [bot] findings triaged",
        "Greptile findings triaged",
        "CodeRabbit feedback triaged",
        "All Bot 1 + Bot 2 review threads resolved",
        "Round ledger comment updated",
    )
    checked = "\n".join(f"- [x] {label}" for label in labels)
    section = "## Bot review (gate)\n" + checked

    # A backtick fence's info string may not contain a backtick: not a fence.
    invalid = "``` foo`bar\n<!-- hidden\n````\n" + section
    assert gate.bot_section(invalid) is None

    # An unmatched backtick is literal, so the opener after it is a comment.
    stray = "Example: `<!-- hidden\n" + section
    assert gate.bot_section(stray) is None

    # An unindented heading ends the list, so the indented fence is code.
    stale = "- example\n# Done\n\n    ```\n<!-- hidden\n    ```\n" + section
    assert gate.bot_section(stale) is None


def test_list_paragraph_continuation_keeps_the_nested_fence():
    labels = (
        "Qodo [bot] findings triaged",
        "Greptile findings triaged",
        "CodeRabbit feedback triaged",
        "All Bot 1 + Bot 2 review threads resolved",
        "Round ledger comment updated",
    )
    checked = "\n".join(f"- [x] {label}" for label in labels)
    # A lazy continuation line does not end the list item, so the four-space
    # fence below is still list content and the comment opener is literal.
    body = (
        "- Example\n<em>continued</em>\n\n"
        "    ```html\n    <!-- literal example\n    ```\n\n"
        "## Bot review (gate)\n" + checked
    )
    assert gate.bot_section(body) == (list(labels), [])


def test_horizontal_rule_and_uppercase_html_end_the_list():
    head = "a" * 40
    hidden = "    ```\n<!-- hidden\n    ```\n\n"
    section = "## Bot review (gate)\n- [x] Qodo [bot] findings triaged\n"
    for opener in ("***", "<DIV></DIV>", "- - -"):
        body = f"- Example\n{opener}\n\n{hidden}{section}"
        assert gate.bot_section(body) is None, opener
        ledger = _ledger_body(
            head, f"- Example\n{opener}\n\n{hidden}- Qodo: no review on {head}\n"
        )
        assert not gate._ledger_no_review("Qodo", head, [_ledger_comment(ledger)]), opener


def test_thematic_break_variants():
    head = "a" * 40
    labels = (
        "Qodo [bot] findings triaged",
        "Greptile findings triaged",
        "CodeRabbit feedback triaged",
        "All Bot 1 + Bot 2 review threads resolved",
        "Round ledger comment updated",
    )
    checked = "\n".join(f"- [x] {label}" for label in labels)
    # Mixed markers are paragraph text and an indented rule is list content:
    # both keep the list open, so the nested fence stays code.
    for rule in ("*-*", "  ***"):
        body = (
            f"- Example\n{rule}\n\n    ```html\n    <!-- literal example\n    ```\n\n"
            "## Bot review (gate)\n" + checked
        )
        assert gate.bot_section(body) == (list(labels), []), rule
        ledger = _ledger_body(
            head,
            f"- Example\n{rule}\n\n    ```\n    <!-- literal example\n    ```\n"
            f"- Qodo: no review on {head}\n",
        )
        assert gate._ledger_no_review("Qodo", head, [_ledger_comment(ledger)]), rule


def test_four_space_fence_does_not_keep_a_comment_open():
    head = "a" * 40
    # GitHub renders a 4-space-indented fence as an indented code block, so the
    # following comment opener is real and hides the rest of the body.
    body = (
        "    ```\n<!-- hidden\n    ```\n\n"
        "## Bot review (gate)\n- [x] Qodo [bot] findings triaged\n"
    )
    assert gate.bot_section(body) is None

    ledger = _ledger_body(
        head, f"    ```\n<!-- hidden\n    ```\n- Qodo: no review on {head}\n"
    )
    assert not gate._ledger_no_review("Qodo", head, [_ledger_comment(ledger)])


def test_ledger_waiver_inside_html_comment_is_ignored():
    head = "a" * 40
    ledger = _ledger_body(head, f"<!--\n- Qodo: no review on {head}\n-->\n")
    comments = [_ledger_comment(ledger)]
    assert not gate._ledger_no_review("Qodo", head, comments)


def test_check_runs_line_reads_the_payload():
    payload = {"check_runs": [
        run("CodeRabbit", "success") | {"pull_requests": [{"number": 1}]},
        run("Greptile Review", "success", app="greptile-apps"),
    ]}
    assert gate.coderabbit_check_line(gate.load_check_runs(payload, 1)) == "pass"

    # A run tied to another PR is dropped, like fetch does.
    foreign = run("CodeRabbit", "success") | {"pull_requests": [{"number": 2}]}
    runs = gate.load_check_runs({"check_runs": [foreign]}, 1)
    assert runs == []
    assert gate.coderabbit_check_line(runs) == "not present"


def test_check_runs_line_names_each_bad_state():
    assert gate.coderabbit_check_line(
        [run("CodeRabbit", "", status="in_progress")]
    ).startswith("pending")
    assert gate.coderabbit_check_line([run("CodeRabbit", "failure")]).startswith("fail")
    assert (
        gate.coderabbit_check_line([run("CodeRabbit", "skipped")])
        == "no clean verdict (skipped/neutral/no-op/ambiguous)"
    )
    forged = run("CodeRabbit", "success", app="evil")
    assert "not 'coderabbitai'" in gate.coderabbit_check_line([forged])


def test_check_runs_line_cli(tmp_path):
    script = ROOT / "tools" / "pr_merge_gate.py"
    payload = tmp_path / "runs.json"
    payload.write_text(
        json.dumps({"check_runs": [
            run("CodeRabbit", "success") | {"pull_requests": [{"number": 1}]},
        ]}),
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, str(script), "1", "--check-runs-line", str(payload)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "pass"


def test_greptile_coverage_requires_the_review_check_name():
    other = run("Greptile Something Else", "success", app="greptile-apps")
    assert not gate._greptile_coverage([other])
    assert gate._greptile_coverage([GREPTILE_OK])


def test_fork_overrides_are_rejected_for_same_repo_prs():
    assert gate._override_problem(True, qodo=True, greptile=False)
    assert gate._override_problem(True, qodo=False, greptile=True)
    assert gate._override_problem(True, qodo=False, greptile=False) is None
    assert gate._override_problem(False, qodo=True, greptile=True) is None
    # --cr-reviewed-sha misuse is rejected wherever it cannot apply.
    assert gate._override_problem(
        False, qodo=False, greptile=False, cr_reviewed_sha_misuse=True
    )
    assert gate._override_problem(
        False, qodo=False, greptile=False, cr_reviewed_sha_misuse=False
    ) is None


# --- --preview (issue #542): required mode, attempts, next safe action ---

def _preview(**over):
    facts = {
        "pr": 42,
        "head_sha": "b" * 40,
        "mode": gate.review_mode("1.0.0", "1.0.0", "## [1.0.0]\n", "## [1.0.0]\n", []),
        "comments": [],
        "check_runs": [],
        "ledger_head": None,
        "ledger_required": True,
        "bot_authored": False,
    }
    facts.update(over)
    return "\n".join(gate.preview_lines(**facts))


def test_review_mode_full_requires_bump_and_new_heading():
    mode = gate.review_mode(
        "1.0.0", "1.1.0", "## [1.0.0] - 2026-01-01\n",
        "## [1.1.0] - 2026-02-01\n\n## [1.0.0] - 2026-01-01\n", [],
    )
    assert mode["mode"] == "full"
    assert mode["heading_added"] is True
    assert mode["unknowns"] == []


def test_review_mode_bump_without_heading_is_unknown():
    mode = gate.review_mode("1.0.0", "1.1.0", "## [1.0.0]\n", "## [1.0.0]\n", [])
    assert mode["mode"] == "unknown"
    assert any("ambiguous" in u for u in mode["unknowns"])


def test_review_mode_missing_versions_is_unknown_without_unversioned_list():
    mode = gate.review_mode(
        None, "1.1.0", "## [1.0.0]\n", "## [1.1.0]\n", ["skills/how/SKILL.md"]
    )
    assert mode["mode"] == "unknown"
    assert mode["unversioned_package_files"] == []
    assert any("base plugin.json" in u for u in mode["unknowns"])
    both = gate.review_mode(None, None, None, None, [])
    assert both["mode"] == "unknown"
    assert len(both["unknowns"]) == 2


def test_preview_unknown_mode_withholds_trigger():
    mode = gate.review_mode("1.0.0", "1.1.0", "## [1.0.0]\n", "## [1.0.0]\n", [])
    text = _preview(mode=mode)
    assert "next safe action: reconcile with the maintainer" in text
    assert "post exactly one whole-comment trigger" not in text
    assert "unversioned package changes" not in text


def test_last_trigger_mode_reads_the_command_text():
    comments = [
        _comment("iap", "@coderabbitai review", "2026-01-01"),
        _comment("coderabbitai[bot]", "@coderabbitai review", "2026-01-01T01:00"),
        _comment("iap", "@coderabbitai full review", "2026-01-02"),
    ]
    assert gate._last_trigger_mode(comments) == "full"
    assert gate._last_trigger_mode(comments[:2]) == "incremental"
    assert gate._last_trigger_mode([]) is None


def test_preview_retry_refused_when_release_classification_changed():
    comments = [
        _comment("iap", "@coderabbitai review", "2026-01-01"),
        _comment(
            "coderabbitai[bot]",
            "<!-- This is an auto-generated comment: rate limited by coderabbit.ai -->\n"
            "## Review limit reached\nNext included review available in 18 minutes.",
            "2026-01-01T12:00",
        ),
    ]
    mode = gate.review_mode(
        "1.0.0", "1.1.0", "## [1.0.0]\n", "## [1.1.0]\n## [1.0.0]\n", [],
    )
    text = _preview(mode=mode, comments=comments)
    assert "release classification changed since the last request" in text
    assert "one retry is allowed" not in text
    # Same evidence with the matching mode keeps the documented retry.
    incremental = gate.review_mode("1.0.0", "1.0.0", "## [1.0.0]\n", "## [1.0.0]\n", [])
    assert "one retry is allowed" in _preview(mode=incremental, comments=comments)


def _ledger_with_manual(row: str) -> list[dict]:
    return [
        _ledger_comment(
            "<!-- round-ledger -->\n<!-- round-ledger:auto:start -->\n"
            f"- head: `{'b' * 40}`\n<!-- round-ledger:auto:end -->\n"
            f"<!-- round-ledger:manual -->\n{row}\n"
        )
    ]


def test_ledger_pending_and_spent_requests_escalate_without_visible_trigger():
    pending = _ledger_with_manual("- CODERABBIT Bot B trigger: PENDING (requested)")
    spent = _ledger_with_manual("- CODERABBIT Bot B trigger: SPENT (run 123)")
    assert gate._ledger_bot_b_state(pending, True) == "pending"
    assert gate._ledger_bot_b_state(spent, True) == "spent"
    assert gate._ledger_bot_b_state(pending, False) is None
    clean = _ledger_with_manual("- CODERABBIT: no pending request, not spent")
    assert gate._ledger_bot_b_state(clean, True) is None
    resolved = _ledger_with_manual("- Bot B pending request resolved")
    assert gate._ledger_bot_b_state(resolved, True) is None
    for state in ("pending", "spent"):
        text = _preview(ledger_state=state)
        assert f"the ledger records a Bot B request as {state.upper()}" in text
        assert "post exactly one whole-comment trigger" not in text
    # A pending reservation also blocks retry advice after a rate-limited try.
    comments = [
        _comment("iap", "@coderabbitai review", "2026-01-01"),
        _comment(
            "coderabbitai[bot]",
            "<!-- This is an auto-generated comment: rate limited by coderabbit.ai -->\n"
            "## Review limit reached\nNext included review available in 18 minutes.",
            "2026-01-01T12:00",
        ),
    ]
    retry = _preview(comments=comments, ledger_state="pending")
    assert "escalate to the maintainer" in retry
    assert "one retry is allowed" not in retry


def test_preview_withholds_trigger_until_bot_a_ready():
    text = _preview(bot_a_ready=False)
    assert "next safe action: wait for Bot A" in text
    assert "post exactly one whole-comment trigger" not in text


def test_premerge_run_does_not_hide_earlier_review_success():
    review = run("CodeRabbit", "success") | {"id": 1, "started_at": "2026-01-01"}
    premerge = run("CodeRabbit: pre-merge checks", "success") | {"id": 2, "started_at": "2026-01-02"}
    assert gate._coderabbit_review_verdict_present([review, premerge])


def test_retry_withheld_when_bot_a_not_ready():
    comments = [
        _comment("iap", "@coderabbitai review", "2026-01-01"),
        _comment(
            "coderabbitai[bot]",
            "<!-- This is an auto-generated comment: rate limited by coderabbit.ai -->\n"
            "## Review limit reached\nNext included review available in 18 minutes.",
            "2026-01-01T12:00",
        ),
    ]
    text = _preview(comments=comments, bot_a_ready=False)
    assert "wait for Bot A before retrying" in text
    assert "one retry is allowed" not in text


def test_premerge_check_success_is_not_a_review_verdict():
    premerge = run("CodeRabbit: pre-merge checks", "success")
    assert gate._coderabbit_verdict_present([premerge])
    assert not gate._coderabbit_review_verdict_present([premerge])
    assert gate._coderabbit_review_verdict_present([CR_CLEAN])
    text = _preview(check_runs=[premerge])
    assert "verdict on this head: none" in text
    assert "do not trigger again" not in text


def test_pending_run_hidden_by_newer_skipped_run_still_waits():
    older_pending = run("CodeRabbit", "", status="in_progress") | {"id": 1, "started_at": "2026-01-01"}
    newer_skip = run("CodeRabbit", "skipped") | {"id": 2, "started_at": "2026-01-02"}
    assert gate._coderabbit_pending([older_pending, newer_skip])
    text = _preview(check_runs=[older_pending, newer_skip])
    assert "wait for the pending review" in text
    conclusive = run("CodeRabbit", "success") | {"id": 3, "started_at": "2026-01-03"}
    assert not gate._coderabbit_pending([older_pending, newer_skip, conclusive])


def test_review_mode_base_changelog_unreadable_is_unknown():
    mode = gate.review_mode(
        "1.0.0", "1.1.0", None, "## [1.1.0]\n## [1.0.0]\n", [],
    )
    assert mode["mode"] == "unknown"
    assert any("CHANGELOG.md could not be read" in u for u in mode["unknowns"])


def test_review_mode_unversioned_package_files_surface_separately():
    mode = gate.review_mode(
        "1.0.0", "1.0.0", "## [1.0.0]\n", "## [1.0.0]\n",
        ["skills/how/SKILL.md", "tools/x.py", "config/models.json"],
    )
    assert mode["unversioned_package_files"] == [
        "skills/how/SKILL.md", "config/models.json",
    ]
    bumped = gate.review_mode(
        "1.0.0", "1.0.1", "## [1.0.0]\n", "## [1.0.1]\n## [1.0.0]\n",
        ["skills/how/SKILL.md"],
    )
    assert bumped["unversioned_package_files"] == []


def test_preview_first_trigger_names_incremental_command():
    text = _preview()
    assert "required mode: incremental" in text
    assert "next safe action: post exactly one whole-comment trigger: @coderabbitai review" in text
    assert "@coderabbitai full review" not in text


def test_preview_full_mode_names_full_trigger():
    mode = gate.review_mode(
        "1.0.0", "1.1.0", "## [1.0.0]\n", "## [1.1.0]\n## [1.0.0]\n", [],
    )
    text = _preview(mode=mode)
    assert "required mode: full" in text
    assert "post exactly one whole-comment trigger: @coderabbitai full review" in text


def test_preview_pending_review_waits():
    comments = [_comment("iap", "@coderabbitai review", "2026-01-01")]
    runs = [run("CodeRabbit", "", status="in_progress")]
    text = _preview(comments=comments, check_runs=runs)
    assert "next safe action: wait for the pending review" in text


def test_preview_rate_limited_attempt_allows_one_retry():
    comments = [
        _comment("iap", "@coderabbitai review", "2026-01-01"),
        _comment(
            "coderabbitai[bot]",
            "<!-- This is an auto-generated comment: rate limited by coderabbit.ai -->\n"
            "## Review limit reached\nNext included review available in 18 minutes.",
            "2026-01-01T12:00",
        ),
    ]
    text = _preview(comments=comments)
    assert "attempts: 1 (spent: 0)" in text
    assert "one retry is allowed" in text
    assert "@coderabbitai rate limit" in text


def test_preview_skipped_attempt_allows_one_retry():
    comments = [
        _comment("iap", "@coderabbitai review", "2026-01-01"),
        _comment(
            "coderabbitai[bot]",
            "<!-- coderabbit-ai-generated:v1 -->\n\n"
            "<!-- This is an auto-generated reply by CodeRabbit -->\n"
            "Incremental review skipped.",
            "2026-01-01T12:00",
        ),
    ]
    text = _preview(comments=comments)
    assert "attempts: 1 (spent: 0)" in text
    assert "one retry is allowed" in text
    assert "@coderabbitai rate limit" in text


def test_preview_two_attempts_escalate_never_third():
    comments = [
        _comment("iap", "@coderabbitai review", "2026-01-01"),
        _comment("iap", "@coderabbitai review", "2026-01-02"),
    ]
    text = _preview(comments=comments)
    assert "escalate to the maintainer; never post a third trigger" in text


def test_preview_verdict_present_never_retriggers():
    comments = [_comment("iap", "@coderabbitai review", "2026-01-01")]
    text = _preview(comments=comments, check_runs=[CR_CLEAN])
    assert "verdict on this head: present" in text
    assert "do not trigger again" in text


def test_preview_spent_without_verdict_escalates_as_ambiguous():
    comments = [_comment("iap", "@coderabbitai review", "2026-01-01")]
    runs = [run("CodeRabbit", "skipped")]
    text = _preview(comments=comments, check_runs=runs)
    assert "consumption as ambiguous" in text


def test_preview_bot_authored_is_exempt():
    text = _preview(bot_authored=True)
    assert "Bot B is exempt for bot-authored PRs" in text


def test_preview_ledger_states():
    assert "ledger: names this head" in _preview(ledger_head="b" * 40)
    assert "ledger: names aaaaaaaa != head; refresh it" in _preview(
        ledger_head="a" * 40
    )
    assert "ledger: not required (fork PR)" in _preview(ledger_required=False)


def test_preview_cli_rejects_offline_inputs(tmp_path):
    script = ROOT / "tools" / "pr_merge_gate.py"
    proc = subprocess.run(
        [sys.executable, str(script), "1", "--preview", "--json", str(tmp_path / "x.json")],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 2
    assert "--preview reads live GitHub state" in proc.stderr


def test_review_verdict_excludes_premerge_but_accepts_real():
    # P1: a standalone "pre-merge checks" success is not review coverage.
    assert gate._coderabbit_review_verdict_present([run("CodeRabbit", "success")])
    assert not gate._coderabbit_review_verdict_present(
        [run("CodeRabbit: pre-merge checks", "success")]
    )
    # A later pre-merge run must not hide an earlier real review.
    assert gate._coderabbit_review_verdict_present(
        [run("CodeRabbit: pre-merge checks", "success"), run("CodeRabbit", "success")]
    )


def test_premerge_checks_success_is_not_a_review_verdict():
    # P1 through evaluate: only a pre-merge-checks success blocks as no verdict;
    # adding a real review satisfies the leg.
    head = "a" * 40
    premerge = run("CodeRabbit: pre-merge checks", "success")
    problems = gate.evaluate(
        [BUILD_OK, premerge], BODY_CLEAN,
        head_sha=head, ledger_head=head, qodo_commit=head, greptile_no_review=True,
    )
    assert any("no successful CodeRabbit review" in p for p in problems)
    assert gate.evaluate(
        [BUILD_OK, premerge, run("CodeRabbit", "success")], BODY_CLEAN,
        head_sha=head, ledger_head=head, qodo_commit=head, greptile_no_review=True,
    ) == []


def test_ledger_cr_stale_rejects_quoted_and_negated_copies():
    head = "f" * 40
    reviewed = "e" + "0" * 39
    genuine = (f"- Bot B verdict stale for current head {head} "
               f"(reviewed `{reviewed}`), findings drained, no re-trigger")
    # Blockquote copy must not count.
    assert not gate._ledger_cr_stale(head, [_cr_stale_ledger_comment(head, [
        "> " + genuine,
    ])])
    # "is not stale" / "were not drained" copy must not count.
    assert not gate._ledger_cr_stale(head, [_cr_stale_ledger_comment(head, [
        f"Bot B verdict is not stale for current head {head} (reviewed `{reviewed}`), findings were not drained, no re-trigger was needed",
    ])])
    # Narrative prefix must not count (not a standalone line).
    assert not gate._ledger_cr_stale(head, [_cr_stale_ledger_comment(head, [
        "Note: " + genuine,
    ])])
    # CodeRabbit finding 1: a negated findings outcome with the otherwise-valid
    # prefix must not count (the old wildcard matched the substrings).
    assert not gate._ledger_cr_stale(head, [_cr_stale_ledger_comment(head, [
        f"- Bot B verdict stale for current head {head} (reviewed `{reviewed}`), not all findings drained, no re-trigger",
    ])])
    assert not gate._ledger_cr_stale(head, [_cr_stale_ledger_comment(head, [
        f"- Bot B verdict stale for current head {head} (reviewed `{reviewed}`), findings drained: no, no re-trigger",
    ])])
    # The genuine standalone line still counts.
    assert gate._ledger_cr_stale(head, [_cr_stale_ledger_comment(head, [genuine])])


def test_stale_disposition_not_reused_after_release_classification_change():
    # CodeRabbit finding 2, second half: a classification-changing push is a
    # new head (plugin.json bump + changelog), so a disposition written for
    # the old head must not carry over after the ledger refresh - and the
    # preview path separately refuses a retry under the changed mode.
    old_head, new_head = "a" * 40, "b" * 40
    reviewed = "e" + "0" * 39
    refreshed = _cr_stale_ledger_comment(new_head, [
        f"- Bot B verdict stale for current head {old_head} (reviewed `{reviewed}`), findings drained, no re-trigger",
    ])
    assert not gate._ledger_cr_stale(new_head, [refreshed])
    comments = [
        _comment("iap", "@coderabbitai review", "2026-01-01"),
        _comment(
            "coderabbitai[bot]",
            "<!-- This is an auto-generated comment: rate limited by coderabbit.ai -->\n"
            "## Review limit reached\nNext included review available in 18 minutes.",
            "2026-01-01T12:00",
        ),
    ]
    mode = gate.review_mode(
        "1.0.0", "1.1.0", "## [1.0.0]\n", "## [1.1.0]\n## [1.0.0]\n", [],
    )
    assert "release classification changed since the last request" in _preview(
        mode=mode, comments=comments
    )


def test_fork_stale_requires_flag_and_prior_review():
    assert gate._fork_stale_accepted(ledger_required=False, allow_stale_cr=True, cr_had_review=True)
    # No review at all on the fork -> not silently waived.
    assert not gate._fork_stale_accepted(ledger_required=False, allow_stale_cr=True, cr_had_review=False)
    # Flag missing -> not accepted.
    assert not gate._fork_stale_accepted(ledger_required=False, allow_stale_cr=False, cr_had_review=True)
    # Same-repo has a ledger -> the fork path must not apply.
    assert not gate._fork_stale_accepted(ledger_required=True, allow_stale_cr=True, cr_had_review=True)


def test_fork_stale_accepted_with_flag_and_review_evidence():
    head = "e" * 40
    # Fork (no ledger), no current-head verdict, but a prior review existed and
    # the maintainer passed the flag -> accepted as the stale disposition.
    assert gate.evaluate(
        [CR_CLEAN | {"conclusion": "skipped"}], BODY_CLEAN,
        head_sha=head, ledger_head=None, qodo_commit=head, greptile_no_review=True,
        ledger_required=False, cr_fork_stale_accepted=True,
    ) == []


def test_fork_stale_without_attestation_blocks():
    head = "e" * 40
    # Fork with no attestation still blocks (the fork path is not a free bypass).
    problems = gate.evaluate(
        [CR_CLEAN | {"conclusion": "skipped"}], BODY_CLEAN,
        head_sha=head, ledger_head=None, qodo_commit=head, greptile_no_review=True,
        ledger_required=False,
    )
    assert any("no successful CodeRabbit review" in p for p in problems)


def test_cr_review_evidence_excludes_approval_only():
    # Thread 8 / Qodo #7: an approval is not evidence the bot reviewed the
    # diff, with or without a body. Qodo #8: evidence must name an earlier
    # head than the current one. Qodo #4: a dismissed finding-bearing
    # review with retained content still proves the review ran.
    earlier, head = "a" * 40, "b" * 40

    def rev(state, body="", commit_id=earlier):
        return {
            "user": {"login": "coderabbitai[bot]"},
            "state": state,
            "body": body,
            "commit_id": commit_id,
        }

    assert gate._cr_review_is_evidence([rev("APPROVED")], head) is False
    assert gate._cr_review_is_evidence([rev("APPROVED", "Looks good to me")], head) is False
    assert gate._cr_review_is_evidence([rev("COMMENTED", "")], head) is True
    assert gate._cr_review_is_evidence([rev("CHANGES_REQUESTED", "")], head) is True
    # Qodo #8: a review on the current head is not stale evidence, and a
    # review without a commit identity cannot be placed on an earlier head.
    assert gate._cr_review_is_evidence([rev("COMMENTED", "", head)], head) is False
    assert gate._cr_review_is_evidence([rev("COMMENTED", "", "")], head) is False
    # Qodo #4: top-level resolve dismisses the finding-bearing review; its
    # retained body counts, an empty dismissed shell does not.
    assert gate._cr_review_is_evidence([rev("DISMISSED", "findings summary")], head) is True
    assert gate._cr_review_is_evidence([rev("DISMISSED", "")], head) is False
    # A non-CodeRabbit approval does not attest either.
    assert gate._cr_review_is_evidence(
        [{"user": {"login": "someone"}, "state": "APPROVED", "body": "",
          "commit_id": earlier}],
        head,
    ) is False


def test_fork_stale_rejects_approval_only_review():
    # Thread 8: a fork with only a bare approval and a skipped review check
    # must NOT be accepted as the stale disposition (no review evidence).
    head = "b" * 40
    approval_only = [{
        "user": {"login": "coderabbitai[bot]"}, "state": "APPROVED", "body": "",
        "commit_id": "a" * 40,
    }]
    problems = gate.evaluate(
        [CR_CLEAN | {"conclusion": "skipped"}], BODY_CLEAN,
        head_sha=head, ledger_head=None, qodo_commit=head, greptile_no_review=True,
        ledger_required=False,
        cr_fork_stale_accepted=gate._cr_review_is_evidence(approval_only, head),
    )
    assert any("no successful CodeRabbit review" in p for p in problems)
    # With a substantive (COMMENTED) review on an earlier head, the flag +
    # evidence accepts the stale fork.
    assert gate.evaluate(
        [CR_CLEAN | {"conclusion": "skipped"}], BODY_CLEAN,
        head_sha=head, ledger_head=None, qodo_commit=head, greptile_no_review=True,
        ledger_required=False,
        cr_fork_stale_accepted=gate._cr_review_is_evidence(
            [{"user": {"login": "coderabbitai[bot]"}, "state": "COMMENTED", "body": "",
              "commit_id": "a" * 40}],
            head,
        ),
    ) == []


def test_fork_cr_evidence_accepts_prior_check_run_only():
    # Qodo #3: a completed review can leave only a check run. The prior-head
    # runs must pass the same review-verdict rules (clean, non-no-op,
    # non-pre-merge, tied to this PR).
    head = "b" * 40
    clean = _cr_run(run_id=7)
    assert gate._fork_cr_evidence([], head, [clean]) is True
    # A standalone pre-merge check is not a review.
    assert gate._fork_cr_evidence([], head, [_cr_run(name="CodeRabbit Pre-Merge Checks")]) is False
    # A no-op (skipped summary) run is not a verdict.
    noop = _cr_run(output={"title": "Review skipped", "summary": "disabled"})
    assert gate._fork_cr_evidence([], head, [noop]) is False
    # An ambiguous (untied) run cannot attest.
    assert gate._fork_cr_evidence([], head, [{**clean, "_pr_ambiguous": True}]) is False
    # A review object on an earlier head still counts without prior runs.
    reviews = [{
        "user": {"login": "coderabbitai[bot]"}, "state": "COMMENTED", "body": "",
        "commit_id": "a" * 40,
    }]
    assert gate._fork_cr_evidence(reviews, head) is True
