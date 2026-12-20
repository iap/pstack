"""Eligibility checks for the pre-merge bot-review gate.

`evaluate` must report GitHub's merge-button state, not only review content:
a stale change request or a blocked merge is a blocker the review gate cannot
see on its own.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("pr_merge_gate", ROOT / "tools" / "pr_merge_gate.py")
assert SPEC and SPEC.loader
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)

BODY = """# Pull request

## Verification
- [x] things

## Bot review (gate)
- [x] Qodo [bot] findings triaged (fixed or answered with evidence) on this head
- [x] Greptile findings triaged (fixed or answered with evidence) on this head
- [x] CodeRabbit feedback triaged from the single standing review (ledger attests incremental vs full + run id, or documented exemption/disposition; automatic approval needs no attestation)
- [x] All Bot 1 + Bot 2 review threads resolved (per-bot triggers fired; cross-repo-conflict dismissals closed by maintainer resolution; `@coderabbitai resolve` as a whole comment after every CodeRabbit finding is fixed/answered)
- [x] Round ledger comment updated (round, head SHA, bot, open findings, action, status)
"""


def problems(**kwargs):
    return gate.evaluate(
        [], BODY, ledger_required=False, qodo_no_review=True, greptile_no_review=True, **kwargs
    )


def test_baseline_is_clean():
    assert problems() == []


def test_stale_change_request_blocks():
    found = problems(review_decision="CHANGES_REQUESTED")
    assert any("requests changes" in p for p in found)


def test_blocked_merge_state_blocks():
    found = problems(merge_state="BLOCKED")
    assert any("BLOCKED" in p for p in found)


def test_conflicting_branch_blocks():
    found = problems(merge_state="DIRTY")
    assert any("conflicts" in p for p in found)


def test_behind_branch_blocks():
    found = problems(merge_state="BEHIND")
    assert any("behind" in p for p in found)


def test_unstable_merge_state_blocks():
    # UNSTABLE means a non-required check is failing: mergeable, but not green.
    found = problems(merge_state="UNSTABLE")
    assert any("UNSTABLE" in p for p in found)


def test_unknown_state_is_not_a_verdict():
    # GitHub recomputes eligibility asynchronously; UNKNOWN right after a push
    # must not block.
    assert problems(merge_state="UNKNOWN") == []


def test_clean_and_approved_pass():
    assert problems(merge_state="CLEAN", review_decision="APPROVED") == []


def test_eligibility_reads_a_live_snapshot():
    merge_state, review_decision = gate._eligibility(
        {"headRefOid": "a" * 40, "mergeStateStatus": "BLOCKED", "reviewDecision": "CHANGES_REQUESTED"},
        "a" * 40,
    )
    assert merge_state == "BLOCKED"
    assert review_decision == "CHANGES_REQUESTED"


def test_eligibility_rejects_a_moved_head():
    # The snapshot must belong to the head whose checks were evaluated.
    with pytest.raises(RuntimeError, match="head moved"):
        gate._eligibility({"headRefOid": "b" * 40}, "a" * 40)


def test_eligibility_tolerates_absent_fields():
    assert gate._eligibility({}, "a" * 40) == (None, None)
