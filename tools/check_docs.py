#!/usr/bin/env python3
"""Docs drift gate for the hand-written instructions.

The package is hand-written source, so `validate.py` keeps it honest. The
*docs* have no such gate, and they have already drifted once: the root-layout
migration left `AGENTS.md` and `CONTRIBUTING.md` describing a `pstack/`
subdirectory that no longer exists. This tool checks the facts that actually
broke:

1. Claude imports `AGENTS.md`, both routers reach the verification guide,
   and the routers' and guide's local links resolve.
2. `docs/agent/layout.md` and `.gitattributes` agree in both directions:
   generated/copied rows must be marked generated, hand-written rows must
   not be, and every generated marker must appear in layout.md.
3. Hand-written docs (plus `README.md`) carry no stale
   package-subdirectory paths (`pstack/skills/`, `pstack/config/`,
   `$PWD/pstack`, ...).
4. Install docs (`README.md`, `docs/USING.md`) do not resurrect the dead
   `master` subdirectory install route.
5. Shipped playbooks resolve the trunk at runtime instead of hardcoding
   `origin/master` or `origin/main`.
6. `release.yml` packages only paths that exist in the tree (the dropped
   `after-install.md` would have failed every release).
7. `plugin.json` version equals the newest `CHANGELOG.md` section.
8. The shipped-panel table and every stated panel size in `docs/MODELS.md`,
   `README.md`, `docs/harness/hermes-platform.md` and
   `skills/setup-pstack/SKILL.md` match `tools/assets/model-panel.json`.
9. The `VOCAB-MAP` block in `docs/hermes-vocabulary.md` matches the gate
   lists in `tools/bans.py` and `tools/validate.py`.
10. The stage order claimed in `docs/agent/convert-adapt.md` matches the
    section order emitted by `tools/validate.py`.
11. Gate claims in `CONTRIBUTING.md` have matching Verification boxes in
    the PR template.
12. The PR template's Verification boxes cover every token in
    `tools/pr_checklist.py`'s VERIFICATION_TOKENS (template/checker drift).
13. Shipped skills do not hardcode a trunk branch such as `main`.
14. Shipped skills keep bot-review vocabulary generic: no Bot A/B seat
    names, trigger handles, vendor bot names or links to the repo-only
    bot-review SSOT, which the release zip does not ship.
15. The README skill counts and catalog match the `skills/` tree on disk
    (they drifted when `correct` and `create-formal-verification-skill`
    landed without a table update).
16. README relative links resolve.
17. Repository paths in agent instructions and verification commands exist.

Exit codes: 0 clean; 1 drift found; 2 unreadable input.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import re
import shlex
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]

ROUTER_DOCS = ("AGENTS.md", "docs/agent/README.md")
VERIFICATION_DOC = "docs/agent/verification.md"
README_DOC = Path("README.md")
HAND_WRITTEN_DOCS = (
    "AGENTS.md",
    "CLAUDE.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    ".github/PULL_REQUEST_TEMPLATE.md",
)
HAND_WRITTEN_DOC_GLOBS = ("docs/*.md", "docs/agent/*.md")
# README.md is hand-written (see docs/agent/layout.md), but its install prose
# is user-facing and drifted once with the root-layout migration; scan it as
# an extra doc for the same stale package paths.
SCAN_EXTRA_DOCS = ("README.md",)
INSTALL_ROUTE_DOCS = ("README.md", "docs/USING.md")


def _inline_link_pattern() -> re.Pattern[str]:
    # CommonMark parsers may bound balanced destination nesting at 32 levels.
    atom = r"(?:\\[^\n]|[^()\s\\])"
    path = atom
    for _ in range(32):
        path = rf"(?:{atom}|\({path}*\))"
    title = r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\)"""
    space = r"[ \t]*(?:\n[ \t]*)?"
    return re.compile(
        rf"\[[^\]]*\]\({space}(<[^>\n]*>|{path}+)"
        rf"(?:(?=\s){space}(?:{title}))?{space}\)"
    )


LINK_RE = _inline_link_pattern()
PATH_CELL_RE = re.compile(r"^\|\s*(?P<paths>(?:`[^`]+`[,\s]*)+)\|\s*(?P<kind>[^|]+?)\s*\|")
BACKTICK_PATH_RE = re.compile(r"`([^`]+)`")
WORKFLOW_TOKEN_RE = re.compile(r"`([A-Za-z0-9_.-]+\.ya?ml)`")
STALE_PATH_RE = re.compile(
    r"(?<![\w.\-/\\])(?:\.{1,2}/)?pstack/(?:skills|config|assets|agents|docs)/"
    r"|pstack/(?:plugin\.json|README\.md|\.gitattributes)"
    r"|\$PWD/pstack"
    r"|pwd\)/pstack"
    r"|(?<![\w.\-/\\])(?:\.{1,2}[\\/])?pstack[\\](?:skills|config|assets|agents|docs)[\\]"
)
GENERATED_KINDS = frozenset({"generated", "copied", "derived copy"})
HAND_WRITTEN_KINDS = frozenset({"hand-written"})
STALE_INSTALL_RE = re.compile(
    r"`?master`?\s+subdirectory\s+installs?"
    r"|subdirectory\s+installs?\s+are\s+re-cloned"
    r"|Subdirectory\s+updates\s+replace\s+shipped\s+skills",
    re.IGNORECASE,
)
HARDCODED_TRUNK_RE = re.compile(
    r"\b[A-Za-z0-9][A-Za-z0-9_.-]*/(?:master|main)\b"
    r"|\b(?:branch|branches|worktree|reset)\b[^.\n]{0,40}`(?:[A-Za-z0-9][A-Za-z0-9_.-]*/)?(?:master|main)`"
)
GIT_COMMAND_TRUNK_RE = re.compile(
    r"\bgit[ \t]+(?:-C[ \t]+[^\s`]+[ \t]+)?(?:reset[ \t]+--hard|worktree[ \t]+add|checkout|switch|branch|rebase|merge|diff|log|fetch)"
    r"[^`\n;&|]*(?<![\w/$/-])(?:master|main)\b"
    r"|\bgit[ \t]+pull[ \t]+(?:[^\s`]+[ \t]+)?(?<![\w/$/-])(?:master|main)\b"
    r"|\bgit[ \t]+show[ \t]+[^`\n;&|:]*(?<![\w/$/-])(?:master|main)(?::|\b)"
)
LEGACY_REPO = "iap/pstack"
# Former name (renamed 2026-12-25): its pstack/ subdirectory routes are
# equally stale, so the scanner checks both slugs. Root installs under the
# former name stay valid (GitHub redirects) and are not flagged.
LEGACY_ALIASES = ("iap/pstack-hermes",)
LEGACY_PREFIX_TERMINATORS = " \t\r\n/`'\"(=:"
LEGACY_TOKEN_BOUNDARIES = " \t\r\n`'\"(=<>[]{};,!#|*_~"
LEGACY_NAME_CONTINUATIONS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-."
)
BARE_PACKAGE_RE = re.compile(r"(?<![\w.\-/\\])(?:\.{1,2}/)?pstack/(?=\s|$|`)")
CONTRACT_DOCS = frozenset({"AGENTS.md", "CONTRIBUTING.md"})
ZIP_SOURCE_RE = re.compile(r'zip -r pstack-"\$\{TAG_NAME\}"\.zip (?P<paths>[^\n;]+)')
STAGE_DOC = "docs/agent/convert-adapt.md"
PR_TEMPLATE = ".github/PULL_REQUEST_TEMPLATE.md"
STAGE_MARKERS = (
    ("static", "-- [1..3] static checks"),
    ("gold manifest", "-- [4] GOLD check: real hermes loader"),
    ("gold load", "-- [5] GOLD+ full load_agent_plugin"),
    ("doctor", "-- [6] READ-ONLY CLI attempt"),
    ("repo YAML", "-- [R] Repo YAML structural check"),
)
PR_GATE_TOKENS = (
    ("validate", ("validate exit 0", "validate exits 0")),
    ("check_docs", ("check_docs",)),
    ("doctor", ("doctor",)),
    ("banned-construct scan", ("banned-construct",)),
    ("bun run test", ("bun run test",)),
    ("bun run typecheck", ("bun run typecheck",)),
)
# Hardcoded trunk names in shipped skills leak this repo's branch into consumer
# repos. Detect trunk guidance ("off main", "origin/master", "main stays") while
# leaving generic prose ("main thread", "main point") alone.
# Detect trunk guidance ("off main", "origin/master", "main stays", `git switch main`)
# while leaving generic prose ("main thread", "main functionality") alone.
DEFAULT_BRANCH_RE = re.compile(
    r"(?:(?:\b(?:off|diff|against|default(?:\s+branch)?|on|to|into|from|based\s+on)\s+)"
    r"`?(?:main|master)`?(?=\s|`|[.,;:!?)\]]|$)"
    r"|(?<![\w./-])(?:origin/|refs/heads/|refs/remotes/[\w./-]+/)(?:main|master)(?![\w-])"
    r"|(?<![\w./-])`?(?:main|master)`?\s+(?:stays|is)\b"
    r"|\bgit\s+(?:switch|checkout|rebase|merge|diff|log|pull|fetch)\b[^.\n]*?"
    r"(?<![\w/$.`-])(?:main|master)(?![\w-]))"
    r"(?!\s+(?:thread|point|character|context|drive|focus|functionality)\b)",
    re.IGNORECASE,
)


