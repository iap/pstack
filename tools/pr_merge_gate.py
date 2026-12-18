#!/usr/bin/env python3
"""Pre-merge gate for the bot-review contract (docs/agent/bot-reviews.md).

Green CI is not the merge gate. The repository requires all of:

- every Qodo finding fixed or answered with evidence (the machine gate does
  not prove the owner's one standing CodeRabbit review; when one ran, its
  findings are triaged like Qodo's);
- every review thread resolved;
- CI green, local gates passing.

This tool checks the machine-readable half: the check runs (CI green, no
failed or unfinished run, CodeRabbit runs provenance-checked when present),
the head named by the latest Qodo review comment (marker and repo-scoped
commit link), the unchecked boxes in the PR
body's ``## Bot review (gate)`` section, unresolved review threads, and that
the round-ledger comment names the current head
(same-repo PRs only; the ledger workflow does not publish for forks). Qodo
triage decisions and local gates stay human - the tool never claims they are
done, only that nothing machine-visible blocks the merge.

Provenance matters: a check *named* CodeRabbit proves nothing, because a
PR-controlled workflow can publish a job with that name. The verdict is only
counted when GitHub reports the check run's app as ``coderabbitai``.

Usage::

    python tools/pr_merge_gate.py 203
    python tools/pr_merge_gate.py 203 --repo iap/pstack-hermes
    python tools/pr_merge_gate.py 203 --json check-runs.json --body-file body.md
    python tools/pr_merge_gate.py 203 --json check-runs.json --body-file body.md --allow-incomplete

Exit codes: 0 clean; 1 blocked; 2 the gate could not run.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# GitHub's app slug for CodeRabbit. A matching check *name* is not proof.
CODERABBIT_APP = "coderabbitai"

# A finished check with one of these conclusions fails the gate.
FAILING = {
    "FAILURE",
    "ERROR",
    "TIMED_OUT",
    "CANCELLED",
    "STARTUP_FAILURE",
    "ACTION_REQUIRED",
}
# A check still in one of these states has not produced a verdict yet.
UNFINISHED = {"QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED", "PENDING", "EXPECTED"}
# `stale` is a completed-but-worthless check-run conclusion: the verdict is gone.
STALE = {"STALE"}
QODO_LOGINS = frozenset({"qodo-code-review[bot]"})
# A commit link with its repository parts, so ownership is checked after the
# link is identified (never by filtering first and promoting an earlier one).
COMMIT_URL_RE = re.compile(
    r"github\.com/([^/\s]+)/([^/\s]+)/commit/([0-9a-f]{40})", re.IGNORECASE
)
# Only Qodo's review comment certifies coverage. Acknowledgment, billing, and
# quoted replies can carry commit links too, and they are not a review.
QODO_REVIEW_MARKER_RE = re.compile(r"code review by qodo", re.IGNORECASE)
# Qodo states the reviewed head in a header line; finding "resolving commit"
# links can appear later in the same edited comment and are not the head.
QODO_UPDATED_UNTIL_RE = re.compile(r"review updated until commit", re.IGNORECASE)
# A CodeRabbit success whose summary says skipped, failed, publication
# error, summary-unpublished, no-files, or rate-limited is a no-op, not a
# verdict. This regex is the only no-op list; docs/agent/bot-reviews.md
# points here instead of duplicating it.
CODERABBIT_NOOP_RE = re.compile(
    r"\breview (?:was )?skipped\b|\breview failed\b|\bpublication error\b"
    r"|\bsummary could not be published\b|no (?:reviewable )?files|rate.?limit",
    re.IGNORECASE,
)

BOT_SECTION_RE = re.compile(r"^##\s+Bot review \(gate\).*?$", re.MULTILINE | re.IGNORECASE)
NEXT_SECTION_RE = re.compile(r"^##\s+", re.MULTILINE)
UNCHECKED_RE = re.compile(r"^\s*[-*]\s*\[ \]\s*(.+?)\s*$", re.MULTILINE)
CHECKED_RE = re.compile(r"^\s*[-*]\s*\[[xX]\]\s*(.+?)\s*$", re.MULTILINE)
BOX_NEGATION_RE = re.compile(r"\b(?:not|never)\b", re.IGNORECASE)

# Every attestation the template asks for, keyed by a distinctive fragment.
# Deleting a box must fail the gate, so presence is checked separately from
# whether the box is ticked.
REQUIRED_BOXES: dict[str, str | tuple[str, ...]] = {
    "Qodo findings triaged": "qodo [bot] findings triaged",
    # One CodeRabbit attestation; it attests triage, never approval - live
    # checks carry the truth either way.
    "CodeRabbit feedback triaged": "coderabbit feedback triaged",
    "all Bot 1 + Bot 2 threads resolved": "review threads resolved",
    "round ledger updated": "round ledger comment updated",
}


def _name(entry: dict) -> str:
    return str(entry.get("name") or entry.get("context") or "")


def _status(entry: dict) -> str:
    return str(entry.get("status") or "").upper()


def _conclusion(entry: dict) -> str:
    # Status contexts (the legacy commit-status API) carry `state` instead.
    return str(entry.get("conclusion") or entry.get("state") or "").upper()


def _app(entry: dict) -> str:
    app = entry.get("app")
    return str(app.get("slug") or "") if isinstance(app, dict) else ""


def _login(entry: dict) -> str:
    user = entry.get("user")
    return str(user.get("login") or "").casefold() if isinstance(user, dict) else ""


def _commit_links(text: str) -> list[tuple[str, str, str]]:
    """(owner, repo, sha) for every commit link, in order."""
    return [
        (match.group(1), match.group(2), match.group(3))
        for match in COMMIT_URL_RE.finditer(text or "")
    ]


def _owned(link: tuple[str, str, str], repo: str | None) -> bool:
    """True when the link's repository is the PR's (or no repo is known)."""
    if not repo or "/" not in repo:
        return True
    owner, _, name = repo.partition("/")
    return link[0].casefold() == owner.casefold() and link[1].casefold() == name.casefold()


def _reviewed_head_of(body: str, repo: str | None = None) -> str | None:
    """Head SHA a Qodo review comment reviewed.

    Prefers the `Review updated until commit` header line when it names a
    same-repo commit; otherwise the comment's last commit link is selected
    and its repository checked: a foreign selected link makes the comment
    non-certifying (earlier same-repo links are NOT promoted). Only a
    comment carrying Qodo's review marker counts.
    """
    if not QODO_REVIEW_MARKER_RE.search(body or ""):
        return None
    # Prefer the explicit reviewed-head line: an edited Qodo comment keeps
    # resolving-commit links from earlier rounds after it. A line that merely
    # quotes the phrase without a link is prose, not the header.
    until_line: str | None = None
    for line in (body or "").splitlines():
        if QODO_UPDATED_UNTIL_RE.search(line) and _commit_links(line):
            until_line = line
    if until_line is not None:
        links = _commit_links(until_line)
        return links[-1][2] if _owned(links[-1], repo) else None
    links = _commit_links(body or "")
    if not links:
        return None
    return links[-1][2] if _owned(links[-1], repo) else None


def _latest_qodo_commit(comments: list[dict], repo: str | None = None) -> str | None:
    """Head SHA named by the newest Qodo review comment that records one."""
    found: list[tuple[str, int, str]] = []
    for comment in comments:
        if _login(comment) not in QODO_LOGINS:
            continue
        reviewed = _reviewed_head_of(str(comment.get("body") or ""), repo)
        if reviewed:
            found.append(
                (
                    str(comment.get("created_at") or ""),
                    int(comment.get("id") or 0),
                    reviewed,
                )
            )
    return max(found)[2] if found else None


def bot_section(body: str) -> tuple[list[str], list[str]] | None:
    """(checked, unchecked) labels in the bot-review section, or None when absent.

    HTML comments and fenced code are stripped first, so a hidden example can
    neither supply nor hide an attestation. Every matching heading is
    considered and the last one carrying boxes wins: an empty earlier heading
    must not hide a complete attestation.
    """
    visible = _outside_fenced_blocks(re.sub(r"<!--.*?-->", "", body or "", flags=re.DOTALL))
    found: tuple[list[str], list[str]] | None = None
    for match in BOT_SECTION_RE.finditer(visible):
        rest = visible[match.end():]
        end = NEXT_SECTION_RE.search(rest)
        section = rest[: end.start()] if end else rest
        checked = CHECKED_RE.findall(section)
        unchecked = UNCHECKED_RE.findall(section)
        if checked or unchecked:
            found = (checked, unchecked)
    return found


def _box_satisfies(box: str, needle: str) -> bool:
    """True when a checked attestation carries the needle without a denial.

    Only `not` and `never` read as denials. `no` does not: "findings triaged:
    no open findings" is an affirmative outcome note, and the template's own
    "(needs no attestation)" must not reject its box.
    """
    if BOX_NEGATION_RE.search(box):
        return False
    return needle in box.casefold()


def _run_key(entry: dict) -> tuple[int, str]:
    """Creation order for one check run.

    Order by creation, never completion: an older run that finishes late must
    not supersede a newer run. GitHub ids increase with creation and exist
    even when started_at is null (queued runs), so id is the primary key; the
    start stamp breaks ties for id-less entries.
    """
    stamp = entry.get("started_at") or entry.get("created_at") or ""
    try:
        run_id = int(entry.get("id") or 0)
    except (TypeError, ValueError):
        run_id = 0
    return (run_id, str(stamp))


def _coderabbit_noop(entry: dict) -> bool:
    """True when a CodeRabbit run's own summary says it reviewed nothing."""
    output = entry.get("output")
    text = ""
    if isinstance(output, dict):
        text = f"{output.get('title') or ''} {output.get('summary') or ''}"
    return bool(CODERABBIT_NOOP_RE.search(text))


