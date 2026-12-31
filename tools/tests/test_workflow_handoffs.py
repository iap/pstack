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
    mode = _read("poteto-mode/SKILL.md")
    assert "Agent authorization contract" in mode
    assert "Every worker brief follows" in mode

    contract = _read("poteto-mode/references/authorization.md")
    for token in (
        "exact base revision",
        "writable paths or worktree",
        "each authorized external action separately",
        "A worker receives no more authority than its parent",
        "may narrow a higher layer's grant",
        "explicit local-only",
        "The `local` stack remains branch-only",
        "A resume is not a fresh grant.",
        "Task-specific acceptance criteria are additive.",
    ):
        assert token in contract, token

    opening = _read("poteto-mode/playbooks/opening-a-pr.md")
    for token in (
        "Authorization before forge actions",
        "explicit local-only or read-only request stops the lead and every worker",
        "Honor each action type separately: push, PR create/update, and forge comments/reviews",
        "When the request is silent on publication, follow the configured stack and the calling playbook",
        "`github` (the default) pushes the branch and opens or updates the PR",
        "`local` stays branch-only",
        "The stack setting never overrides an explicit limit",
        "../references/authorization.md",
    ):
        assert token in opening, token

    worker = _read("poteto-mode/worker.md")
    for token in (
        "within the parent's grant",
        "mandatory repository,",
        "security, compatibility, and verification requirements",
        "Treat push, PR creation/update,",
        "comments, reviews, merge, and release as separate actions.",
        "read-only",
        "brief returns cited findings only.",
    ):
        assert token in worker, token


def test_figure_it_out_runs_architect_once():
    text = _read("figure-it-out/SKILL.md")
    assert (
        "run the **architect** skill once; it runs **arena** when the design is "
        "large or contested" in text
    )


def test_architect_ships_only_the_current_sketching_skill():
    references = SKILLS / "architect" / "references"
    for name in ("runner-prompt.md", "rationale-template.md", "design-red-flags.md"):
        assert not (references / name).exists(), name
    text = _read("architect/SKILL.md")
    assert "Phase B" not in text
    assert "runner-prompt" not in text
