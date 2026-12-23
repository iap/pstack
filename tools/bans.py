"""Single source of truth for the install-scanner-clean banned constructs.

Consumed by tools/validate.py (F-publish check) and tools/scanner_gate.py
(the CI gate) so the two can never drift apart. The scan scope mirrors the
real hermes install scanner: EVERY UTF-8-decodable file in the package,
not just .md/.json/.txt. Undecodable (binary) package files get a
byte-level scan for the security bans only. ``node_modules`` is pruned as
generated dependency content unless Git tracks a file under it: a
force-added tracked file ships in Git/ZIP installs, so it is scanned like
any other package file, while untracked generated installs stay pruned.
An exported tree (no Git repository) prunes nothing under ``node_modules``
— every packaged dependency ships, so all of it is scanned — and any other
tracked-file lookup failure raises instead of reporting a partial scan.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

# Package-wide: no exceptions. These mirror hermes install-scanner verdicts
# that BLOCK installs and cannot be --force overridden.
SECURITY_BANS: tuple[tuple[str, str], ...] = (
    ("tailscale.com/install.sh", "privilege escalation: curl|sudo sh installer"),
    ("FOR_AGENTS.md", "persistence: copy-instructions pattern"),
    ("http://127.0.0.1:4173", "network: hardcoded loopback endpoint literal"),
    ("https://127.0.0.1:4173", "network: hardcoded loopback endpoint literal"),
    ("ws://127.0.0.1:4173", "network: hardcoded loopback endpoint literal"),
    ("wss://127.0.0.1:4173", "network: hardcoded loopback endpoint literal"),
)

# Whitespace/NUL-squashed probe set: a needle split across lines (or
# UTF-16-encoded, whose NULs decode as text) evades the literal search.
# Removing [\s\x00] from both sides catches those forms; the needles are
# distinctive enough that squash-collisions are not a practical FP risk
# (verified: zero squash-only hits on the current package tree).
_SQUASH_RE = re.compile(r"[\s\x00]+")

# Hermes-facing surface only. Both token lists are empty (the bans were
# reverted; see docs/hermes-vocabulary.md), so there is nothing to exempt.
DELEGATION_VOCAB_BANS: tuple[str, ...] = ()
# Cursor transcript alias for session_search. Flagged in Markdown only (the
# same scope validate.py's T9 check uses): the shipped worktree-audit.sh
# legitimately mentions the Cursor transcript dir for a compatibility check.
TRANSCRIPT_VOCAB_BANS: tuple[str, ...] = ()
VOCAB_EXEMPT_PREFIXES: tuple[str, ...] = ()
GENERATED_DEPENDENCY_DIRS: frozenset[str] = frozenset({"node_modules"})
# Repo-root tooling/documentation directories (only when at package root)
ROOT_TOOLING_DIRS: frozenset[str] = frozenset({"tools", "docs", ".github", ".git", ".venv", ".pytest-tmp", ".pytest_cache", ".ruff_cache"})

# Top-level entries that constitute the installed Hermes package (issue #128).
# Scanning is allowlist-based: only files under these entries are package content.
# Everything else in a checkout (tools/, docs/, .github/, scratch dumps, ...) is
# repo tooling and must not be scanned as if it were package content. Poteto-mode
# tooling lives under `skills/poteto-mode/scripts/` inside `skills/`; bun is the
# sole package manager here.
# NOTICE.md is in the allowlist because release.yml ships it in the ZIP:
# the shipped-file definition and the scanned-file definition must agree.
PACKAGE_TOP_LEVEL: frozenset[str] = frozenset({
    "plugin.json", "README.md", "LICENSE", "NOTICE.md",
    "skills", "config",
})


STAGE_IGNORE_NAMES = (
    "node_modules",
    ".venv",
    ".pytest-tmp",
    ".pytest_cache",
    ".ruff_cache",
    ".validate-data",
    "__pycache__",
)


def _is_junction(path: Path) -> bool:
    """True for a Windows directory junction (a reparse point that is not a symlink).

    `Path.is_junction()` only exists on Python 3.12+, and on 3.11
    `is_symlink()` is False for junctions while `copytree` follows them
    even with `symlinks=True`, so detect the reparse attribute directly.
    """
    if sys.platform != "win32":
        return False
    try:
        attrs = os.lstat(path).st_file_attributes
    except (OSError, AttributeError):
        return False
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    return bool(attrs & reparse) and not path.is_symlink()


def _is_absolute_or_rooted(target: str) -> bool:
    """True for absolute, root-relative, or drive-relative link targets.

    `os.path.isabs` alone misses Windows forms: on win32 `ntpath.isabs`
    is False for `/abs`, `\\abs`, and drive-relative `C:foo`, yet all
    three anchor at the volume/drive instead of the link's directory, so
    preserved unchanged they would validate the live checkout (or break
    outright) rather than staged content.
    """
    if os.path.isabs(target):
        return True
    if sys.platform != "win32":
        return False
    stripped = target.lstrip()
    if stripped[:1] in ("/", "\\"):
        return True
    return len(stripped) >= 2 and stripped[0].isalpha() and stripped[1] == ":"


def is_ignored_name(name: str) -> bool:
    """True when *name* is generated scratch staging omits.

    One matcher for candidate collection, traversal, the staged-content
    walk, and the copy callback, so Windows case variants (NODE_MODULES)
    are treated exactly like the copy excludes them. Exact on
    case-sensitive filesystems, case-folded on Windows where the
    filesystem itself folds case.
    """
    if sys.platform == "win32":
        return name.lower() in _STAGE_IGNORE_NAMES_FOLDED
    return name in STAGE_IGNORE_NAMES


_STAGE_IGNORE_NAMES_FOLDED = frozenset(name.lower() for name in STAGE_IGNORE_NAMES)


def _top_level_matches(name: str, selected: frozenset[str]) -> bool:
    """True when *name* denotes a top-level entry actually selected for copying.

    Matching is against the selected inventory under this filesystem's
    lookup semantics (case-folded on Windows), so a link into an
    uppercase SKILLS directory on a case-sensitive NTFS root - which the
    canonical lookup never selected - is not approved by folding alone.
    """
    if name in selected:
        return True
    if sys.platform == "win32":
        return name.lower() in {entry.lower() for entry in selected}
    return False


def _walk_stack(
    root: Path, start: Path, *raw_parts: str, require_exist: bool = False,
    selected: frozenset[str] | None = None,
) -> list[str] | None:
    """Final component stack of a link walk, or None when the walk leaves staged content.

    Same component semantics as _walk_is_staged (see its docstring). With
    require_exist, every entered component (before `..` cancels it) must
    exist on disk — a missing intermediate hop (missing/../real.txt)
    reports None even though normalization lands on a real file. *selected*
    is the set of top-level entry names actually being copied; when None
    it defaults to the full PACKAGE_TOP_LEVEL allowlist.
    """
    if selected is None:
        selected = frozenset(PACKAGE_TOP_LEVEL)
    try:
        stack = list(start.relative_to(root).parts)
    except ValueError:
        return None
    pending: list[str] = []
    for raw in raw_parts:
        pending.extend(Path(raw).parts)
    expansions = 0
    while pending:
        part = pending.pop(0)
        if part == "..":
            if not stack:
                return None
            stack.pop()
        elif part == ".":
            continue
        else:
            if (not stack and not _top_level_matches(part, selected)) or is_ignored_name(part):
                return None
            stack.append(part)
            walked = root.joinpath(*stack)
            if require_exist and not walked.exists() and not walked.is_symlink():
                return None
            if walked.is_symlink():
                expansions += 1
                if expansions > 40:
                    return None
                stack.pop()
                target = os.readlink(walked)
                if _is_absolute_or_rooted(target):
                    return None
                pending = list(Path(target).parts) + pending
    return stack


def _walk_is_staged(
    root: Path, start: Path, *raw_parts: str, selected: frozenset[str] | None = None
) -> bool:
    """True when every name a relative link walk enters is staged content.

    Each component is checked before ``..`` cancels it, so a hop such as
    ``tools/..`` is seen even though normalization would erase it: the
    staged tree omits ``tools/``, so a preserved link through it dangles
    even when the final target is staged. Directory symlinks encountered
    mid-walk are spliced in physically (their relative target components
    are walked next), so ``up/tools/...`` with ``up -> ../..`` is checked
    as the root-level ``tools`` hop it really is. *root* and *start* are
    absolute lexical (non-resolving) paths sharing the *pkg*-as-given
    prefix. Expansion is capped; a walk needing more splices than the cap
    is a link loop and reports False.
    """
    return _walk_stack(root, start, *raw_parts, selected=selected) is not None


def _reject_symlink_loops(candidates: list[Path]) -> None:
    """Reject link chains that loop (or exceed the kernel's 40-hop limit).

    Followed link-by-link with physical-parent hops so detection works on
    every Python: older `Path.resolve()` raises `RuntimeError` on a loop,
    newer versions silently leave it unresolved — either way staging must
    refuse it here as a `ValueError` callers can report as a failed check.
    (The staged-content walk additionally splices directory links
    component-by-component; this pre-pass exists so a true loop fails with
    a loop diagnostic instead of a walk refusal.)
    """
    for candidate in candidates:
        seen: set[str] = set()
        current = candidate
        for _ in range(41):
            if not current.is_symlink():
                break
            # Key and next hop are computed from the physical parent, so a
            # link through a symlinked directory (dir/../a.txt with
            # dir -> deep/nested) resolves to the file it really names
            # instead of lexically collapsing back onto the link itself.
            key = os.path.join(os.path.realpath(current.parent), current.name)
            if key in seen:
                raise ValueError(f"symlink loop involving {candidate}; refusing to stage")
            seen.add(key)
            raw = os.readlink(current)
            if _is_absolute_or_rooted(raw):
                break  # absolute/rooted targets are rejected by the caller-side check
            current = Path(os.path.join(os.path.realpath(current.parent), raw))
        else:
            raise ValueError(
                f"symlink chain from {candidate} exceeds 40 links (loop?); refusing to stage"
            )


def _reject_directory_cycles(pkg: Path, entries: list[Path]) -> None:
    """Refuse links that make included-directory traversal cyclic.

    A single link can resolve fine yet point at an ancestor (or itself
    through a chain): Hermes Doctor copies the staged tree recursively
    and would loop forever on such a link. Walk only included entries
    (top-level allowlist, ignored names pruned); a symlinked directory
    whose resolved identity is already on the active traversal path is a
    cycle and is refused before anything is created.
    """

    def identity(path: Path) -> tuple[int, int]:
        st = path.stat()
        return (st.st_dev, st.st_ino)

    checked: set[tuple[int, int]] = set()

    def walk(directory: Path, active: frozenset) -> None:
        # Enumerate the *resolved* directory, not the accumulated alias
        # path: iterdir through a long alias chain can exceed the
        # filesystem symlink-lookup limit and silently skip the closing
        # edge of a ring. Identity (dev, ino) is resolved-location based,
        # so ancestor detection is unaffected. Fully checked identities
        # are memoized so alias fan-out cannot re-walk subtrees
        # exponentially; only the active path counts as an ancestor, so
        # acyclic sibling links (assets/shared -> ../skills) stay valid.
        try:
            children = sorted(directory.iterdir())
        except OSError:
            return
        for child in children:
            if is_ignored_name(child.name):
                continue
            if child.is_symlink() or child.is_dir():
                if not child.is_dir():
                    continue
                try:
                    target_id = identity(child)
                except OSError:
                    continue
                if target_id in active:
                    raise ValueError(
                        f"directory link {child} re-enters an enclosing directory; "
                        "refusing to stage a cyclic package tree"
                    )
                if target_id in checked:
                    continue
                walk(child.resolve(), active | {target_id})
                checked.add(target_id)

    # Start from the allowlisted entries with the package root kept on
    # the active path: assets -> . re-enters the root and is refused,
    # assets -> skills/ok enters an unvisited directory and stays valid,
    # and links under non-allowlist roots (tools/ scratch) never run.
    root_active = frozenset({identity(pkg)})
    for entry in entries:
        if not entry.is_dir():
            continue
        try:
            entry_id = identity(entry)
        except OSError:
            continue
        if entry_id in root_active:
            raise ValueError(
                f"directory link {entry} re-enters the package root; "
                "refusing to stage a cyclic package tree"
            )
        if entry.is_symlink():
            walk(entry.resolve(), root_active | {entry_id})
        else:
            walk(entry, root_active | {entry_id})
        checked.add(entry_id)


def _copy_tree_typed(src: Path, dst: Path) -> None:
    """Recursively copy *src* to *dst*, recreating links with explicit typing.

    `shutil.copytree(symlinks=True)` never invokes copy_function for
    links (verified in CPython 3.11 source), so nested directory links
    were recreated untyped: on Windows a link whose target does not yet
    exist in staging becomes a file-type link that does not traverse.
    This traversal mirrors copytree's filtering (ignored names pruned)
    while passing target_is_directory from the source link.
    """
    dst.mkdir(parents=True, exist_ok=True)
    for child in sorted(src.iterdir()):
        if is_ignored_name(child.name):
            continue
        target = dst / child.name
        if child.is_symlink():
            os.symlink(
                os.readlink(child), target, target_is_directory=child.is_dir()
            )
        elif child.is_dir():
            _copy_tree_typed(child, target)
        else:
            shutil.copy2(child, target)


def _reject_escaping_symlinks(
    pkg: Path, entries: list[Path], selected: frozenset[str]
) -> None:
    """Refuse links that staging cannot safely relocate.

    Rejected before anything is created: Windows junctions (always
    absolute, followed by the copy even with `symlinks=True`), absolute
    symlink targets (inside the package or not — preserved unchanged they
    would validate the live checkout instead of the staged tree), links
    resolving outside *pkg*, links resolving to content that is not
    staged (outside the allowlist top level or under ignored scratch),
    and directory links that make included traversal cyclic.
    Relative links to staged content are preserved as links by the copy.
    """
    root = pkg.resolve()
    candidates: list[Path] = []
    for entry in entries:
        if _is_junction(entry):
            raise ValueError(
                f"junction {entry} is not supported in staging; "
                "replace it with real directories or a relative symlink"
            )
        if entry.is_symlink():
            candidates.append(entry)
        if entry.is_dir() and not entry.is_symlink():
            for dirpath, dirnames, filenames in os.walk(entry):
                dirnames[:] = [d for d in dirnames if not is_ignored_name(d)]
                for name in list(dirnames):
                    candidate = Path(dirpath) / name
                    if _is_junction(candidate):
                        raise ValueError(
                            f"junction {candidate} is not supported in staging; "
                            "replace it with real directories or a relative symlink"
                        )
                for name in dirnames + filenames:
                    if is_ignored_name(name):
                        # copytree omits ignored names wholesale; validating
                        # an ignored dangling link would let excluded
                        # scratch veto staging.
                        continue
                    candidate = Path(dirpath) / name
                    if candidate.is_symlink():
                        candidates.append(candidate)
    _reject_symlink_loops(candidates)
    lexical_root = Path(os.path.abspath(pkg))
    for candidate in candidates:
        raw = os.readlink(candidate)
        if _is_absolute_or_rooted(raw):
            raise ValueError(
                f"absolute symlink {candidate} -> {raw}; refusing to stage "
                "(symlink targets must be relative and stay inside the package)"
            )
        # Every traversed hop must be staged content: a chain through an
        # unstaged hop (e.g. alias -> ../../tools/bridge -> ../skills/ok/
        # real.txt, or alias -> ../../tools/../skills/ok/real.txt where
        # normalization would cancel the tools/ hop) resolves to an allowed
        # final file in the source tree, but the preserved alias dangles
        # in the staged tree where the hop does not exist.
        # The walk starts at the candidate itself (not its parent): the
        # walk splices the candidate's own target when it expands the name,
        # so passing raw as well would traverse the target twice (and a
        # target that climbs out, e.g. alias -> ../../README.md, would be
        # rejected on the second pass). Starting at parent + name keeps
        # loop semantics in the walk's expansion cap, while the loop
        # pre-pass above keeps plain a <-> b detection lexical and
        # version-independent.
        if not _walk_is_staged(
            lexical_root, Path(os.path.abspath(candidate.parent)), candidate.name,
            selected=selected,
        ):
            raise ValueError(
                f"symlink {candidate} -> {raw}, which is not staged content; "
                "refusing to stage a link chain through unstaged paths"
            )
        try:
            target = candidate.resolve()
        except RuntimeError as exc:
            raise ValueError(f"symlink {candidate} cannot be resolved ({exc}); refusing to stage") from exc
        # Every intermediate component the walk enters must exist:
        # resolve() normalizes missing/../real.txt away, but the kernel
        # (and the staged copy) cannot follow through a nonexistent hop.
        # Verified per hop during the walk (see _walk_stack's
        # require_exist), not via Path.exists() on the link itself, which
        # normalizes `..` before following on win32 and false-negatives
        # valid `../../` targets. Non-strict resolve() happily returns an
        # in-package path for a dangling target; preserved unchanged it
        # would stage as a broken link and doctor would validate a tree
        # that differs from the source. Retained links must be followable.
        if _walk_stack(
            lexical_root, Path(os.path.abspath(candidate.parent)), candidate.name,
            require_exist=True, selected=selected,
        ) is None:
            raise ValueError(
                f"symlink {candidate} -> {raw} cannot be followed in the source tree; "
                "refusing to stage a dangling link"
            )
        if target != root and not target.is_relative_to(root):
            raise ValueError(
                f"symlink {candidate} resolves outside the package ({target}); "
                "refusing to stage a copy containing outside content"
            )
        parts = target.relative_to(root).parts
        if parts and (
            not _top_level_matches(parts[0], selected)
            or any(is_ignored_name(part) for part in parts)
        ):
            raise ValueError(
                f"symlink {candidate} resolves to {target}, which is not staged content; "
                "refusing to stage a dangling or out-of-package link"
            )


def stage_package_copy(pkg: Path, dest: Path) -> Path:
    """Copy only the package top-level entries from *pkg* into *dest*.

    Doctor/install tooling copies whatever tree it is pointed at, so
    generated scratch (``.pytest-tmp``, ``.venv``, caches, ``node_modules``)
    must not ride along at any depth: a locked scratch directory otherwise
    fails a doctor run for reasons unrelated to the package. *dest* is
    created (parents included) and should be empty or not yet exist;
    a destination inside the package is rejected before anything is
    created, as are junctions, absolute or root-relative symlinks, and
    symlinks resolving outside *pkg* or to unstaged content.
    """
    entries = [
        pkg / entry
        for entry in sorted(PACKAGE_TOP_LEVEL)
        if (pkg / entry).is_file() or (pkg / entry).is_dir() or (pkg / entry).is_symlink()
    ]
    pkg_resolved = pkg.resolve()
    dest_resolved = dest.resolve()
    if dest_resolved == pkg_resolved or dest_resolved.is_relative_to(pkg_resolved):
        raise ValueError(
            f"staging destination {dest} is inside the package {pkg}; "
            "use a temporary directory outside the package (staging refused)"
        )
    for entry in entries:
        try:
            entry_resolved = entry.resolve()
        except RuntimeError as exc:
            raise ValueError(f"package entry {entry} cannot be resolved ({exc}); refusing to stage") from exc
        if dest_resolved == entry_resolved or dest_resolved.is_relative_to(entry_resolved):
            raise ValueError(
                f"staging destination {dest} is inside package entry {entry.name}; "
                "use a temporary directory outside the package"
            )
    selected = frozenset(entry.name for entry in entries)
    _reject_escaping_symlinks(pkg, entries, selected)
    _reject_directory_cycles(pkg, entries)
    dest.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        target = dest / entry.name
        if entry.is_dir() and not entry.is_symlink():
            _copy_tree_typed(entry, target)
        elif entry.is_symlink():
            # Internal link (escape already rejected); preserve it as a link.
            # Copy in sorted top-level order, so a directory link (assets ->
            # skills/ok) is created before its target exists: on Windows an
            # untyped os.symlink would then create a file link that does not
            # traverse as a directory.
            os.symlink(os.readlink(entry), target, target_is_directory=entry.is_dir())
        else:
            shutil.copy2(entry, target)
    return dest


def is_package_path(rel: Path) -> bool:
    """True when ``rel`` (relative to the package root) is package content."""
    return bool(rel.parts) and rel.parts[0] in PACKAGE_TOP_LEVEL


# Repo-level tooling/documentation files that are NOT part of the installed package.
# These may legitimately reference banned constructs in explanatory context.
EXEMPT_REPO_FILES: frozenset[str] = frozenset({
    "AGENTS.md", "CONTRIBUTING.md", "SECURITY.md", "CHANGELOG.md",
    "pyproject.toml", ".gitattributes", ".coderabbit.yaml",
})


def is_generated_dependency_path(path: Path) -> bool:
    """True for dependency installs created by runtime/tool verification."""
    if path.parts and path.parts[0] in GENERATED_DEPENDENCY_DIRS:
        return True
    # Also skip node_modules anywhere for safety
    return any(part == "node_modules" for part in path.parts)


# Backstop for the scanner walk below: the visited-directory guard makes
# link cycles terminate, and this cap bounds pathological fan-out the same
# way the staging walks cap link expansions (see _walk_stack).
_MAX_SCAN_ENTRIES = 1_000_000


def _is_scanned_node_modules_name(name: str) -> bool:
    """True when *name* is pruned as ``node_modules`` by the scanner walk.

    Shares staging's platform case rule via `is_ignored_name`: pruned
    case-insensitively on win32 (where the filesystem folds case) and by
    exact name elsewhere, so a ``NODE_MODULES`` directory is scanned on
    case-sensitive filesystems.
    """
    return name.lower() == "node_modules" and is_ignored_name(name)


# Repo-local Git environment overrides that must not redirect the lookup
# away from *pkg*'s own index/repository (e.g. an exported-tree scan run
# from a hook or CI step that exports GIT_INDEX_FILE/GIT_DIR).
_GIT_ENV_OVERRIDES = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
)

# Command-scoped git config (git -c / GIT_CONFIG_COUNT + KEY/VALUE pairs) can
# rewrite URLs (url.*.insteadOf) and redirect repository discovery. The
# TypeScript mirror is host-env.ts COMMAND_SCOPED_CONFIG; keep them in sync.
_COMMAND_SCOPED_GIT_CONFIG_RE = re.compile(
    r"^GIT_CONFIG_(?:COUNT|PARAMETERS|KEY_\d+|VALUE_\d+)$"
)


def is_git_env_override(name: str) -> bool:
    """True for env vars that must not redirect git away from the chosen repo."""
    return name in _GIT_ENV_OVERRIDES or bool(
        _COMMAND_SCOPED_GIT_CONFIG_RE.match(name)
    )


def _git_tracked_files(pkg: Path) -> set[str] | None:
    """Repo-relative POSIX paths Git tracks under *pkg*, per coverage mode.

    Returns the tracked set on Git success (prune untracked generated
    content only), or None for an exported tree — ``git ls-files`` reports
    "not a git repository" — where nothing under ``node_modules`` is
    pruned because every packaged dependency ships. Any other failure
    (git missing, timeout, dubious ownership, any other nonzero exit)
    raises RuntimeError: a partial scan must never report clean, though
    the stderr warning is retained for diagnosis.

    One bulk ``git ls-files -z`` per scan (mirrors
    ``validate.tracked_files``); per-path ``git ls-files -- <path>`` probes
    during the walk would be far more subprocesses. Output is split as
    BYTES and decoded per part — ``os.fsdecode`` on POSIX (surrogateescape,
    so undecodable tracked names match the walk's undecodable names),
    strict UTF-8 on win32 — never with errors="replace", which would
    diverge from the names the walk produces. Repo-local Git environment
    overrides are stripped so the lookup always reads *pkg*'s own index.
    """
    env = {k: v for k, v in os.environ.items() if not is_git_env_override(k)}
    # Pin the locale so the "not a git repository" diagnostic below is
    # English regardless of the caller's locale.
    env["LC_ALL"] = "C"
    try:
        proc = subprocess.run(
            ["git", "-C", str(pkg), "ls-files", "-z"],
            capture_output=True,
            timeout=30,
            env=env,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(
            f"scanner: tracked-file lookup unavailable ({exc}); "
            "refusing to report an incomplete scan",
            file=sys.stderr,
        )
        raise RuntimeError(
            f"package scan cannot determine tracked files ({exc}); "
            "incomplete scan, refusing to report clean"
        ) from exc
    if proc.returncode != 0:
        stderr_text = proc.stderr.decode("utf-8", "replace")
        # Anchor on a diagnostic LINE: the phrase appearing inside a path
        # in some other error (e.g. a malformed .git file naming the path)
        # must not select exported-tree mode.
        if any(
            line.startswith("fatal: not a git repository")
            for line in stderr_text.splitlines()
        ):
            print(
                "scanner: not a git repository; scanning exported tree "
                "(all node_modules content included)",
                file=sys.stderr,
            )
            return None
        detail = stderr_text.strip().splitlines()
        first = detail[0] if detail else "git ls-files failed"
        print(
            f"scanner: tracked-file lookup unavailable ({first}); "
            "refusing to report an incomplete scan",
            file=sys.stderr,
        )
        raise RuntimeError(
            f"package scan cannot determine tracked files ({first}); "
            "incomplete scan, refusing to report clean"
        )
    try:
        if sys.platform == "win32":
            parts = [part.decode("utf-8") for part in proc.stdout.split(b"\0") if part]
        else:
            parts = [os.fsdecode(part) for part in proc.stdout.split(b"\0") if part]
    except UnicodeDecodeError as exc:
        print(
            f"scanner: tracked-file lookup undecodable ({exc}); "
            "refusing to report an incomplete scan",
            file=sys.stderr,
        )
        raise RuntimeError(
            f"package scan cannot decode tracked files ({exc}); "
            "incomplete scan, refusing to report clean"
        ) from exc
    return set(parts)


def _tracked_node_modules_prefixes(pkg: Path) -> set[str] | None:
    """Every ancestor prefix (posix, platform-case-folded) of a tracked path.

    A path is tracked-relevant when it is in this set: it either is a
    tracked file itself or is a directory containing one. ``None`` is
    exported-tree mode (no Git repository): callers prune nothing under
    ``node_modules``. Other lookup failures raise (see
    ``_git_tracked_files``).
    """
    tracked = _git_tracked_files(pkg)
    if tracked is None:
        return None
    fold = sys.platform == "win32"
    prefixes: set[str] = set()
    for rel in tracked:
        parts = rel.split("/")
        for index in range(1, len(parts) + 1):
            prefix = "/".join(parts[:index])
            prefixes.add(prefix.lower() if fold else prefix)
    return prefixes


def _is_pruned_generated_rel(
    rel: tuple[str, ...], tracked_prefixes: set[str] | None
) -> bool:
    """True when *rel* is under ``node_modules`` and must not be scanned.

    With a Git tracked set, only untracked paths are pruned: a tracked
    file under ``node_modules`` (and each directory leading to it) is
    scanned, while untracked siblings in the same ``node_modules`` tree
    stay pruned as generated installs. In exported-tree mode
    (``tracked_prefixes is None``) nothing is pruned: an exported tree
    ships every packaged dependency, so all of it is scanned.
    """
    if tracked_prefixes is None:
        return False
    if not any(_is_scanned_node_modules_name(part) for part in rel):
        return False
    key = "/".join(rel)
    if sys.platform == "win32":
        key = key.lower()
    return key not in tracked_prefixes


def _scanned_directory_identity(path: Path) -> tuple[int, int, str]:
    """Identity of the directory *path* resolves to, following links.

    `os.stat` follows symlinks and junctions, so a link and its target
    share an identity. Filesystems that report no inode fall back to the
    realpath, which likewise names the same target for a link and the
    directory it points at. Raises OSError to the caller, which decides
    whether the directory is a skippable broken link or a failure to
    report loudly.
    """
    st = os.stat(path)
    if st.st_ino:
        return (st.st_dev, st.st_ino, "")
    return (st.st_dev, 0, os.path.realpath(path))


def _stat_link_target(
    child: Path, resolved: Path | None, rel_display: str
) -> os.stat_result | None:
    """Follow-stat a link target: stat result, or None when unreachable.

    None only when the target is genuinely missing: FileNotFoundError /
    NotADirectoryError from the follow-stat itself, or (Windows reports
    ERROR_INVALID_NAME/EINVAL for a dangling ``../`` target instead of
    ENOENT) when the resolved target itself lstats as missing, or when
    resolution already failed as a loop (reported through the escaping
    channel by the caller). PermissionError or any other OSError on a
    target that exists — or whose existence cannot be disproved — is an
    incomplete scan, never a silent dangling verdict.
    """
    try:
        return os.stat(child)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except PermissionError as exc:
        raise RuntimeError(
            f"package scan cannot stat {rel_display}: {exc}; "
            "incomplete scan, refusing to report a partial scan as clean"
        ) from exc
    except OSError as exc:
        if resolved is None:
            return None
        try:
            os.lstat(resolved)
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError:
            pass
        raise RuntimeError(
            f"package scan cannot stat {rel_display}: {exc}; "
            "incomplete scan, refusing to report a partial scan as clean"
        ) from exc


def _resolved_pkg_rel(path: Path, pkg_resolved: Path) -> tuple[str, ...] | None:
    """Package-relative parts of *path*'s resolved target, or None.

    None when the target escapes *pkg* or cannot be resolved (loop
    resolution failure), so callers fall back to the lexical relative
    path alone. Non-strict resolution keeps dangling targets usable:
    their normalized would-be location is still package-relative (or
    recognizably escaping).
    """
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError):
        return None
    try:
        return resolved.relative_to(pkg_resolved).parts
    except ValueError:
        return None


def _iter_package_files(
    pkg: Path, tracked_prefixes: set[str] | None
) -> tuple[list[Path], list[tuple[str, str]]]:
    """Every file reachable under pkg's package entries, by link path.

    `Path.rglob` does not descend into symlinked directories, so banned
    content reachable only through a directory link (e.g. ``skills/linkdir``
    pointing at a sibling directory) passed the scanner silently. This walk
    follows symlinked directories and Windows junctions whose resolved
    target stays inside *pkg* — the same boundary staging enforces — but
    never descends a link escaping *pkg*, so results do not depend on host
    directories outside the package. Escaping file links are recorded the
    same way (and their outside content is not scanned); internal file
    aliases are collected so their content is scanned like the real path.
    Reports use the lexical link path so users can find the entry. Visited
    directory identities are never revisited, so a link back to an ancestor
    terminates instead of looping or duplicating reports. Link directories
    are deferred until every real directory reachable without crossing a
    link has been claimed, so an internal alias never shadows the real
    path of the same directory. Non-package top-level entries and untracked
    ``node_modules`` (platform case rule via `_is_pruned_generated_rel`;
    tracked files under ``node_modules`` are scanned) are pruned exactly
    as the filters in `iter_text_files` drop them; every other name is
    scanned as before. Prune decisions for children reached through a
    link consider BOTH the lexical relative path and the resolved
    relative path (relative to *pkg* when the target stays inside):
    admission under either view admits the entry. An unreadable directory
    raises RuntimeError naming its package-relative path rather than
    reporting a partial scan as clean; a broken link's content is never
    read, but the link itself is reported (dangling when its target
    stays inside *pkg*, escaping when it leaves). The entry cap is
    charged lazily per scandir entry, before the entry is buffered, so
    an over-cap directory raises without being read to the end.
    Returns ``(files, escaping, dangling)`` where escaping entries are
    ``(posix-rel-path, "directory" | "file" | "link")`` ("link" when the
    escaping target does not exist) and dangling entries are
    posix-rel-paths of internal links whose target is missing.
    """
    visited: set[tuple[tuple[int, int, str], bool, bool]] = set()
    files: list[Path] = []
    escaping: list[tuple[str, str]] = []
    dangling: list[str] = []
    entries_seen = 0
    try:
        pkg_resolved = pkg.resolve()
    except (OSError, RuntimeError):
        pkg_resolved = Path(os.path.realpath(pkg))

    def rel_display(rel: tuple[str, ...]) -> str:
        return "/".join(rel) if rel else "."

    def claim(path: Path, rel: tuple[str, ...], *, is_link: bool = False) -> bool:
        try:
            identity = _scanned_directory_identity(path)
        except FileNotFoundError as exc:
            if is_link:
                return False
            raise RuntimeError(
                f"package scan cannot stat directory {rel_display(rel)}: {exc}"
            ) from exc
        except OSError as exc:
            raise RuntimeError(
                f"package scan cannot stat directory {rel_display(rel)}: {exc}"
            ) from exc
        # Coverage policies are claimed separately: a directory claimed
        # under one pruning policy must not suppress a later walk of the
        # same identity under a policy that checks more. The key carries
        # BOTH views, not just their conjunction: a tracked
        # node_modules alias to an ordinary in-package directory
        # (lexical view under node_modules, resolved view outside it)
        # prunes lexically-pruned children whose resolved target escapes
        # (resolved view is None, so no admission bonus) — e.g. a nested
        # escaping link is skipped — while an ordinary alias to the same
        # directory reports it. Keying only on "restricted" (both views
        # under node_modules) would collapse those walks onto one claim
        # and let whichever alias claimed first suppress the other's
        # classification. The two flags are booleans, so the key space
        # per identity stays finite and alias cycles still terminate.
        # In exported-tree mode nothing is pruned, so both flags are
        # False and every walk shares one claim.
        lexical_generated = tracked_prefixes is not None and any(
            _is_scanned_node_modules_name(part) for part in rel
        )
        resolved_generated = False
        if lexical_generated:
            resolved_rel = _resolved_pkg_rel(path, pkg_resolved)
            resolved_generated = resolved_rel is None or any(
                _is_scanned_node_modules_name(part) for part in resolved_rel
            )
        key = (identity, lexical_generated, resolved_generated)
        if key in visited:
            return False
        visited.add(key)
        return True

    def walk(
        start: Path,
        start_rel: tuple[str, ...],
        links_out: list[tuple[Path, tuple[str, ...]]],
    ) -> None:
        nonlocal entries_seen
        stack: list[tuple[Path, tuple[str, ...]]] = [(start, start_rel)]
        while stack:
            current, rel = stack.pop()
            subdirs: list[tuple[Path, tuple[str, ...]]] = []
            try:
                with os.scandir(current) as entries_iter:
                    # Charge the cap per entry as it arrives, before
                    # buffering it, so an over-cap directory raises the
                    # moment the cap is exceeded instead of after its
                    # whole listing has been read. Buffering (then sorting
                    # by name) preserves the previous claiming order.
                    buffered = []
                    for entry in entries_iter:
                        entries_seen += 1
                        if entries_seen > _MAX_SCAN_ENTRIES:
                            raise RuntimeError(
                                f"package scan exceeded {_MAX_SCAN_ENTRIES} entries; "
                                "refusing to report a partial scan as clean"
                            )
                        buffered.append(entry)
                    buffered.sort(key=lambda entry: entry.name)
                    for entry in buffered:
                        name = entry.name
                        if rel == () and name not in PACKAGE_TOP_LEVEL:
                            continue
                        child = current / name
                        child_rel = rel + (name,)
                        # Prune gate: a lexically pruned entry is admitted
                        # when its resolved relative path (through any
                        # link ancestors, or the entry's own link target)
                        # is not pruned; outside-package resolved targets
                        # get no admission bonus (the lexical view governs).
                        if _is_pruned_generated_rel(child_rel, tracked_prefixes):
                            resolved_rel = _resolved_pkg_rel(child, pkg_resolved)
                            if resolved_rel is None or _is_pruned_generated_rel(
                                resolved_rel, tracked_prefixes
                            ):
                                continue
                        # Classify via lstat BEFORE following the entry:
                        # is_dir()/is_file() follow links, so a dangling
                        # link looks like neither and vanished silently.
                        try:
                            lst = entry.stat(follow_symlinks=False)
                        except OSError as exc:
                            raise RuntimeError(
                                f"package scan cannot stat {rel_display(child_rel)}: {exc}"
                            ) from exc
                        if entry.is_symlink() or stat.S_ISLNK(lst.st_mode) or _is_junction(child):
                            # Link entry: resolve the target (non-strict)
                            # and probe existence by following stat. The
                            # link's own content is never read here.
                            try:
                                resolved = child.resolve()
                            except (OSError, RuntimeError):
                                resolved = None
                            # Missing target / path through a regular
                            # file / resolution loop: unreachable (None).
                            # PermissionError on an existing target raises
                            # inside the helper (incomplete scan).
                            followed = _stat_link_target(
                                child, resolved, "/".join(child_rel)
                            )
                            if resolved is None:
                                # Unresolvable loop: cannot prove the
                                # target stays inside, so report it in the
                                # fail-safe channel as an escaping link.
                                escaping.append(
                                    (
                                        "/".join(child_rel),
                                        "link" if followed is None else "directory",
                                    )
                                )
                                continue
                            if (
                                resolved != pkg_resolved
                                and not resolved.is_relative_to(pkg_resolved)
                            ):
                                if followed is None:
                                    kind = "link"
                                elif stat.S_ISDIR(followed.st_mode):
                                    kind = "directory"
                                else:
                                    kind = "file"
                                escaping.append(("/".join(child_rel), kind))
                                continue
                            if followed is None:
                                dangling.append("/".join(child_rel))
                                continue
                            if stat.S_ISDIR(followed.st_mode):
                                links_out.append((child, child_rel))
                            elif stat.S_ISREG(followed.st_mode):
                                files.append(child)
                            # Other types (fifo/socket/device) are not
                            # queued for reading, exactly as the non-link
                            # branch below treats them.
                            continue
                        if stat.S_ISDIR(lst.st_mode):
                            if claim(child, child_rel):
                                subdirs.append((child, child_rel))
                        elif stat.S_ISREG(lst.st_mode):
                            files.append(child)
                        # Other types (fifo/socket/device) are not scanned,
                        # exactly as the previous is_file() gate behaved.
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError as exc:
                raise RuntimeError(
                    f"package scan cannot read directory {rel_display(rel)}: {exc}"
                ) from exc
            stack.extend(reversed(subdirs))

    claim(pkg, ())
    links: list[tuple[Path, tuple[str, ...]]] = []
    walk(pkg, (), links)
    while links:
        next_links: list[tuple[Path, tuple[str, ...]]] = []
        for link, link_rel in sorted(links, key=lambda item: item[0]):
            # Staging boundary: never descend a link whose resolved
            # target escapes the package; internal aliases are descended.
            # Escaping links are recorded for find_violations: other
            # consumers (release ZIP, Git-installed trees) copy the tree
            # differently than staging, so an escaping link must not pass
            # silently.
            try:
                resolved = link.resolve()
            except (OSError, RuntimeError):
                escaping.append(("/".join(link_rel), "directory"))
                continue
            if resolved != pkg_resolved and not resolved.is_relative_to(pkg_resolved):
                # Backstop for a target that changed since classification
                # (the walk already classifies escaping/dangling links):
                # kind "link" when the target no longer exists.
                followed = _stat_link_target(link, resolved, "/".join(link_rel))
                kind = "directory"
                if followed is None:
                    kind = "link"
                elif not stat.S_ISDIR(followed.st_mode):
                    kind = "file"
                escaping.append(("/".join(link_rel), kind))
                continue
            if claim(link, link_rel, is_link=True):
                walk(link, link_rel, next_links)
        links = next_links
    return sorted(files), sorted(set(escaping)), sorted(set(dangling))


def iter_text_files(pkg: Path) -> Iterator[tuple[str, str]]:
    """Yield (posix-rel-path, text) for every UTF-8-decodable file in pkg."""
    yield from _iter_text_files(pkg, _tracked_node_modules_prefixes(pkg))


def _iter_text_files(
    pkg: Path, tracked_prefixes: set[str] | None
) -> Iterator[tuple[str, str]]:
    files, _escaping, _dangling = _iter_package_files(pkg, tracked_prefixes)
    for p in files:
        rel = p.relative_to(pkg)
        if not is_package_path(rel):
            continue
        # No lexical prune re-check here: the walk already applied the
        # prune decision (lexical OR resolved admission), and re-checking
        # lexically alone would drop admitted link-reached files.
        rel_posix = rel.as_posix()
        if rel_posix in EXEMPT_REPO_FILES:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # binary pass (find_violations) handles these
        except OSError as exc:
            raise RuntimeError(
                f"package scan cannot read file {rel_posix}: {exc}; "
                "incomplete scan, refusing to report a partial scan as clean"
            ) from exc
        yield rel_posix, text


def find_vocab_violations(pkg: Path) -> list[str]:
    """Return one human-readable line per banned delegation-vocabulary hit.

    Vocabulary-only subset of `find_violations`, invoked by
    `scanner_gate.py --vocab-only` (issue #157). Both token lists are empty
    (reverted), so this is currently a no-op; the transcript alias would be
    flagged in Markdown only — the shipped worktree-audit.sh legitimately
    mentions it for a compatibility check.
    """
    return _find_vocab_violations(pkg, _tracked_node_modules_prefixes(pkg))


def _find_vocab_violations(pkg: Path, tracked_prefixes: set[str] | None) -> list[str]:
    # Text-only by design: undecodable files are byte-scanned for the
    # security bans in find_violations, never for vocabulary.
    bad: list[str] = []
    for rel, text in _iter_text_files(pkg, tracked_prefixes):
        if rel.startswith(VOCAB_EXEMPT_PREFIXES):
            continue
        for needle in DELEGATION_VOCAB_BANS:
            if needle in text:
                bad.append(f"{rel}: {needle} [delegation vocab, hermes-facing]")
        if rel.endswith(".md"):
            for needle in TRANSCRIPT_VOCAB_BANS:
                if needle in text:
                    bad.append(f"{rel}: {needle} [transcript vocab, hermes-facing]")
    return bad


def find_violations(pkg: Path) -> list[str]:
    """Return one human-readable line per banned construct found in pkg.

    Single walk, single read per file: each file's bytes are read once,
    decoded in memory, and checked on the text path (security + vocab
    needles) or — when undecodable — the byte path (security needles
    only, marked "(binary)"). The binary path closes the suffix gap
    where needle bytes after invalid bytes (or a NUL suffix) previously
    passed because the text pass skipped undecodable files. An
    unreadable file raises RuntimeError naming its package-relative
    path rather than being skipped silently.
    """
    tracked_prefixes = _tracked_node_modules_prefixes(pkg)
    bad: list[str] = []
    files, escaping_links, dangling_links = _iter_package_files(pkg, tracked_prefixes)
    for rel, kind in escaping_links:
        label = "link" if kind == "link" else f"{kind} link"
        bad.append(
            f"{rel}: {label} escapes package "
            "(staging rejects escaping links; ZIP/Git-install consumers copy differently) "
            "[security, package-wide]"
        )
    for rel in dangling_links:
        bad.append(
            f"{rel}: dangling link (target does not exist) "
            "[security, package-wide]"
        )
    # Skip vocab processing entirely while both lists are empty (they
    # are; see DELEGATION_VOCAB_BANS) without changing output.
    check_vocab = bool(DELEGATION_VOCAB_BANS or TRANSCRIPT_VOCAB_BANS)
    for p in files:
        rel = p.relative_to(pkg)
        if not is_package_path(rel):
            continue
        rel_posix = rel.as_posix()
        if rel_posix in EXEMPT_REPO_FILES:
            continue
        try:
            data = p.read_bytes()
        except OSError as exc:
            raise RuntimeError(
                f"package scan cannot read file {rel_posix}: {exc}; "
                "incomplete scan, refusing to report a partial scan as clean"
            ) from exc
        # Filename form of the persistence pattern: shipping a file NAMED
        # FOR_AGENTS.md is the pattern even when its content is clean.
        filename_banned = rel.name == "FOR_AGENTS.md"
        if filename_banned:
            bad.append(
                f"{rel_posix}: FOR_AGENTS.md (persistence: copy-instructions pattern) "
                "[security, package-wide]"
            )
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            reported: set[str] = set()
            for needle, why in SECURITY_BANS:
                if any(needle.encode(enc) in data for enc in ("utf-8", "utf-16-le", "utf-16-be")):
                    bad.append(
                        f"{rel_posix}: {needle} ({why}) [security, package-wide] (binary)"
                    )
                    reported.add(needle)
            # Split forms: a needle broken by encoded whitespace is not a
            # contiguous byte sequence in any encoding. Decode UTF-16
            # (BOM-aware, then both byte orders) and run the same squash
            # probe the text path uses.
            # Replacement decoding everywhere: strict decoding discards
            # the whole buffer over one malformed byte (a trailing \xff
            # escaping an odd-length UTF-16 needle, or one invalid byte
            # in mostly-UTF-8 text), while the decodable region still
            # carries the banned construct.
            decoded_forms = [
                data.decode(enc, errors="replace")
                for enc in ("utf-8", "utf-16", "utf-16-le", "utf-16-be")
            ]
            squashed_forms = [_SQUASH_RE.sub("", form) for form in decoded_forms]
            for needle, why in SECURITY_BANS:
                if needle in reported:
                    continue
                if any(_SQUASH_RE.sub("", needle) in form for form in squashed_forms):
                    bad.append(
                        f"{rel_posix}: {needle} ({why}) [security, package-wide] (binary)"
                    )
            continue
        squashed = _SQUASH_RE.sub("", text)
        for needle, why in SECURITY_BANS:
            if filename_banned and needle == "FOR_AGENTS.md":
                continue  # already reported by filename above
            if needle in text or _SQUASH_RE.sub("", needle) in squashed:
                bad.append(f"{rel_posix}: {needle} ({why}) [security, package-wide]")
        if check_vocab and not rel_posix.startswith(VOCAB_EXEMPT_PREFIXES):
            for needle in DELEGATION_VOCAB_BANS:
                if needle in text:
                    bad.append(f"{rel_posix}: {needle} [delegation vocab, hermes-facing]")
            if rel_posix.endswith(".md"):
                for needle in TRANSCRIPT_VOCAB_BANS:
                    if needle in text:
                        bad.append(f"{rel_posix}: {needle} [transcript vocab, hermes-facing]")
    return bad