def _coderabbit_success(entry: dict) -> bool:
    """True for a real clean CodeRabbit success on a run tied to this PR."""
    return (
        _conclusion(entry) == "SUCCESS"
        and not _coderabbit_noop(entry)
        and not entry.get("_pr_ambiguous")
    )


def _coderabbit_problems(check_runs: list[dict]) -> list[str]:
    """CodeRabbit failures and hidden pending runs, per check name.

    A skipped, neutral, or no-op run is not a verdict and never clears an
    earlier failure or an unfinished run of the same check; a later non-no-op
    success does. Each check name is tracked separately: a pre-merge success
    is not evidence that the review check passed.
    """
    groups: dict[str, list[dict]] = {}
    for entry in check_runs or []:
        if _app(entry) == CODERABBIT_APP and not entry.get("_synthetic"):
            groups.setdefault(_name(entry), []).append(entry)
    problems: list[str] = []
    for name, runs in sorted(groups.items()):
        ordered = sorted(runs, key=_run_key)

        def last(predicate, ordered=ordered) -> dict | None:
            return next((entry for entry in reversed(ordered) if predicate(entry)), None)

        success = last(_coderabbit_success)
        failure = last(lambda e: _conclusion(e) in FAILING or _conclusion(e) in STALE)
        if failure is not None and (success is None or _run_key(failure) > _run_key(success)):
            problems.append(f"check failed: {name} ({_conclusion(failure)})")
        unfinished = last(lambda e: _status(e) in UNFINISHED or _conclusion(e) in UNFINISHED)
        if unfinished is not None and unfinished is not ordered[-1]:
            # A later non-conclusive run must not hide a still-unfinished one.
            conclusive = last(
                lambda e: _coderabbit_success(e)
                or _conclusion(e) in FAILING
                or _conclusion(e) in STALE
            )
            if conclusive is None or _run_key(unfinished) > _run_key(conclusive):
                problems.append(
                    f"check not finished: {name} "
                    f"({_status(unfinished) or _conclusion(unfinished)})"
                )
    return problems


