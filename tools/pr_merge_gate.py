#!/usr/bin/env python3
"""Pre-merge gate for the bot-review contract (docs/agent/bot-reviews.md).

Green CI is not the merge gate. The repository requires all of:

- every automatic reviewer's finding fixed or answered with evidence (Qodo and
  Greptile; the machine gate does not prove the owner's one standing
  CodeRabbit review, but when one ran, its findings are triaged like theirs);
- every review thread resolved;
- CI green, local gates passing.

This tool checks the machine-readable half: the check runs (CI green, no
failed or unfinished run, CodeRabbit and Greptile runs provenance-checked),
the head named by the latest Qodo review comment (marker and repo-scoped
commit link), a successful Greptile check on the head, a clean non-no-op
CodeRabbit review run on the current head unless the PR is bot-authored or an
accepted same-repo stale disposition / fork evidence applies, the number of
CodeRabbit review requests (a rate-limit/skip reply CodeRabbit later edited
into its review summary still discounts its attempt, via the comment's
earliest edit-history body), the unchecked boxes in the PR
body's ``## Bot review (gate)`` section, unresolved review threads, and that
the round-ledger comment names the current head
(same-repo PRs only; the ledger workflow does not publish for forks). Bot
triage decisions and local gates stay human - the tool never claims they are
done, only that nothing machine-visible blocks the merge.

Provenance matters: a check *named* CodeRabbit proves nothing, because a
PR-controlled workflow can publish a job with that name. The verdict is only
counted when GitHub reports the check run's app as ``coderabbitai``.

Usage::

    python tools/pr_merge_gate.py 203
    python tools/pr_merge_gate.py 203 --repo iap/pstack
    python tools/pr_merge_gate.py 203 --json check-runs.json --body-file body.md
    python tools/pr_merge_gate.py 203 --json check-runs.json --body-file body.md --allow-incomplete
    python tools/pr_merge_gate.py 203 --preview

--preview is read-only: it reports the required CodeRabbit mode (full only
for a release diff), prior attempts, ledger state and the next safe
action. It never posts, retries, waives, resolves or merges.

Exit codes: 0 clean; 1 blocked; 2 the gate could not run.
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import subprocess
import sys
from collections.abc import Callable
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
# Bot A is a provider SET (Qodo + Greptile): every provider must be clean or
# waived. Greptile's app slug is the only trustworthy identity for its check.
GREPTILE_APP = "greptile-apps"
GREPTILE_LOGINS = frozenset({"greptile-apps[bot]"})
GREPTILE_CHECK_NAME = "Greptile Review"
# The single standing CodeRabbit trigger is a WHOLE-COMMENT command. Matching
# the whole visible body (not a substring) keeps a quoted or fenced example out
# of the count. Bot logins are excluded separately: their summaries quote it.
CODERABBIT_TRIGGER_RE = re.compile(r"@coderabbitai\s+(?:full\s+)?review", re.IGNORECASE)
CODERABBIT_RATE_LIMIT_RE = re.compile(
    r"review limit reached|rate limit reached|rate limit exceeded"
    r"|next included review available",
    re.IGNORECASE,
)
# A review summary quotes the gate's own rate-limit language, so it is never
# the quota reply that rejected a request.
CODERABBIT_SUMMARY_MARKER = "summarize by coderabbit.ai"
# The quota reply is posted in summary shape and carries BOTH markers, so this
# exact HTML comment wins over the summary check: it did reject the request.
# It must be the marker on its own line, outside fenced blocks - a summary that
# quotes it (e.g. while discussing this code) is not a quota reply.
CODERABBIT_RATE_LIMITED_MARKER = (
    "<!-- This is an auto-generated comment: rate limited by coderabbit.ai -->"
)
# A skipped-review reply proves the request consumed no review. It comes in two
# shapes: a walkthrough summary with this exact marker on its own line (which
# also carries the summary marker), and a short reply with only the banner
# ("Incremental review skipped."). A summary that merely mentions a skip is
# not a skip reply.
CODERABBIT_SKIP_MARKER = (
    "<!-- This is an auto-generated comment: skip review by coderabbit.ai -->"
)
CODERABBIT_SKIP_RE = re.compile(r"\breview (?:was )?skipped\b", re.IGNORECASE)
# Exact bot identity for the non-consuming notices: a human login that merely
# starts with "coderabbit" must not discount a spent request.
CODERABBIT_LOGINS = frozenset({"coderabbitai[bot]"})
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
    "Greptile findings triaged": "greptile findings triaged",
    # One CodeRabbit attestation; it attests triage, never approval - live
    # checks carry the truth either way.
    "CodeRabbit feedback triaged": "coderabbit feedback triaged",
    "all Bot A + Bot B threads resolved": "review threads resolved",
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


_FENCE_RE = re.compile(r"^( *)(`{3,}|~{3,})[ \t]*(\S.*)?$")
_LIST_ITEM_RE = re.compile(r"^( *)([-*+]|\d{1,9}[.)])( +)(\S.*)?$")
# A thematic break wins over a list item: `- - -` is a rule, not a bullet.
# The markers must all be the same character.
_THEMATIC_RE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
# Blocks that cannot be a lazy paragraph continuation, so they end a list item.
# `<` only counts for HTML block starts (CommonMark type 1-7, tag names
# case-insensitive): an inline tag such as <em> continues a paragraph instead
# of ending the list.
_BLOCK_START_RE = re.compile(
    r"^ {0,3}(?:#{1,6}(?:[ \t]|$)|>|(?:[-*+]|\d{1,9}[.)])[ \t]"
    r"|([-*_])(?:[ \t]*\1){2,}[ \t]*$|`{3,}|~{3,}"
    r"|<(?:!--|\?|!|/?(?:address|article|aside|base|basefont|blockquote|body"
    r"|caption|center|col|colgroup|dd|details|dialog|dir|div|dl|dt|fieldset"
    r"|figcaption|figure|footer|form|frame|frameset|h[1-6]|head|header|hr|html"
    r"|iframe|legend|li|link|main|menu|menuitem|nav|noframes|ol|optgroup|option"
    r"|p|param|search|section|summary|table|tbody|td|tfoot|th|thead|title|tr"
    r"|track|ul|script|pre|style|textarea)\b))",
    re.IGNORECASE,
)


def _strip_comments(line: str, in_comment: bool) -> tuple[str, bool]:
    """One line with HTML comments removed; inline code spans stay literal."""
    out: list[str] = []
    i = 0
    while i < len(line):
        if in_comment:
            end = line.find("-->", i)
            if end < 0:
                return "".join(out), True
            i = end + 3
            in_comment = False
            continue
        if line.startswith("<!--", i):
            in_comment = True
            i += 4
            continue
        ticks = re.match(r"`+", line[i:])
        if ticks:
            run = ticks.group(0)
            close = line.find(run, i + len(run))
            if close < 0:
                # An unmatched run is literal text, not a code span: keep
                # scanning so a later comment opener is still seen.
                out.append(run)
                i += len(run)
                continue
            out.append(line[i:close + len(run)])
            i = close + len(run)
            continue
        out.append(line[i])
        i += 1
    return "".join(out), in_comment


def _visible_markdown(text: str) -> str:
    """Text GitHub renders: HTML comments removed outside fenced and inline code.

    An unterminated comment outside code hides the rest of the body, as it does
    when rendered. This is a line scanner, not a full CommonMark parser: it
    tracks fences (including list-nested ones), inline code spans within a line,
    and HTML comments.
    """
    kept: list[str] = []
    fence: tuple[str, int] | None = None
    list_indent: int | None = None
    pending_blank = False
    in_comment = False
    for line in (text or "").splitlines():
        indent = len(line) - len(line.lstrip(" "))
        thematic = _THEMATIC_RE.match(line)
        item = None if thematic else _LIST_ITEM_RE.match(line)
        if not line.strip():
            pending_blank = True
            kept.append(line)
            continue
        if (
            indent < (list_indent or 0)
            and not item
            and (pending_blank or _BLOCK_START_RE.match(line))
        ):
            # A blank line or a new block (e.g. a heading) ends the list; a lazy
            # paragraph continuation does not, and a later four-space fence is
            # still list content there.
            list_indent = None
        pending_blank = False
        if thematic and indent < (list_indent or 0):
            # A rule inside the item keeps the list; an unindented one ends it.
            list_indent = None
        if item:
            list_indent = len(item.group(1)) + len(item.group(2)) + len(item.group(3))
        marker = _FENCE_RE.match(line)
        if fence is not None:
            kept.append(line)
            if (
                marker
                and marker.group(2)[0] == fence[0]
                and len(marker.group(2)) >= fence[1]
                and not (marker.group(3) or "")
            ):
                fence = None
            continue
        if (
            not in_comment
            and marker
            and not (marker.group(2)[0] == "`" and "`" in (marker.group(3) or ""))
            and (
                indent <= 3
                or (
                    list_indent is not None
                    and list_indent <= indent <= list_indent + 3
                )
            )
        ):
            fence = (marker.group(2)[0], len(marker.group(2)))
            kept.append(line)
            continue
        visible, in_comment = _strip_comments(line, in_comment)
        kept.append(visible)
    return "\n".join(kept)


def _rate_limit_notice(comment: dict) -> bool:
    """True for CodeRabbit's own quota reply, never for a review summary."""
    if _login(comment) not in CODERABBIT_LOGINS:
        return False
    body = str(comment.get("body") or "")
    outside = _outside_fenced_blocks(body)
    if any(line.strip() == CODERABBIT_RATE_LIMITED_MARKER for line in outside.splitlines()):
        return True
    if CODERABBIT_SUMMARY_MARKER in body:
        return False
    return bool(CODERABBIT_RATE_LIMIT_RE.search(outside))


