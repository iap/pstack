"""Contract guards for the Feature/Architect/Investigation workflow handoffs.

Issue #545: Feature passes its discovery to Architect, Architect reuses it and
returns to one implementation owner, and worker briefs carry the run's actual
authorization. Investigation stays read-only. These are shipped skill-text
contracts; each assertion names a behavior another agent would notice if lost.
"""

from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2] / "skills"


def _read(rel: str) -> str:
    return (SKILLS / rel).read_text(encoding="utf-8")


def test_feature_passes_discovery_to_architect_and_keeps_one_owner():
    text = _read("poteto-mode/playbooks/feature.md")
    for token in (
        "revision SHA",
        "scope",
        "affected files",
        "assumptions",
        "traced findings",
        "one implementation owner",
        "refresh discovery only if the revision, a dependency or an assumption changed",
        "authorized actions",
        "local-only work stops before forge actions",
    ):
        assert token in text, token


def test_architect_reuses_discovery_and_keeps_standalone_behavior():
    text = _read("architect/SKILL.md")
    for token in (
        "revision SHA",
        "scope",
        "affected files",
        "assumptions",
        "traced `how` findings",
        "Do not repeat discovery",
        "matches the current revision, dependencies and assumptions",
        "refresh it with the `how` skill only when one of them changed",
        "one implementation owner named by Feature",
        "Standalone, sketch in the caller's session",
        "arena",
    ):
        assert token in text, token


def test_investigation_is_read_only_and_has_no_forge_actions():
    text = _read("poteto-mode/playbooks/investigation.md")
    for token in (
        "read-only",
        "never edit repository files, commit, push, open or edit a PR, or post to a forge",
        "Exit before general tool-building or PR steps",
        "hand back to the user with the cited findings",
    ):
        assert token in text, token


def test_worker_briefs_carry_authorization_and_local_only_stops():
    text = _read("poteto-mode/SKILL.md")
    for token in (
        "Every worker brief states its authorization",
        "revision SHA",
        "writable scope",
        "repository edits",
        "PR create/update",
        "forge comments",
        "local-only edit stops before push, PR or comment",
        "This limit applies to the lead as well as every worker",
    ):
        assert token in text, token
    opening = _read("poteto-mode/playbooks/opening-a-pr.md")
    for token in (
        "Authorization before forge actions",
        "stop the lead and every worker before push, PR create/update, comments or reviews",
        "even when the configured stack is `github`; the stack setting is not authorization",
    ):
        assert token in opening, token
    worker = _read("poteto-mode/worker.md")
    for token in (
        "authorized external actions",
        "Do not push, open or update a PR, or post to GitHub unless the",
        "read-only brief returns cited findings only",
    ):
        assert token in worker, token


def test_figure_it_out_runs_architect_once():
    text = _read("figure-it-out/SKILL.md")
    assert (
        "run the **architect** skill once; it runs **arena** when the design is "
        "large or contested" in text
    )