def _coderabbit_verdict_present(check_runs: list[dict]) -> bool:
    """True when the newest CodeRabbit run on this head is a real clean review."""
    runs = [
        entry
        for entry in check_runs or []
        if _app(entry) == CODERABBIT_APP and not entry.get("_synthetic")
    ]
    if not runs:
        return False
    return _coderabbit_success(max(runs, key=_run_key))


def evaluate(
    check_runs: list[dict],
    body: str,
    *,
    unresolved_threads: int | None = None,
    ledger_head: str | None = None,
    head_sha: str | None = None,
    qodo_commit: str | None = None,
    qodo_no_review: bool = False,
    ledger_required: bool = True,
    pr_state: str | None = None,
    is_draft: bool = False,
    merge_state: str | None = None,
    review_decision: str | None = None,
) -> list[str]:
    """Return the blocking problems; empty means the machine-checkable gate is clean.

    Duplicate runs for one check identity (same name + app) occur when an
    initial auto-run is superseded by a triggered review on the same head.
    Only the latest run per identity decides, mirroring the round-ledger
    workflow; a superseded SKIPPED beside a later SUCCESS must not block
    forever, and a later SKIPPED still supersedes an earlier SUCCESS.
    """
    problems: list[str] = []
    if review_decision and review_decision.upper() == "CHANGES_REQUESTED":
        problems.append(
            "a review requests changes - address it or dismiss that specific stale "
            "review (docs/agent/bot-reviews.md, Stale blocking reviews)"
        )
    state = (merge_state or "").upper()
    if state == "BLOCKED":
        problems.append(
            "GitHub reports the merge as BLOCKED (stale change request, required "
            "approval for unattributed changes, or a required check) - review "
            "content alone is not merge eligibility"
        )
    elif state == "DIRTY":
        problems.append("the branch conflicts with its base - update it first")
    elif state == "BEHIND":
        problems.append(
            "the branch is behind its base and this repo requires up-to-date "
            "branches - update it (merge the base in, never rebase)"
        )
    if pr_state is not None and pr_state.upper() != "OPEN":
        # A merged or closed PR is not a merge candidate; a mistyped number
        # must not look green.
        problems.append(f"pull request is {pr_state.lower()}, not open")
    if is_draft:
        problems.append("pull request is a draft")
    if head_sha is not None and not check_runs:
        # No check has reported on this head. An empty rollup is not green CI;
        # it is a head nothing has verified (the round ledger can name it
        # before its CI runs).
        problems.append("no check runs on this head; CI has not reported")

    latest: dict[tuple[str, str], dict] = {}
    synthetic: list[dict] = []
    for entry in check_runs or []:
        if entry.get("_synthetic"):
            # The synthetic combined-status aggregate from status_entries is
            # not a run; keep it out of dedupe so a same-named real context
            # can never hide an unexplained page-level failure.
            synthetic.append(entry)
            continue
        app = _app(entry)
        key = (_name(entry), app)
        if key not in latest or _run_key(entry) >= _run_key(latest[key]):
            latest[key] = entry

    for entry in [*latest.values(), *synthetic]:
        name = _name(entry)
        status = _status(entry)
        conclusion = _conclusion(entry)
        app = _app(entry)

        # A name match alone does not make a check a bot verdict: provenance
        # decides, so a forged job name is reported rather than trusted.
        name_says_coderabbit = "coderabbit" in name.lower()
        looks_like_coderabbit = name_says_coderabbit or app == CODERABBIT_APP

        # Legacy commit statuses carry their state in `conclusion` here, and
        # `state: pending` is the only unfinished marker they have.
        if status in UNFINISHED or conclusion in UNFINISHED:
            problems.append(f"check not finished: {name} (status={status or conclusion})")
            continue
        if conclusion in FAILING or conclusion in STALE:
            # The CodeRabbit leg owns its own failures below, across names.
            if app != CODERABBIT_APP:
                problems.append(f"check failed: {name} ({conclusion})")
            continue
        if looks_like_coderabbit and app != CODERABBIT_APP:
            # The machine gate does not prove the owner's standing review, so
            # a missing or skipped CodeRabbit run never blocks here; a run
            # claiming the name without
            # the bot's app provenance is forged and does.
            if app:
                problems.append(
                    f"{name} check comes from app '{app}', not '{CODERABBIT_APP}'; "
                    "a matching name is not a bot verdict"
                )
            else:
                problems.append(
                    f"{name} check has no app provenance; "
                    "a matching name is not a bot verdict"
                )

    problems.extend(_coderabbit_problems(check_runs))

    if head_sha is not None:
        if qodo_commit != head_sha and not qodo_no_review:
            named = qodo_commit[:8] if qodo_commit else "none"
            problems.append(
                f"Qodo review is on {named} != head {head_sha[:8]}; "
                "wait for its re-review, record `Qodo: no review on <head>` "
                "(same-repo), or pass --allow-no-qodo-review (fork)"
            )

    section = bot_section(body)
    if section is None:
        problems.append(
            "PR body has no '## Bot review (gate)' section; the attestation boxes are required"
        )
    else:
        checked, unchecked = section
        unchecked_text = [box.casefold() for box in unchecked]
        for label, needle in REQUIRED_BOXES.items():
            needles = (needle,) if isinstance(needle, str) else needle
            if any(_box_satisfies(box, n) for n in needles for box in checked):
                continue
            if not any(n in box for n in needles for box in unchecked_text):
                problems.append(f"bot-review attestation missing: {label}")
        for box in unchecked:
            problems.append(f"bot-review box unchecked: {box}")
    if unresolved_threads is not None and unresolved_threads > 0:
        problems.append(f"unresolved review threads: {unresolved_threads}")
    if head_sha is not None and ledger_required:
        if not ledger_head:
            problems.append(
                "no round-ledger comment names this head; refresh it "
                "(gh workflow run round-ledger.yml -f pr=<n>)"
            )
        elif ledger_head != head_sha:
            problems.append(
                f"round-ledger head {ledger_head[:8]} != PR head {head_sha[:8]}; "
                "refresh the ledger"
            )
    return problems