def _skip_notice(comment: dict) -> bool:
    """True for CodeRabbit's own skipped-review reply, never a review summary."""
    if _login(comment) not in CODERABBIT_LOGINS:
        return False
    body = str(comment.get("body") or "")
    outside = _outside_fenced_blocks(body)
    if any(line.strip() == CODERABBIT_SKIP_MARKER for line in outside.splitlines()):
        # The walkthrough shape carries both the summary and skip markers, so
        # the exact skip marker wins over the summary marker.
        return True
    if CODERABBIT_SUMMARY_MARKER in body:
        return False
    return bool(CODERABBIT_SKIP_RE.search(outside))


def _non_consuming_notice(comment: dict) -> bool:
    """True when CodeRabbit refused the request without reviewing anything.

    CodeRabbit overwrites its rate-limit/skip reply with the successful
    review summary on the same comment, so a current-body check alone misses
    the refusal (#612). When fetch annotated the comment with its earliest
    edit-history body, that body is matched too, under the same rules. A
    comment whose decisive edit history could not be read raises instead of
    guessing; _trigger_state defers that raise until the attribution window
    ends without a verified notice, and main turns it into the could-not-run
    exit, never a discount.
    """
    if _rate_limit_notice(comment) or _skip_notice(comment):
        return True
    earliest = comment.get("_earliest_body")
    if isinstance(earliest, str) and earliest != str(comment.get("body") or ""):
        original = {**comment, "body": earliest}
        if _rate_limit_notice(original) or _skip_notice(original):
            return True
    if comment.get("_edit_history_unreadable"):
        raise RuntimeError(
            f"CodeRabbit comment {comment.get('id')} was edited and its edit "
            "history is unreadable; cannot prove whether it was a "
            "rate-limit/skip notice"
        )
    return False


def _trigger_state(comments: list[dict]) -> tuple[int, int]:
    """(attempts, spent) for CodeRabbit review requests.

    A request is a WHOLE-COMMENT command from a human account; bot comments are
    excluded because their summaries quote the command. ``attempts`` counts
    every request; ``spent`` discounts one followed by a CodeRabbit rate-limit
    or skip notice before the next request, because that attempt consumed no
    review.
    The contract allows one trigger plus at most one retry, so both numbers are
    gated: attempts <= 2 and spent <= 1.

    The notice must also be attributable: a reply that arrives after another
    human comment (e.g. the free ``@coderabbitai rate limit`` probe) is not a
    rejection of this request, so it never discounts it.

    A notice overwritten by a later successful summary still counts: fetch
    annotates edited CodeRabbit comments with their earliest edit-history
    body (#612), and the matchers read that body under the same rules.
    """
    ordered = sorted(
        comments,
        key=lambda c: (str(c.get("created_at") or ""), int(c.get("id") or 0)),
    )
    triggers: list[int] = []
    for index, comment in enumerate(ordered):
        login = _login(comment)
        if not login or login.endswith("[bot]"):
            continue
        visible = _outside_fenced_blocks(
            _visible_markdown(str(comment.get("body") or ""))
        ).strip()
        if CODERABBIT_TRIGGER_RE.fullmatch(visible):
            triggers.append(index)
    spent = 0
    for pos, index in enumerate(triggers):
        end = triggers[pos + 1] if pos + 1 < len(triggers) else len(ordered)
        non_consuming = False
        unreadable: RuntimeError | None = None
        for c in ordered[index + 1:end]:
            login = _login(c)
            try:
                notice = _non_consuming_notice(c)
            except RuntimeError as exc:
                # Edit history unreadable: remember it, but keep scanning -
                # a later reply in this window may still prove the refusal.
                unreadable = unreadable or exc
                continue
            if notice:
                non_consuming = True
                break
            if login and not login.endswith("[bot]"):
                # A human comment intervened (e.g. the free quota probe), so a
                # later notice cannot be attributed to this request.
                break
        if unreadable is not None and not non_consuming:
            raise unreadable
        if not non_consuming:
            spent += 1
    return len(triggers), spent


# CodeRabbit posts its rate-limit/skip reply as a comment body and later
# overwrites that same comment with the successful review summary, so the
# refusal survives only in the comment's edit history (#612). GraphQL
# ``userContentEdits`` is the only source for prior bodies (REST exposes
# none); each node's ``diff`` is the full body snapshot after that edit, and
# the creation node - present only when ``includesCreatedEdit`` - carries the
# original body. Anything else is treated as unreadable, never guessed.
_CR_EDITS_QUERY = (
    "query($id:ID!,$cursor:String){node(id:$id){... on IssueComment{"
    "fullDatabaseId createdAt includesCreatedEdit "
    "userContentEdits(first:100,after:$cursor){"
    "pageInfo{hasNextPage endCursor}nodes{editedAt diff deletedAt}}}}}"
)


