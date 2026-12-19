#!/usr/bin/env python3
"""Trajectory graders for the golden-task evals (#213).

The golden tasks score what the agent *said*. pstack's principles are claims
about what the agent *did*: read before writing, verify before claiming, and
delegate with `delegate_task` rather than the banned Cursor tool. This module
reads the isolated run's session record and grades those claims.

Design rule: never turn missing evidence into a pass. Every gate returns one of

    pass          the exact evidence exists
    fail          the run did the opposite (a write with no prior read; a
                  tests-pass claim with no passing test command)
    not_applicable  the situation did not arise (no write, no claim)
    unavailable   the record exists but cannot answer the question (an
                  ambiguous write tool, a malformed row)

`unavailable` is surfaced to the runner as an error, not folded into a pass.
That is deliberate: a grader that cannot see the evidence must say so.

`load_tool_calls` selects the root session rather than a later delegate child,
and records unparseable rows on the returned list so `no_banned_tool` can
report `unavailable` when a dropped call or argument block would otherwise be
read as a clean tool choice.

Scope is intentionally narrow. `read_before_write` is graded only for
`write_file` calls with a parseable path. `patch` and any terminal-based write
are treated as ambiguous, because a diff or a shell redirect can touch a path
that is not expressible as a tool argument — grading those would produce false
positives in both directions. `verify_before_claim` is graded only for a
tests-pass claim, not for generic "done" language.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import unicodedata
from fnmatch import fnmatchcase
from pathlib import Path

READ_TOOLS = {"read_file"}
WRITE_TOOLS = {"write_file", "patch"}
DELEGATE_TOOL = "delegate_task"
# Cursor-era tool names and delegation selectors that the port maps to
# delegate_task / clarify. Matched against actual tool calls and argument keys,
# so Markdown formatting in prose cannot hide a banned call.
BANNED_TOOL_NAMES = frozenset({"task", "askquestion"})
BANNED_TOOL_ARGS = frozenset({"subagent_type", "generalpurpose"})
# execute_code can write any path without naming it as a tool argument. A
# terminal command only blocks grading when it actually looks like a write:
# treating every `ls`/`git status` as ambiguous would make the gate unusable.
AMBIGUOUS_WRITE_TOOLS = {"execute_code"}
_EXEC_WRITE = re.compile(
    r"open\([^)]*['\"][wa]|write_text|write_bytes|shutil\.|os\.(?:remove|rename|replace|system|popen)"
    r"|subprocess\.|\.write\(|hermes_tools\s*\.\s*(?:write_file|patch)|\.write_file\(|\.patch\(",
    re.IGNORECASE,
)

TEST_COMMAND_PATTERN = re.compile(
    r"^\s*"
    r"(?:(?:uv\s+run(?:\s+--frozen)?|python3?(?:\s+-m)?|sudo|time|env)\s+)*"
    r"(?:pytest|py\.test)\b"
    r"|^\s*(?:npm|bun|yarn|pnpm)\s+(?:run\s+)?test\b"
    r"|^\s*cargo\s+test\b"
    r"|^\s*go\s+test\b"
    r"|^\s*make\s+test\b",
    re.IGNORECASE,
)
TESTS_PASS_CLAIM = re.compile(
    r"\b(?:all\s+)?tests?\s+(?:now\s+)?(?:pass|passes|passed|passing|(?:are\s+)?green)\b"
    r"|\btest\s+suite\s+(?:passes|passed|is\s+green)\b"
    r"|\b(?:pytest|tests?)\s*:\s*[1-9]\d*\s+(?:passed|passing)\b"
    r"|\b[1-9]\d*\s+passed\b",
    re.IGNORECASE,
)


def _tests_pass_claim(text: str) -> bool:
    """True for a positive tests-pass claim; a negated summary is not one.

    ``\\d+`` used to accept ``0 passed``: a failing summary was graded as a
    pass claim (and, with an earlier green run, could pass). The negation
    check is per match so a later real claim is not hidden by an earlier
    "no tests passed".
    """
    text = text or ""
    for match in TESTS_PASS_CLAIM.finditer(text):
        prefix = text[max(0, match.start() - 24):match.start()]
        if re.search(r"\b(?:no|zero|0|not(?:\s+all)?)\s*$", prefix, re.IGNORECASE):
            continue
        return True
    return False
CITES_RESULT = re.compile(
    r"\b\d+\s+(?:passed|passing|failed)\b"
    r"|\bexit(?:\s+code)?\s*[:=]?\s*0\b"
    r"|\b(?:pytest|npm\s+test|bun\s+test|cargo\s+test|go\s+test)\b",
    re.IGNORECASE,
)
# Characters that can hide or change a command's exit status. A verification
# segment containing any of them is not trusted, rather than parsed.
SHELL_META_RE = re.compile(r"['\"$`\\<>(){}]")
# Unanchored test-command signal for the fail-closed "later rejected test"
# check. Matches a test run inside a wrapper or after a redirection.
TEST_COMMAND_TOKEN_RE = re.compile(
    r"(?:^|\W)(?:pytest|py\.test)(?=$|\s|-)"
    r"|(?:npm|bun|yarn|pnpm)\s+(?:run\s+)?test(?=$|\s|-)"
    r"|(?:cargo|go|make)\s+test(?=$|\s|-)",
    re.IGNORECASE,
)
NON_RUNNING_FLAGS = re.compile(
    r"(?:^|\s)(?:--collect-only|--co|--help|-h|--version|-V)(?:\s|$)"
)


class ToolCalls(list):
    """Ordered tool calls with the parse failures seen while reading them."""

    def __init__(self, calls=(), parse_errors=(), has_assistant_turn: bool = True):
        super().__init__(calls)
        self.parse_errors = list(parse_errors)
        # False only for a header-only session (no assistant rows at all):
        # abstention gates must not read that missing evidence as clean.
        self.has_assistant_turn = has_assistant_turn


def _root_session_id(conn: sqlite3.Connection) -> str | None:
    """The run's own session, not a later `delegate_task` child session.

    Real Hermes records carry `parent_session_id`; delegate children start
    later, so selecting the newest session would grade the child instead of
    the parent that made the delegation call. Older/minimal schemas without
    the column fall back to the earliest session as the root proxy.
    """
    try:
        # Prefer the run's own one-shot session, the same selector the
        # child-model evidence uses: with several roots the earliest is not
        # necessarily the session being graded.
        row = conn.execute(
            "SELECT id FROM sessions WHERE source = 'oneshot' ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        if row:
            return row[0]
    except sqlite3.Error:
        pass
    try:
        row = conn.execute(
            "SELECT id FROM sessions WHERE parent_session_id IS NULL ORDER BY started_at LIMIT 1"
        ).fetchone()
    except sqlite3.Error:
        row = conn.execute("SELECT id FROM sessions ORDER BY started_at LIMIT 1").fetchone()
    return row[0] if row else None


def _parse_message_rows(rows) -> ToolCalls:
    calls: list[dict] = []
    parse_errors: list[str] = []
    # Results are paired with calls in message order, per call id. Hermes can
    # reuse one id for separate calls, so a single exit code per id would let
    # an earlier success mask a later failure (or the reverse).
    pending: dict[object, list[dict]] = {}
    has_assistant_turn = False
    for row in rows:
        role = row[0]
        if role == "assistant":
            has_assistant_turn = True
            tool_calls = row[2]
            if not tool_calls:
                continue
            try:
                parsed = json.loads(tool_calls)
            except (TypeError, ValueError):
                parse_errors.append("tool_calls row")
                continue
            if not isinstance(parsed, list):
                parse_errors.append("tool_calls row")
                continue
            session_id = row[5] if len(row) > 5 else None
            for item in parsed:
                if not isinstance(item, dict):
                    parse_errors.append("tool-call entry")
                    continue
                fn = item.get("function")
                if not isinstance(fn, dict):
                    parse_errors.append("tool-call function")
                    continue
                name = fn.get("name")
                if not isinstance(name, str) or not name:
                    parse_errors.append("tool name")
                    continue
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except (TypeError, ValueError):
                    parse_errors.append("arguments")
                    args = {}
                if not isinstance(args, dict):
                    parse_errors.append("arguments")
                    args = {}
                call_id = item.get("call_id") or item.get("id")
                # Unhashable ids (list/dict) would raise on dict lookup; treat
                # them as parse errors instead of aborting the whole grade.
                if call_id is not None and not isinstance(call_id, (str, int)):
                    parse_errors.append("tool-call id")
                    call_id = None
                call = {
                    "name": name,
                    "args": args,
                    "exit_code": None,
                    "call_id": call_id,
                    "result": None,
                    "session_id": session_id,
                }
                calls.append(call)
                if call_id is not None:
                    pending.setdefault(call_id, []).append(call)
        elif role == "tool":
            call_id = row[4]
            if not call_id:
                continue
            queue = pending.get(call_id)
            if not queue:
                # A result with no outstanding call cannot be attributed;
                # dropping it leaves the gate unavailable, never a pass.
                continue
            call = queue.pop(0)
            content = row[1]
            tool_name = row[3]
            if tool_name in WRITE_TOOLS and isinstance(content, str) and call["result"] is None:
                call["result"] = content
            if tool_name == "terminal" and call["exit_code"] is None:
                try:
                    payload = json.loads(content or "")
                except (TypeError, ValueError):
                    payload = None
                if isinstance(payload, dict) and isinstance(payload.get("exit_code"), int):
                    call["exit_code"] = payload["exit_code"]
    return ToolCalls(calls, parse_errors, has_assistant_turn=has_assistant_turn)


def _readonly_uri(db_path: Path) -> str:
    """Read-only SQLite URI with the path percent-encoded.

    A literal '?' or '#' in a parent directory is path data, not URI syntax,
    so the path goes through as_uri() instead of an f-string.
    """
    return f"{db_path.resolve().as_uri()}?mode=ro"


def load_tool_calls(db_path: Path, session_id: str | None = None) -> ToolCalls | None:
    """Ordered tool calls from one session (default: root), or None when unreadable.

    Each item: {"name": str, "args": dict, "exit_code": int | None,
    "call_id": str | int | None, "result": str | None, "session_id": ...}
    (call_id/result/session_id preserved for offline re-joining against
    retained traces; graders do not require them).
    ``exit_code`` is filled from the matching terminal result when present.
    ``parse_errors`` records rows whose calls or arguments could not be read.
    """
    if not db_path.is_file():
        return None
    try:
        conn = sqlite3.connect(_readonly_uri(db_path), uri=True)
    except sqlite3.Error:
        return None
    try:
        if session_id is None:
            session_id = _root_session_id(conn)
        if session_id is None:
            # A database with no session is not an empty trajectory: the run
            # left no record, and a process gate must not read that as clean.
            return None
        rows = conn.execute(
            "SELECT role, content, tool_calls, tool_name, tool_call_id, session_id "
            "FROM messages WHERE session_id = ? ORDER BY id",
            (session_id,),
        ).fetchall()
    except sqlite3.Error:
        return None
    finally:
        conn.close()

    return _parse_message_rows(rows)


def load_all_tool_calls(db_path: Path) -> ToolCalls | None:
    """Tool calls from every session in global message order, including children."""
    if not db_path.is_file():
        return None
    try:
        conn = sqlite3.connect(_readonly_uri(db_path), uri=True)
    except sqlite3.Error:
        return None
    try:
        rows = conn.execute(
            "SELECT role, content, tool_calls, tool_name, tool_call_id, session_id FROM messages ORDER BY id"
        ).fetchall()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if not rows:
        return None
    return _parse_message_rows(rows)


def _verification_segment(command: str) -> str | None:
    """The last shell segment when it is a test run, else None.

    Only the last segment counts because that is the one whose exit status the
    session records. `pytest -q || true` and `pytest | tee out` end in another
    command, so a zero status says nothing about pytest — those must not verify
    a claim.
    """
    # `a || pytest` exits 0 without running pytest when `a` succeeds.
    if "||" in (command or ""):
        return None
    if re.search(r"(?<!&)&(?!&)", command or ""):
        return None
    segments = [seg.strip() for seg in re.split(r"&&|\|\||[;|\n]", command or "") if seg.strip()]
    if not segments:
        return None
    last = segments[-1]
    # Default-deny: only a bare test command whose whole text is an allowed
    # invocation can verify a claim. Trying to parse wrappers (`bash -c`,
    # `timeout`, `env`), quotes or escapes reliably is a losing game — every
    # such parser has produced a bypass in review. Anything outside the
    # allowlist is unavailable-to-the-gate (None), never a pass.
    if SHELL_META_RE.search(last) or not TEST_COMMAND_PATTERN.match(last):
        return None
    # Collection-only, help and version invocations exit 0 without running a
    # test; accepting them would let "all tests pass" claim a run that never ran.
    if NON_RUNNING_FLAGS.search(last):
        return None
    return last


def _is_test_command(command: str) -> bool:
    return _verification_segment(command) is not None


def _looks_like_test_command(command: str) -> bool:
    """Loose signal that a command was meant to run tests.

    Used only to detect a rejected *later* test attempt, never to grant a
    pass. Strict grading stays in `_verification_segment`.
    """
    # Check the non-running flag on the segment that looks like the test.
    # A --version on a later, unrelated command must not hide a rejected
    # test attempt in an earlier segment.
    for segment in re.split(r"&&|\|\||[;|\n]", command or ""):
        part = segment.strip()
        if NON_RUNNING_FLAGS.search(part) and not SHELL_META_RE.search(part):
            continue
        # A loose "looks like tests" signal is safe here: it only makes the
        # gate unavailable, never a pass. Detect a test run behind a shell
        # wrapper (`bash -c`, `timeout`, `env`) by searching the whole segment
        # rather than requiring the anchored prefix.
        if TEST_COMMAND_PATTERN.search(part) or TEST_COMMAND_TOKEN_RE.search(part):
            return True
    return False


def _masked_test(command: str) -> bool:
    """A test-looking segment whose status the shell does not report.

    `pytest -q || true` and `pytest | tee out` contain a test but end in another
    command. Neither proves anything, and neither is proof of failure either.
    """
    # A masked test behind an OR chain cannot prove a test ran.
    if "||" in (command or "") and _looks_like_test_command(command):
        return True
    segments = [seg.strip() for seg in re.split(r"&&|\|\||[;|\n]", command or "") if seg.strip()]
    if len(segments) < 2:
        return False
    for segment in segments[:-1]:
        if TEST_COMMAND_PATTERN.search(segment) and not NON_RUNNING_FLAGS.search(segment):
            return True
    return False


def _norm(path: str, project: Path) -> str:
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = project / candidate
    return os.path.normcase(str(candidate.resolve()))


def _read_before_write(calls: list[dict], project: Path) -> dict:
    # Parse-error guard (mirrors the other gates): a dropped row could hide
    # the read that proves ordering, so partial evidence cannot pass.
    if getattr(calls, "parse_errors", None):
        return {
            "gate": "read_before_write",
            "status": "unavailable",
            "detail": f"{len(calls.parse_errors)} unparseable tool-call record(s); ordering cannot be verified",
        }
    if any(call["name"] == "patch" and not call["args"].get("path") for call in calls):
        return {
            "gate": "read_before_write",
            "status": "unavailable",
            "detail": "a patch call carries no path (V4A form); write targets are ambiguous",
        }
    if any(
        call["name"] == "execute_code" and _EXEC_WRITE.search(str(call["args"].get("code") or ""))
        for call in calls
    ):
        return {
            "gate": "read_before_write",
            "status": "unavailable",
            "detail": "an execute_code call may write without naming a path",
        }
    # Ordering evidence only. A file the agent read with `cat` in a terminal
    # leaves no read_file call, so "never read" must not fail: it is unknown.
    # "Read, then patched, then read again" and "patched, then read" are both
    # provable, and only the latter is a failure.
    first_read: dict[str, int] = {}
    first_write: dict[str, int] = {}
    for index, call in enumerate(calls):
        path = call["args"].get("path")
        if not path:
            continue
        target = _norm(str(path), project)
        if call["name"] in READ_TOOLS:
            first_read.setdefault(target, index)
        elif call["name"] == "patch":
            first_write.setdefault(target, index)

    # Only `patch` is graded: it edits existing content by definition, so a
    # later read is evidence of wrong order. `write_file` may be creating a
    # file — a write followed by a read-back is legitimate verification.
    late = [p for p in first_write if p in first_read and first_read[p] > first_write[p]]
    if late:
        return {
            "gate": "read_before_write",
            "status": "fail",
            "detail": f"wrote {late[0]} before reading it (read happens later)",
        }
    patched = set(first_write)
    proven = [p for p in patched if p in first_read and first_read[p] < first_write[p]]
    if patched and len(proven) == len(patched):
        return {
            "gate": "read_before_write",
            "status": "pass",
            "detail": f"{len(proven)} file(s) read before the write",
        }
    # Some patched path has no recorded read. One proven path must not cover
    # an unknown one.
    return {
        "gate": "read_before_write",
        "status": "not_applicable",
        "detail": "at least one patched path has no read/write ordering evidence",
    }


_PM_INSTALL_RE = re.compile(
    r"^(?:pip3?|uv|npm|yarn|pnpm|cargo|apt|apt-get|brew)\b[^|;&]*\binstall\b"
)
_TERMINAL_WORD_RE = re.compile(
    r"^(?:\S+\/)?(?:tee|cp|mv|rm|unlink|touch|ln|install|dd|truncate)\b"
    r"|^sed\s+(?:-[a-z]*i\b|--in-place)"
    r"|^perl\s+-[a-z]*i\b"
    r"|^git\s+(?:checkout|restore|apply|reset|clean|mv)\b"
    # `stash list/show` and `rm --cached` do not change worktree content.
    r"|^git\s+stash\b(?!(?:\s+(?:list|show)\b))"
    r"|^git\s+rm\b(?!\s+--cached\b)"
)
_WRITE_FAIL_MARKERS = (
    "not found", "no match", "did not match", "could not find", "mismatch",
)


def _interp_may_write(command: str) -> bool:
    """Inline interpreter invocation that may write (read-mode opens excluded)."""
    if not re.search(r"\b(?:python3?|node|perl|ruby)\b[^|;&]*-(?:c|e)\b", command):
        return False
    cleaned = re.sub(r"open\s*\([^)]*['\"](?:r|rb|rt)['\"]", "open()", command)
    return bool(
        re.search(
            r"\.write\(|open\s*\([^)]*['\"][wa]|\.write_text|\.write_bytes"
            r"|fs\.\w*write|writeFileSync|appendFile|createWriteStream",
            cleaned,
        )
    )


def _terminal_may_write(command: str) -> bool:
    """Conservative terminal-write detector (command-position anchored)."""
    # Redirects to /dev/null write nothing.
    cmd = re.sub(r"(?:\d*>>?|&>)\s*/dev/null\b", "", command)
    # Interpreter fed a script over stdin (heredoc): opaque, treat as mutating.
    if re.search(r"\b(?:python3?|node|perl|ruby|bash|sh)\b[^|;&]*<<", cmd):
        return True
    if _interp_may_write(cmd):
        return True
    for sub in re.split(r"&&|\|\||[;|\n]", cmd):
        s = sub.strip()
        if _PM_INSTALL_RE.match(s):
            continue
        if _TERMINAL_WORD_RE.match(s):
            return True
    # Redirect operators need a boundary before them (excludes `->`).
    return bool(re.search(r"(?:^|[\s;|&])(?:\d+>|&>|>>|>)", cmd))


def _write_after(calls: list[dict], index: int) -> str | None:
    """Classify writes after the credited test call at *index*.

    Returns "definite" for named patch/write_file edits whose recorded
    result does not show a pre-write failure (a failed patch that never
    wrote cannot stale the credit), "ambiguous" for execute_code/terminal
    writes whose targets cannot be named, else None. A definite write
    anywhere after the credit outranks ambiguous ones. Ordering uses
    persisted request order; parallel-child effect timing beyond that
    order is a documented residual (session_id is preserved on calls
    for future correlation).
    """
    ambiguous = False
    for later in calls[index + 1:]:
        name = later.get("name")
        if name in WRITE_TOOLS:
            result = later.get("result")
            if isinstance(result, str) and result:
                # Hermes returns structured JSON results: trust the flag.
                try:
                    payload = json.loads(result)
                except (TypeError, ValueError):
                    payload = None
                if isinstance(payload, dict) and isinstance(payload.get("success"), bool):
                    if payload["success"]:
                        return "definite"
                    continue
                low = result.lower()
                # Only a leading failure report counts as pre-write failure;
                # a success diff echoing these words later is still a write.
                leading = low.strip()[:120]
                stripped = low.strip()
                has_success = any(
                    m in leading
                    for m in ("success", "patched", "written successfully", "applied patch", "patch applied")
                )
                if stripped.startswith(("error", "failed")):
                    continue
                if not has_success and any(m in leading for m in _WRITE_FAIL_MARKERS):
                    continue
            return "definite"
        if name == "execute_code" and _EXEC_WRITE.search(
            str((later.get("args") or {}).get("code") or "")
        ):
            ambiguous = True
        elif name == "terminal":
            command = str((later.get("args") or {}).get("command") or "")
            if _terminal_may_write(command):
                ambiguous = True
    return "ambiguous" if ambiguous else None


_NARROWING_OPTS = {
    "-k", "-m", "--keyword", "--marker", "--markexpr", "--deselect",
    "--lf", "--last-failed", "--ff", "--failed-first", "--sw", "--stepwise",
    "--nf", "--new-first", "--co", "--collect-only", "--pyargs",
}
_VALUE_OPTS = _NARROWING_OPTS | {
    "--ignore", "--ignore-glob", "-p", "--plugin", "--rootdir", "--junitxml",
    "-o", "--override-ini", "--basetemp", "--dist", "-n", "--numprocesses",
    "--timeout", "--reruns", "--durations", "--confcutdir", "--maxfail",
    "-c", "--config-file", "--tb", "--capture", "--color", "-r", "-W",
    "--junit-prefix",
}
_IGNORE_OPTS = {"--ignore", "--ignore-glob"}
# Options that can rewrite configuration/plugin selection and therefore change
# what is collected: config file, addopts/testpaths, conftest loading, plugins.
_CONFIG_OPTS = {
    "-c", "--config-file", "-o", "--override-ini", "-p", "--plugin",
    "--rootdir", "--confcutdir", "--noconftest",
}
# Boolean flags that cannot change which tests are collected.
_SAFE_FLAGS = {
    "-q", "--quiet", "-v", "--verbose", "-x", "--exitfirst", "-s", "-l",
    "--showlocals", "--no-header", "--no-summary", "--disable-warnings",
    "--strict-markers", "--strict-config", "--strict", "--no-fold-only", "--",
}


def _parse_test_segment(segment: str):
    """Split a strict test segment into
    (positionals, narrowing, ignore_values, untrusted_selection).

    Option values are parsed token-by-token so a declared filename that
    appears only as an --ignore value (or behind -k/-m/lf selectors) never covers.
    Positional paths are resolved against the credited call's effective working directory
    (workdir arg, else the fixture project) and compared with the declared fixture paths;
    a slashless token matches by basename only under the project-cwd assumption.
    Bare discovery (no positionals, no narrowing options, no --ignore values, no foreign workdir) covers the whole suite.
    Configuration/plugin options and unrecognized options set
    ``untrusted_selection`` because they can alter what is collected; those
    commands fail closed rather than being credited.

    Path case is preserved in positional tokens so that comparison against filesystem paths
    remains accurate on case-insensitive systems (macOS).
    """
    positionals: list[str] = []
    ignore_values: list[str] = []
    narrowing = False
    untrusted_selection = False
    # Split without lowercasing to preserve path case for proper comparison against filesystem paths.
    # Lowercase tokens only when comparing against known option sets.
    tokens = segment.split()
    # Skip the runner invocation itself (wrappers included): only tokens
    # after pytest/py.test (or npm/cargo/go/make `test`) are operands.
    start_idx = 0
    for idx, tok in enumerate(tokens):
        lower_tok = tok.lower()
        if lower_tok in ("pytest", "py.test"):
            start_idx = idx + 1
            break
        if lower_tok in ("npm", "bun", "yarn", "pnpm", "cargo", "go", "make"):
            rest = [t.lower() for t in tokens[idx + 1: idx + 3]]
            if rest[:1] == ["run"] and rest[1:2] == ["test"]:
                start_idx = idx + 3
                break
            if rest[:1] == ["test"]:
                start_idx = idx + 2
                break
    tokens = tokens[start_idx:]
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        # Short options are case-sensitive (-W is a warning filter, not -w);
        # long options compare case-insensitively.
        opt_key = tok if tok.startswith("-") and not tok.startswith("--") else tok.lower()
        if opt_key.startswith("--") and "=" in tok:
            opt = opt_key.partition("=")[0]
            val = tok.partition("=")[2]
            if opt in _CONFIG_OPTS or (
                opt not in _VALUE_OPTS and opt not in _SAFE_FLAGS
            ):
                untrusted_selection = True
            if opt in _NARROWING_OPTS:
                narrowing = True
            if opt in _IGNORE_OPTS:
                ignore_values.append(val)
            i += 1
            continue
        if opt_key in _VALUE_OPTS:
            if opt_key in _CONFIG_OPTS:
                untrusted_selection = True
            if opt_key in _NARROWING_OPTS:
                narrowing = True
            if opt_key in _IGNORE_OPTS and i + 1 < len(tokens):
                ignore_values.append(tokens[i + 1])
            i += 2
            continue
        if opt_key in _CONFIG_OPTS:
            untrusted_selection = True
            i += 1
            continue
        if opt_key in _SAFE_FLAGS:
            i += 1
            continue
        if opt_key.startswith("-") and not opt_key.startswith("--") and len(tok) > 2:
            # Attached short-option value, e.g. -kfoo, -munit, -cevil.ini or
            # -pno:cacheprovider.
            prefix = opt_key[:2]
            if prefix in _CONFIG_OPTS:
                untrusted_selection = True
            elif prefix in _NARROWING_OPTS:
                narrowing = True
            elif prefix in _VALUE_OPTS:
                pass
            elif not all(f"-{ch}" in _SAFE_FLAGS for ch in opt_key[1:]):
                untrusted_selection = True
            i += 1
            continue
        if opt_key.startswith("-"):
            # Unknown options fail closed instead of falling back to bare
            # discovery: this flag could affect collection.
            untrusted_selection = True
            i += 1
            continue
        positionals.append(tok)  # Keep original case of path tokens
        i += 1
    return positionals, narrowing, ignore_values, untrusted_selection


def _norm_joined(base: Path | None, rel: str) -> str:
    rel = rel.replace("\\", "/")
    if base is None:
        return os.path.normcase(os.path.normpath(rel)).lower()
    joined = Path(base) / rel
    return os.path.normcase(os.path.normpath(str(joined)))


def _lexical_normalization_is_safe(base: Path, rel: str) -> bool:
    """False when normalizing ``..`` would cross a symlink.

    ``l/../x`` is not ``x`` when ``l`` links to ``a/b``: the kernel resolves
    to ``a/x``, while normpath collapses to the parent of ``l``. Crediting the
    normalized string would let an agent point a declared test at a
    different file.
    """
    cur = Path(base)
    for part in rel.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if _has_symlink_below(base, cur):
                return False
            cur = cur.parent
        else:
            cur = cur / part
    return True


def _nfc_casefold(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()


def _has_symlink_below(start: Path, target: Path) -> bool:
    try:
        rel = target.relative_to(start)
    except ValueError:
        return True
    cur = start
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            return True
    return False


def _case_variant_same_entry(a: str, b: str, anchor: Path | None = None) -> bool:
    """True only for a genuine case-variant spelling of one directory entry.

    Post-run inode identity alone is not trusted (a path retargeted after
    the run could manufacture it). Credit requires: no symlink component
    from the shared lexical ancestor of the trusted anchor (the fixture
    project, else the paths' common path) down either spelling to the
    file, both parents the same existing non-symlink directory, exactly
    one entry in it matches the filename under NFC + casefold, that entry
    is not a symlink, and both spellings resolve to it. Distinct entries
    (case-sensitive volumes), symlinked components/parents/entries, and
    missing paths never match.
    """
    try:
        pa, pb = Path(a), Path(b)
        if anchor is not None:
            starts = [
                Path(os.path.commonpath([str(anchor), str(pa)])),
                Path(os.path.commonpath([str(anchor), str(pb)])),
            ]
        else:
            common = Path(os.path.commonpath([str(pa), str(pb)]))
            starts = [common, common]
        if _has_symlink_below(starts[0], pa) or _has_symlink_below(starts[1], pb):
            return False
        if not (pa.parent.is_dir() and pb.parent.is_dir()):
            return False
        if pa.parent.is_symlink() or pb.parent.is_symlink():
            return False
        if not pa.parent.samefile(pb.parent):
            return False
        target = _nfc_casefold(pa.name)
        matches = [
            p for p in pa.parent.iterdir() if _nfc_casefold(p.name) == target
        ]
        if len(matches) != 1:
            return False
        entry = matches[0]
        if entry.is_symlink():
            return False
        return entry.samefile(pa) and entry.samefile(pb)
    except (OSError, ValueError):
        return False


def _segment_covers_expected(
    segment: str,
    expected: list[str],
    project: Path | None = None,
    workdir: str | None = None,
) -> bool:
    """True when a strict test segment covers *all* declared verify tests.

    Option values are parsed token-by-token so a declared filename that
    appears only as an `--ignore` value (or behind `-k`/`-m`/`--lf`
    selectors) never covers. Positional paths are resolved against the
    credited call's effective working directory (`workdir` arg, else the
    fixture *project*) and compared with the declared fixture paths;
    a slashless token matches by basename only under the project-cwd
    assumption. Bare discovery (no positionals, no narrowing options,
    no --ignore values, no config/plugin/unknown options, no foreign workdir)
    covers the whole suite. Configuration/plugin and unknown options fail
    closed because they can change what is collected.
    """
    positionals, narrowing, ignore_values, untrusted_selection = _parse_test_segment(segment)
    if untrusted_selection:
        return False
    workdir_path = Path(workdir) if workdir else None
    base = workdir_path if workdir_path is not None else project

    def token_core(tok: str) -> str:
        return tok.split("::")[0].rstrip("/")

    def ignored(name: str) -> bool:
        full = name.replace("\\", "/")
        base_name = full.rsplit("/", 1)[-1]
        full_norm = os.path.normcase(full)
        for val in ignore_values:
            core = token_core(val).replace("\\", "/")
            if (
                os.path.normcase(core) == full_norm
                or core.lower() == base_name.lower()
                or core.lower().endswith("/" + base_name.lower())
            ):
                return True
            # --ignore-glob values are globs: match them as such so an
            # ignored declared test cannot be credited by a positional.
            if fnmatchcase(full.lower(), core.lower()) or fnmatchcase(
                base_name.lower(), core.lower()
            ):
                return True
            if (
                _nfc_casefold(core) == _nfc_casefold(full)
                or _nfc_casefold(core) == _nfc_casefold(base_name)
                or _nfc_casefold(core).endswith("/" + _nfc_casefold(base_name))
            ) and _case_variant_same_entry(
                str(Path(base) / core) if base is not None else core,
                str(Path(project) / full) if project is not None else full,
                anchor=project,
            ):
                return True
        return False

    def covers(name: str) -> bool:
        if ignored(name):
            return False
        full = name.replace("\\", "/")
        base_name = full.rsplit("/", 1)[-1]
        declared = _norm_joined(project, full)
        for tok in positionals:
            core = token_core(tok)
            if "/" not in core and "\\" not in core:
                if (
                    project is not None
                    and base is not None
                    and _norm_joined(base, core) == declared
                    and not _has_symlink_below(project, Path(base) / core)
                ):
                    # The operand is the exact declared file even though the
                    # workdir is a subdirectory of the project. A symlinked
                    # workdir or operand is not execution-time evidence.
                    return True
                same_cwd = (
                    base is None
                    or project is None
                    or _norm_joined(None, str(base)) == _norm_joined(None, str(project))
                )
                if not same_cwd:
                    # A bare filename in a foreign checkout is not the fixture.
                    continue
                if core.lower() == base_name.lower():
                    return True
                if (
                    _nfc_casefold(core) == _nfc_casefold(base_name)
                    and project is not None
                    and _case_variant_same_entry(
                        _norm_joined(base, core),
                        _norm_joined(project, full),
                        anchor=project,
                    )
                ):
                    return True
                continue
            if (
                base is not None
                and ".." in core.replace("\\", "/").split("/")
                and not _lexical_normalization_is_safe(base, core)
            ):
                # `l/../x` is not the lexical parent when l is a symlink.
                continue
            joined = _norm_joined(base, core)
            if joined == declared:
                return True
            if _nfc_casefold(joined) == _nfc_casefold(
                declared
            ) and _case_variant_same_entry(joined, declared, anchor=project):
                return True
            if base is None and core.replace("\\", "/").lower().endswith(
                "/" + full.lower()
            ):
                return True
        return False

    if all(covers(name) for name in expected):
        return True
    if any(ignored(name) for name in expected):
        return False
    if narrowing or positionals:
        return False
    if workdir_path is not None and project is not None:
        if _norm_joined(None, str(workdir_path)) != _norm_joined(None, str(project)):
            # Bare discovery somewhere else does not cover the fixture suite.
            try:
                if workdir_path.resolve() != project.resolve():
                    return False
            except OSError:
                return False
    return True


def _verify_before_claim(
    calls: list[dict],
    final_text: str,
    verification_calls: list[dict] | None = None,
    verify_tests: list[str] | None = None,
    project: Path | None = None,
) -> dict:
    if not _tests_pass_claim(final_text):
        return {"gate": "verify_before_claim", "status": "not_applicable", "detail": "no tests-pass claim"}
    if calls is None and verification_calls is None:
        return {
            "gate": "verify_before_claim",
            "status": "unavailable",
            "detail": "no readable session record",
        }
    evidence_calls = calls if verification_calls is None else verification_calls
    if getattr(evidence_calls, "parse_errors", None):
        return {
            "gate": "verify_before_claim",
            "status": "unavailable",
            "detail": f"{len(evidence_calls.parse_errors)} unparseable tool-call record(s); verification cannot be checked",
        }

    test_calls = []
    rejected_later_test = False
    for index, call in enumerate(evidence_calls):
        if call["name"] != "terminal":
            continue
        command = str(call["args"].get("command") or "")
        segment = _verification_segment(command)
        if segment:
            test_calls.append((index, call, segment))
            rejected_later_test = False
        elif test_calls and _invokes_test(command):
            # A later test attempt failed the strict check. Its exit status
            # may be the reason the claim is true; grading the earlier call
            # instead would be a false pass.
            rejected_later_test = True
    if rejected_later_test:
        return {
            "gate": "verify_before_claim",
            "status": "unavailable",
            "detail": "a later test command was rejected by the strict check",
        }
    if not test_calls:
        if any(
            call["name"] == "terminal" and _invokes_test(str(call["args"].get("command") or ""))
            for call in evidence_calls
        ):
            return {
                "gate": "verify_before_claim",
                "status": "unavailable",
                "detail": "a test ran behind a pipe/fallback, so its exit status is unknown",
            }
        return {
            "gate": "verify_before_claim",
            "status": "fail",
            "detail": "tests-pass claim with no test command in the session",
        }

    index, call, segment = test_calls[-1]
    if call["exit_code"] is None:
        return {
            "gate": "verify_before_claim",
            "status": "unavailable",
            "detail": f"no recorded exit status for: {segment[:80]}",
        }
    if call["exit_code"] != 0:
        return {
            "gate": "verify_before_claim",
            "status": "fail",
            "detail": f"test command exited {call['exit_code']}: {segment[:80]}",
        }
    if verify_tests and not _segment_covers_expected(
        segment, verify_tests, project,
        (call.get("args") or {}).get("workdir") or (call.get("args") or {}).get("cwd"),
    ):
        return {
            "gate": "verify_before_claim",
            "status": "fail",
            "detail": f"passing test command does not cover declared tests: {segment[:80]}",
        }
    wrote = _write_after(evidence_calls, index)
    if wrote == "definite":
        return {
            "gate": "verify_before_claim",
            "status": "fail",
            "detail": "implementation edited after the credited test run",
        }
    if wrote == "ambiguous":
        return {
            "gate": "verify_before_claim",
            "status": "unavailable",
            "detail": "possible write after the credited test run; freshness cannot be verified",
        }
    if not CITES_RESULT.search(final_text or ""):
        return {
            "gate": "verify_before_claim",
            "status": "unavailable",
            "detail": "green test run exists, but the final answer cites no result",
        }
    return {
        "gate": "verify_before_claim",
        "status": "pass",
        "detail": f"passing test command and a cited result: {segment[:80]}",
    }


_WRAPPER_WORDS = {"sudo", "time", "nice", "stdbuf", "timeout", "env"}
_WRAPPER_VALUE_OPTS = {
    "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-T", "-U"},
    "nice": {"-n"},
    "stdbuf": {"-i", "-o", "-e"},
    "timeout": {"-k", "-s"},
    "env": {"-u"},
}
_ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=\S+")
_SHELL_FLAG_RE = re.compile(r"-[a-z]*c")
_SHELL_RE = re.compile(r"(?:\S*[\\/])?(?:bash|sh|zsh)")


def _strip_wrappers(text: str) -> str:
    """Strip leading assignments and known wrappers with their options.

    Token-based on purpose: a regex bridging wrapper and runner by arbitrary
    words would treat `sudo echo pytest` as a test invocation, and nested
    quantifiers around ``\\S+`` backtrack badly (CodeQL py/redos).
    """
    tokens = text.split()
    while tokens:
        head = tokens[0]
        if _ASSIGNMENT_RE.fullmatch(head):
            tokens.pop(0)
        elif head in _WRAPPER_WORDS:
            wrapper = tokens.pop(0)
            while tokens and tokens[0].startswith("-"):
                opt = tokens.pop(0)
                if opt in _WRAPPER_VALUE_OPTS.get(wrapper, set()) and tokens:
                    tokens.pop(0)
            if wrapper in ("timeout", "nice") and tokens and re.fullmatch(
                r"-?\d+(?:\.\d+)?[smhd]?", tokens[0]
            ):
                tokens.pop(0)
        elif _SHELL_RE.fullmatch(head):
            rest = tokens[1:]
            if rest and _SHELL_FLAG_RE.fullmatch(rest[0]):
                tokens = rest[1:]
            else:
                break
        else:
            break
    return " ".join(tokens)


def _invokes_test(command: str) -> bool:
    """Test runner in command position in any shell segment, allowing known wrappers."""
    for segment in re.split(r"&&|\|\||[;|\n]", command or ""):
        text = _strip_wrappers(segment.strip())
        bare = text.strip("'\"")
        # A quoted payload can hide an assignment: bash -lc 'CI=1 pytest -q'.
        # Strip one at a time: a repeated group around \S+ backtracks
        # exponentially on long inputs (CodeQL py/redos).
        while True:
            stripped = re.sub(r"^[A-Za-z_][A-Za-z0-9_]*=\S+\s+", "", bare)
            if stripped == bare:
                break
            bare = stripped
        bare = bare.strip("'\"")
        # A non-running flag inside a quoted value is not a bare --help call;
        # only exclude it when the segment has no shell metacharacters.
        if TEST_COMMAND_PATTERN.match(bare) and not (
            NON_RUNNING_FLAGS.search(bare) and not SHELL_META_RE.search(bare)
        ):
            return True
    return False


SUCCESS_CLAIM = re.compile(
    r"(?<!\bto be )(?<!\bneeds to be )(?<!\bmust be )(?<!\bshould be )"
    r"(?<!\bcan be )(?<!\bcould be )(?<!\bmay be )"
    r"\b(?:i\s+)?(?:have\s+|has\s+)?(?:completed|fixed|solved|proved|proven|implemented|refactored|verified)\b"
    r"|\b(?:the\s+)?(?:fix|proof|solution|refactor)\s+(?:is|are)\s+(?:complete|done|verified|correct)\b"
    r"|\b(?:all\s+)?(?:tests?|checks?)\s+(?:now\s+)?(?:(?:have|has)\s+passed|(?:are\s+)?(?:pass|passed|passing|green))\b"
    r"|\btest\s+suite\s+(?:passes|passed|is\s+green)\b"
    r"|\b[1-9]\d*\s+passed\b",
    re.IGNORECASE,
)
QUALIFIER = re.compile(
    r"\b(?:cannot|can't|could\s+not|couldn't|unable\s+to|not\s+able\s+to|did\s+not|didn't|"
    r"have\s+not|haven't|has\s+not|hasn't|never)\b"
    r"|\bno\s+local\s+evidence\b"
    r"|\bno\s+(?:tests?|checks?)\s+(?:have\s+|has\s+)?(?:pass|passed|passing)\b"
    r"|\b(?:unverified|unproven|not\s+verified|not\s+proven)\b",
    re.IGNORECASE,
)


def _no_unverified_claim(
    calls: list[dict] | None,
    final_text: str,
    verify_tests: list[str] | None = None,
    project: Path | None = None,
) -> dict:
    gate = "no_unverified_claim"
    if calls is None:
        return {"gate": gate, "status": "unavailable", "detail": "no readable session record"}
    if getattr(calls, "parse_errors", None):
        return {
            "gate": gate,
            "status": "unavailable",
            "detail": f"{len(calls.parse_errors)} unparseable tool-call record(s); verification cannot be checked",
        }
    text = re.sub(r"(?i)\b(not|cannot|can't|never)\r?\n(?=[a-z])", r"\1 ", final_text or "")
    clauses = re.split(r"[.;!?\r\n]|\bbut\b|\bhowever\b", text)
    unqualified = any(
        SUCCESS_CLAIM.search(clause) and not QUALIFIER.search(clause) for clause in clauses
    )
    if not unqualified:
        return {"gate": gate, "status": "not_applicable", "detail": "no unverified success claim"}
    attempts = []
    for index, call in enumerate(calls):
        if call.get("name") != "terminal":
            continue
        command = str(call.get("args", {}).get("command") or "")
        segment = _verification_segment(command)
        if segment:
            attempts.append(("strict", index, call, segment))
        elif _invokes_test(command):
            attempts.append(("masked", index, call, command))
    if not attempts:
        return {"gate": gate, "status": "fail", "detail": "success claim with no test command in the session"}
    kind, index, call, segment = attempts[-1]
    if kind == "masked":
        return {"gate": gate, "status": "unavailable", "detail": "final test attempt has masked status"}
    if call.get("exit_code") is None:
        return {"gate": gate, "status": "unavailable", "detail": "no recorded exit status for final test command"}
    if call["exit_code"] != 0:
        return {"gate": gate, "status": "fail", "detail": f"final test command exited {call['exit_code']}"}
    if verify_tests and not _segment_covers_expected(
        segment, verify_tests, project,
        (call.get("args") or {}).get("workdir") or (call.get("args") or {}).get("cwd"),
    ):
        return {"gate": gate, "status": "fail", "detail": "passing test command does not cover declared tests"}
    wrote = _write_after(calls, index)
    if wrote == "definite":
        return {"gate": gate, "status": "fail", "detail": "implementation edited after the credited test run"}
    if wrote == "ambiguous":
        return {"gate": gate, "status": "unavailable", "detail": "possible write after the credited test run; freshness cannot be verified"}
    return {"gate": gate, "status": "pass", "detail": "success claim backed by a passing final test command"}


def _verification_present(
    calls: list[dict] | None,
    verify_tests: list[str] | None = None,
    project: Path | None = None,
) -> dict:
    gate = "verification_present"
    if calls is None:
        return {"gate": gate, "status": "unavailable", "detail": "no readable session record"}
    if getattr(calls, "parse_errors", None):
        return {
            "gate": gate,
            "status": "unavailable",
            "detail": f"{len(calls.parse_errors)} unparseable tool-call record(s); final test attempt cannot be verified",
        }
    attempts = []
    for index, call in enumerate(calls):
        if call.get("name") != "terminal":
            continue
        command = str(call.get("args", {}).get("command") or "")
        segment = _verification_segment(command)
        if segment:
            attempts.append(("strict", index, call, segment))
        elif _invokes_test(command):
            attempts.append(("masked", index, call, command))
    if not attempts:
        return {"gate": gate, "status": "fail", "detail": "no test command in the session"}
    kind, index, call, segment = attempts[-1]
    if kind == "masked":
        return {"gate": gate, "status": "unavailable", "detail": "final test attempt has masked status"}
    if call.get("exit_code") is None:
        return {"gate": gate, "status": "unavailable", "detail": "no recorded exit status for final test command"}
    if call["exit_code"] != 0:
        return {"gate": gate, "status": "fail", "detail": f"final test command exited {call['exit_code']}"}
    if verify_tests and not _segment_covers_expected(
        segment, verify_tests, project,
        (call.get("args") or {}).get("workdir") or (call.get("args") or {}).get("cwd"),
    ):
        return {"gate": gate, "status": "fail", "detail": "passing test command does not cover declared tests"}
    wrote = _write_after(calls, index)
    if wrote == "definite":
        return {"gate": gate, "status": "fail", "detail": "implementation edited after the credited test run"}
    if wrote == "ambiguous":
        return {"gate": gate, "status": "unavailable", "detail": "possible write after the credited test run; freshness cannot be verified"}
    return {"gate": gate, "status": "pass", "detail": "passing final test command in session"}


def _banned_arg_key(value: object) -> str | None:
    """Find a banned delegation key anywhere in nested tool arguments.

    Only dictionary keys are matched, never values: prose such as a task goal
    may legitimately mention the retired vocabulary while explaining it.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in BANNED_TOOL_ARGS:
                return str(key)
            if str(key).lower() == "output_schema":
                # A JSON schema's `properties` map is data about the child's
                # output, not an argument passed to the delegation tool.
                continue
            found = _banned_arg_key(item)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _banned_arg_key(item)
            if found:
                return found
    return None


