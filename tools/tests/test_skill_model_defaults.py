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

# Phrases from the removed recovery rule: pick a same-family slug instead of
# falling back to the effective delegation model by omitting `model`.
LEGACY_FALLBACK_PHRASES = (
    "closest valid slug of the same family",
    "or to the default if the rule or the line is missing",
)


def _has_legacy_fallback(line: str) -> bool:
    return any(p in line for p in LEGACY_FALLBACK_PHRASES)


def _legacy_fallback_lines(text: str) -> list[tuple[int, str]]:
    """Return numbered lines carrying the removed recovery rule.

    Shared by the corpus scan and its negative control so the control tests
    the same predicate the scan uses, not a copy that can drift.
    """
    return [
        (lineno, line)
        for lineno, line in enumerate(text.splitlines(), 1)
        if _has_legacy_fallback(line)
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
        for lineno, line in _legacy_fallback_lines(md.read_text(encoding="utf-8")):
            offenders.append(f"{md.relative_to(SKILLS)}:{lineno}: {line.strip()}")
    assert not offenders, "legacy fallback prose in skill markdown:\n" + "\n".join(offenders)


def test_legacy_fallback_guard_flags_prefixed_text():
    """Negative control: the guard must flag the pre-fix recovery rule, so a
    guard that matches nothing cannot look healthy on the current corpus."""
    pre_fix = (
        "Use the closest valid slug of the same family when the configured model is rejected,\n"
        "or to the default if the rule or the line is missing.\n"
        "Otherwise omit `model` and use the effective delegation model.\n"
    )
    offenders = _legacy_fallback_lines(pre_fix)
    assert len(offenders) == 2, offenders
    assert "effective delegation model" not in " ".join(line for _, line in offenders)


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


CONFIRMED_FREE_CONTRACT = (
    "zero input and zero output cost",
    "provider pricing metadata",
    "model.options",
    "GET /api/model/options",
    "pricing[slug].input",
    "cost.input",
    "cost.output",
    "missing entry is unpriced",
    "not proof of free access",
    "paid or unpriced stealth slugs",
)

STEALTH_FREE_SCOPES = {
    "skills/setup-pstack/SKILL.md": {
        "preset": ("**(b) Ask for a preset.**", "**(c) Ask for a budget.**"),
        "budget": ("**(d) Apply it.**", "**(e) Show the roles and confirm.**"),
        "validate": ("### 4. Validate", "### 5. Write the config"),
    },
    "docs/MODELS.md": {
        "preset": ("- **`stealth/free`**", "\n- **`custom`**"),
        "budget": ("Budgets are `large`", "\n## Example"),
    },
}


def _between(text: str, markers: tuple[str, str]) -> str:
    start, end = markers
    begin = text.index(start)
    finish = text.index(end, begin + len(start))
    return text[begin:finish]


def _normalized(text: str) -> str:
    return " ".join(text.split())


def _missing_confirmed_free_contract(text: str) -> list[str]:
    text = _normalized(text)
    missing = [phrase for phrase in CONFIRMED_FREE_CONTRACT if phrase not in text]
    if not re.search(r"confirmed[- ]free", text, re.IGNORECASE):
        missing.append("confirmed-free")
    return missing


def _missing_stealth_free_budget_contract(text: str) -> list[str]:
    text = _normalized(text)
    missing = []
    for phrase in (
        "For `stealth/free`",
        "confirmed-free",
        "same-family fallback",
        "needing a choice",
        "paid, unpriced, or unconfirmed",
    ):
        if phrase not in text:
            missing.append(phrase)
    return missing


def test_stealth_free_preset_documents_require_confirmed_zero_pricing():
    for rel, scopes in STEALTH_FREE_SCOPES.items():
        text = (SKILLS.parent / rel).read_text(encoding="utf-8")
        preset = _between(text, scopes["preset"])
        missing = _missing_confirmed_free_contract(preset)
        assert not missing, f"{rel} preset: {missing}"
        missing = _missing_stealth_free_budget_contract(
            _between(text, scopes["budget"])
        )
        assert not missing, f"{rel} budget: {missing}"


def test_stealth_free_validation_scopes_rewrites_to_confirmed_free():
    rel = "skills/setup-pstack/SKILL.md"
    text = (SKILLS.parent / rel).read_text(encoding="utf-8")
    validate = _normalized(_between(text, STEALTH_FREE_SCOPES[rel]["validate"]))
    for phrase in (
        "For the `stealth/free` preset",
        "preset mapping or budget rewriting",
        "confirmed-free set",
        "explicitly chooses in (e)",
        "only exception",
    ):
        assert phrase in validate, phrase


def test_stealth_free_contract_guard_rejects_unqualified_stealth_wording():
    pre_fix = (
        "`stealth/free` considers only detected slugs matching `stealth/*` "
        "or containing `:free` or `-free`; a role with no free candidate "
        "becomes `inherit-parent`."
    )
    assert _missing_confirmed_free_contract(pre_fix)


def test_stealth_free_contract_guard_ignores_unrelated_sections():
    """Negative control: valid wording elsewhere in the file cannot satisfy a
    missing preset contract, and invalid unrelated prose cannot fail it."""
    preset_markers = STEALTH_FREE_SCOPES["skills/setup-pstack/SKILL.md"]["preset"]
    valid_preset = "confirmed-free " + " ".join(CONFIRMED_FREE_CONTRACT)
    unqualified_preset = (
        "`stealth/free` considers only detected slugs matching `stealth/*` "
        "or containing `:free` or `-free`."
    )
    with_contract_elsewhere = (
        "### Unrelated guidance\n\n"
        f"{valid_preset}\n\n"
        "**(b) Ask for a preset.**\n"
        f"{unqualified_preset}\n\n"
        "**(c) Ask for a budget.**\n"
    )
    preset = _between(with_contract_elsewhere, preset_markers)
    assert _missing_confirmed_free_contract(preset)

    with_invalid_elsewhere = (
        "**(b) Ask for a preset.**\n"
        f"{valid_preset}\n\n"
        "**(c) Ask for a budget.**\n\n"
        "### Unrelated guidance\n\n"
        "Every `stealth/*` slug is free.\n"
    )
    preset = _between(with_invalid_elsewhere, preset_markers)
    assert not _missing_confirmed_free_contract(preset)
