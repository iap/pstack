#!/usr/bin/env python3
"""Assert the hermes-agent pin in validate-gold.yml and install-smoke.yml is well-formed and in lockstep.

Slimmed for the standalone refactor (issue #156, drop PR): the upstream pin
lockstep and the NOTICE-vs-plugin version coupling both retired when the
converter was dropped. The HERMES_PIN checks below survive.

Exit codes: 0 pin is well-formed; 1 mismatch or malformed; 2 unreadable input.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml
from yaml_dupes import duplicate_keys

ROOT = Path(__file__).resolve().parents[1]

# HERMES_PIN: full lowercase 40-char SHA, declared exactly once per workflow,
# in validate-gold.yml and install-smoke.yml; both must agree so the release
# smoke tests the same hermes build the loader gate does.
HERMES_PIN_WORKFLOW = "validate-gold.yml"
HERMES_PIN_WORKFLOWS = ("validate-gold.yml", "install-smoke.yml")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def _declared_pins(path: Path) -> list:
    """Top-level env HERMES_PIN values declared in one workflow ([] if none/unreadable)."""
    try:
        composed = yaml.compose(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return []
    values: list = []
    if isinstance(composed, yaml.MappingNode):
        for key_node, val_node in composed.value:
            if getattr(key_node, "value", None) == "env" and isinstance(val_node, yaml.MappingNode):
                for ek, ev in val_node.value:
                    if getattr(ek, "value", None) == "HERMES_PIN":
                        values.append(getattr(ev, "value", None))
    return values


def _all_pin_values(path: Path) -> list:
    """Every HERMES_PIN value at any level of one workflow (overrides included)."""
    try:
        composed = yaml.compose(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return []
    values: list = []

    def _walk(node) -> None:
        if isinstance(node, yaml.MappingNode):
            for key_node, val_node in node.value:
                if getattr(key_node, "value", None) == "HERMES_PIN":
                    values.append(getattr(val_node, "value", None))
                _walk(val_node)
                _walk(key_node)
        elif isinstance(node, yaml.SequenceNode):
            for item in node.value:
                _walk(item)

    if composed is not None:
        _walk(composed)
    return values


def check_hermes_pin(root: Path = ROOT) -> tuple[int, list[str]]:
    """Verify HERMES_PIN: full lowercase 40-char SHA, declared exactly once in
    validate-gold.yml, and named in CONTRIBUTING.md (issue #129 item 2)."""
    report: list[str] = []
    problems: list[str] = []

    hermes_wf = root / ".github" / "workflows" / HERMES_PIN_WORKFLOW
    if not hermes_wf.is_file():
        problems.append(f"HERMES_PIN: {HERMES_PIN_WORKFLOW} is missing; cannot verify pin")
        report.extend(f"FAIL: {p}" for p in problems)
        return 1, report

    try:
        text = hermes_wf.read_text(encoding="utf-8")
    except OSError as exc:
        problems.append(f"cannot read {HERMES_PIN_WORKFLOW}: {exc}")
        report.extend(f"FAIL: {p}" for p in problems)
        return 1, report

    # Count ALL HERMES_PIN declarations in the document.
    all_pin_values: list[str] = []
    top_level_pin_values: list[str] = []

    try:
        composed = yaml.compose(text)
    except yaml.YAMLError as exc:
        problems.append(f"{HERMES_PIN_WORKFLOW} is not valid YAML: {exc}")
        composed = None

    def _walk_all_pins(node):
        """Recursively collect all HERMES_PIN values in the document."""
        if isinstance(node, yaml.MappingNode):
            for key_node, val_node in node.value:
                key = key_node.value if hasattr(key_node, "value") else str(key_node)
                if key == "HERMES_PIN":
                    v = val_node.value if hasattr(val_node, "value") else None
                    all_pin_values.append(v)
                _walk_all_pins(val_node)
                _walk_all_pins(key_node)
        elif isinstance(node, yaml.SequenceNode):
            for item in node.value:
                _walk_all_pins(item)

    if composed is not None:
        _walk_all_pins(composed)

    # Top-level env: HERMES_PIN
    if composed is not None and isinstance(composed, yaml.MappingNode):
        for key_node, val_node in composed.value:
            key = key_node.value if hasattr(key_node, "value") else str(key_node)
            if key == "env" and isinstance(val_node, yaml.MappingNode):
                for ek, ev in val_node.value:
                    ek_name = ek.value if hasattr(ek, "value") else str(ek)
                    if ek_name == "HERMES_PIN":
                        v = ev.value if hasattr(ev, "value") else None
                        top_level_pin_values.append(v)

    hermes_values = top_level_pin_values

    # Reject overrides: if HERMES_PIN appears outside top-level env, fail.
    if len(all_pin_values) != len(top_level_pin_values):
        problems.append(
            f"HERMES_PIN declared outside top-level env: "
            f"{len(all_pin_values) - len(top_level_pin_values)} override(s) found"
        )

    # Also check duplicate keys anywhere in the document.
    dupes: list[str] = duplicate_keys(composed) if composed is not None else []
    if "HERMES_PIN" in dupes:
        problems.append(f"HERMES_PIN declared multiple times in {HERMES_PIN_WORKFLOW}")

    if len(hermes_values) != 1 and "HERMES_PIN" not in dupes:
        # A duplicate declaration is already reported above; don't add a
        # second message for the same cause.
        problems.append(
            f"HERMES_PIN: expected exactly one declaration in "
            f"{HERMES_PIN_WORKFLOW}, found {len(hermes_values)}"
        )

    if len(hermes_values) == 1:
        hv = hermes_values[0]
        if not isinstance(hv, str) or not SHA_RE.fullmatch(hv):
            problems.append(f"HERMES_PIN is not a full lowercase 40-char SHA: {hv!r}")
        else:
            report.append(f"  {HERMES_PIN_WORKFLOW}: HERMES_PIN {hv}")
            for other in HERMES_PIN_WORKFLOWS:
                if other == HERMES_PIN_WORKFLOW:
                    continue
                other_path = root / ".github" / "workflows" / other
                other_values = _declared_pins(other_path)
                all_values = _all_pin_values(other_path)
                if len(all_values) != len(other_values):
                    problems.append(
                        f"HERMES_PIN override in {other}: declared at job/step level "
                        f"({len(all_values)} total vs {len(other_values)} top-level)"
                    )
                elif len(other_values) != 1:
                    problems.append(
                        f"HERMES_PIN: expected exactly one declaration in {other}, "
                        f"found {len(other_values)}"
                    )
                elif other_values[0] != hv:
                    problems.append(
                        f"HERMES_PIN drift: {other} pins {other_values[0]!r}, "
                        f"{HERMES_PIN_WORKFLOW} pins {hv!r}"
                    )
                else:
                    report.append(f"  {other}: HERMES_PIN {other_values[0]} (matches)")

    contributing = root / "CONTRIBUTING.md"
    if contributing.is_file():
        if "HERMES_PIN" not in contributing.read_text(encoding="utf-8"):
            problems.append("HERMES_PIN is not named in CONTRIBUTING.md")
    else:
        problems.append("CONTRIBUTING.md missing; cannot verify HERMES_PIN is named")

    if problems:
        report.extend(f"FAIL: {p}" for p in problems)
        return 1, report
    return 0, report

ACTION_USES_RE = re.compile(r"uses:\s*[\"']?([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+)@([^\s\"']+)")


def check_action_pins(root: Path = ROOT) -> tuple[int, list[str]]:
    """Every external action must be pinned to one SHA across all workflows.

    Dependabot bumps pins it can see, but a hand-copied second version of the
    same action drifts silently; lockstep here makes drift a gate failure.
    Local composite actions (`./.github/...`) carry no `@<sha>` and are skipped.
    """
    by_action: dict[str, set[str]] = {}
    files = sorted((root / ".github" / "workflows").glob("*.yml"))
    files += sorted((root / ".github" / "workflows").glob("*.yaml"))
    files += sorted((root / ".github" / "actions").glob("*/action.yml"))
    files += sorted((root / ".github" / "actions").glob("*/action.yaml"))
    paths = [p for p in files if p.is_file()]
    if not paths:
        return 2, [f"action pins: no workflow files under {root / '.github'}"]
    problems: list[str] = []
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            problems.append(f"action pins: cannot read {path}: {exc}")
            continue
        for action, ref in ACTION_USES_RE.findall(text):
            if not re.fullmatch(r"[0-9a-f]{40}", ref):
                problems.append(f"action not pinned to a full SHA: {action}@{ref} in {path.name}")
                continue
            by_action.setdefault(action.lower(), set()).add(ref)
    report: list[str] = []
    for action in sorted(by_action):
        shas = by_action[action]
        if len(shas) != 1:
            problems.append(f"action pin drift: {action} pinned to {sorted(shas)}")
        else:
            report.append(f"  {action}@{next(iter(shas))[:12]} (lockstep)")
    if problems:
        report.extend(f"FAIL: {p}" for p in problems)
        return 1, report
    return 0, report


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for check_pins."""
    ap = argparse.ArgumentParser(prog="check_pins.py", description=__doc__)
    ap.add_argument("--root", type=Path, default=ROOT, help="repository root")
    args = ap.parse_args(argv)
    # HERMES_PIN (issue #129)
    hcode, hreport = check_hermes_pin(args.root)
    hstream = sys.stderr if hcode else sys.stdout
    for line in hreport:
        print(line, file=hstream)
    if hcode == 0:
        print("hermes pin: verified")
    acode, areport = check_action_pins(args.root)
    astream = sys.stderr if acode else sys.stdout
    for line in areport:
        print(line, file=astream)
    if acode == 0:
        print("action pins: verified")
    return acode or hcode


if __name__ == "__main__":
    raise SystemExit(main())
