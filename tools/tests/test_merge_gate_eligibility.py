"""Eligibility checks for the pre-merge bot-review gate.

`evaluate` must report GitHub's merge-button state, not only review content:
a stale change request or a blocked merge is a blocker the review gate cannot
see on its own.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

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
- [x] CodeRabbit feedback triaged when a review ran (owner-optional)
- [x] All Bot 1 + Bot 2 review threads resolved
- [x] Round ledger comment updated
"""


def problems(**kwargs):
    return gate.evaluate([], BODY, ledger_required=False, qodo_no_review=True, **kwargs)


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


def test_unknown_state_is_not_a_verdict():
    # GitHub recomputes eligibility asynchronously; UNKNOWN right after a push
    # must not block.
    assert problems(merge_state="UNKNOWN") == []


def test_clean_and_approved_pass():
    assert problems(merge_state="CLEAN", review_decision="APPROVED") == []
