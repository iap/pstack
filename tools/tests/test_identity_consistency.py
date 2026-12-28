"""Fail-closed guard for the project's name identity.

The install noun, the uv project label and the lockfile root must all be
`pstack`, and the slug-drift User-Agent must not carry a stale identity. Any
tracked file that still references the former repository slug outside the
explicit ALLOWED set (functional aliases, historical records, fixture data,
the negative assertion) fails the build, so new drift cannot land silently.

The pattern is assembled at runtime so this file does not itself contain the
literal it is guarding against.
"""

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STALE = re.compile("pstack" + r"[-_]?" + "hermes|pstack" + "hermes", re.IGNORECASE)

ALLOWED = {
    ".github/workflows/round-ledger.yml": "functional jq alias for the former repo slug",
    "AGENTS.md": "historical rename note (decision record)",
    "CHANGELOG.md": "append-only historical log; old names are legitimately recorded",
    "CONTRIBUTING.md": "copyright holder description (deliberate per standalone-decisions section 5)",
    "NOTICE.md": "port attribution identity (deliberate; distinguishes upstream Cursor pstack)",
    "docs/standalone-decisions.md": "historical rename record in the durable decision doc",
    "skills/poteto-mode/scripts/orch/orch.test.ts": "test fixture data (skills/ edits require a version bump; not identity)",
    "tools/check_docs.py": "functional LEGACY_ALIASES for the former repo slug",
    "tools/dependabot_batch.py": "functional _REPO_NAME_ALIASES",
    "tools/pr_merge_gate.py": "functional _FORMER_REPO constant",
    "tools/tests/test_check_docs.py": "functional legacy install-route fixtures",
    "tools/tests/test_dependabot_batch.py": "functional alias-logic tests",
    "tools/tests/test_pr_merge_gate.py": "functional ledger alias test",
    "tools/tests/test_install_smoke.py": "negative assertion (must NOT contain the former slug)",
}


def tracked_files():
    out = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return out.splitlines()


def stale_hits():
    hits = {}
    for name in tracked_files():
        path = ROOT / name
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if STALE.search(line):
                hits.setdefault(name, []).append(lineno)
    return hits


def test_manifest_identity_is_pstack():
    manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^name\s*=\s*"([^"]+)"', pyproject, re.M)
    assert match, "pyproject [project] name not found"
    assert manifest["name"] == "pstack"
    assert match.group(1) == "pstack"
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    root = None
    for block in lock.split("[[package]]")[1:]:
        if 'source = { virtual = "." }' in block:
            name = re.search(r'name = "([^"]+)"', block)
            root = name.group(1) if name else None
            break
    assert root == "pstack", f"uv.lock virtual root is {root!r}"


def test_no_unexpected_stale_identity():
    hits = stale_hits()
    unexpected = {path: lines for path, lines in hits.items() if path not in ALLOWED}
    assert not unexpected, f"unexpected former-slug references: {unexpected}"


def test_slug_drift_user_agent_is_clean():
    source = (ROOT / "tools/slug_drift.py").read_text(encoding="utf-8")
    match = re.search(r'USER_AGENT\s*=\s*"([^"]+)"', source)
    assert match, "USER_AGENT not found in slug_drift.py"
    assert match.group(1) == "pstack-model-drift-watch"
    assert "hermes" not in match.group(1).lower()


def test_security_md_is_clean():
    security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert not STALE.search(security), "SECURITY.md still references the former slug"