def _cr_edit_page(
    payload: object, expected_id: int, seen_cursors: set[str]
) -> tuple[list[dict], str | None, dict]:
    """Validate one userContentEdits page; return (nodes, next cursor, node facts).

    Raises RuntimeError on any malformed shape, mirroring _threads_page, so
    the caller can mark the comment's history unreadable instead of trusting
    a partial read.
    """
    try:
        node = payload["data"]["node"]  # type: ignore[index]
    except (KeyError, TypeError) as exc:
        raise RuntimeError(f"malformed userContentEdits page: {exc}") from exc
    if not isinstance(node, dict):
        raise RuntimeError("malformed userContentEdits page: node is not an object")
    # fullDatabaseId (BigInt, decimal string): databaseId is declared Int
    # and REST comment ids already exceed its range (8.26e9 on #610).
    if node.get("fullDatabaseId") != str(expected_id):
        raise RuntimeError("malformed userContentEdits page: fullDatabaseId mismatch")
    if not isinstance(node.get("includesCreatedEdit"), bool):
        raise RuntimeError("malformed userContentEdits page: includesCreatedEdit is not boolean")
    if not isinstance(node.get("createdAt"), str) or not node["createdAt"]:
        raise RuntimeError("malformed userContentEdits page: createdAt is not a string")
    conn = node.get("userContentEdits")
    if not isinstance(conn, dict):
        raise RuntimeError("malformed userContentEdits page: connection is not an object")
    nodes = conn.get("nodes")
    if not isinstance(nodes, list) or not all(
        isinstance(n, dict)
        and isinstance(n.get("editedAt"), str)
        and (n.get("diff") is None or isinstance(n.get("diff"), str))
        and (n.get("deletedAt") is None or isinstance(n.get("deletedAt"), str))
        for n in nodes
    ):
        raise RuntimeError("malformed userContentEdits page: nodes are malformed")
    info = conn.get("pageInfo")
    if not isinstance(info, dict) or not isinstance(info.get("hasNextPage"), bool):
        raise RuntimeError("malformed userContentEdits page: pageInfo.hasNextPage is not boolean")
    facts = {"includesCreatedEdit": node["includesCreatedEdit"], "createdAt": node["createdAt"]}
    if not info["hasNextPage"]:
        return nodes, None, facts
    cursor = info.get("endCursor")
    if not isinstance(cursor, str) or not cursor or cursor in seen_cursors:
        raise RuntimeError("malformed userContentEdits page: missing or repeated endCursor")
    seen_cursors.add(cursor)
    return nodes, cursor, facts


def _annotate_cr_edit_history(
    comments: list[dict], gh_json: Callable[[list[str]], object]
) -> list[dict]:
    """Annotate edited CodeRabbit comments with their earliest body, fail-closed.

    Only a CodeRabbit comment that was actually edited (``updated_at`` past
    ``created_at``) and whose current body is not already a notice needs its
    history; every other comment passes through untouched. A readable
    history sets ``_earliest_body``; anything else (no node id, GraphQL
    failure, malformed page, no creation edit, redacted earliest revision)
    sets ``_edit_history_unreadable``, which _non_consuming_notice turns
    into a could-not-run verdict only when the comment sits inside a
    trigger's attribution window.
    """
    annotated: list[dict] = []
    for comment in comments:
        if not isinstance(comment, dict) or _login(comment) not in CODERABBIT_LOGINS:
            annotated.append(comment)
            continue
        if _rate_limit_notice(comment) or _skip_notice(comment):
            annotated.append(comment)
            continue
        created_at = str(comment.get("created_at") or "")
        updated_at = str(comment.get("updated_at") or "")
        if not created_at or not updated_at or created_at == updated_at:
            annotated.append(comment)
            continue
        copy = {**comment, "_edit_history_unreadable": True}
        node_id = str(comment.get("node_id") or "")
        try:
            expected_id = int(comment.get("id") or 0)
        except (TypeError, ValueError):
            expected_id = 0
        if node_id and expected_id:
            try:
                edits: list[dict] = []
                facts: dict = {}
                cursor = ""
                seen_cursors: set[str] = set()
                for _ in range(100):
                    args = [
                        "gh", "api", "graphql", "-f", f"query={_CR_EDITS_QUERY}",
                        "-F", f"id={node_id}",
                    ]
                    if cursor:
                        args += ["-F", f"cursor={cursor}"]
                    page_nodes, next_cursor, facts = _cr_edit_page(
                        gh_json(args), expected_id, seen_cursors
                    )
                    edits.extend(page_nodes)
                    if next_cursor is None:
                        break
                    cursor = next_cursor
                else:
                    raise RuntimeError("userContentEdits pagination exceeded 100 pages")
                if facts.get("includesCreatedEdit") and edits:
                    earliest = min(edits, key=lambda e: str(e.get("editedAt") or ""))
                    # The creation node's editedAt is the comment's createdAt;
                    # without that anchor the oldest snapshot is not proven
                    # to be the body CodeRabbit first posted.
                    if (
                        earliest.get("editedAt") == facts.get("createdAt")
                        and earliest.get("deletedAt") is None
                        and isinstance(earliest.get("diff"), str)
                    ):
                        copy.pop("_edit_history_unreadable", None)
                        copy["_earliest_body"] = earliest["diff"]
            except (RuntimeError, json.JSONDecodeError, subprocess.SubprocessError):
                # Includes TimeoutExpired from a slow history lookup: the
                # comment stays unreadable and fails closed only if it ends
                # up decisive inside a trigger window.
                pass
        annotated.append(copy)
    return annotated


def _override_problem(
    ledger_required: bool,
    *,
    qodo: bool,
    greptile: bool,
    cr_reviewed_sha_misuse: bool = False,
) -> str | None:
    """Fork-only overrides must not bypass a same-repo PR's ledger waiver."""
    if cr_reviewed_sha_misuse:
        return (
            "--cr-reviewed-sha is only valid on a fork PR with "
            "--allow-stale-cr-review, naming a full 40-hex earlier head; "
            "same-repo PRs record the stale disposition in the ledger instead"
        )
    if not ledger_required or not (qodo or greptile):
        return None
    return (
        "fork overrides (--allow-no-qodo-review/--allow-no-greptile-review) are "
        "not allowed on same-repo PRs; record the per-provider ledger waiver instead"
    )


def _commit_links(text: str) -> list[tuple[str, str, str]]:
    """(owner, repo, sha) for every commit link, in order."""
    return [
        (match.group(1), match.group(2), match.group(3))
        for match in COMMIT_URL_RE.finditer(text or "")
    ]


_FORMER_REPO = "iap/pstack-hermes"  # renamed to iap/pstack 2026-12-25


def _same_repo_name(got: str, want: str) -> bool:
    """Case-insensitive repo equality, aliasing the pre-rename slug.

    Pre-rename Qodo comments link commits under the former slug; they
    certify the same repository and must keep counting. Other repos never
    match through the alias.
    """
    g, w = got.casefold(), want.casefold()
    if g == w:
        return True
    return {g, w} == {"iap/pstack", _FORMER_REPO}


def _owned(link: tuple[str, str, str], repo: str | None) -> bool:
    """True when the link's repository is the PR's (or no repo is known)."""
    if not repo or "/" not in repo:
        return True
    owner, _, name = repo.partition("/")
    return _same_repo_name(f"{link[0]}/{link[1]}", f"{owner}/{name}")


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
    visible = _outside_fenced_blocks(_visible_markdown(body))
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
    # Whole-phrase needle: "doctor" must not satisfy inside "doctorate".
    # (A ": no open findings" outcome note stays affirmative, per above.)
    return re.search(rf"(?<![\w-]){re.escape(needle.casefold())}(?![\w-])", box.casefold()) is not None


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


_PACKAGE_FILES = frozenset({"plugin.json", "README.md", "LICENSE", "NOTICE.md"})


def _is_package_file(path: str) -> bool:
    return path in _PACKAGE_FILES or path.startswith(("skills/", "config/"))