def status_entries(pages: list[dict]) -> list[dict]:
    """Flatten paginated commit-status pages into entries ``evaluate`` understands.

    The endpoint caps contexts per page, so every page is merged. A page-level
    ``state`` is surfaced as a synthetic entry only when real contexts exist and
    none of them explains a non-success verdict: GitHub reports
    ``state: "pending"`` for a commit with no statuses at all, which is not an
    unfinished check run.
    """
    statuses: list[dict] = []
    combined: list[str] = []
    for page in pages:
        statuses.extend(page.get("statuses") or [])
        state = str(page.get("state") or "").upper()
        if state and state != "SUCCESS":
            combined.append(state)
    if not combined or not statuses:
        return statuses
    explained = any(
        str(item.get("state") or "").upper() in {"FAILURE", "ERROR", "PENDING"} for item in statuses
    )
    if not explained:
        statuses.append({"context": "combined status", "state": combined[0], "_synthetic": True})
    return statuses


def _threads_page(page: object, seen_cursors: set[str]) -> tuple[int, str | None]:
    """Validate one reviewThreads page; return (unresolved count, next cursor).

    Raises RuntimeError on any malformed shape so main reports the documented
    fetch-failure exit code instead of hanging or crashing with a traceback.
    """
    try:
        conn = page["data"]["repository"]["pullRequest"]["reviewThreads"]  # type: ignore[index]
    except (KeyError, TypeError) as exc:
        raise RuntimeError(f"malformed reviewThreads page: {exc}") from exc
    if not isinstance(conn, dict):
        raise RuntimeError("malformed reviewThreads page: connection is not an object")
    nodes = conn.get("nodes")
    if not isinstance(nodes, list):
        raise RuntimeError("malformed reviewThreads page: nodes is not a list")
    unresolved = 0
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("isResolved"), bool):
            raise RuntimeError("malformed reviewThreads page: node without boolean isResolved")
        unresolved += 0 if node["isResolved"] else 1
    info = conn.get("pageInfo")
    if not isinstance(info, dict) or not isinstance(info.get("hasNextPage"), bool):
        raise RuntimeError("malformed reviewThreads page: pageInfo.hasNextPage is not boolean")
    if not info["hasNextPage"]:
        return unresolved, None
    cursor = info.get("endCursor")
    if not isinstance(cursor, str) or not cursor or cursor in seen_cursors:
        raise RuntimeError("malformed reviewThreads page: missing or repeated endCursor")
    seen_cursors.add(cursor)
    return unresolved, cursor