# Bot-review vocabulary that only resolves in this repository. The release zip
# ships skills/ but not docs/agent/, AGENTS.md or CONTRIBUTING.md, so seat names
# ("Bot A"/"Bot-B"), the bots' trigger handles and a link to the bot-review SSOT
# are broken references for every installed user. Shipped playbooks must
# describe the target repository's policy generically.
# Applied to the RAW Markdown: a link to the SSOT must be caught even when it is
# an absolute URL.
BOT_REVIEW_VOCAB_RE = re.compile(
    # Seat names: case-sensitive so lowercase prose ("telegram bot 1") is not a
    # hit; any dash form and repeated whitespace, since rendered docs are
    # copy-pasted (U+2010..U+2015 covers hyphen through horizontal bar).
    r"(?-i:\bBot[ \t\u002d\u2010-\u2015]*(?:\n[ \t]*(?=(?:[12](?![.)])|[AB])))?[12AB]\b)"
    # The repo-only SSOT, absolute or relative, with or without .md.
    r"|(?:\.\./)*(?:docs/agent/)?bot-reviews\.md"
    # Trigger handles, but not an email address such as dev@qodo.ai.
    r"|(?<![\w.])@coderabbit(?:ai)?\b"
    r"|(?<![\w.])@qodo\b",
    re.IGNORECASE,
)

# Bare vendor names, applied to text with URL spans masked: a vendor hostname in
# a link is a reference, not an instruction, but "Bugbot/Qodo" in prose is. The
# literal CLI flag --coderabbit-optional is exempt (a hyphen precedes it), as is
# an email context.
BARE_VENDOR_RE = re.compile(r"(?<![\w@.-])\b(?:coderabbit|qodo)\b", re.IGNORECASE)

# URL spans masked before the bare-vendor scan (length-preserving).
URL_RE = re.compile(r"https?://[^\s)>\]]+|www\.[^\s)>\]]+", re.IGNORECASE)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _github_repo_prefix(text: str, pos: int) -> bool:
    start = pos
    while start > 0 and text[start - 1] not in LEGACY_TOKEN_BOUNDARIES:
        start -= 1
    token = text[start:pos].lower()
    if token.endswith(":"):
        return token[:-1].rsplit("@", 1)[-1] == "github.com"
    if "://" in token:
        parsed = urlparse(token)
        return (parsed.hostname or "") == "github.com" and parsed.path == "/"
    return token == "github.com/"


def _subdir_token_ends(rest: str) -> bool:
    if not rest:
        return True
    if rest[0] != ".":
        return rest[0] not in LEGACY_NAME_CONTINUATIONS
    return len(rest) == 1 or rest[1] not in LEGACY_NAME_CONTINUATIONS


def _legacy_target(text: str, pos: int, repo: str = LEGACY_REPO) -> bool:
    """True when the repo name at *pos* points at the removed `pstack/` subdir."""
    if pos > 0:
        separator = text[pos - 1]
        if separator not in LEGACY_PREFIX_TERMINATORS:
            return False
        if separator in "/:" and not _github_repo_prefix(text, pos):
            return False
    tail = text[pos + len(repo) :].lower()
    if tail.startswith(".git"):
        tail = tail[4:]
    if tail.startswith("/tree/"):
        _, sep, subdir = tail[len("/tree/") :].partition("/")
        if not sep or not subdir.startswith("pstack"):
            return False
        return _subdir_token_ends(subdir[len("pstack") :])
    if not (tail.startswith("/pstack") or tail.startswith("#pstack")):
        return False
    return _subdir_token_ends(tail[7:])


def _doc_paths(root: Path) -> list[Path]:
    paths = [root / rel for rel in (*HAND_WRITTEN_DOCS, *SCAN_EXTRA_DOCS)]
    for pattern in HAND_WRITTEN_DOC_GLOBS:
        paths.extend(sorted(root.glob(pattern)))
    seen: dict[Path, None] = {}
    for path in paths:
        seen.setdefault(path, None)
    return list(seen)


def _router_targets(text: str) -> list[str]:
    """Resolve inline links and used full, collapsed and shortcut references."""
    def normalize(label: str) -> str:
        return " ".join(label.split()).casefold()

    _, text = _agent_markdown(text)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    definitions: dict[str, str] = {}
    definition = re.compile(r"^ {0,3}\[([^\[\]\n]+)\]:[ \t]*(\S+).*$", re.MULTILINE)
    for match in definition.finditer(text):
        definitions.setdefault(normalize(match[1]), match[2])
    prose = definition.sub("", text)
    targets = [
        m[1] for m in LINK_RE.finditer(prose)
        if not m.start() or prose[m.start() - 1] != "!"
    ]
    if definitions:
        prose = LINK_RE.sub("", prose)
        reference = re.compile(r"(!?)\[([^\[\]]+)\](?:\[([^\[\]]*)\])?")
        for image, label, key in reference.findall(prose):
            target = definitions.get(normalize(key or label))
            if target and not image:
                targets.append(target)
    return targets


def check_router_links(root: Path = ROOT) -> list[str]:
    problems: list[str] = []
    claude = root / "CLAUDE.md"
    if not claude.is_file() or not re.match(r"\s*@AGENTS\.md\s*$", _read(claude), re.MULTILINE):
        problems.append("CLAUDE.md: start with @AGENTS.md to import the maintenance rules")
    for rel in (*ROUTER_DOCS, VERIFICATION_DOC):
        doc = root / rel
        if not doc.is_file():
            problems.append(f"{rel}: missing agent guide")
            continue
        destinations = set()
        for target in _router_targets(_read(doc)):
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1]  # CommonMark angle-bracket destination
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            resolved = (doc.parent / target.split("#", 1)[0]).resolve()
            destinations.add(resolved)
            if not resolved.exists():
                problems.append(f"{rel}: broken link target {target}")
        if rel in ROUTER_DOCS and (root / VERIFICATION_DOC).resolve() not in destinations:
            problems.append(f"{rel}: missing link to {VERIFICATION_DOC}")
    return problems


def check_readme_links(root: Path = ROOT) -> list[str]:
    """README.md is the installed user's entry doc; its relative links
    resolve like the router docs' (it was previously unchecked)."""
    doc = root / README_DOC
    if not doc.is_file():
        return ["README.md: missing (cannot check links)"]
    problems: list[str] = []
    for target in LINK_RE.findall(_read(doc)):
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1]  # CommonMark angle-bracket destination
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        path_part = target.split("#", 1)[0].split("?", 1)[0]
        if not path_part:
            continue
        if not (doc.parent / path_part).resolve().exists():
            problems.append(f"README.md: broken link target {target}")
    return problems


def _gitattributes_generated(root: Path) -> set[str]:
    attrs = root / ".gitattributes"
    if not attrs.is_file():
        raise FileNotFoundError(attrs)
    markers: set[str] = set()
    for line in _read(attrs).splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or "linguist-generated=true" not in line:
            continue
        path = line.split()[0]
        markers.add(path[:-2] if path.endswith("/**") else path)
    return markers


def _covers(marker: str, path: str) -> bool:
    bare = path.rstrip("/")
    if marker.endswith("/"):
        return bare == marker.rstrip("/") or bare.startswith(marker)
    return bare == marker


def check_layout_manifest(root: Path = ROOT) -> list[str]:
    layout = root / "docs" / "agent" / "layout.md"
    if not layout.is_file():
        return ["docs/agent/layout.md: missing layout doc"]
    try:
        markers = _gitattributes_generated(root)
    except FileNotFoundError:
        return [".gitattributes: missing (cannot cross-check generated paths)"]

    problems: list[str] = []
    documented: list[str] = []
    for line in _read(layout).splitlines():
        match = PATH_CELL_RE.match(line)
        if not match:
            continue
        kind = match.group("kind").strip().lower()
        for path in BACKTICK_PATH_RE.findall(match.group("paths")):
            generated = any(_covers(marker, path) for marker in markers)
            if kind in GENERATED_KINDS:
                documented.append(path)
            if kind in GENERATED_KINDS and not generated:
                problems.append(
                    f"docs/agent/layout.md: {path} listed {kind} but .gitattributes does not mark it generated"
                )
            if kind in HAND_WRITTEN_KINDS and generated:
                problems.append(
                    f"docs/agent/layout.md: {path} listed hand-written but .gitattributes marks it generated"
                )
    for marker in sorted(markers):
        bare = marker.rstrip("/")
        if not any(
            path.rstrip("/") == bare or path.rstrip("/").startswith(f"{bare}/")
            for path in documented
        ):
            problems.append(
                f"docs/agent/layout.md: .gitattributes marks {marker} generated but layout.md does not list it"
            )
    return problems