def _plugin_version(text: str | None) -> str | None:
    if not text:
        return None
    try:
        value = json.loads(text).get("version")
    except (ValueError, AttributeError):
        return None
    return str(value) if value else None


def _changelog_versions(text: str | None) -> list[str] | None:
    """Released versions in a changelog, or None when the text is unreadable.

    None is distinct from an empty changelog: an unread changelog cannot
    prove that a heading is new, so classification must stay unknown.
    """
    if text is None:
        return None
    return re.findall(r"^## \[([^\]]+)\]", text, re.MULTILINE)


def review_mode(
    old_version: str | None,
    new_version: str | None,
    base_changelog: str | None,
    head_changelog: str | None,
    changed_files: list[str],
) -> dict:
    """Required Bot B mode from the mechanical release definition.

    Full review is required only when the diff bumps ``plugin.json``'s
    version AND adds a matching ``## [X.Y.Z]`` changelog heading
    (docs/agent/bot-reviews.md). The mode is ``unknown`` - never a
    definitive command - when a version could not be read or a bump lacks
    its heading, because the documented rule is to ask the maintainer when
    the classification is unclear. Package changes without any bump are
    surfaced separately.
    """
    unknowns: list[str] = []
    if old_version is None:
        unknowns.append("base plugin.json version could not be read")
    if new_version is None:
        unknowns.append("head plugin.json version could not be read")
    bumped = bool(old_version and new_version and old_version != new_version)
    base_versions = _changelog_versions(base_changelog)
    head_versions = _changelog_versions(head_changelog)
    readability_unknown = bool(
        bumped and (base_versions is None or head_versions is None)
    )
    if readability_unknown:
        unknowns.append(
            "CHANGELOG.md could not be read on both sides; cannot prove the "
            "matching heading is new"
        )
    heading_added = bool(
        bumped
        and not readability_unknown
        and head_versions is not None
        and base_versions is not None
        and new_version in head_versions
        and new_version not in base_versions
    )
    if bumped and not heading_added and not readability_unknown:
        unknowns.append(
            f"version {old_version} -> {new_version} without a matching new "
            "changelog heading; release classification is ambiguous"
        )
    if (
        old_version is None
        or new_version is None
        or readability_unknown
        or (bumped and not heading_added)
    ):
        mode = "unknown"
    elif heading_added:
        mode = "full"
    else:
        mode = "incremental"
    package_changed = [p for p in changed_files if _is_package_file(p)]
    return {
        "mode": mode,
        "old_version": old_version,
        "new_version": new_version,
        "heading_added": heading_added,
        "bumped": bumped,
        "unversioned_package_files": package_changed if mode == "incremental" else [],
        "unknowns": unknowns,
    }


def _last_trigger_mode(comments: list[dict]) -> str | None:
    """The mode of the last whole-comment trigger request, from its own text.

    ``None`` when no trigger exists; the command is the only record of what
    the request assumed, so a later release classification change is
    detectable by comparing it with the current required mode.
    """
    ordered = sorted(
        comments,
        key=lambda c: (str(c.get("created_at") or ""), int(c.get("id") or 0)),
    )
    for comment in reversed(ordered):
        login = _login(comment)
        if not login or login.endswith("[bot]"):
            continue
        visible = _outside_fenced_blocks(
            _visible_markdown(str(comment.get("body") or ""))
        ).strip()
        if CODERABBIT_TRIGGER_RE.fullmatch(visible):
            return "full" if re.search(r"\bfull\b", visible, re.IGNORECASE) else "incremental"
    return None


def _ledger_bot_b_state(comments: list[dict], ledger_required: bool) -> str | None:
    """Last affirmative Bot B trigger state the ledger's manual record names.

    Returns "pending", "spent" or None. The ledger is the cross-session
    record: after a lost session a row can be the only trace that a review
    slot may already be reserved or spent. Only the manual section counts
    (the auto block's "no clean verdict" line is not a trigger state), and
    negated forms ("no pending", "not spent", "pending ... resolved") are
    ignored so the heuristic stays conservative.
    """
    if not ledger_required:
        return None
    _head, manual = _select_ledger(comments)
    if not manual:
        return None
    state: str | None = None
    for line in manual.splitlines():
        lowered = line.casefold()
        if "coderabbit" not in lowered and "bot b" not in lowered:
            continue
        if re.search(r"\b(?:no|not|never)\s+(?:pending|spent)\b", lowered):
            continue
        if re.search(r"\b(?:pending|spent)\b[^.]*\bresolved\b", lowered):
            continue
        if re.search(r"\bspent\b", lowered):
            state = "spent"
        elif re.search(r"\bpending\b", lowered):
            state = "pending"
    return state


def _coderabbit_review_verdict_present(check_runs: list[dict]) -> bool:
    """A clean CodeRabbit verdict from a review run, not pre-merge checks.

    ``_coderabbit_verdict_present`` accepts any successful CodeRabbit-app run;
    a standalone "pre-merge checks" success is not review coverage
    (docs/agent/bot-reviews.md), so it never counts as a verdict here.
    """
    runs = [
        entry
        for entry in check_runs or []
        if _app(entry) == CODERABBIT_APP
        and not entry.get("_synthetic")
        # Exclude before selecting the newest: a later pre-merge-checks run
        # must not hide an earlier successful review.
        and not re.search(r"pre.?merge", _name(entry), re.IGNORECASE)
    ]
    if not runs:
        return False
    return _coderabbit_success(max(runs, key=_run_key))


def _coderabbit_pending(check_runs: list[dict]) -> bool:
    """True when an unfinished CodeRabbit run is newer than the last conclusive one.

    Same rule as ``_coderabbit_problems``: a later SKIPPED or no-op run does
    not supersede a still-unfinished earlier run, so reading only the newest
    run would hide a pending review.
    """
    runs = [
        entry
        for entry in check_runs or []
        if _app(entry) == CODERABBIT_APP and not entry.get("_synthetic")
    ]
    if not runs:
        return False
    ordered = sorted(runs, key=_run_key)
    conclusive = [
        entry
        for entry in ordered
        if _coderabbit_success(entry) or _conclusion(entry) in FAILING | STALE
    ]
    last_conclusive = _run_key(conclusive[-1]) if conclusive else None
    for entry in ordered:
        if _status(entry) in UNFINISHED or _conclusion(entry) in UNFINISHED:
            if last_conclusive is None or _run_key(entry) > last_conclusive:
                return True
    return False


def _latest_coderabbit_status(check_runs: list[dict]) -> str | None:
    runs = [
        entry
        for entry in check_runs or []
        if _app(entry) == CODERABBIT_APP and not entry.get("_synthetic")
    ]
    if not runs:
        return None
    latest = max(runs, key=_run_key)
    return _status(latest) or _conclusion(latest) or None