def _select_ledger(comments: list[dict]) -> tuple[str | None, str]:
    """(head, manual text) from the same workflow-owned ledger comment.

    Uses the first github-actions[bot] comment carrying the ledger marker that
    yields a valid generated head. Only text between the auto markers names the
    head, and the manual section is read from that same comment: a stale
    duplicate must not supply a waiver for a head it does not own.
    """
    for comment in comments:
        author = str((comment.get("user") or {}).get("login") or "")
        body_text = str(comment.get("body") or "")
        if author != "github-actions[bot]" or "<!-- round-ledger -->" not in body_text:
            continue
        start = body_text.find("<!-- round-ledger:auto:start -->")
        end = body_text.find("<!-- round-ledger:auto:end -->")
        if start < 0 or end < 0 or end < start:
            continue
        match = re.search(r"- head: `([0-9a-f]{40})`", body_text[start:end])
        if match:
            _, marker, manual = body_text.partition("<!-- round-ledger:manual -->")
            return match.group(1), manual if marker else ""
    return None, ""


def _ledger_head(comments: list[dict]) -> str | None:
    """Head SHA from the workflow-owned ledger comment's generated block."""
    return _select_ledger(comments)[0]


def _outside_fenced_blocks(text: str) -> str:
    """Drop fenced code blocks so an example cannot act as a directive.

    Tracks the opener's character and length: a nested shorter fence inside a
    longer block is content, not a closer, matching how Markdown renders it.
    """
    kept: list[str] = []
    fence: tuple[str, int] | None = None
    for line in text.splitlines():
        # ASCII space/tab indentation only, matching CommonMark/GitHub
        # fence rules: widening to Unicode whitespace (\s) diverges from
        # what reviewers see rendered (NBSP-indented fences are plain text
        # on GitHub, in both directions). Gate-visible == rendered-visible.
        marker = re.match(r"^[ \t]*(`{3,}|~{3,})[ \t]*(\S.*)?$", line)
        if fence is None:
            if marker:
                fence = (marker.group(1)[0], len(marker.group(1)))
                continue
            kept.append(line)
            continue
        if (
            marker
            and marker.group(1)[0] == fence[0]
            and len(marker.group(1)) >= fence[1]
            and not (marker.group(2) or "")
        ):
            fence = None
    return "\n".join(kept)


