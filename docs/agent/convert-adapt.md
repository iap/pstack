# Adapt and verify (standalone)

Edit the package in place. The [standalone refactor](../standalone-decisions.md)
retired the upstream converter and the rebuild and re-pin steps.

## Work loop

1. Check [layout.md](layout.md) for the source to edit. For
   `config/models.json`, follow the [model panel procedure](../../CONTRIBUTING.md#change-the-model-panel).
2. Follow the [package change procedure](../../CONTRIBUTING.md#add-or-change-a-package-surface)
   for tracking, tests, versioning and release notes.
3. Run [verification](verification.md) on the edited tree. Use the relevant
   script and install checks in addition to the root commands.

## Hermes vocabulary

Use the [Hermes vocabulary map](../hermes-vocabulary.md) in package output,
docs and tooling, including prose and paths outside the automated checks.
`tools/validate.py` enforces `HERMES_ADAPTATION_BANS` and checks for Cursor
discovery tokens. `tools/scanner_gate.py` checks security bans. Its
`--vocab-only` mode does nothing while the delegation and transcript
lists in `tools/bans.py` are empty.

## Verify

Check the edited package with [Hermes doctor](verification.md#hermes-doctor)
for install-relevant changes. Optionally load `poteto-mode` per
[USING.md](../USING.md). If doctor passes but the unmodified package
fails, investigate the Hermes harness before rewriting a skill.
Follow [the release procedure](../../CONTRIBUTING.md#release) for publication.

Validate runs static → gold manifest → gold load → doctor → repo YAML.
The static stage covers Hermes adaptation and model-panel consistency.
The doctor stage records the CLI result without failing package validation.