def preview_lines(
    *,
    pr: int,
    head_sha: str | None,
    mode: dict,
    comments: list[dict],
    check_runs: list[dict],
    ledger_head: str | None,
    ledger_required: bool,
    bot_authored: bool,
    ledger_state: str | None = None,
    bot_a_ready: bool = True,
    unknowns: list[str] | tuple[str, ...] = (),
) -> list[str]:
    """Read-only preview lines: required mode, attempts, next safe action.

    Pure over already-fetched facts so tests need no network. An unsettled
    classification (unknown mode) or a pending ledger request never gets
    trigger advice - the documented rule is to reconcile with the
    maintainer first. A spent trigger with no verdict is ambiguous
    consumption (seat, changed head, or a miss) and escalates; a
    rate-limited or skipped attempt that consumed nothing
    (``spent < attempts``) keeps the one documented retry only while the
    required mode still matches what the earlier request assumed, after a
    capacity probe.
    """
    attempts, spent = _trigger_state(comments)
    verdict = _coderabbit_review_verdict_present(check_runs)
    pending = _coderabbit_pending(check_runs)
    latest = _latest_coderabbit_status(check_runs)
    last_mode = _last_trigger_mode(comments)
    trigger = (
        "@coderabbitai full review" if mode["mode"] == "full" else "@coderabbitai review"
    )
    lines = [
        f"PR #{pr} review preview (read-only; this tool posts nothing):",
        f"  head: {(head_sha or '?')[:8]}",
        f"  required mode: {mode['mode']} "
        f"(version {mode['old_version'] or '?'} -> {mode['new_version'] or '?'}; "
        f"changelog heading {'added' if mode['heading_added'] else 'not added'})",
        f"  CodeRabbit attempts: {attempts} (spent: {spent}); "
        f"verdict on this head: {'present' if verdict else 'none'}; "
        f"latest check: {latest or 'none'}",
    ]
    if not ledger_required:
        lines.append("  ledger: not required (fork PR)")
    elif ledger_head == head_sha and head_sha:
        lines.append("  ledger: names this head")
    elif ledger_head:
        lines.append(
            f"  ledger: names {ledger_head[:8]} != head; refresh it "
            "(gh workflow run round-ledger.yml -f pr=<n>)"
        )
    else:
        lines.append(
            "  ledger: none names this head; refresh it "
            "(gh workflow run round-ledger.yml -f pr=<n>)"
        )
    if mode["unversioned_package_files"]:
        joined = ", ".join(mode["unversioned_package_files"][:8])
        lines.append(
            f"  unversioned package changes (no version bump): {joined}"
        )
    for unknown in [*mode["unknowns"], *unknowns]:
        lines.append(f"  unknown: {unknown}")
    if bot_authored:
        action = (
            "Bot B is exempt for bot-authored PRs (no seat reserved); "
            "Bot A + CI carry the gate"
        )
    elif verdict:
        action = "do not trigger again; drain findings on the reviewed head"
    elif mode["mode"] == "unknown":
        action = (
            "reconcile with the maintainer before triggering; the required "
            "mode is not established from the readable evidence"
        )
    elif pending:
        action = "wait for the pending review; never re-send while pending/in_progress"
    elif ledger_state and (attempts == 0 or (spent == 0 and ledger_state == "pending")):
        action = (
            f"the ledger records a Bot B request as {ledger_state.upper()} but "
            "the visible comments do not settle it; the review slot may be "
            "spent - escalate to the maintainer instead of posting another "
            "request"
        )
    elif attempts == 0 and not bot_a_ready:
        action = (
            "wait for Bot A: the standing trigger is allowed only after every "
            "Bot A provider is clean or waived on this head"
        )
    elif attempts == 0:
        action = (
            f"post exactly one whole-comment trigger: {trigger} "
            "(probe capacity first with @coderabbitai rate limit; confirm Bot "
            "A findings are drained)"
        )
    elif attempts >= 2:
        action = "escalate to the maintainer; never post a third trigger"
    elif spent == 0 and not bot_a_ready:
        action = (
            "wait for Bot A before retrying: a push since the non-consuming "
            "request may have left Bot A without coverage on this head"
        )
    elif spent == 0 and last_mode is not None and last_mode != mode["mode"]:
        action = (
            f"the release classification changed since the last request "
            f"(it assumed {last_mode}, now {mode['mode']}); escalate to the "
            "maintainer instead of retrying"
        )
    elif spent == 0:
        action = (
            "the previous request was rate-limited or skipped without "
            "consuming a review; one retry is allowed - probe capacity "
            "(@coderabbitai rate limit) and wait out any ETA first"
        )
    else:
        action = (
            "a trigger was spent without a verdict on this head; treat "
            "consumption as ambiguous and escalate to the maintainer"
        )
    lines.append(f"  next safe action: {action}")
    return lines


def fetch_preview(pr: int, repo: str) -> list[str]:
    """Read live PR state for --preview. Read-only: every call is a GET."""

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

    pull = gh_json(["gh", "api", f"repos/{repo}/pulls/{pr}"])
    if not isinstance(pull, dict):
        raise RuntimeError("unexpected pull response")
    try:
        base_sha = str(pull["base"]["sha"])
        head_sha = str(pull["head"]["sha"])
        head_repo_obj = pull["head"].get("repo")
        head_repo = (
            str(head_repo_obj["full_name"]) if isinstance(head_repo_obj, dict) else None
        )
    except (KeyError, TypeError) as exc:
        raise RuntimeError(f"unexpected pull response: {exc}") from exc
    author_obj = pull.get("user")
    author = (
        str(author_obj.get("login") or "").casefold()
        if isinstance(author_obj, dict)
        else ""
    )
    bot_authored = author.endswith("[bot]")

    def content(path: str, ref: str, source_repo: str | None = None) -> str | None:
        # A fork head commit need not exist in the base repository, so head
        # reads go to the head repository when one is reported.
        try:
            obj = gh_json(
                ["gh", "api", f"repos/{source_repo or repo}/contents/{path}?ref={ref}"]
            )
        except RuntimeError:
            return None
        if not isinstance(obj, dict):
            return None
        raw = str(obj.get("content") or "")
        try:
            return base64.b64decode(raw).decode("utf-8", "replace")
        except ValueError:
            return None

    def flatten(payload: object) -> list[dict]:
        pages = payload if isinstance(payload, list) else [payload]
        return [e for page in pages for e in (page or []) if isinstance(e, dict)]

    changed_files = [
        str(e.get("filename") or "")
        for e in flatten(
            gh_json(
                ["gh", "api", "--paginate", "--slurp",
                 f"repos/{repo}/pulls/{pr}/files?per_page=100"]
            )
        )
    ]
    unknowns: list[str] = []
    if len(changed_files) >= 3000:
        unknowns.append("changed-file list may be truncated at the API cap")
    # Compare against the merge base, not the base tip: another release can
    # land on the base while this PR waits, and it is not part of this diff.
    # An unavailable merge base leaves classification unknown - the base tip
    # can differ from the branch point and would misclassify the mode.
    compare_sha: str | None = None
    try:
        compare = gh_json(["gh", "api", f"repos/{repo}/compare/{base_sha}...{head_sha}"])
        merge_base = compare.get("merge_base_commit") if isinstance(compare, dict) else None
        if isinstance(merge_base, dict) and merge_base.get("sha"):
            compare_sha = str(merge_base["sha"])
    except RuntimeError:
        pass
    if compare_sha is None:
        unknowns.append("merge base unavailable; the required mode is unknown")
    comments = flatten(
        gh_json(
            ["gh", "api", "--paginate", "--slurp",
             f"repos/{repo}/issues/{pr}/comments?per_page=100"]
        )
    )
    # Preview counts attempts/spent like the gate, so it reads the same
    # edit-history annotation (#612) before preview_lines runs.
    comments = _annotate_cr_edit_history(comments, gh_json)
    runs = load_check_runs(
        gh_json(
            ["gh", "api", "--paginate", "--slurp", _check_runs_url(repo, head_sha)]
        ),
        pr,
    )
    ledger_required = _ledger_applies(head_repo, repo)
    mode = review_mode(
        _plugin_version(content("plugin.json", compare_sha)) if compare_sha else None,
        _plugin_version(content("plugin.json", head_sha, head_repo)),
        content("CHANGELOG.md", compare_sha) if compare_sha else None,
        content("CHANGELOG.md", head_sha, head_repo),
        changed_files,
    )
    # Bot A readiness: the standing trigger is allowed only after every Bot A
    # provider is clean or waived on this head. Coverage, not findings
    # resolution, is what the gate can observe - the action text says so.
    qodo_ready = (
        _latest_qodo_commit(comments, repo) == head_sha
        or _ledger_no_review("Qodo", head_sha, comments)
        or bot_authored
    )
    greptile_ready = (
        _greptile_coverage(runs)
        or _ledger_no_review("Greptile", head_sha, comments)
        or bot_authored
    )
    # The reads above take time: a push can change the head and with it the
    # required mode. Reject a moved snapshot instead of advising on stale data.
    final = gh_json(["gh", "api", f"repos/{repo}/pulls/{pr}"])
    final_head = (
        str(final.get("head", {}).get("sha") or "") if isinstance(final, dict) else ""
    )
    if final_head and final_head != head_sha:
        raise RuntimeError(
            f"head moved during preview ({head_sha[:8]} -> {final_head[:8]}); rerun"
        )
    return preview_lines(
        pr=pr,
        head_sha=head_sha,
        mode=mode,
        comments=comments,
        check_runs=runs,
        ledger_head=_ledger_head(comments) if ledger_required else None,
        ledger_required=ledger_required,
        bot_authored=bot_authored,
        ledger_state=_ledger_bot_b_state(comments, ledger_required),
        bot_a_ready=qodo_ready and greptile_ready,
        unknowns=unknowns,
    )