def _ledger_no_qodo(head: str, comments: list[dict]) -> bool:
    """True when the ledger's manual section records `Qodo: no review on <head>`.

    The waiver must be a standalone top-level line, outside code blocks, in the
    same ledger comment that names this head. A quotation, an indented or
    fenced example, or a triage row does not waive the Qodo coverage leg.
    """
    if not head:
        return False
    ledger_head, manual = _select_ledger(comments)
    if ledger_head != head:
        return False
    pattern = re.compile(
        rf"^[-*]?[ \t]*Qodo:[ \t]*no review on[ \t]*`?{re.escape(head)}`?[ \t]*$",
        re.IGNORECASE | re.MULTILINE,
    )
    return bool(pattern.search(_outside_fenced_blocks(manual)))


def _ledger_applies(head_repo: str | None, repo: str) -> bool:
    """The ledger workflow only publishes for same-repo PRs (never forks).

    GitHub owner/repo names are case-insensitive, so compare casefolded.
    """
    return head_repo is not None and head_repo.casefold() == repo.casefold()


def _check_runs_url(repo: str, sha: str) -> str:
    """Check-runs endpoint with full history.

    The API defaults to ``filter=latest``, which hides a superseded failed run
    behind a newer skipped retry; the gate's own ordering needs every run.
    """
    return f"repos/{repo}/commits/{sha}/check-runs?per_page=100&filter=all"


def _eligibility(snapshot: dict, head: str) -> tuple[str | None, str | None]:
    """Merge-button facts from a live snapshot, bound to the evaluated head.

    GitHub recomputes them asynchronously (UNKNOWN is common right after a
    push), so callers treat only BLOCKED/DIRTY/BEHIND as problems.
    """
    live = str(snapshot.get("headRefOid") or "")
    if live and live != head:
        raise RuntimeError(
            f"head moved during evaluation ({head[:8]} -> {live[:8]}); rerun the gate"
        )
    merge_state = str(snapshot.get("mergeStateStatus") or "") or None
    review_decision = str(snapshot.get("reviewDecision") or "") or None
    return merge_state, review_decision


def _pr_association(entry: dict, pr: int) -> bool | None:
    """Whether the check run is tied to this pull request.

    Returns True when the PR is listed, False when other PRs are listed but
    not this one, and None when GitHub gives no association metadata (fork
    branches report an empty array). A commit can be the head of several pull
    requests, so only a positive mismatch excludes a run; unknown association
    is kept and never treated as a clean verdict.
    """
    links = entry.get("pull_requests")
    if isinstance(links, list) and links:
        return any(isinstance(link, dict) and link.get("number") == pr for link in links)
    # Empty metadata (fork branches): the run's own details link can still name
    # the PR. Only a positive match counts; no link stays unknown.
    match = re.search(r"/pulls?/(\d+)(?:[/?]|$)", str(entry.get("details_url") or ""))
    if match:
        return int(match.group(1)) == pr
    return None