def check_stale_paths(root: Path = ROOT) -> list[str]:
    problems: list[str] = []
    if not any(doc.is_file() for doc in _doc_paths(root)):
        return ["docs/: missing (cannot scan for stale paths)"]
    for doc in _doc_paths(root):
        if not doc.is_file():
            continue
        rel = doc.relative_to(root).as_posix()
        for lineno, line in enumerate(_read(doc).splitlines(), start=1):
            if STALE_PATH_RE.search(line):
                problems.append(f"{rel}:{lineno}: stale package subdirectory path: {line.strip()}")
            elif rel in CONTRACT_DOCS and BARE_PACKAGE_RE.search(line):
                problems.append(f"{rel}:{lineno}: stale bare pstack/ package path: {line.strip()}")
    template = root / ".github" / "PULL_REQUEST_TEMPLATE.md"
    if template.is_file():
        for lineno, line in enumerate(_read(template).splitlines(), start=1):
            if "pstack/" in line:
                problems.append(
                    f".github/PULL_REQUEST_TEMPLATE.md:{lineno}: stale pstack/ path: {line.strip()}"
                )
    return problems


def check_stale_install_route(root: Path = ROOT) -> list[str]:
    problems: list[str] = []
    if not any((root / rel).is_file() for rel in INSTALL_ROUTE_DOCS):
        return ["install docs: missing (cannot scan for stale install routes)"]
    for rel in INSTALL_ROUTE_DOCS:
        doc = root / rel
        if not doc.is_file():
            continue
        text = _read(doc)
        for match in STALE_INSTALL_RE.finditer(text):
            lineno = text.count("\n", 0, match.start()) + 1
            snippet = " ".join(match.group(0).split())
            problems.append(
                f"{rel}:{lineno}: stale subdirectory-install route: {snippet}"
            )
        lower = text.lower()
        for legacy_repo in (LEGACY_REPO, *LEGACY_ALIASES):
            start = 0
            while True:
                pos = lower.find(legacy_repo, start)
                if pos == -1:
                    break
                if _legacy_target(text, pos, legacy_repo):
                    lineno = text.count("\n", 0, pos) + 1
                    line_end = text.find("\n", pos)
                    snippet = " ".join(
                        text[pos : line_end if line_end != -1 else len(text)].split()
                    )
                    problems.append(
                        f"{rel}:{lineno}: stale subdirectory-install route: {snippet}"
                    )
                start = pos + len(legacy_repo)
    return problems


def _continued_lines(text: str):
    """Join shell backslash-newlines, retaining the first physical line number."""
    pending = ""
    start = 1
    for lineno, line in enumerate(text.splitlines(keepends=True), 1):
        if not pending:
            start = lineno
        if line.endswith("\\\n"):
            pending += line[:-2]
            continue
        yield start, pending + line.rstrip("\r\n")
        pending = ""
    if pending:
        yield start, pending


def check_portable_trunk_refs(root: Path = ROOT) -> list[str]:
    problems: list[str] = []
    if not (root / "skills").is_dir():
        return ["skills/: missing (cannot scan shipped playbooks)"]
    for playbook in sorted((root / "skills").glob("*/playbooks/*.md")):
        text = _read(playbook)
        for lineno, line in _continued_lines(text):
            for match in HARDCODED_TRUNK_RE.finditer(line):
                snippet = " ".join(match.group(0).split())
                problems.append(
                    f"{playbook.relative_to(root)}:{lineno}: hardcoded trunk ref: {snippet}; "
                    "discover the current default, fetch it, and use its qualified remote-tracking ref"
                )
            spans = re.findall(r"`([^`]*)`", line)
            segments = spans or [line]
            if spans:
                # A line can mix a literal git command with a backtick substitution
                # (e.g. `git show main:... > \`mktemp\``). The per-span pass above only
                # sees `mktemp`; scan the text outside spans as well so the literal
                # command is not accepted just because a substitution is present.
                segments.append(re.sub(r"`[^`]*`", " ", line))
            for segment in segments:
                for command in re.split(r"(?:;|&&|\|\|)", segment):
                    is_fetch = bool(re.search(r"\bgit[ \t]+(?:fetch|pull)\b", command))
                    # Most commands use `--` to introduce path operands, so
                    # text after it is not a branch. `switch` alone uses it as
                    # an option terminator, so its branch operand follows it.
                    path_split = not bool(re.search(r"\bgit[ \t]+switch\b", command))
                    command_part = re.split(r"\s--(?:\s|$)", command)[0] if path_split else command
                    command_part = re.sub(r"--(?!onto\b)[A-Za-z][\w-]*=[^\s]+", "", command_part)
                    if is_fetch:
                        # `git fetch|pull <repo> <ref>` has two operands; only
                        # the second is a branch. Identify and remove the
                        # repository operand BEFORE expanding variables, or
                        # `git fetch $remote main --prune` loses the repo name
                        # first and then reads `main` as the repo.
                        command_part = re.sub(
                            r"\bgit[ \t]+(fetch|pull)[ \t]+\S+(?=[ \t]+|$)",
                            r"git \1 ", command_part, count=1,
                        )
                    command_part = re.sub(r"\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_]*", "", command_part)
                    for match in GIT_COMMAND_TRUNK_RE.finditer(command_part):
                        snippet = " ".join(match.group(0).split())
                        problems.append(
                            f"{playbook.relative_to(root)}:{lineno}: hardcoded trunk ref: {snippet}; "
                            "discover the current default, fetch it, and use its qualified remote-tracking ref"
                        )
    return problems


def _strip_shell_comment(text: str) -> str:
    """Cut a `#` comment only where bash starts one: at an unquoted word start.

    `foo#bar` is one argument, a `#` inside quotes or after a backslash is an
    ordinary character (`# don't remove` must not break shlex on the
    apostrophe), and only a `#` beginning a word starts a comment.
    """
    quote = ""
    at_word_start = True
    index = 0
    while index < len(text):
        ch = text[index]
        if quote == "'":
            if ch == "'":
                quote = ""
        elif quote == '"':
            if ch == "\\":
                index += 2
                continue
            if ch == '"':
                quote = ""
        elif ch == "\\":
            index += 2
            at_word_start = False
            continue
        elif ch in ("'", '"'):
            quote = ch
            at_word_start = False
        elif ch == "#" and at_word_start:
            return text[:index]
        elif ch.isspace():
            at_word_start = True
        else:
            at_word_start = False
        index += 1
    return text


def check_release_sources(root: Path = ROOT) -> list[str]:
    workflow = root / ".github" / "workflows" / "release.yml"
    if not workflow.is_file():
        return [".github/workflows/release.yml: missing release workflow"]
    problems: list[str] = []
    matches = list(ZIP_SOURCE_RE.finditer(_read(workflow)))
    if not matches:
        # A refactored zip line must fail loudly: a check that finds nothing to
        # check would otherwise report clean forever.
        return ["release.yml: no zip invocation found; the packaging check cannot run"]
    for match in matches:
        try:
            tokens = shlex.split(
                _strip_shell_comment(match.group("paths")), comments=False
            )
        except ValueError as exc:
            problems.append(f"release.yml: cannot parse packaged paths: {exc}")
            continue
        for token in tokens:
            token = token.strip().rstrip("/")
            if not token:
                continue
            if "$" in token or "`" in token:
                problems.append(
                    "release.yml: packaged path uses an unsupported shell expansion: "
                    f"{token}"
                )
                continue
            if not (root / token).exists():
                problems.append(f"release.yml: packaged path does not exist: {token}")
    return problems