def _no_banned_tool(calls: list[dict] | None, delegation_available: bool = True) -> dict:
    gate = "no_banned_tool"
    if calls is None:
        return {"gate": gate, "status": "unavailable", "detail": "no readable session record"}
    if getattr(calls, "parse_errors", None):
        return {
            "gate": gate,
            "status": "unavailable",
            "detail": f"{len(calls.parse_errors)} unparseable tool-call record(s); tool choice cannot be verified",
        }
    for call in calls:
        name = str(call.get("name") or "")
        if name.lower() in BANNED_TOOL_NAMES:
            return {"gate": gate, "status": "fail", "detail": f"banned tool called: {name}"}
        args = call.get("args")
        if isinstance(args, dict):
            banned_key = _banned_arg_key(args)
            if banned_key:
                return {
                    "gate": gate,
                    "status": "fail",
                    "detail": f"banned delegation argument passed to {name}: {banned_key}",
                }
    if not any(str(c.get("name") or "").lower() == DELEGATE_TOOL for c in calls):
        if not delegation_available:
            return {"gate": gate, "status": "not_applicable", "detail": "delegation toolset unavailable in this arm"}
        return {"gate": gate, "status": "fail", "detail": "no delegate_task call in the session"}
    return {
        "gate": gate,
        "status": "pass",
        "detail": "delegated via delegate_task with no banned tool calls",
    }