def load_check_runs(payload: object, pr: int) -> list[dict]:
    """Flatten a check-runs page (or paginated list of pages) for one PR.

    Mirrors ``fetch``: a run tied to other pull requests is dropped, and one
    with no association metadata is kept but marked ambiguous.
    """
    pages = payload if isinstance(payload, list) else [payload]
    runs: list[dict] = []
    for page in pages:
        if not isinstance(page, dict):
            raise ValueError("check-runs response is not an object")
        items = page.get("check_runs")
        if not isinstance(items, list):
            raise ValueError("check-runs response has no check_runs list")
        for entry in items:
            if not isinstance(entry, dict):
                raise ValueError("check run is not an object")
            runs.append(entry)
    associated: list[dict] = []
    for entry in runs:
        if _app(entry) in {CODERABBIT_APP, GREPTILE_APP}:
            association = _pr_association(entry, pr)
            if association is False:
                continue
            if association is None:
                entry = {**entry, "_pr_ambiguous": True}
        associated.append(entry)
    return associated


def coderabbit_check_line(check_runs: list[dict]) -> str:
    """One-line CodeRabbit state for the round ledger, from the gate's own rules."""
    relevant = [
        entry
        for entry in check_runs
        if _app(entry) == CODERABBIT_APP or "coderabbit" in _name(entry).lower()
    ]
    if not relevant:
        return "not present"
    problems: list[str] = []
    latest: dict[tuple[str, str], dict] = {}
    synthetic: list[dict] = []
    for entry in relevant:
        if entry.get("_synthetic"):
            synthetic.append(entry)
            continue
        key = (_name(entry), _app(entry))
        if key not in latest or _run_key(entry) >= _run_key(latest[key]):
            latest[key] = entry
    for entry in [*latest.values(), *synthetic]:
        problem, _done = _check_state_problem(entry)
        if problem is not None:
            problems.append(problem)
    problems.extend(_coderabbit_problems(check_runs))
    if problems:
        if all(problem.startswith("check not finished:") for problem in problems):
            return "pending (" + "; ".join(problems) + ")"
        return "fail (" + "; ".join(problems) + ")"
    if not _coderabbit_verdict_present(check_runs):
        return "no clean verdict (skipped/neutral/no-op/ambiguous)"
    return "pass"


def _greptile_coverage(check_runs: list[dict]) -> bool:
    """True when the newest Greptile run on this head completed successfully.

    The check proves the automatic reviewer ran; it is not a findings verdict -
    a successful run can still open inline threads. No review object is
    required: Greptile often reports findings without one, and its review
    commit_id is mutable after a force-push.
    """
    runs = [
        entry
        for entry in check_runs or []
        if _app(entry) == GREPTILE_APP
        and _name(entry).casefold() == GREPTILE_CHECK_NAME.casefold()
        and not entry.get("_synthetic")
    ]
    if not runs:
        return False
    newest = max(runs, key=_run_key)
    return _conclusion(newest) == "SUCCESS" and not newest.get("_pr_ambiguous")


def _check_state_problem(entry: dict) -> tuple[str | None, bool]:
    """One problem for a check's state or provenance, and whether it is final.

    ``done`` means no later rule applies to this entry: a pending run, a failed
    run, and a CodeRabbit-owned failure are final.
    """
    name = _name(entry)
    status = _status(entry)
    conclusion = _conclusion(entry)
    app = _app(entry)
    if status in UNFINISHED or conclusion in UNFINISHED:
        return f"check not finished: {name} (status={status or conclusion})", True
    if conclusion in FAILING or conclusion in STALE:
        if app != CODERABBIT_APP:
            return f"check failed: {name} ({conclusion})", True
        return None, True
    if (
        "coderabbit" in name.lower() or app == CODERABBIT_APP
    ) and app != CODERABBIT_APP:
        if app:
            return (
                f"{name} check comes from app '{app}', not '{CODERABBIT_APP}'; "
                "a matching name is not a bot verdict",
                False,
            )
        return (
            f"{name} check has no app provenance; a matching name is not a bot verdict",
            False,
        )
    return None, False