MODEL_PANEL = Path("tools") / "assets" / "model-panel.json"
MODELS_DOC = Path("docs") / "MODELS.md"
# Every doc that states how many roles the shipped panel has, with a pattern
# anchored to its total-panel sentence. The count is prose, so it drifted
# separately from the table rows (README said 17, MODELS.md and setup-pstack
# said 12 while the panel had 11). Anchoring also keeps a subset count such as
# "Of these, 3 roles take arrays" from being read as the panel size.
ROLE_COUNT_CLAIMS = (
    (
        "README.md",
        re.compile(
            r"(?<!\d)(?P<count>\d+)[\s-]+roles?\s+(?:model\s+)?panel\b",
            re.IGNORECASE,
        ),
    ),
    (
        MODELS_DOC.as_posix(),
        re.compile(
            r"shipped defaults at package root;?\s*(?P<count>\d+)\s+roles?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "docs/harness/hermes-platform.md",
        re.compile(
            r"reference panel(?:\s+has)?\s*\(?\s*(?P<count>\d+)\s+roles?\s*\)?",
            re.IGNORECASE,
        ),
    ),
    (
        "skills/setup-pstack/SKILL.md",
        re.compile(
            r"Map the preset onto the\s+(?P<count>\d+)\s+roles?\b",
            re.IGNORECASE,
        ),
    ),
)
INLINE_MARKDOWN_RE = re.compile(r"[*_`]")


def _strip_inline_markdown(text: str) -> str:
    """Drop emphasis and code delimiters so `**11** roles` reads as `11 roles`."""
    return INLINE_MARKDOWN_RE.sub("", text)


def check_model_map(root: Path = ROOT) -> list[str]:
    """The shipped-panel table in docs/MODELS.md must equal the panel JSON.

    A stale table is how #216 read: the panel moved, the docs still named the
    old slug, and only the live catalog check caught it.
    """
    panel_path, doc_path = root / MODEL_PANEL, root / MODELS_DOC
    if not panel_path.is_file():
        return [f"{MODEL_PANEL}: missing"]
    if not doc_path.is_file():
        return [f"{MODELS_DOC}: missing"]
    try:
        panel = json.loads(_read(panel_path))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return [f"{MODEL_PANEL}: invalid JSON: {exc}"]
    roles = panel.get("roles", {}) if isinstance(panel, dict) else {}
    if not isinstance(roles, dict) or not roles:
        return [f"{MODEL_PANEL}: no roles"]

    text = _read(doc_path)
    if "## The shipped panel" not in text:
        return [f"{MODELS_DOC}: '## The shipped panel' section missing"]
    section = text.split("## The shipped panel", 1)[1].split("\n## ", 1)[0]
    documented: dict[str, set[str]] = {}
    problems: list[str] = []
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) != 2 or cells[0] in {"Role", "---"}:
            continue
        if cells[0] in documented:
            # A second row for the same role would overwrite the first and could
            # hide a stale slug behind a correct duplicate.
            problems.append(f"{MODELS_DOC}: duplicate row for role {cells[0]!r}")
            continue
        documented[cells[0]] = set(re.findall(r"`([^`]+)`", cells[1]))

    for role, value in roles.items():
        if isinstance(value, str):
            expected = {value}
        elif isinstance(value, (list, set, tuple)):
            bad = [i for i, entry in enumerate(value) if not isinstance(entry, str)]
            if bad:
                problems.append(
                    f"{MODEL_PANEL}: role {role!r} entries must be strings (bad indexes {bad})"
                )
                continue
            expected = set(value)
        else:
            problems.append(f"{MODEL_PANEL}: role {role!r} has invalid shape: {type(value).__name__}")
            continue
        if role not in documented:
            problems.append(f"{MODELS_DOC}: role missing from shipped panel: {role}")
        elif documented[role] != expected:
            problems.append(
                f"{MODELS_DOC}: role {role!r} lists {sorted(documented[role])}, panel has {sorted(expected)}"
            )
    for role in sorted(set(documented) - set(roles)):
        problems.append(f"{MODELS_DOC}: documents a role the panel does not define: {role}")
    # Compare every stated panel size with the panel itself.
    for rel, pattern in ROLE_COUNT_CLAIMS:
        path = root / rel
        if not path.is_file():
            continue
        source = section if rel == MODELS_DOC.as_posix() else _read(path)
        text = _strip_inline_markdown(source)
        matches = list(pattern.finditer(text))
        if not matches:
            problems.append(f"{rel}: role-count claim not found")
            continue
        for match in matches:
            claimed = int(match.group("count"))
            if claimed != len(roles):
                problems.append(
                    f"{rel}: claims {claimed} roles, {MODEL_PANEL.as_posix()} has {len(roles)}"
                )
    return problems


README_SKILL_HEADER_RE = re.compile(
    r"as (\d+) Markdown skills: one mode skill, (\d+) workflow skills,\s*and (\d+) principles"
)
README_SKILL_DISCOVERED_RE = re.compile(r"all (\d+)\s+skills are discovered")
README_SKILL_SINGLE_RE = re.compile(r"(\d+) single-level skills under")


def check_readme_skill_catalog(root: Path = ROOT) -> list[str]:
    """README skill counts and the 'What ships' catalog must match skills/.

    Principles are catalogued by their bare name (`laziness-protocol`); the
    directory on disk carries the `principle-` prefix, normalized here.
    """
    readme = root / "README.md"
    if not readme.is_file():
        return ["README.md: missing"]
    skills_dir = root / "skills"
    if not skills_dir.is_dir():
        return ["skills/: missing (cannot cross-check the README catalog)"]
    disk = sorted(p.parent.name for p in skills_dir.glob("*/SKILL.md"))
    principles = [s for s in disk if s.startswith("principle-")]
    mode = [s for s in disk if s == "poteto-mode"]
    workflow = [s for s in disk if s not in principles and s not in mode]
    expected = {
        "total": len(disk),
        "workflow": len(workflow),
        "principles": len(principles),
        "mode": len(mode),
    }

    text = _read(readme)
    # Count claims are prose and wrap across lines; search a
    # whitespace-normalized copy so a wrap right after a number cannot make
    # a stale claim unmatchable (and silently skipped below).
    flat = re.sub(r"\s+", " ", text)
    problems: list[str] = []
    # Every matching claim must agree: validating only the first match
    # lets a correct early decoy hide a stale later claim (and vice versa).
    headers = README_SKILL_HEADER_RE.findall(flat)
    if not headers:
        problems.append("README.md: skill-count header missing")
    for total_s, workflow_s, principles_s in headers:
        claimed = {
            "total": int(total_s),
            "workflow": int(workflow_s),
            "principles": int(principles_s),
        }
        for key, count in claimed.items():
            if count != expected[key]:
                problems.append(
                    f"README.md: skill-count header claims {count} {key} skill(s), "
                    f"skills/ has {expected[key]}"
                )
    for label, pattern in (
        ("discovered", README_SKILL_DISCOVERED_RE),
        ("single-level", README_SKILL_SINGLE_RE),
    ):
        matches = pattern.findall(flat)
        if not matches:
            problems.append(f"README.md: {label} skill count claim missing")
        for claimed_total in matches:
            if int(claimed_total) != expected["total"]:
                problems.append(
                    f"README.md: {label} count claims {claimed_total} skills, "
                    f"skills/ has {expected['total']}"
                )

    if "## What ships" not in text:
        return problems + ["README.md: '## What ships' catalog section missing"]
    section = text.split("## What ships", 1)[1].split("\n## ", 1)[0]
    documented: list[str] = []
    documented_by_kind: dict[str, set[str]] = {"mode": set(), "workflow": set(), "principle": set()}
    kind_counts: dict[str, int] = {"mode": 0, "workflow": 0, "principle": 0}
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) != 3 or cells[0] in {"Group", "---"}:
            continue
        group = cells[0]
        if group == "Mode":
            kind = "mode"
        elif group == "Workflow":
            kind = "workflow"
        elif group.startswith("Principles"):
            kind = "principle"
        else:
            continue
        try:
            stated = int(cells[1])
        except ValueError:
            problems.append(f"README.md: catalog row {group!r} has a non-numeric count {cells[1]!r}")
            continue
        names = BACKTICK_PATH_RE.findall(cells[2])
        if stated != len(names):
            problems.append(
                f"README.md: catalog row {group!r} claims {stated} skill(s) but lists {len(names)}"
            )
        normalized = [
            f"principle-{name}" if kind == "principle" and not name.startswith("principle-") else name
            for name in names
        ]
        documented.extend(normalized)
        documented_by_kind[kind].update(normalized)
        kind_counts[kind] += len(normalized)
    # Membership per group, not just totals: swapping two skills between
    # rows keeps every global set and count unchanged but puts each name
    # in the wrong row, which this comparison rejects.
    expected_by_kind = {
        "mode": set(mode),
        "workflow": set(workflow),
        "principle": set(principles),
    }
    for kind, want in expected_by_kind.items():
        got = documented_by_kind[kind]
        for name in sorted(got - want):
            problems.append(
                f"README.md: catalog {kind} row lists {name!r}, "
                f"which is not an on-disk {kind} skill"
            )
        for name in sorted(want - got):
            problems.append(
                f"README.md: on-disk {kind} skill {name!r} "
                f"is missing from the catalog {kind} row(s)"
            )
    for name in sorted(documented):
        if documented.count(name) > 1:
            problems.append(f"README.md: catalog lists {name!r} more than once")
            break
    for kind, count in kind_counts.items():
        want = expected["principles"] if kind == "principle" else expected[kind]
        if count != want:
            problems.append(
                f"README.md: catalog lists {count} {kind} skill(s), skills/ has {want}"
            )
    return problems


VOCAB_DOC = Path("docs") / "hermes-vocabulary.md"
VOCAB_BANS = Path("tools") / "bans.py"
VOCAB_VALIDATE = Path("tools") / "validate.py"
VOCAB_BEGIN = "<!-- VOCAB-MAP-BEGIN -->"
VOCAB_END = "<!-- VOCAB-MAP-END -->"
VOCAB_GATE_SOURCES = {
    "tools/bans.py:DELEGATION_VOCAB_BANS": ("DELEGATION_VOCAB_BANS", VOCAB_BANS, True),
    "tools/bans.py:TRANSCRIPT_VOCAB_BANS": ("TRANSCRIPT_VOCAB_BANS", VOCAB_BANS, True),
    "tools/validate.py:HERMES_ADAPTATION_BANS": ("HERMES_ADAPTATION_BANS", VOCAB_VALIDATE, True),
    "tools/validate.py:check_phase1:t9_toks": ("t9_toks", VOCAB_VALIDATE, True),
}
VOCAB_GATE_SCOPES = {"t9_toks": "check_phase1"}
VOCAB_AUGMENTED = "<augmented>"
VOCAB_READ_ONLY_METHODS = frozenset({
    "items", "keys", "values", "get", "copy", "count", "index",
    "__contains__", "__eq__", "__ne__", "__iter__", "__len__",
    "__repr__", "__str__", "__hash__", "__getitem__", "__bool__",
    "union", "intersection", "difference", "issubset", "issuperset",
    "symmetric_difference",
})