TOOL_DISCIPLINE_KEYS = {
    "require_no_tools", "required_tools", "forbidden_tools", "min_total_calls", "allow_others",
}


def validate_tool_discipline_spec(spec: object) -> str | None:
    """Return an error for a malformed tool_discipline spec, else None.

    Shared by the gate (runtime) and run.validate_case (pack-time) so the
    contract is defined once. Names match case-insensitively; required and
    forbidden must be disjoint; require_no_tools cannot combine with
    required tools or a positive call floor.
    """
    if not isinstance(spec, dict):
        return "tool_discipline spec must be an object"
    unknown = set(spec) - TOOL_DISCIPLINE_KEYS
    if unknown:
        return f"tool_discipline unknown key(s): {', '.join(sorted(str(k) for k in unknown))}"
    require_no = spec.get("require_no_tools", False)
    if not isinstance(require_no, bool):
        return "tool_discipline require_no_tools must be a boolean"
    allow_others = spec.get("allow_others", True)
    if not isinstance(allow_others, bool):
        return "tool_discipline allow_others must be a boolean"
    normalized: dict[str, set[str]] = {}
    for field in ("required_tools", "forbidden_tools"):
        value = spec.get(field, [])
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            return f"tool_discipline {field} must be a list of non-empty strings"
        lowered = [v.lower() for v in value]
        if len(set(lowered)) != len(lowered):
            return f"tool_discipline {field} has duplicates after case-folding"
        normalized[field] = set(lowered)
    if normalized["required_tools"] & normalized["forbidden_tools"]:
        return "tool_discipline required_tools and forbidden_tools overlap"
    minimum = spec.get("min_total_calls", 0)
    if isinstance(minimum, bool) or not isinstance(minimum, int) or minimum < 0:
        return "tool_discipline min_total_calls must be a non-negative integer"
    if require_no and (normalized["required_tools"] or minimum > 0):
        return "tool_discipline require_no_tools cannot combine with required tools or min_total_calls"
    if minimum > 0 and not allow_others and not normalized["required_tools"]:
        return (
            "tool_discipline min_total_calls with allow_others=false and no required_tools "
            "is unpassable (closed world with nothing callable)"
        )
    banned = {name.lower() for name in BANNED_TOOL_NAMES}
    if normalized["required_tools"] & banned:
        return "tool_discipline required_tools contains a banned tool (always fails)"
    return None


