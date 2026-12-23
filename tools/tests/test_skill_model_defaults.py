"""Skills must not embed a concrete model as their no-panel fallback.

Regression for #239: the shipped panel is a documentation artifact that no
skill reads at runtime. With no per-profile pstack-models.json or role line,
a concrete embedded slug is the only model the skill will instruct the agent
to use. Those slugs are Cursor-family names Hermes rejects, so the fallback
must be to omit `model` and let the subagent use the effective delegation
model (`delegation.model` from `config.yaml` when set, otherwise the parent
chat model).
"""

import re
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2] / "skills"

# A concrete model assigned as a default/fallback by a skill instruction.
# The setup-pstack effort-ladder example ("turns `...` into `...`") is not a
# default and deliberately does not match.
CONCRETE_DEFAULT_RE = re.compile(
    r"(?:default(?:s| to)?|fallback|use|choose from|one each on|"
    r"go to your strongest judgment model|read the `judgment and prose`)\s*"
    r"(?:one each on\s*)?"
    r"`(?:grok|claude|gpt|meituan|qwen|meta|z-ai)[^`]*`",
    re.IGNORECASE,
)

# Skills that spawn subagents and name a panel role line explicitly. The
# fallback changes to parent model; explicit per-profile overrides do not.
ROLE_LINE_SKILLS = {
    "how/SKILL.md": ["how explorer"],
    "swarm/SKILL.md": ["swarm workers"],
    "arena/SKILL.md": ["arena runners", "arena cross-judge pool"],
    "interrogate/SKILL.md": ["interrogate reviewers"],
    "poteto-mode/SKILL.md": ["feature, refactoring", "judgment and prose", "hardest tasks"],
}

# Playbooks defer to poteto-mode's role mapping; they name the configured
# model, not the literal role label.
PLAYBOOKS = [
    "poteto-mode/playbooks/feature.md",
    "poteto-mode/playbooks/bug-fix.md",
    "poteto-mode/playbooks/perf-issue.md",
    "poteto-mode/playbooks/refactoring.md",
    "poteto-mode/playbooks/hillclimb.md",
    "poteto-mode/playbooks/multi-phase-plan.md",
]


def test_no_concrete_model_defaults_in_skills():
    offenders = []
    for md in sorted(SKILLS.rglob("*.md")):
        for lineno, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
            if CONCRETE_DEFAULT_RE.search(line):
                offenders.append(f"{md.relative_to(SKILLS)}:{lineno}: {line.strip()}")
    assert not offenders, "concrete model defaults in skill markdown:\n" + "\n".join(offenders)


def test_consensus_claims_are_qualified_for_shared_models():
    """Multi-model agreement claims must not stand unqualified now that the
    no-panel fallback can give every delegate the same effective model.
    """
    offenders = []
    for md in sorted(SKILLS.rglob("*.md")):
        for lineno, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
            if "Agreement is high-signal." in line and "only when" not in line:
                offenders.append(f"{md.relative_to(SKILLS)}:{lineno}: {line.strip()}")
    assert not offenders, "unqualified consensus claim:\n" + "\n".join(offenders)


def test_no_legacy_default_fallback_prose():
    """The removed 'use the default / closest same-family slug' recovery rule
    must not survive in any spawning skill; a rejected configured model now
    falls back to the effective delegation model by omitting `model`.
    """
    offenders = []
    for md in sorted(SKILLS.rglob("*.md")):
        for lineno, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
            if ("closest valid slug of the same family" in line
                    or "or to the default if the rule or the line is missing" in line):
                offenders.append(f"{md.relative_to(SKILLS)}:{lineno}: {line.strip()}")
    assert not offenders, "legacy fallback prose in skill markdown:\n" + "\n".join(offenders)


def test_delegation_decision_has_one_shipped_source():
    canonical = (SKILLS / "hermes-agent" / "SKILL.md").read_text(encoding="utf-8")
    for token in (
        "## Delegation decision (single source)",
        "parent chat model",
        "delegation.model",
        "model_map",
        "profile_routes",
        "max_spawn_depth",
        "max_concurrent_children",
        "route.refused: true",
        "different model families",
    ):
        assert token in canonical, token
    scenarios = (
        "Stock Hermes",
        "Missing panel or `inherit-parent`",
        "`model_map`",
        "`profile_routes`",
        "Stale session",
        "Shallow depth",
        "Identical effective models",
        "Directly invoked skill",
        "Nested workflow",
    )
    for scenario in scenarios:
        assert f"| {scenario} |" in canonical, scenario
    callers = [*ROLE_LINE_SKILLS, "no-comments/SKILL.md"]
    for rel in callers:
        text = (SKILLS / rel).read_text(encoding="utf-8")
        for token in (
            "Delegation decision",
            "pstack:hermes-agent",
            "agent-plugin-pstack-<digest>:hermes-agent",
            "skills/hermes-agent/SKILL.md",
        ):
            assert token in text, (rel, token)
    for rel in PLAYBOOKS:
        text = (SKILLS / rel).read_text(encoding="utf-8")
        assert "Delegation decision" in text, rel
    arena = (SKILLS / "arena" / "SKILL.md").read_text(encoding="utf-8")
    assert "different model families" in arena
    assert "those two models are distinct" not in arena


def test_delegation_fallback_is_not_duplicated_outside_hermes_agent():
    canonical = SKILLS / "hermes-agent" / "SKILL.md"
    banned = (
        "the effective delegation model (`delegation.model` when set",
        "If delegate_task rejects a configured",
        "role: `leaf`",
    )
    offenders = []
    for md in sorted(SKILLS.rglob("*.md")):
        if md == canonical:
            continue
        text = md.read_text(encoding="utf-8")
        for phrase in banned:
            if phrase in text:
                offenders.append(f"{md.relative_to(SKILLS)}: {phrase}")
    assert not offenders, offenders


def test_explicit_panel_role_overrides_remain():
    for rel, role_lines in ROLE_LINE_SKILLS.items():
        text = (SKILLS / rel).read_text(encoding="utf-8")
        for role in role_lines:
            assert f"`{role}`" in text, (rel, role)