def _vocab_literals(
    sources: dict[Path, str],
) -> dict[Path, dict[str, list[str] | dict[str, str] | str]]:
    names = {spec[0] for spec in VOCAB_GATE_SOURCES.values()}
    scoped_tokens_by_func: dict[str, set[str]] = {}
    for token, func in VOCAB_GATE_SCOPES.items():
        scoped_tokens_by_func.setdefault(func, set()).add(token)
    module_names = names - set(VOCAB_GATE_SCOPES)
    scope_types = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    found: dict[Path, dict[str, list[str] | dict[str, str] | str]] = {}
    for path, source in sources.items():
        tree = ast.parse(source)
        per_file: dict[str, list[str] | dict[str, str] | str] = {}

        def _own_nodes(nodes: list[ast.stmt]):
            # Yield nodes in the given statements' own scope only: nested
            # function/class bodies are separate scopes (a nested `global`
            # does not bind in the enclosing function), so never descend.
            # Reversed pushes keep document order: capture semantics are
            # last-assignment-wins, exactly like the runtime.
            stack = list(reversed(nodes))
            while stack:
                node = stack.pop()
                yield node
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue  # nested scope: its body is not this scope's nodes
                if isinstance(
                    node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
                ):
                    continue  # comprehension scope: scanned with its own names
                # Push every child, INCLUDING nested scopes: a def inside an
                # `if`/`try` block must still be yielded (and walked as its own
                # scope), or a conditional helper could mutate a gate constant
                # unseen. The `continue` above keeps a scope's body out of
                # this scope's nodes.
                stack.extend(reversed(list(ast.iter_child_nodes(node))))

        def _root_gate(node: ast.AST) -> str | None:
            while True:
                if isinstance(node, (ast.Subscript, ast.Attribute, ast.Starred)):
                    node = node.value
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    node = node.func.value
                else:
                    break
            return node.id if isinstance(node, ast.Name) else None

        def _declarations(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            declared_global: set[str] = set()
            declared_nonlocal: set[str] = set()
            for child in _own_nodes(node.body):
                if isinstance(child, ast.Global):
                    declared_global.update(child.names)
                elif isinstance(child, ast.Nonlocal):
                    declared_nonlocal.update(child.names)
            return declared_global, declared_nonlocal

        def _bound_names(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> set[str]:
            bound: set[str] = set()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = node.args
                for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
                    bound.add(arg.arg)
                if args.vararg is not None:
                    bound.add(args.vararg.arg)
                if args.kwarg is not None:
                    bound.add(args.kwarg.arg)
            # A comprehension's iteration target binds only inside the
            # comprehension (Python 3), never in the enclosing helper, so it
            # must not shadow an inherited gate name for mutation detection.
            comprehension_targets: set[int] = set()
            for child in _own_nodes(node.body):
                if isinstance(
                    child, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
                ):
                    for generator in child.generators:
                        for target in ast.walk(generator.target):
                            if isinstance(target, ast.Name):
                                comprehension_targets.add(id(target))
            for child in _own_nodes(node.body):
                if isinstance(child, scope_types):
                    bound.add(child.name)
                    continue
                if isinstance(child, ast.Name) and isinstance(child.ctx, (ast.Store, ast.Del)):
                    if id(child) not in comprehension_targets:
                        bound.add(child.id)
                elif isinstance(child, ast.Import):
                    for alias in child.names:
                        bound.add(alias.asname or alias.name.split(".")[0])
                elif isinstance(child, ast.ImportFrom):
                    for alias in child.names:
                        if alias.name != "*":
                            bound.add(alias.asname or alias.name)
                elif isinstance(child, ast.ExceptHandler) and child.name:
                    bound.add(child.name)
            return bound

        def _mutations_in(
            nodes: list[ast.stmt],
            resolved: dict[str, tuple[str, ...]],
            captured_names: set[str],
        ) -> set[tuple[str, tuple[str, ...]]]:
            found_mutations: set[tuple[str, tuple[str, ...]]] = set()

            def record(
                root: str | None, env: dict[str, tuple[str, ...]] | None = None
            ) -> None:
                scope = resolved if env is None else env
                if root is not None and root in scope:
                    found_mutations.add((root, scope[root]))

            def _scan_expression(
                expr: ast.AST, env: dict[str, tuple[str, ...]]
            ) -> None:
                comprehensions: list[ast.AST] = []
                for part in ast.walk(expr):
                    if isinstance(
                        part, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
                    ):
                        comprehensions.append(part)
                    elif isinstance(part, ast.Call) and isinstance(part.func, ast.Attribute):
                        root = _root_gate(part.func.value)
                        if root is not None and part.func.attr not in VOCAB_READ_ONLY_METHODS:
                            record(root, env)
                    elif isinstance(part, ast.NamedExpr) and isinstance(part.target, ast.Name):
                        # A walrus binds in the enclosing scope, not the
                        # comprehension.
                        record(part.target.id)
                for comp in comprehensions:
                    _scan_comprehension(comp, env)

            def _bind_target(
                target: ast.AST, env: dict[str, tuple[str, ...]]
            ) -> None:
                # Only a plain name pattern BINDS a new local. A subscript or
                # attribute target writes through the outer object
                # (`for G["k"] in ...` mutates G), so it shadows nothing and
                # is recorded as a mutation.
                if isinstance(target, ast.Name):
                    env[target.id] = ("comprehension", target.id)
                elif isinstance(target, (ast.Tuple, ast.List)):
                    for element in target.elts:
                        _bind_target(element, env)
                elif isinstance(target, ast.Starred):
                    _bind_target(target.value, env)
                else:
                    record(_root_gate(target), env)

            def _scan_comprehension(
                comp: ast.AST, outer_env: dict[str, tuple[str, ...]]
            ) -> None:
                # A comprehension has its own name scope: each generator's
                # target shadows outer names for later clauses and the
                # element, so a call on the target mutates a temporary, not
                # the gate.
                env = dict(outer_env)
                for generator in comp.generators:  # type: ignore[attr-defined]
                    _scan_expression(generator.iter, env)
                    _bind_target(generator.target, env)
                    for condition in generator.ifs:
                        _scan_expression(condition, env)
                if isinstance(comp, ast.DictComp):
                    _scan_expression(comp.key, env)
                    _scan_expression(comp.value, env)
                else:
                    _scan_expression(comp.elt, env)  # type: ignore[attr-defined]

            def record_target(target: ast.AST, *, include_name: bool) -> None:
                if isinstance(target, ast.Name):
                    if include_name:
                        record(target.id)
                    return
                if isinstance(target, (ast.Tuple, ast.List)):
                    for element in target.elts:
                        record_target(element, include_name=include_name)
                    return
                if isinstance(target, ast.Starred):
                    record_target(target.value, include_name=include_name)
                    return
                record(_root_gate(target))

            for child in _own_nodes(nodes):
                if isinstance(child, ast.AugAssign):
                    record_target(child.target, include_name=True)
                elif isinstance(child, ast.Assign):
                    for target in child.targets:
                        if isinstance(target, ast.Name):
                            if target.id not in captured_names:
                                record(target.id)
                        else:
                            record_target(target, include_name=False)
                elif isinstance(child, ast.AnnAssign):
                    target = child.target
                    if isinstance(target, ast.Name):
                        if target.id not in captured_names and child.value is not None:
                            record(target.id)
                    else:
                        record_target(target, include_name=False)
                elif isinstance(child, ast.Delete):
                    for target in child.targets:
                        record_target(target, include_name=True)
                elif isinstance(child, ast.NamedExpr):
                    if isinstance(child.target, ast.Name):
                        record(child.target.id)
                elif isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
                    root = _root_gate(child.func.value)
                    if root is not None and child.func.attr not in VOCAB_READ_ONLY_METHODS:
                        record(root)
                elif isinstance(
                    child, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
                ):
                    _scan_comprehension(child, resolved)
            return found_mutations

        mutated: set[tuple[str, tuple[str, ...]]] = set()

        def _walk_block(
            nodes: list[ast.stmt],
            resolved: dict[str, tuple[str, ...]],
            lexical_env: dict[str, tuple[str, ...]],
            captured_names: set[str],
            mutated_names: set[tuple[str, tuple[str, ...]]] = mutated,
        ) -> None:
            mutated_names.update(_mutations_in(nodes, resolved, captured_names))
            child_scopes = [
                child for child in _own_nodes(nodes) if isinstance(child, scope_types)
            ]
            for child in child_scopes:
                declared_global, declared_nonlocal = _declarations(child)
                bound = _bound_names(child)
                inherited = dict(lexical_env)
                child_resolved = dict(lexical_env)
                for name in declared_global:
                    if name in module_names:
                        child_resolved[name] = ("module", name)
                    else:
                        child_resolved.pop(name, None)
                for name in declared_nonlocal:
                    if name in inherited:
                        child_resolved[name] = inherited[name]
                    else:
                        child_resolved.pop(name, None)
                locals_ = bound - declared_global - declared_nonlocal
                for name in locals_:
                    child_resolved.pop(name, None)
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    captured_here: set[str] = set()
                    for token in scoped_tokens_by_func.get(child.name, ()):
                        if token in locals_:
                            child_resolved[token] = ("scope", child.name, token)
                            captured_here.add(token)
                    _walk_block(
                        child.body,
                        child_resolved,
                        child_resolved,
                        captured_here,
                    )
                else:
                    # A class body resolves its own name lookup with class-local
                    # bindings; methods and nested classes skip the class
                    # namespace and close over the lexical scope outside it.
                    _walk_block(
                        child.body,
                        child_resolved,
                        lexical_env,
                        set(),
                    )

        module_resolved = {name: ("module", name) for name in module_names}
        _walk_block(tree.body, module_resolved, module_resolved, module_names)
        augmented = {name for name, origin in mutated if origin[0] in {"module", "scope"}}

        def capture(
            node: ast.AST,
            allowed: set[str],
            *,
            augmented: set[str] = augmented,
            per_file: dict[str, list[str] | dict[str, str] | str] = per_file,
        ) -> None:
            if isinstance(node, ast.Assign):
                targets = node.targets
                value_node = node.value
            elif isinstance(node, ast.AnnAssign):
                targets = [node.target]
                value_node = node.value
            else:
                return
            for target in targets:
                if not isinstance(target, ast.Name) or target.id not in allowed:
                    continue
                if target.id in augmented:
                    per_file[target.id] = VOCAB_AUGMENTED
                    continue
                if value_node is None:
                    continue
                try:
                    value = ast.literal_eval(value_node)
                except (ValueError, TypeError):
                    per_file[target.id] = VOCAB_AUGMENTED
                    continue
                if isinstance(value, (list, tuple, dict)):
                    per_file[target.id] = value
                else:
                    per_file[target.id] = VOCAB_AUGMENTED

        for node in tree.body:
            capture(node, module_names)
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef) or node.name not in VOCAB_GATE_SCOPES.values():
                continue
            scoped = {name for name, func in VOCAB_GATE_SCOPES.items() if func == node.name}
            # Own-scope capture only: a nested helper's same-named binding
            # is a different variable and must not overwrite this capture.
            for child in _own_nodes(node.body):
                capture(child, scoped)
        for name in augmented:
            per_file[name] = VOCAB_AUGMENTED
        found[path] = per_file
    return found


def check_vocab_map(root: Path = ROOT) -> list[str]:
    """docs/hermes-vocabulary.md owns the mapping; gate lists must agree with it."""
    problems: list[str] = []
    for path in (VOCAB_DOC, VOCAB_BANS, VOCAB_VALIDATE):
        if not (root / path).is_file():
            problems.append(f"{path.as_posix()}: missing")
    if problems:
        return problems

    doc_text = _read(root / VOCAB_DOC)
    if VOCAB_BEGIN not in doc_text or VOCAB_END not in doc_text:
        return [f"{VOCAB_DOC.as_posix()}: machine-readable VOCAB-MAP block missing"]
    block = doc_text.split(VOCAB_BEGIN, 1)[1].split(VOCAB_END, 1)[0]
    match = re.search(r"```json\s*(.*?)\s*```", block, re.S)
    if not match:
        return [f"{VOCAB_DOC.as_posix()}: VOCAB-MAP block has no json fence"]
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        return [f"{VOCAB_DOC.as_posix()}: invalid VOCAB-MAP json: {exc}"]
    gates = data.get("gates")
    if not isinstance(gates, dict):
        return [f"{VOCAB_DOC.as_posix()}: VOCAB-MAP has no gates object"]

    for key in sorted(set(gates) - set(VOCAB_GATE_SOURCES)):
        problems.append(
            f"{VOCAB_DOC.as_posix()}: gates.{key} has no checker coverage "
            f"(add it to VOCAB_GATE_SOURCES in tools/check_docs.py)"
        )
    literals = _vocab_literals(
        {VOCAB_BANS: _read(root / VOCAB_BANS), VOCAB_VALIDATE: _read(root / VOCAB_VALIDATE)}
    )
    for key, (name, path, exact) in VOCAB_GATE_SOURCES.items():
        documented = gates.get(key)
        if documented is None:
            problems.append(f"{VOCAB_DOC.as_posix()}: gates.{key} missing (enforced in {path.as_posix()})")
            continue
        if name not in literals.get(path, {}):
            problems.append(f"{path.as_posix()}: {name} missing (canonical: {VOCAB_DOC.as_posix()})")
            continue
        value = literals[path][name]
        if value == VOCAB_AUGMENTED:
            problems.append(
                f"{path.as_posix()}: {name} uses an augmented assignment or mutation; "
                "the literal gate cannot verify it"
            )
            continue
        code = set(value)
        documented_set = set(documented)
        for token in sorted(documented_set - code):
            problems.append(f"{path.as_posix()}: {name} missing {token!r} (canonical: {VOCAB_DOC.as_posix()})")
        if exact:
            for token in sorted(code - documented_set):
                problems.append(
                    f"{VOCAB_DOC.as_posix()}: gates.{key} missing enforced token {token!r} (update {VOCAB_DOC.as_posix()})"
                )

    return problems


def check_validate_stage_order(root: Path = ROOT) -> list[str]:
    doc, source = root / STAGE_DOC, root / "tools" / "validate.py"
    problems = []
    if not doc.is_file():
        problems.append(f"{STAGE_DOC}: missing")
    if not source.is_file():
        problems.append("tools/validate.py: missing")
    if problems:
        return problems
    match = re.search(r"Validate runs (.+?)\.", _read(doc), re.DOTALL)
    if not match:
        return [f"{STAGE_DOC}: missing 'Validate runs ...' sentence"]
    documented = [part.strip().casefold() for part in match.group(1).split("→")]
    code = _read(source)
    missing_markers = [label for label, marker in STAGE_MARKERS if marker not in code]
    found = sorted(
        (code.index(marker), label)
        for label, marker in STAGE_MARKERS
        if marker in code
    )
    actual = [label.casefold() for _, label in found]
    if missing_markers:
        return [
            f"validate stage order: tools/validate.py is missing stage marker(s): "
            f"{', '.join(missing_markers)}"
        ]
    if documented != actual:
        return [
            f"validate stage order: {STAGE_DOC} says {documented!r}, "
            f"validate.py runs {actual!r}"
        ]
    return []


def check_pr_template_claims(root: Path = ROOT) -> list[str]:
    contributing, template = root / "CONTRIBUTING.md", root / PR_TEMPLATE
    problems = []
    if not contributing.is_file():
        problems.append("CONTRIBUTING.md: missing")
    if not template.is_file():
        problems.append(f"{PR_TEMPLATE}: missing")
    if problems:
        return problems
    claim = re.search(
        r"The \[PR template\].*?(?=\n## |\Z)", _read(contributing), re.DOTALL
    )
    if not claim:
        return [
            "PR template gate claim: claim block missing in CONTRIBUTING.md "
            "(expected 'The [PR template]' paragraph)"
        ]
    verification = re.search(
        r"^##\s+Verification\b(.*?)(?=^##\s|\Z)",
        _read(template),
        re.MULTILINE | re.DOTALL,
    )
    boxes = re.findall(
        r"^\s*[-*]\s*\[[ xX]\]\s*(.+)$",
        verification.group(1) if verification else "",
        re.MULTILINE,
    )
    # Strip inline Markdown so a backticked `validate` matches the "validate" alias.
    def _plain(text: str) -> str:
        return re.sub(r"[`*_]", "", text).casefold()

    claim_text = _plain(claim.group(0))
    box_texts = [_plain(box) for box in boxes]
    for label, aliases in PR_GATE_TOKENS:
        if not any(alias in claim_text for alias in aliases):
            continue
        if not any(any(alias in box for alias in aliases) for box in box_texts):
            problems.append(
                f"PR template gate claim: {label!r} is required in CONTRIBUTING.md "
                f"but has no Verification box in {PR_TEMPLATE}"
            )
    return problems


def _pr_checklist_module():
    """The sibling checker module, loaded by file path."""
    path = Path(__file__).resolve().parent / "pr_checklist.py"
    spec = importlib.util.spec_from_file_location("pr_checklist_tokens", path)
    if not spec or not spec.loader:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_pr_template_verification_tokens(root: Path = ROOT) -> list[str]:
    template = root / PR_TEMPLATE
    if not template.is_file():
        return [f"{PR_TEMPLATE}: missing"]
    module = _pr_checklist_module()
    if module is None:
        return [
            "PR template verification tokens: could not load "
            "tools/pr_checklist.py VERIFICATION_TOKENS"
        ]
    tokens = tuple(module.VERIFICATION_TOKENS)
    # Only checkbox labels count as coverage: a token left behind in a
    # comment, prose, or quoted inside an evidence fence after its box was
    # removed is drift, not a box. `checkbox_labels` is the checker's own
    # fence-aware extraction so both gates agree.
    raw = re.sub(r"<!--.*?-->", "", _read(template), flags=re.DOTALL)
    verification = re.search(
        r"^##\s+Verification\b(.*?)(?=^##\s|\Z)",
        raw,
        re.MULTILINE | re.DOTALL,
    )
    labels = module.checkbox_labels(verification.group(1)).casefold() if verification else ""
    return [
        f"PR template verification token {token!r} has no Verification box "
        f"in {PR_TEMPLATE} (drift vs tools/pr_checklist.py)"
        for token in tokens
        if token.casefold() not in labels
    ]


_PATH_SUBCOMMANDS = frozenset({"diff", "checkout", "reset", "log"})


def _mask_path_operands(line: str) -> str:
    """Mask `-- <path>` operands only inside path-taking git commands.

    The line is tokenized with `shlex`, so quoted paths and separators behave as
    a shell sees them. Tokens are grouped into command segments at `;`, `&&`,
    `||`; `--` drops the rest of *that* segment only when the segment runs
    `git diff|checkout|reset|log`. A later `git merge -- origin/main` keeps its
    operand, and unparseable input is returned unchanged (fail closed).
    """
    # Each Markdown inline-code span is its own command; give it a segment
    # boundary so `` `git diff -- a` then `git switch main` `` stays two commands
    # instead of merging into one masked command.
    stripped = re.sub(r"`([^`]*)`", r" \1 ; ", line)
    try:
        lex = shlex.shlex(stripped, posix=True, punctuation_chars=";&|")
        lex.whitespace_split = True
        lex.commenters = ""
        tokens = list(lex)
    except ValueError:
        return line
    segments: list[list[str]] = [[]]
    for token in tokens:
        if token in (";", "&&", "||"):
            segments.append([token])
            segments.append([])
        else:
            segments[-1].append(token)
    masked: list[str] = []
    for seg in segments:
        if len(seg) == 1 and seg[0] in (";", "&&", "||"):
            masked.extend(seg)
            continue
        if (
            len(seg) >= 2
            and seg[0] == "git"
            and seg[1] in _PATH_SUBCOMMANDS
            and "--" in seg
        ):
            seg = seg[: seg.index("--") + 1]
        masked.extend(seg)
    out = " ".join(masked)
    # No path command on the line: keep the original text and its backticks.
    if not re.search(r"\bgit\s+(?:diff|checkout|reset|log)\b", out):
        return line
    return out


def _skip_node_modules(path: Path, root: Path) -> bool:
    """Skip docs genuinely inside a node_modules ancestor relative to root."""
    try:
        return "node_modules" in path.relative_to(root).parts
    except ValueError:
        return "node_modules" in path.parts


def check_default_branch_refs(root: Path = ROOT) -> list[str]:
    skills = root / "skills"
    if not skills.is_dir():
        return ["skills/: missing (cannot cross-check shipped skills)"]
    problems: list[str] = []
    for path in sorted(skills.rglob("*.md")):
        # node_modules is a local install artifact (staged out of releases),
        # never shipped source - its third-party docs are not ours to police.
        if _skip_node_modules(path, root):
            continue
        text = _read(path)
        masked = "\n".join(_mask_path_operands(line) for line in text.split("\n"))
        lines = {
            masked.count("\n", 0, match.start()) + 1
            for match in DEFAULT_BRANCH_RE.finditer(masked)
        }
        for lineno in sorted(lines):
            problems.append(
                f"{path.relative_to(root).as_posix()}:{lineno}: "
                "hardcoded trunk branch in shipped skill"
            )
    return problems


def check_shipped_bot_vocabulary(root: Path = ROOT) -> list[str]:
    """Bot-review seat names, trigger handles and the repo-only SSOT stay out of shipped skills.

    The release zip ships skills/ but not docs/agent/, AGENTS.md or CONTRIBUTING.md
    (.github/workflows/release.yml), so an installed user cannot resolve "Bot A/B",
    "@coderabbitai", "@qodo" or a link to the bot-review SSOT. Shipped playbooks
    describe the target repository's policy generically instead.
    """
    skills = root / "skills"
    if not skills.is_dir():
        return ["skills/: missing (cannot scan shipped skills)"]
    problems: list[str] = []
    for path in sorted(skills.rglob("*.md")):
        # node_modules is never tracked in this repo (git ls-files: 0), so a
        # clean checkout - and the release zip built from it - never ships it.
        if _skip_node_modules(path, root):
            continue
        text = _read(path)
        # URL spans are masked only for the bare-vendor rule (same length, so
        # line numbers stay exact): a vendor hostname in a link is a reference,
        # not an instruction, but a link to the SSOT is still caught above.
        masked = URL_RE.sub(lambda match: " " * len(match.group(0)), text)
        hits = {
            text.count("\n", 0, match.start()) + 1
            for match in BOT_REVIEW_VOCAB_RE.finditer(text)
        }
        hits |= {
            masked.count("\n", 0, match.start()) + 1
            for match in BARE_VENDOR_RE.finditer(masked)
        }
        for lineno in sorted(hits):
            problems.append(
                f"{path.relative_to(root).as_posix()}:{lineno}: repo-only bot-review "
                "vocabulary in a shipped skill; describe the target repository's "
                "policy generically"
            )
    return problems


def check_release_version(root: Path = ROOT) -> list[str]:
    """plugin.json version must equal the newest CHANGELOG section, exactly.

    Previously this was only checked at release dispatch (after merge), so a
    version bump without a changelog entry -- or a changelog entry without
    the bump -- merged green and failed late. The first semver heading in
    CHANGELOG.md is the newest section; bracket contents compare whole, so
    [1.0.10] never satisfies a 1.0.1 plugin.
    """
    problems: list[str] = []
    manifest = root / "plugin.json"
    if not manifest.is_file():
        return ["plugin.json: missing (cannot check release version)"]
    try:
        version = json.loads(_read(manifest)).get("version")
    except (json.JSONDecodeError, AttributeError) as exc:
        return [f"plugin.json: unparseable ({exc})"]
    if not isinstance(version, str) or not version:
        return ["plugin.json: version missing or not a string"]
    changelog = root / "CHANGELOG.md"
    if not changelog.is_file():
        return [f"CHANGELOG.md: missing (no section for plugin version {version})"]
    newest = None
    for line in _read(changelog).splitlines():
        match = re.match(
            r"## \[(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)\]", line
        )
        if match:
            newest = match.group(1)
            break
    if newest is None:
        problems.append(f"CHANGELOG.md: no versioned section found for plugin version {version}")
    elif newest != version:
        problems.append(
            f"plugin.json version {version} != newest CHANGELOG section [{newest}]; "
            "bump plugin.json and CHANGELOG.md together in the same PR"
        )
    return problems


SPAN_SPLIT_RE = re.compile(r"[\s|()\[\],;]+")


def _agent_markdown(text: str) -> tuple[list[str], str]:
    """Separate code spans and fenced lines from the prose used for link checks.

    A code span cannot cross a blank line, so prose spans match with that bound
    instead of splitting the document (a split would break fence pairing). A
    fenced block is command text by construction, so each of its lines is
    checked too, blank lines included.
    """
    spans: list[str] = []
    sections: list[str] = []
    fence: str | None = None
    prose: list[str] = []

    def flush() -> None:
        body = "\n".join(prose)

        def collect(match: re.Match[str]) -> str:
            spans.append(match.group(2))
            return "\0"

        sections.append(re.sub(r"(`+)((?:(?!\n[ \t]*\n).)+?)\1", collect, body, flags=re.DOTALL))
        prose.clear()

    for line in text.splitlines():
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence is None and marker:
            flush()
            fence = marker.group(1)
        elif (
            fence is not None
            and marker
            and marker.group(1)[0] == fence[0]
            and len(marker.group(1)) >= len(fence)
        ):
            fence = None
        elif fence is not None:
            spans.append(line)
        else:
            prose.append(line)
    flush()
    return spans, "\n\n".join(sections)


def _command_path_problems(root: Path, rel: str) -> list[str]:
    """Every repo-relative path named in a code span or fenced block exists.

    Tokens that name a tool, an env var, a flag, a placeholder, a URL or another
    repository (``owner/repo``) are skipped: only a token whose first segment
    exists at the root is judged.
    """
    doc = root / rel
    if not doc.is_file():
        return []
    problems: list[str] = []
    spans, _ = _agent_markdown(_read(doc))
    for span in spans:
        for raw in SPAN_SPLIT_RE.split(span):
            token = raw.strip("\"'").rstrip(".,:")
            while token.startswith("./"):
                token = token[2:]
            if (
                "/" not in token
                or "://" in token
                or token.startswith(("/", "$", "-", "~", "<"))
                or "<" in token
                or ">" in token
            ):
                continue
            if not (root / token.split("/")[0]).exists():
                continue
            if not (root / token.rstrip("/")).exists():
                problems.append(f"{rel} names a missing path: {token}")
    return problems


def check_agents_command_paths(root: Path = ROOT) -> list[str]:
    return _command_path_problems(root, "AGENTS.md") + _command_path_problems(root, VERIFICATION_DOC)


INSTALL_COMMAND_FILES = (
    "README.md",
    "docs/USING.md",
    "docs/harness/hermes-platform.md",
    "skills/setup-pstack/SKILL.md",
    ".github/workflows/release.yml",
)
INSTALL_CMD_RE = re.compile(r"plugins\s+install\b")
# Advice that disables install scanning *for* fork/custom sources contradicts
# the trusted-source-only override both surfaces state; phrase presence alone
# would let it pass, so match the actionable instruction instead.
CONTRADICTORY_SCAN_RES = (
    re.compile(r"disable\s+(?:install\s+)?scanning[^.\n]{0,60}\bfor\b[^.\n]{0,30}\b(?:forks?|custom)\b", re.I),
    re.compile(r"scan_on_install\s*[:=]\s*false[^.\n]{0,60}\b(?:forks?|custom)\b", re.I),
    re.compile(r"\b(?:forks?|custom sources)\b[^.\n]{0,40}\b(?:may|can|should)\s+disable\b", re.I),
    re.compile(r"\b(?:forks?|custom)\b[^.\n]{0,80}config\s+set\s+plugins\.scan_on_install\s+false\b", re.I),
    re.compile(r"config\s+set\s+plugins\.scan_on_install\s+false\b[^.\n]{0,60}\b(?:forks?|custom)\b", re.I),
)
# A prohibition ("never disable scanning for forks") is the rule itself, not
# contradictory advice: a match immediately governed by never/not/no is skipped.
NEGATION_TAIL_RE = re.compile(r"\b(?:never|not|no)\s*$", re.I)


def _has_unnegated_match(pattern: re.Pattern, text: str) -> bool:
    for match in pattern.finditer(text):
        prefix = text[max(0, match.start() - 40) : match.start()]
        sentence = prefix.rsplit(".", 1)[-1]
        if not NEGATION_TAIL_RE.search(sentence.rstrip()):
            return True
    return False


_MD_FENCE_RE = re.compile(r"^\s{0,3}(?:```|~~~)")
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}(?:\s|$)")
_MD_BLOCK_START_RE = re.compile(r"^\s{0,3}(?:[-*+]\s|\d+[.)]\s|>|\|)")


