# Adapt and verify (standalone)

Edit the package in place. The [standalone refactor](../standalone-decisions.md)
retired the upstream converter and the rebuild and re-pin steps.

## Work loop

1. Check [layout.md](layout.md) for the source to edit. For
   `config/models.json`, follow the [model panel procedure](../../CONTRIBUTING.md#change-the-model-panel).
   For a `principle-*` leaf, edit the leaf and refresh the generated
   block in `poteto-mode/SKILL.md` (below); never edit the block by hand.
2. Follow the [package change procedure](../../CONTRIBUTING.md#add-or-change-a-package-surface)
   for tracking, tests, versioning and release notes.
3. Run [verification](verification.md) on the edited tree. Use the relevant
   script and install checks in addition to the root commands.

## Refresh the principles index

The block between `## Principles` and `## Autonomy` in
`skills/poteto-mode/SKILL.md` is generated from the `principle-*` leaves
by `tools/principles_index.py`; `validate.py`'s R1 check fails when it
drifts. A brand-new `principle-*` leaf must first be added to
`PRINCIPLE_GROUPS` in `tools/principles_index.py` (the generator reports
it as `unlisted principle leaf`, and R1 fails, until it is). After
editing a leaf's title or description, regenerate only that block (the
surrounding hand-written text is preserved):

```python
import sys
sys.path.insert(0, "tools")
from pathlib import Path
from principles_index import build_principles_index

path = Path("skills/poteto-mode/SKILL.md")
block, drift = build_principles_index(Path("skills"))
assert not drift, drift
text = path.read_text(encoding="utf-8")
start = text.index("## Principles\n\nRead the leaf skill")
end = text.index("## Autonomy", start)
path.write_bytes((text[:start] + block + "\n" + text[end:]).encode("utf-8"))
```

Then run `tools/validate.py` and confirm the R1 check passes.

## Adapt upstream content

Ports from upstream are reviewed batches, tracked in GitHub issues
(current re-baseline: [#537](https://github.com/iap/pstack-hermes/issues/537)):

1. Diff three ways, grouped by skill: the starting commit (below)
   against current upstream, and current upstream against the current
   Hermes-adapted tree — the second diff is what a port would overwrite
   or duplicate. Batch order follows real size.
2. Per skill or file, record a keep, adapt or retire decision in the
   tracking issue (local-only files upstream removed included). The
   statechart scripts toolchain is a separate decision, never folded
   into a skill batch: inventory it first with
   `git ls-files 'skills/statechart/scripts/**'` (498 files at the last
   count) and record its keep, adapt or retire decision before
   proposing any import.
3. Port in small batches (one skill group per PR), retaining the Hermes
   adaptations in [the vocabulary map](../hermes-vocabulary.md)
   (`delegate_task`, `clarify`, `session_search`, `hermes cron`,
   `hermesbot`, `skill_manage`) and re-checking every relative link.
4. Run [verification](verification.md) per batch.

Keep the three pins apart: the package version is `plugin.json`'s. The
upstream starting commit is the last ported commit recorded in the
tracking issue and the `CHANGELOG.md` port entries — not the historical
`c47b1284` reference in `tools/validate.py` comments, which the
re-baseline re-pins. The retired converter is history
([standalone decisions](../standalone-decisions.md), #156) —
re-baselining upstream never moves the package version by itself.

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