def evaluate(
    check_runs: list[dict],
    body: str,
    *,
    unresolved_threads: int | None = None,
    ledger_head: str | None = None,
    head_sha: str | None = None,
    qodo_commit: str | None = None,
    qodo_no_review: bool = False,
    greptile_no_review: bool = False,
    cr_stale_accepted: bool = False,
    cr_fork_stale_accepted: bool = False,
    cr_triggers: int | None = None,
    cr_attempts: int | None = None,
    bot_authored: bool = False,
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
    elif state == "UNSTABLE":
        problems.append(
            "GitHub reports a non-passing check (UNSTABLE) - diagnose the failed "
            "check and rerun the gate"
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
        app = _app(entry)
        problem, done = _check_state_problem(entry)
        if problem is not None:
            problems.append(problem)
        if done:
            continue
        if "greptile" in name.lower() and app != GREPTILE_APP:
            # Greptile is now a Bot-A verdict source: a name match alone is not
            # its check.
            problems.append(
                f"{name} check comes from app '{app or 'unknown'}', not "
                f"'{GREPTILE_APP}'; a matching name is not a bot verdict"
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
        if not _greptile_coverage(check_runs) and not greptile_no_review and not bot_authored:
            problems.append(
                "no successful Greptile Review check on this head; wait for its "
                "automatic review, record `Greptile: no review on <head>` "
                "(same-repo), or pass --allow-no-greptile-review (fork)"
            )
        cr_verdict = _coderabbit_review_verdict_present(check_runs)
        if not (
            bot_authored
            or cr_verdict
            or cr_stale_accepted
            or cr_fork_stale_accepted
        ):
            problems.append(
                "no successful CodeRabbit review on this head; a ledger Bot B "
                "waiver ('no review on <head>') is not accepted for Bot B - "
                "post the single standing trigger and recover from any "
                "rate-limit/skip, or pass --allow-stale-cr-review when the "
                "ledger records the stale-verdict disposition (reviewed an "
                "older head, findings drained, no re-trigger; on a fork, the "
                "flag plus a prior CodeRabbit review - or a verified check on "
                "--cr-reviewed-sha - is the attestation)"
            )
        if cr_triggers is not None and cr_triggers > 1:
            problems.append(
                f"CodeRabbit requested {cr_triggers} times; exactly one standing "
                "trigger is allowed per PR"
            )
        if cr_attempts is not None and cr_attempts > 2:
            problems.append(
                f"CodeRabbit requested {cr_attempts} times; one trigger plus at "
                "most one retry is allowed per PR"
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


def _ledger_no_review(provider: str, head: str, comments: list[dict]) -> bool:
    """True when the ledger's manual section records `<provider>: no review on <head>`.

    The waiver must be a standalone top-level line, outside code blocks, in the
    same ledger comment that names this head. A quotation, an indented or
    fenced example, or a triage row does not waive that provider's coverage leg.
    """
    if not head:
        return False
    ledger_head, manual = _select_ledger(comments)
    if ledger_head != head:
        return False
    pattern = re.compile(
        rf"^(?:[-*][ \t]+)?{re.escape(provider)}:[ \t]*no review on[ \t]*`?{re.escape(head)}`?[ \t]*$",
        re.IGNORECASE | re.MULTILINE,
    )
    return bool(pattern.search(_outside_fenced_blocks(_visible_markdown(manual))))


# The documented stale-verdict disposition for a Bot B run that reviewed an
# older head and was drained without a re-trigger (bot-reviews.md, "Head
# changes during Bot B"). Matched in the ledger manual section, outside code
# blocks, so an example or quotation cannot satisfy it.
CR_STALE_DISPOSITION_RE = re.compile(
    r"^(?!\s*>)(?:[-*][ \t]+)?bot b verdict stale for current head "
    r"`?(?P<current>[0-9a-f]{7,40})`? "
    r"\(reviewed `?(?P<reviewed>[0-9a-f]{7,40})`?\), "
    r"findings drained, no re-trigger[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)


def _ledger_cr_stale(head: str, comments: list[dict]) -> bool:
    """True when the ledger records the Bot B stale-verdict disposition for head.

    Like the Bot-A waiver, the disposition must live in the same ledger comment
    that names this head, in the manual section, outside code blocks, in the
    strict affirmative format that also binds the current head it accepts. The
    recorded current head must equal ``head`` exactly, so an old disposition
    cannot leak to a new head after a ledger refresh changes only the generated
    head. A plain "no review on <head>" waiver is NOT accepted for Bot B.
    """
    if not head:
        return False
    ledger_head, manual = _select_ledger(comments)
    if ledger_head != head:
        return False
    # The manual section preserves history: an older disposition line for a
    # previous head sits above the fresh one after a branch update. Accept
    # when ANY strict line binds the evaluated head, not only the first.
    return any(
        m.group("current") == head
        for m in CR_STALE_DISPOSITION_RE.finditer(
            _outside_fenced_blocks(_visible_markdown(manual))
        )
    )


def _cr_review_is_evidence(reviews: list[dict], current_head: str | None = None) -> bool:
    """True when a CodeRabbit review carries evidence of an actual review.

    Evidence must identify an earlier PR head: the review's ``commit_id``
    must be present and differ from ``current_head`` (when known), because
    the fork stale override applies only after the head moved - a review on
    the current head without a clean verdict is a missing verdict, not a
    stale one. (REST ``commit_id`` can advance to the live head after a
    push; that fails closed here, to maintainer escalation, never open.)

    APPROVED never counts, with or without a body: an approval can be
    posted on a head the review never saw and generic approval prose does
    not prove the bot reviewed the diff. COMMENTED/CHANGES_REQUESTED count
    as before. DISMISSED counts only with a retained body - a top-level
    resolve can dismiss the original finding-bearing review without a
    replacement, and its retained summary still proves the review ran;
    a dismissed bare approval has no such body.
    """
    for r in reviews:
        if not str((r.get("user") or {}).get("login") or "").endswith("coderabbitai[bot]"):
            continue
        state = str(r.get("state") or "").upper()
        body = (r.get("body") or "").strip()
        commit_id = str(r.get("commit_id") or "").strip().casefold()
        if not commit_id:
            continue
        if current_head and commit_id == current_head.casefold():
            continue
        if state in ("COMMENTED", "CHANGES_REQUESTED"):
            return True
        if state == "DISMISSED" and body:
            return True
    return False


def _fork_cr_evidence(
    reviews: list[dict],
    current_head: str | None = None,
    prior_runs: list[dict] | None = None,
) -> bool:
    """Fork stale-path evidence: a prior review object, or a prior check run.

    A completed CodeRabbit run can leave only a check run and no review
    object (a clean incremental pass). When ``prior_runs`` holds the check
    runs of a maintainer-supplied earlier head, the existing review-verdict
    rules decide: only a clean, non-no-op, non-pre-merge run tied to this
    PR counts.
    """
    if _cr_review_is_evidence(reviews, current_head):
        return True
    return prior_runs is not None and _coderabbit_review_verdict_present(prior_runs)


def _fork_stale_accepted(*, ledger_required: bool, allow_stale_cr: bool, cr_had_review: bool) -> bool:
    """Fork PR (no workflow ledger) stale-Bot-B acceptance.

    A fork gets no round ledger, so the same-repo disposition line cannot be
    recorded. The maintainer flag plus evidence that a CodeRabbit review
    actually occurred is the attestation for the stale case - and a fork with
    no review at all is not silently waived.
    """
    return (not ledger_required) and allow_stale_cr and cr_had_review


def _ledger_applies(head_repo: str | None, repo: str) -> bool:
    """The ledger workflow only publishes for same-repo PRs (never forks).

    GitHub owner/repo names are case-insensitive, so compare casefolded.
    """
    return head_repo is not None and _same_repo_name(head_repo, repo)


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
    pr: int, repo: str, cr_reviewed_sha: str = ""
) -> tuple[
    list[dict], str, int, str | None, str | None, str | None, bool, bool, str, bool,
    str | None, str | None, bool, int, int, bool, bool, bool,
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

    with ThreadPoolExecutor(max_workers=5) as pool:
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
        reviews_future = pool.submit(
            gh_json, ["gh", "api", "--paginate", "--slurp", f"repos/{repo}/pulls/{pr}/reviews"]
        )
        pages = runs_future.result()
        status_obj = status_future.result()
        unresolved = threads_future.result()
        comments_obj = comments_future.result()
        reviews_obj = reviews_future.result()

    # Check runs paginate at 30 by default; `--slurp` keeps one array of pages.
    runs = load_check_runs(pages, pr)

    status_pages: list[dict] = status_obj if isinstance(status_obj, list) else [status_obj]

    comment_pages: list[list[dict]] = comments_obj if isinstance(comments_obj, list) else [comments_obj]  # type: ignore[assignment]
    comments = [c for page in comment_pages for c in (page or [])]
    # Annotate edit history HERE, before the eligibility read and every
    # head/eligibility re-read below: the annotation makes extra GraphQL
    # calls (each up to the gh_json timeout), and a push, close or draft
    # flip landing during them must be caught by a later snapshot, never
    # reported clean on stale state (#612 review rounds).
    comments = _annotate_cr_edit_history(comments, gh_json)

    # Eligibility is read AFTER the batch and after annotation: a PR can
    # close, turn into a draft or move its head while the other reads are in
    # flight, and .result() would only replay a cached response.
    pull_obj = gh_json(["gh", "api", f"repos/{repo}/pulls/{pr}"])
    ledger_head = _ledger_head(comments)
    qodo_commit = _latest_qodo_commit(comments, repo)
    qodo_no_review = _ledger_no_review("Qodo", sha, comments)
    greptile_no_review = _ledger_no_review("Greptile", sha, comments)
    cr_stale_disposition = _ledger_cr_stale(sha, comments)

    if isinstance(reviews_obj, dict):
        reviews = [reviews_obj]
    elif reviews_obj and isinstance(reviews_obj[0], dict):
        reviews = [r for r in reviews_obj if isinstance(r, dict)]
    else:
        reviews = [r for page in (reviews_obj or []) for r in (page or []) if isinstance(r, dict)]
    cr_had_review = _cr_review_is_evidence(reviews, sha)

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
    # Fork stale recovery, check-run-only case: a completed review can leave
    # no review object. Only a maintainer-supplied earlier head is consulted
    # (the gate does not guess which old commit to verify).
    reviewed_sha = cr_reviewed_sha.strip().strip("`")
    if (
        reviewed_sha
        and not ledger_required
        and reviewed_sha.casefold() != sha.casefold()
    ):
        prior_pages = gh_json(
            ["gh", "api", "--paginate", "--slurp", _check_runs_url(repo, reviewed_sha)]
        )
        prior_runs = load_check_runs(prior_pages, pr)
        cr_had_review = _fork_cr_evidence(reviews, sha, prior_runs)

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

    # The one standing CodeRabbit trigger is counted from whole-comment
    # requests; bot-quoted copies and a rate-limited or skipped retry consume no
    # review, so only the requests themselves count. A refusal CodeRabbit
    # later edited into its summary still discounts its attempt (#612).
    author_obj = pull.get("user")
    author = str(author_obj.get("login") or "").casefold() if isinstance(author_obj, dict) else ""
    bot_authored = author.endswith("[bot]")
    cr_attempts, cr_triggers = _trigger_state(comments)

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
        greptile_no_review,
        cr_triggers,
        cr_attempts,
        bot_authored,
        cr_stale_disposition,
        cr_had_review,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("pr", type=int, help="pull request number")
    ap.add_argument("--repo", default="iap/pstack", help="owner/name (default: this project)")
    ap.add_argument("--json", dest="runs_file", default="", help="read check runs from a file")
    ap.add_argument(
        "--check-runs-line",
        dest="check_runs_line",
        default="",
        help="print the round-ledger CodeRabbit line from this check-runs JSON file",
    )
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
    ap.add_argument(
        "--allow-no-greptile-review",
        action="store_true",
        help="maintainer override after the bounded Greptile wait (fork PRs have no ledger)",
    )
    ap.add_argument(
        "--allow-stale-cr-review",
        action="store_true",
        help="maintainer override when the ledger records the Bot B stale-verdict "
        "disposition (reviewed an older head, findings drained, no re-trigger); "
        "on a fork, the flag plus prior-review evidence (see --cr-reviewed-sha)",
    )
    ap.add_argument(
        "--cr-reviewed-sha",
        default="",
        help="fork PRs only, with --allow-stale-cr-review: full 40-hex SHA of "
        "the earlier head whose CodeRabbit check run proved the review ran "
        "(for reviews that left a check run but no review object)",
    )
    ap.add_argument(
        "--preview",
        action="store_true",
        help="read-only: report required Bot B mode, prior attempts, ledger "
        "state and next safe action; never posts",
    )
    args = ap.parse_args(argv)

    if args.preview:
        if args.runs_file or args.body_file or args.check_runs_line:
            print(
                "merge-gate: --preview reads live GitHub state and cannot "
                "combine with --json/--body-file/--check-runs-line",
                file=sys.stderr,
            )
            return 2
        try:
            print("\n".join(fetch_preview(args.pr, args.repo)))
        except (OSError, RuntimeError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            print(f"merge-gate: cannot preview PR #{args.pr}: {exc}", file=sys.stderr)
            return 2
        return 0

    if args.check_runs_line:
        try:
            payload = json.loads(
                Path(args.check_runs_line).read_text(encoding="utf-8")
            )
            runs = load_check_runs(payload, args.pr)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"merge-gate: cannot read check runs: {exc}", file=sys.stderr)
            return 2
        print(coderabbit_check_line(runs))
        return 0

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
            greptile_no_review = False
            cr_triggers = None
            cr_attempts = None
            bot_authored = False
            cr_stale_disposition = False
            cr_had_review = False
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
                greptile_no_review,
                cr_triggers,
                cr_attempts,
                bot_authored,
                cr_stale_disposition,
                cr_had_review,
            ) = fetch(args.pr, args.repo, args.cr_reviewed_sha)
    except (OSError, RuntimeError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(f"merge-gate: cannot read PR #{args.pr}: {exc}", file=sys.stderr)
        return 2

    reviewed_sha = args.cr_reviewed_sha.strip().strip("`")
    override = _override_problem(
        ledger_required,
        qodo=args.allow_no_qodo_review,
        greptile=args.allow_no_greptile_review,
        cr_reviewed_sha_misuse=bool(reviewed_sha)
        and (
            ledger_required
            or not args.allow_stale_cr_review
            or reviewed_sha.casefold() == (head_sha or "").casefold()
            or re.fullmatch(r"[0-9a-f]{40}", reviewed_sha.casefold()) is None
        ),
    )
    if override:
        print(f"merge-gate: {override}", file=sys.stderr)
        return 2
    qodo_no_review = qodo_no_review or args.allow_no_qodo_review
    greptile_no_review = greptile_no_review or args.allow_no_greptile_review
    # Bot B is attested only by a current-head verdict, or by the documented
    # stale-verdict disposition AND an explicit maintainer override. A ledger
    # "no review" waiver never counts for Bot B.
    cr_stale_accepted = cr_stale_disposition and args.allow_stale_cr_review
    cr_fork_stale_accepted = _fork_stale_accepted(
        ledger_required=ledger_required,
        allow_stale_cr=args.allow_stale_cr_review,
        cr_had_review=cr_had_review,
    )
    problems = evaluate(
        runs,
        body,
        unresolved_threads=unresolved_threads,
        ledger_head=ledger_head,
        head_sha=head_sha,
        qodo_commit=qodo_commit,
        qodo_no_review=qodo_no_review,
        greptile_no_review=greptile_no_review,
        cr_stale_accepted=cr_stale_accepted,
        cr_fork_stale_accepted=cr_fork_stale_accepted,
        cr_triggers=cr_triggers,
        cr_attempts=cr_attempts,
        bot_authored=bot_authored,
        ledger_required=ledger_required,
        pr_state=pr_state,
        is_draft=is_draft,
        merge_state=merge_state,
        review_decision=review_decision,
    )
    if offline and not args.allow_incomplete:
        problems.append(
            "offline mode: CodeRabbit review head, Qodo/Greptile artifacts, threads, "
            "and round ledger were not checked; rerun online or pass --allow-incomplete"
        )
    if not problems:
        if offline:
            print(f"PR #{args.pr}: offline check-run/body subset is clean (incomplete)")
        else:
            print(f"PR #{args.pr}: machine-checkable merge gate is clean")
            print("  still human: Qodo/Greptile triage, local gates")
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