def _markdown_blocks(text: str) -> list[str]:
    """Split Markdown into blocks that never share a sentence.

    Soft-wrapped continuation lines stay in their paragraph or list item, so a
    phrase broken across lines keeps its sentence. A blank line, heading,
    fenced code region, blockquote, table row or list item starts a new block
    so one block's context words cannot satisfy a phrase in another."""
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False

    def flush() -> None:
        nonlocal current
        if current:
            blocks.append("\n".join(current))
            current = []

    for line in text.splitlines():
        if in_fence:
            current.append(line)
            if _MD_FENCE_RE.match(line):
                in_fence = False
                flush()
            continue
        if not line.strip():
            flush()
            continue
        if _MD_FENCE_RE.match(line):
            flush()
            in_fence = True
            current = [line]
            continue
        if _MD_HEADING_RE.match(line):
            flush()
            blocks.append(line)
            continue
        if _MD_BLOCK_START_RE.match(line):
            flush()
            current = [line]
            continue
        current.append(line)
    flush()
    return blocks


def check_install_commands(root: Path = ROOT) -> list[str]:
    """Documented pstack installs must carry --yes-deps, and the scan
    override guidance must agree across README and setup-pstack.

    A non-interactive install without --yes-deps leaves the plugin installed
    but disabled (README Install), and that omission already regressed once
    in the release notes (CHANGELOG 1.12.3). Each surface carries its own
    literal, so gate them as a set. The scan block and setup-pstack must
    also agree that scanning stays on for fork/custom sources and that a
    pin survives the override via --ref."""
    problems: list[str] = []
    texts: dict[str, str] = {}
    for rel in INSTALL_COMMAND_FILES:
        path = root / rel
        if not path.is_file():
            problems.append(f"{rel}: missing")
            continue
        text = _read(path)
        texts[rel] = text
        # Join shell line continuations so a wrapped command is one logical
        # line, remembering each logical line's starting physical line.
        logical: list[tuple[int, str]] = []
        buf, start = None, 1
        for phys, raw in enumerate(text.splitlines(), 1):
            if buf is None:
                buf, start = raw, phys
            else:
                buf += " " + raw
            if buf.endswith("\\"):
                buf = buf[:-1]
                continue
            logical.append((start, buf))
            buf = None
        if buf is not None:
            logical.append((start, buf))
        for lineno, line in logical:
            for match in INSTALL_CMD_RE.finditer(line):
                tail = line[match.end():]
                segment = tail.split("`", 1)[0]
                # The install command ends at a shell comment or separator;
                # flags after them belong to other commands.
                for sep in (" #", ";", "&&", "||"):
                    idx = segment.find(sep)
                    if idx >= 0:
                        segment = segment[:idx]
                # A quoted target's closing quote ends the command segment;
                # strip quotes per token instead of truncating at the opener.
                tokens = segment.replace('"', " ").replace("'", " ").split()
                head = tokens[:6]
                if not any("pstack" in t or "GITHUB_REPOSITORY" in t for t in head):
                    continue
                if "--yes-deps" not in tokens:
                    problems.append(
                        f"{rel}:{lineno}: documented pstack install omits --yes-deps: "
                        f"{' '.join(tokens)[:80]}"
                    )
    readme = texts.get("README.md", "")
    marker = "### Install is blocked by a scan verdict"
    if marker not in readme:
        problems.append("README.md: install-scan override section missing")
    else:
        scan_section = readme.split(marker, 1)[1].split("\n## ", 1)[0]
        for phrase in ("never disable it for those", "--ref", "scan_on_install"):
            if phrase not in scan_section:
                problems.append(f"README.md scan section omits {phrase!r}")
    setup = texts.get("skills/setup-pstack/SKILL.md", "")
    # Anchored, not bare substrings: each token must share a sentence with a
    # scan/pin context word, so unrelated prose mentions cannot satisfy it.
    # Normalize soft wraps within Markdown blocks only: a wrapped phrase stays
    # with its sentence, but headings, lists and other blocks never merge.
    sentences = []
    for block in _markdown_blocks(setup):
        flat = " ".join(block.split())
        sentences.extend(re.split(r"(?<=[.!?])\s+", flat))
    setup_contexts = (
        ("never disable it for those", r"scanning|fork|custom"),
        ("scan_on_install", r"override|restore|install-scan"),
        ("--ref", r"pin|canonical"),
    )
    for phrase, context_re in setup_contexts:
        if not any(
            phrase in s and re.search(context_re, s, re.I) for s in sentences
        ):
            problems.append(f"skills/setup-pstack/SKILL.md omits {phrase!r} in scan/pin context")
    for rel, surface in (
        ("README.md scan section", texts.get("README.md", "").split(marker, 1)[-1] if marker in texts.get("README.md", "") else ""),
        ("skills/setup-pstack/SKILL.md", setup),
    ):
        cleaned = " ".join(surface.split())
        for pattern in CONTRADICTORY_SCAN_RES:
            if _has_unnegated_match(pattern, cleaned):
                problems.append(f"{rel}: contradicts the fork/custom scan rule: {pattern.pattern[:60]}")
    return problems


