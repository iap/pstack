#!/usr/bin/env python3
"""Check a pull-request description against the tree that PR proposes.

Advisory by design: this reports contradictions, it does not enforce them. The
enforcing gate is the CI `build` job. Exit codes:

  0  every machine-checkable claim in the PR body holds (or there was nothing
     to check - a PR that does not touch the generated package)
  1  a checked box with no evidence pasted, an empty evidence fence, or
     evidence pasted without any recognized checked box (compact bullets or
     orphaned output are flagged, never silently accepted)
  2  the input could not be read/parsed at all

Every run prints a summary of how many Verification boxes were recognized
(checked/unchecked) and how much evidence was in compact-bullet format, so a
body with zero recognized checks never reports as a silent validation.

Usage:
  pr_checklist.py <pr-body-file>
  pr_checklist.py --help

Retired with the standalone refactor (issue #156): the provenance-block
pin comparison died with the upstream converter. Only the box-evidence
check remains.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

CHECKED_BOX_RE = re.compile(r"^\s*[-*]\s*\[x\]\s*(.+?)\s*$", re.MULTILINE | re.IGNORECASE)
ANY_BOX_RE = re.compile(r"^\s*[-*]\s*\[[ xX]\]")
# Evidence is either an explicit "Evidence:" label with text after it or a
# fenced code block holding real output (what the template asks for).


# Only the template's own evidence placeholders are contradictions; generic
# angle brackets in pasted output (e.g. `<generics>`) are not.
TEMPLATE_PLACEHOLDER_RE = re.compile(
    r"<(?:output|git status --porcelain output)(?:>|,)", re.IGNORECASE
)

# Evidence tokens the Verification section of the PR template must offer a
# box for (docs/agent/verification.md, plus the conditional checks). This
# tuple is the single list check_docs.py imports for its drift check, so the
# template, the checker and the docs gate cannot silently disagree.
VERIFICATION_TOKENS = (
    "tools/validate.py",
    "pytest",
    "ruff check",
    "check_docs.py",
    "scanner_gate.py",
    "plugins doctor",
    "bun run test",
    "statechart",
    "needs_bash",
    "ci.yml",
)

# Command hints that mark a plain bullet as pasted verification evidence in
# compact form (the format several merged PRs used instead of the boxes).
_COMPACT_COMMAND_RE = re.compile(
    r"validate\.py|pytest|ruff|check_docs|scanner_gate|plugins doctor|bun run|actionlint",
    re.IGNORECASE,
)
_COMPACT_RESULT_RE = re.compile(
    r"->|→|\bpassed\b|\bpass\b|\bexit 0\b|\bgreen\b|\bok\b", re.IGNORECASE
)
_UNCHECKED_BOX_RE = re.compile(r"^\s*[-*]\s*\[\s\]", re.MULTILINE)
_EVIDENCE_LABEL_RE = re.compile(r"evidence\s*:\s*(\S.*)$", re.IGNORECASE)


def strip_html_comments(body: str) -> str:
    """Remove <!-- ... --> blocks. The template embeds its instructions as HTML
    comments, and a checked box plus its placeholder output live inside those
    comments in the template itself - not a contributor claim."""
    return re.sub(r"<!--.*?-->", "", body, flags=re.DOTALL)


_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")


def _fence_opener(line: str) -> tuple[str, int] | None:
    """(char, length) if *line* opens a fence, else None.

    A backtick fence's info string may not contain backticks (CommonMark);
    a shorter fence line inside a longer fence is content, not a closer.
    """
    m = _FENCE_RE.match(line)
    if not m:
        return None
    fence, rest = m.groups()
    if fence[0] == "`" and "`" in rest:
        return None
    return fence[0], len(fence)


def _closes_fence(line: str, opener: tuple[str, int]) -> bool:
    """True when *line* closes *opener*: same char, at least as long, no info."""
    m = _FENCE_RE.match(line)
    if not m:
        return False
    fence, rest = m.groups()
    return fence[0] == opener[0] and len(fence) >= opener[1] and not rest.strip()


def _fence_blocks(lines: list[str]) -> list[list[str]]:
    """Return the content lines of every fenced code block in *lines*."""
    blocks: list[list[str]] = []
    current: list[str] | None = None
    opener: tuple[str, int] | None = None
    for line in lines:
        if current is None:
            opened = _fence_opener(line)
            if opened is not None:
                current = []
                opener = opened
            continue
        if opener is not None and _closes_fence(line, opener):
            blocks.append(current)
            current = None
            opener = None
            continue
        current.append(line)
    if current is not None:
        blocks.append(current)
    return blocks


def _evidence_status(window: list[str]) -> str:
    """Classify one checked box's evidence window.

    "ok" needs real content: a fence holding a non-blank, non-placeholder
    line, or an `Evidence:` label followed by text. An empty fence is its
    own contradiction - it renders as evidence while proving nothing.
    """
    blocks = _fence_blocks(window)
    fence_lines = [line for block in blocks for line in block]
    # A leftover template placeholder anywhere in the fence dominates: real
    # output pasted beneath `<output>` without removing it is still partly
    # the template, not evidence.
    if any(TEMPLATE_PLACEHOLDER_RE.search(line) for line in fence_lines):
        return "placeholder"
    # A placeholder `Evidence:` label dominates the same way, even when a
    # real fence follows it in the window.
    for line in window:
        m = _EVIDENCE_LABEL_RE.search(line)
        if m and TEMPLATE_PLACEHOLDER_RE.search(m.group(1)):
            return "placeholder"
    for line in fence_lines:
        if line.strip():
            return "ok"
    for line in window:
        m = _EVIDENCE_LABEL_RE.search(line)
        if m and not TEMPLATE_PLACEHOLDER_RE.search(m.group(1)):
            return "ok"
    if any(TEMPLATE_PLACEHOLDER_RE.search(line) for line in window):
        return "placeholder"
    if blocks:
        return "empty"
    return "none"


def check_box_evidence(body: str) -> list[str]:
    """A checked box with no pasted evidence proves nothing - the template says
    so itself. Flag every checked box whose own section carries no evidence."""
    problems: list[str] = []
    lines = body.splitlines()
    opener: tuple[str, int] | None = None
    for i, line in enumerate(lines):
        if opener is not None:
            if _closes_fence(line, opener):
                opener = None
            continue
        opened = _fence_opener(line)
        if opened is not None:
            opener = opened
            continue
        # Checkbox-looking lines inside pasted output are evidence text, not
        # box claims; only scan for boxes outside fences.
        m = CHECKED_BOX_RE.match(line)
        if not m:
            continue
        # Scan forward until the next checkbox or heading: that window is this
        # box's own evidence slot. If it ends without an evidence marker (or at
        # the next checkbox/heading immediately), the box is bare. A pasted
        # template placeholder is not evidence either.
        window: list[str] = []
        win_opener: tuple[str, int] | None = None
        for follow in lines[i + 1 :]:
            if win_opener is not None:
                window.append(follow)
                if _closes_fence(follow, win_opener):
                    win_opener = None
                continue
            opened = _fence_opener(follow)
            if opened is not None:
                win_opener = opened
                window.append(follow)
                continue
            # Headings and boxes end the window only outside a fence: pasted
            # output legitimately contains `#` comments and checkbox-like
            # lines that are evidence, not structure.
            if ANY_BOX_RE.match(follow) or follow.strip().startswith("#"):
                break
            window.append(follow)
        status = _evidence_status(window)
        label = m.group(1)[:70]
        if status == "none":
            problems.append(f"checked box has no evidence pasted: {label!r}")
        elif status == "placeholder":
            problems.append(
                f"checked box still contains the template placeholder: {label!r}"
            )
        elif status == "empty":
            problems.append(f"checked box has an empty evidence fence: {label!r}")
    return problems


def _compact_bullets(section: str) -> list[str]:
    """Plain bullets that paste a command and its result without a checkbox.

    Several merged PRs reported verification this way; the template's boxes
    are the recognized format, so these are surfaced by name instead of
    being silently counted as a pass.
    """
    found: list[str] = []
    opener: tuple[str, int] | None = None
    for line in section.splitlines():
        if opener is not None:
            if _closes_fence(line, opener):
                opener = None
            continue
        opened = _fence_opener(line)
        if opened is not None:
            opener = opened
            continue
        stripped = line.strip()
        if not stripped.startswith(("-", "*")):
            continue
        rest = stripped[1:].lstrip()
        if rest.startswith("["):
            continue
        if _COMPACT_COMMAND_RE.search(line) and _COMPACT_RESULT_RE.search(line):
            found.append(stripped[:90])
    return found


def _box_counts(section: str) -> tuple[int, int]:
    """(checked, unchecked) box counts outside fenced output.

    Pasted results can contain checkbox-looking lines (`- [ ] follow-up`);
    those are output, not Verification boxes, and must not inflate counts.
    """
    checked = unchecked = 0
    opener: tuple[str, int] | None = None
    for line in section.splitlines():
        if opener is not None:
            if _closes_fence(line, opener):
                opener = None
            continue
        opened = _fence_opener(line)
        if opened is not None:
            opener = opened
            continue
        if CHECKED_BOX_RE.match(line):
            checked += 1
        elif _UNCHECKED_BOX_RE.match(line):
            unchecked += 1
    return checked, unchecked


def _has_orphan_evidence(section: str) -> bool:
    """True when result-like evidence exists outside any checked box's slot.

    A result marker (passed/PASS/exit 0/...) is required so that skip
    explanations under unchecked boxes - the dependabot-batch generator
    writes plain `n/a - ...` text into those fences - are not mistaken for
    orphaned results. Both fenced output and `Evidence:` labels count.
    """
    for block in _fence_blocks(section.splitlines()):
        for line in block:
            if (
                line.strip()
                and not TEMPLATE_PLACEHOLDER_RE.search(line)
                and _COMPACT_RESULT_RE.search(line)
            ):
                return True
    for line in section.splitlines():
        m = _EVIDENCE_LABEL_RE.search(line)
        if (
            m
            and not TEMPLATE_PLACEHOLDER_RE.search(m.group(1))
            and _COMPACT_RESULT_RE.search(m.group(1))
        ):
            return True
    return False


def checkbox_labels(section_text: str) -> str:
    """Checkbox label lines outside fenced output, joined with newlines.

    Shared by `missing_template_tokens` here and the drift check in
    `check_docs.py` so both count coverage identically: a checkbox quoted
    inside an evidence fence is pasted output, not a template box.
    """
    labels: list[str] = []
    opener: tuple[str, int] | None = None
    for line in section_text.splitlines():
        if opener is not None:
            if _closes_fence(line, opener):
                opener = None
            continue
        opened = _fence_opener(line)
        if opened is not None:
            opener = opened
            continue
        if ANY_BOX_RE.match(line):
            labels.append(line)
    return "\n".join(labels)


def missing_template_tokens(template_text: str) -> list[str]:
    """VERIFICATION_TOKENS with no checkbox label in the Verification section.

    Only checkbox lines count: a token surviving in a comment or prose after
    its box was removed is drift, not coverage.
    """
    section = re.search(
        r"^##\s+Verification\b(.*?)(?=^##\s|\Z)",
        strip_html_comments(template_text),
        re.MULTILINE | re.DOTALL,
    )
    labels = checkbox_labels(section.group(1)).casefold() if section else ""
    return [token for token in VERIFICATION_TOKENS if token.casefold() not in labels]


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(
        prog="pr_checklist.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("body", type=Path, help="PR description file ('-' for stdin)")
    ap.add_argument(
        "--all-boxes",
        action="store_true",
        help="check every checked box, not just the Verification section",
    )
    args = ap.parse_args(argv)

    if str(args.body) == "-":
        body = sys.stdin.read()
    else:
        if not args.body.is_file():
            print(f"error: PR body file not found: {args.body}", file=sys.stderr)
            return 2
        body = args.body.read_text(encoding="utf-8", errors="replace")

    failures: list[str] = []
    notes: list[str] = []
    # Evidence is only meaningful for the Verification section. Boxes elsewhere
    # (e.g. "Affected surface") are scope declarations, not claims backed by
    # pasted output, so requiring evidence for them would be noise.
    verification_only = not args.all_boxes


    body_wo_comments = strip_html_comments(body)
    section = re.search(r"^##\s+Verification\b(.*?)(?=^##\s|\Z)",
                        body_wo_comments, re.MULTILINE | re.DOTALL)
    section_text = section.group(1) if section else ""
    checked, unchecked = _box_counts(section_text) if section else (0, 0)
    bullets = _compact_bullets(section_text) if section else []

    if section:
        if verification_only:
            failures.extend(check_box_evidence(section_text))
        else:
            failures.extend(check_box_evidence(body_wo_comments))
        # Compact-bullet evidence is unrecognized in any mix: checking one
        # box does not excuse pasting the rest as plain bullets. Orphaned
        # results (output with no checked box) are likewise named. A section
        # with no claims at all (the template itself, boxes unchecked and
        # fences still placeholders, or fences explaining skips) stays a
        # pass - nothing was claimed.
        if bullets:
            failures.append(
                "verification evidence in compact-bullet format is not "
                f"recognized ({len(bullets)} bullet(s), first: "
                f"{bullets[0]!r}); use the template's checked boxes"
            )
        elif checked == 0 and _has_orphan_evidence(section_text):
            failures.append(
                "evidence pasted in Verification but no box is checked; "
                "check the box each output belongs to"
            )
    elif not verification_only:
        failures.extend(check_box_evidence(body_wo_comments))
    else:
        notes.append("no '## Verification' section found; box-evidence check skipped")

    for note in notes:
        print(f"note: {note}")
    print(
        "pr-checklist: verification "
        f"checked={checked} unchecked={unchecked} "
        f"unrecognized-bullets={len(bullets)}"
    )
    for failure in failures:
        print(f"FAIL: {failure}", file=sys.stderr)

    if failures:
        print(f"\npr-checklist: {len(failures)} contradiction(s)", file=sys.stderr)
        return 1
    print("pr-checklist: no contradictions found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