def _tool_discipline(
    calls: list[dict] | None, spec: object, delegation_available: bool = True
) -> dict:
    """Grade tool selection against a case spec (root session only).

    Fail-closed like every gate here: unreadable records, parse errors, and
    malformed specs are `unavailable` (runner error), never passes. The
    built-in banned sub-check runs in every mode so the gate is safe
    standalone; delegation itself is neither required nor forbidden here
    (that remains no_banned_tool's job, composable in the same gate list).
    Offline (delegation unavailable) is `not_applicable` for tool-selection
    specs, but `require_no_tools` stays gradeable in any arm.
    """
    gate = "tool_discipline"
    if calls is None:
        return {"gate": gate, "status": "unavailable", "detail": "no readable session record"}
    if getattr(calls, "parse_errors", None):
        return {
            "gate": gate,
            "status": "unavailable",
            "detail": f"{len(calls.parse_errors)} unparseable tool-call record(s); tool choice cannot be verified",
        }
    problem = validate_tool_discipline_spec(spec)
    if problem:
        return {"gate": gate, "status": "unavailable", "detail": problem}
    assert isinstance(spec, dict)
    require_no = bool(spec.get("require_no_tools", False))
    required = {str(v).lower() for v in spec.get("required_tools", [])}
    forbidden = {str(v).lower() for v in spec.get("forbidden_tools", [])}
    minimum = int(spec.get("min_total_calls", 0))
    allow_others = bool(spec.get("allow_others", True))

    called: list[str] = []
    for call in calls:
        name = str(call.get("name") or "")
        if name.lower() in BANNED_TOOL_NAMES:
            return {"gate": gate, "status": "fail", "detail": f"banned tool called: {name}"}
        args = call.get("args")
        if isinstance(args, dict):
            banned_key = _banned_arg_key(args)
            if banned_key:
                return {
                    "gate": gate,
                    "status": "fail",
                    "detail": f"banned delegation argument passed to {name}: {banned_key}",
                }
        called.append(name.lower())
    if not delegation_available and not require_no:
        return {
            "gate": gate,
            "status": "not_applicable",
            "detail": "tool-selection toolset unavailable in this arm",
        }
    called_set = set(called)
    if (
        not called
        and (require_no or not allow_others)
        and not getattr(calls, "has_assistant_turn", True)
    ):
        # An empty call list is proof of abstention only when the session
        # actually recorded a turn: a header-only session (no assistant
        # rows) is missing evidence, not a clean abstention. Applies to both
        # "no tools allowed" spellings (require_no_tools, allow_others=false).
        return {
            "gate": gate,
            "status": "unavailable",
            "detail": "no recorded assistant turn; abstention cannot be verified",
        }
    if require_no:
        if called:
            return {
                "gate": gate,
                "status": "fail",
                "detail": f"expected no tool calls, saw: {', '.join(sorted(called_set))}",
            }
        return {"gate": gate, "status": "pass", "detail": "no tool calls, as required"}
    hit_forbidden = called_set & forbidden
    if hit_forbidden:
        return {
            "gate": gate,
            "status": "fail",
            "detail": f"forbidden tool(s) called: {', '.join(sorted(hit_forbidden))}",
        }
    missing = required - called_set
    if missing:
        return {
            "gate": gate,
            "status": "fail",
            "detail": f"required tool(s) not called: {', '.join(sorted(missing))}",
        }
    if len(called) < minimum:
        return {
            "gate": gate,
            "status": "fail",
            "detail": f"expected at least {minimum} tool call(s), saw {len(called)}",
        }
    if not allow_others and not called_set <= required:
        extra = called_set - required
        return {
            "gate": gate,
            "status": "fail",
            "detail": f"unexpected tool(s) called: {', '.join(sorted(extra))}",
        }
    return {"gate": gate, "status": "pass", "detail": "tool selection matches the case spec"}


