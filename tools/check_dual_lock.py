#!/usr/bin/env python3
"""Bun-lock consistency gate.

hermes now uses bun exclusively (the npm package-lock.json was removed).
This check verifies that the direct dependency versions declared in
package.json match the versions recorded in bun.lock, so a bun bump cannot
desync the lockfile.

Usage: check_dual_lock.py [--root DIR]
Exit: 0 dual locks agree; 1 mismatch; 2 unreadable input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUN_ENTRY_RE = re.compile(r'"([^"]+)":\s*\[\s*"[^"]+@([^",]+)"')
DEP_SECTIONS = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")


def discover_roots(repo_root: Path) -> list[Path]:
    """Every skills/*/scripts tree carrying package.json (lock checked by check()).

    A tree whose bun.lock disappeared must fail loudly, not vanish from the
    scan: discovery by package.json alone keeps it visible and check()
    reports the unreadable lock.
    """
    return [m.parent.parent for m in sorted((repo_root / "skills").glob("*/scripts/package.json"))]


def direct_deps(root: Path) -> dict[str, str]:
    manifest = json.loads((root / "scripts/package.json").read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("package.json top level must be a JSON object")
    deps: dict[str, str] = {}
    for section in DEP_SECTIONS:
        if section not in manifest:
            continue
        entries = manifest[section]
        if not isinstance(entries, dict):
            raise ValueError(f"package.json {section} must be a JSON object")
        for name, version in entries.items():
            if not isinstance(name, str) or not isinstance(version, str):
                raise ValueError(
                    f"package.json {section} entries must map names to string versions"
                )
            # An exact pin beats a later range for the same name (peer ranges
            # must not mask an exact dependency pin from an earlier section).
            if name not in deps or (_is_exact_version(version) and not _is_exact_version(deps[name])):
                deps[name] = version
    return deps


def bun_versions(root: Path) -> dict[str, str]:
    text = (root / "scripts/bun.lock").read_text(encoding="utf-8")
    return dict(BUN_ENTRY_RE.findall(text))


def _is_exact_version(value: str) -> bool:
    # Only enforce version equality for pinned (exact) declarations. Ranges
    # and "latest" resolve to a concrete version in bun.lock, so equality
    # against the declared string is meaningless for them; presence suffices.
    return bool(re.fullmatch(r"\d+\.\d+\.\d+(?:[-+].*)?", value.strip()))


def check(root: Path) -> tuple[int, list[str]]:
    try:
        deps = direct_deps(root)
        bun = bun_versions(root)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        return 2, [f"dual-lock: unreadable input: {exc}"]
    problems = []
    for name in sorted(deps):
        if name not in bun:
            problems.append(f"dual-lock: {name} missing from bun.lock")
        elif _is_exact_version(deps[name]) and bun[name] != deps[name]:
            problems.append(
                f"dual-lock: {name} bun {bun[name]} != declared {deps[name]}"
            )
    return (1 if problems else 0), problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=None, help="single skill root (default: every skills/*/scripts tree)")
    args = ap.parse_args(argv)
    if args.root:
        roots = [Path(args.root).resolve()]
    else:
        # The release job runs a staged copy from a temp dir; fall back to cwd.
        repo = ROOT if (ROOT / "skills").is_dir() else Path.cwd()
        roots = discover_roots(repo)
        if not roots:
            print("dual-lock: no skills/*/scripts trees found", file=sys.stderr)
            return 2
    overall = 0
    for root in roots:
        code, problems = check(root)
        for line in problems:
            print(f"{root}: {line}", file=sys.stderr)
        if code == 0:
            print(f"dual-lock: {root} bun.lock versions match package.json")
        overall = overall or code
    return overall


if __name__ == "__main__":
    raise SystemExit(main())
