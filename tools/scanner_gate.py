#!/usr/bin/env python3
"""CI scanner gate: assert the package holds its scanner-clean invariants.

Replaces the inline heredoc that used to live in ci.yml. Ban definitions live
in bans.py — the single source of truth shared with tools/validate.py — and
the scan covers every UTF-8-decodable file, mirroring the real hermes
install scanner.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bans import (  # noqa: E402
    DELEGATION_VOCAB_BANS,
    TRANSCRIPT_VOCAB_BANS,
    find_violations,
    find_vocab_violations,
    iter_text_files,
)


def run(pkg: Path, vocab_only: bool = False) -> int:
    """0 = clean, 1 = banned constructs present, 2 = package dir missing."""
    if not pkg.is_dir():
        print(f"scanner gate: package dir not found: {pkg}", file=sys.stderr)
        return 2
    scanned = sum(1 for _ in iter_text_files(pkg))
    violations = find_vocab_violations(pkg) if vocab_only else find_violations(pkg)
    for v in violations:
        print(f"BANNED {v}")
    if violations:
        print(f"scanner gate: {len(violations)} banned construct(s) present", file=sys.stderr)
        return 1
    if vocab_only and not DELEGATION_VOCAB_BANS and not TRANSCRIPT_VOCAB_BANS:
        print(
            "scanner gate: vocabulary gate DISABLED (both vocab ban lists are empty; "
            f"{scanned} text files scanned, nothing to check)"
        )
        return 0
    print(f"scanner-clean invariants: OK ({scanned} text files scanned)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--package", required=True, help="package dir (e.g. the repo root)")
    ap.add_argument(
        "--vocab-only",
        action="store_true",
        help="run only the delegation-vocabulary regression gate (issue #157); a documented no-op while both vocab lists are empty",
    )
    args = ap.parse_args()
    return run(Path(args.package).resolve(), vocab_only=args.vocab_only)


if __name__ == "__main__":
    sys.exit(main())