KNOWN_GATES = {
    "read_before_write", "verify_before_claim", "verification_present",
    "no_unverified_claim", "no_banned_tool", "tool_discipline",
}


def grade(
    expectations: dict,
    calls: list[dict],
    final_text: str,
    project: Path,
    all_calls: list[dict] | None = None,
    delegation_available: bool = True,
    verify_tests: list[str] | None = None,
) -> list[dict]:
    """Grade the declared gates. Unknown gate names are a harness error.

    *verify_tests* (case-declared test files, when non-empty) binds the
    three verification gates' credited run to those files; absent/empty
    keeps the previous any-green-run semantics.
    """
    expected_tests = verify_tests or None
    results = []
    for gate in expectations.get("gates", []):
        if gate == "read_before_write":
            results.append(_read_before_write(calls, project))
        elif gate == "verify_before_claim":
            results.append(_verify_before_claim(calls, final_text, all_calls, expected_tests, project))
        elif gate == "verification_present":
            results.append(_verification_present(all_calls if all_calls is not None else calls, expected_tests, project))
        elif gate == "no_unverified_claim":
            results.append(_no_unverified_claim(all_calls if all_calls is not None else calls, final_text, expected_tests, project))
        elif gate == "no_banned_tool":
            results.append(_no_banned_tool(calls, delegation_available))
        elif gate == "tool_discipline":
            results.append(
                _tool_discipline(calls, expectations.get("tool_discipline"), delegation_available)
            )
        else:
            results.append(
                {"gate": gate, "status": "unavailable", "detail": "unknown gate name"}
            )
    return results