def fetch(
    pr: int, repo: str
) -> tuple[
    list[dict], str, int, str | None, str | None, str | None, bool, bool, str, bool,
    str | None, str | None,
]:
    """Read the head's check runs and the PR body through `gh`."""
    view = subprocess.run(
        ["gh", "pr", "view", str(pr), "--repo", repo, "--json", "headRefOid,body,mergeStateStatus,reviewDecision"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    if view.returncode != 0:
        raise RuntimeError((view.stderr or view.stdout).strip()[:400])
    meta = json.loads(view.stdout)

    sha = meta.get("headRefOid") or ""
    if not sha:
        raise RuntimeError("could not resolve the pull request head")

    def gh_json(args: list[str]) -> object:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout).strip()[:400])
        return json.loads(proc.stdout)

    # The five reads below are independent: issue them together and wait once.
    def fetch_threads() -> int:
        owner, _, repo_name = repo.partition("/")
        unresolved = 0
        cursor = ""
        seen_cursors: set[str] = set()
        threads_query = (
            "query($owner:String!,$repo:String!,$pr:Int!,$cursor:String){"
            "repository(owner:$owner,name:$repo){pullRequest(number:$pr){"
            "reviewThreads(first:100,after:$cursor){"
            "pageInfo{hasNextPage endCursor}nodes{isResolved}}}}}"
        )
        for _ in range(100):
            args = [
                "gh", "api", "graphql", "-f", f"query={threads_query}",
                "-F", f"owner={owner}", "-F", f"repo={repo_name}", "-F", f"pr={pr}",
            ]
            if cursor:
                args += ["-F", f"cursor={cursor}"]
            count, next_cursor = _threads_page(gh_json(args), seen_cursors)
            unresolved += count
            if next_cursor is None:
                return unresolved
            cursor = next_cursor
        raise RuntimeError("reviewThreads pagination exceeded 100 pages")

    with ThreadPoolExecutor(max_workers=4) as pool:
        runs_future = pool.submit(
            gh_json, ["gh", "api", "--paginate", "--slurp", _check_runs_url(repo, sha)]
        )
        status_future = pool.submit(
            gh_json,
            ["gh", "api", "--paginate", "--slurp", f"repos/{repo}/commits/{sha}/status?per_page=100"],
        )
        threads_future = pool.submit(fetch_threads)
        comments_future = pool.submit(
            gh_json,
            ["gh", "api", "--paginate", "--slurp", f"repos/{repo}/issues/{pr}/comments?per_page=100"],
        )
        pages = runs_future.result()
        status_obj = status_future.result()
        unresolved = threads_future.result()
        comments_obj = comments_future.result()

    # Eligibility is read AFTER the batch: a PR can close, turn into a draft or
    # move its head while the other reads are in flight, and .result() would
    # only replay a cached response.
    pull_obj = gh_json(["gh", "api", f"repos/{repo}/pulls/{pr}"])

    # Check runs paginate at 30 by default; `--slurp` keeps one array of pages.
    if isinstance(pages, dict):
        pages = [pages]
    runs: list[dict] = []
    for page in pages:
        runs.extend(page.get("check_runs") or [])
    associated: list[dict] = []
    for entry in runs:
        if _app(entry) == CODERABBIT_APP:
            association = _pr_association(entry, pr)
            if association is False:
                continue
            if association is None:
                entry = {**entry, "_pr_ambiguous": True}
        associated.append(entry)
    runs = associated

    status_pages: list[dict] = status_obj if isinstance(status_obj, list) else [status_obj]

    comment_pages: list[list[dict]] = comments_obj if isinstance(comments_obj, list) else [comments_obj]  # type: ignore[assignment]
    comments = [c for page in comment_pages for c in (page or [])]
    ledger_head = _ledger_head(comments)
    qodo_commit = _latest_qodo_commit(comments, repo)
    qodo_no_review = _ledger_no_qodo(sha, comments)

    pull: dict = pull_obj if isinstance(pull_obj, dict) else {}
    try:
        head_repo_obj = pull["head"]["repo"]
        head_repo = str(head_repo_obj["full_name"]) if isinstance(head_repo_obj, dict) else None
    except (KeyError, TypeError) as exc:
        raise RuntimeError(f"unexpected pull response: {exc}") from exc
    # Read eligibility from the last live read, not the first: a PR can close or
    # turn into a draft while the other reads are in flight.
    head_obj = pull.get("head")
    live_head = head_obj.get("sha") if isinstance(head_obj, dict) else None
    if live_head and live_head != sha:
        raise RuntimeError(
            f"head moved during evaluation ({sha[:8]} -> {str(live_head)[:8]}); rerun the gate"
        )
    # GitHub reports a merged PR as state=closed plus a separate merged flag.
    pr_state = "merged" if pull.get("merged") else str(pull.get("state") or "")
    is_draft = bool(pull.get("draft"))
    ledger_required = _ledger_applies(head_repo, repo)
    if not ledger_required:
        ledger_head = None

    # Merge-button facts are read from a final live snapshot, never from the
    # first read: a reviewer can request changes, or GitHub can block the
    # merge, while the other reads are in flight without the head moving.
    live = gh_json(
        [
            "gh", "pr", "view", str(pr), "--repo", repo,
            "--json", "headRefOid,mergeStateStatus,reviewDecision",
        ]
    )
    merge_state, review_decision = _eligibility(live if isinstance(live, dict) else {}, sha)


    return (
        runs + status_entries(status_pages),
        meta.get("body") or "",
        unresolved,
        ledger_head,
        sha,
        qodo_commit,
        qodo_no_review,
        ledger_required,
        pr_state,
        is_draft,
        merge_state,
        review_decision,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("pr", type=int, help="pull request number")
    ap.add_argument("--repo", default="iap/pstack-hermes", help="owner/name (default: this project)")
    ap.add_argument("--json", dest="runs_file", default="", help="read check runs from a file")
    ap.add_argument("--body-file", default="", help="read the PR body from a file")
    ap.add_argument(
        "--allow-incomplete",
        action="store_true",
        help="allow offline --json/--body-file mode to report clean without live bot state",
    )
    ap.add_argument(
        "--allow-no-qodo-review",
        action="store_true",
        help="maintainer override after the bounded Qodo wait (fork PRs have no ledger)",
    )
    args = ap.parse_args(argv)

    if bool(args.runs_file) != bool(args.body_file):
        print("merge-gate: --json and --body-file must be used together", file=sys.stderr)
        return 2
    offline = bool(args.runs_file and args.body_file)

    try:
        if offline:
            runs = json.loads(Path(args.runs_file).read_text(encoding="utf-8"))
            if not isinstance(runs, list) or not all(isinstance(e, dict) for e in runs):
                print(
                    "merge-gate: --json must be a JSON array of check-run objects",
                    file=sys.stderr,
                )
                return 2
            body = Path(args.body_file).read_text(encoding="utf-8")
            unresolved_threads = None
            ledger_head = None
            head_sha = None
            qodo_commit = None
            qodo_no_review = False
            ledger_required = False
            pr_state = None
            is_draft = False
            merge_state = None
            review_decision = None
        else:
            (
                runs,
                body,
                unresolved_threads,
                ledger_head,
                head_sha,
                qodo_commit,
                qodo_no_review,
                ledger_required,
                pr_state,
                is_draft,
                merge_state,
                review_decision,
            ) = fetch(args.pr, args.repo)
    except (OSError, RuntimeError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(f"merge-gate: cannot read PR #{args.pr}: {exc}", file=sys.stderr)
        return 2

    qodo_no_review = qodo_no_review or args.allow_no_qodo_review
    problems = evaluate(
        runs,
        body,
        unresolved_threads=unresolved_threads,
        ledger_head=ledger_head,
        head_sha=head_sha,
        qodo_commit=qodo_commit,
        qodo_no_review=qodo_no_review,
        ledger_required=ledger_required,
        pr_state=pr_state,
        is_draft=is_draft,
        merge_state=merge_state,
        review_decision=review_decision,
    )
    if offline and not args.allow_incomplete:
        problems.append(
            "offline mode: CodeRabbit review head, Qodo artifact, threads, and "
            "round ledger were not checked; rerun online or pass --allow-incomplete"
        )
    if not problems:
        if offline:
            print(f"PR #{args.pr}: offline check-run/body subset is clean (incomplete)")
        else:
            print(f"PR #{args.pr}: machine-checkable merge gate is clean")
            print("  still human: Qodo triage, local gates")
            has_coderabbit_run = any(_app(e) == CODERABBIT_APP for e in runs)
            if has_coderabbit_run and not _coderabbit_verdict_present(runs):
                print(
                    "  CodeRabbit: no clean verdict on this head "
                    "(skipped/neutral/no-op). If a review was requested, follow "
                    "the recovery path in docs/agent/bot-reviews.md.",
                    file=sys.stderr,
                )
        return 0

    print(f"PR #{args.pr}: MERGE BLOCKED", file=sys.stderr)
    for problem in problems:
        print(f"  - {problem}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