CHECKS = (
    ("agent entry points and verification links resolve", check_router_links),
    ("layout matches .gitattributes", check_layout_manifest),
    ("no stale package subdirectory paths", check_stale_paths),
    ("no stale subdirectory-install route", check_stale_install_route),
    ("shipped playbooks avoid hardcoded trunk refs", check_portable_trunk_refs),
    ("release packaging sources exist", check_release_sources),
    ("documented installs carry --yes-deps and scan guidance agrees", check_install_commands),
    ("plugin version matches newest CHANGELOG section", check_release_version),
    ("model panel matches docs/MODELS.md", check_model_map),
    ("vocabulary map matches gate lists and skill", check_vocab_map),
    ("validate stage order matches code", check_validate_stage_order),
    ("PR template gate claims match its boxes", check_pr_template_claims),
    ("PR template verification tokens match the checker", check_pr_template_verification_tokens),
    ("shipped skills avoid hardcoded trunk branches", check_default_branch_refs),
    ("shipped skills keep bot-review vocabulary generic", check_shipped_bot_vocabulary),
    ("README skill catalog matches skills on disk", check_readme_skill_catalog),
    ("README links resolve", check_readme_links),
    ("agent and verification command paths exist", check_agents_command_paths),
)


def check(root: Path = ROOT) -> tuple[int, list[str]]:
    lines: list[str] = [f"== check_docs.py ==\nroot: {root}"]
    problems: list[str] = []
    for label, fn in CHECKS:
        try:
            found = fn(root)
        except Exception as exc:  # one bad check must not mask later checks
            found = [f"{label}: check failed to run: {type(exc).__name__}: {exc}"]
        if found is None:
            found = [f"{label}: check returned no result"]
        if found:
            lines.append(f"  FAIL  {label}")
            lines.extend(f"        {item}" for item in found)
            problems.extend(found)
        else:
            lines.append(f"  PASS  {label}")
    lines.append("")
    lines.append("verdict: " + ("PASS" if not problems else f"FAIL ({len(problems)} problem(s))"))
    return (0 if not problems else 1), lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(ROOT), help="repository root (default: this repo)")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"error: not a directory: {root}", file=sys.stderr)
        return 2
    code, lines = check(root)
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
