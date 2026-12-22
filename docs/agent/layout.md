# Package layout

Which paths are **hand-written** (source) since the standalone refactor
(#156). The upstream converter and its generated-output rule are retired;
git history preserves the final converted state.

| Path | Kind | Notes |
|---|---|---|
| `plugin.json` | hand-written | Root agent-plugin manifest (JSON). Edit directly. |
| `skills/` | hand-written | All `SKILL.md` and references. Edit directly — except the principles block inside `skills/poteto-mode/SKILL.md`, which is generated from the `principle-*` leaves (refresh procedure in [Adaptation](convert-adapt.md)). |
| `config/models.json` | derived copy | Model panel; source of truth is `tools/assets/model-panel.json` — edit that and mirror here (Stage-D equality in `validate.py` enforces both). |
| `README.md` | hand-written | Edit directly. |
| `LICENSE` | hand-written | MIT for this distribution (© Iko); upstream pstack attribution lives in `NOTICE.md`. Edit directly. |
| `tools/`, `tools/assets/` | hand-written | Validator, bans, scanner, assets source. |
| `skills/poteto-mode/scripts/package.json`, `skills/poteto-mode/scripts/bun.lock`, `skills/poteto-mode/scripts/` | hand-written | Runtime tooling (`@iap/poteto-mode-tools`); run from `skills/poteto-mode/scripts/`. |
| `skills/statechart/scripts/package.json`, `skills/statechart/scripts/bun.lock`, `skills/statechart/scripts/` | hand-written | Runtime tooling for the `statechart` skill (498 files: backends, frontends, render pipeline, tests); run from `skills/statechart/scripts/`. Its full suite needs a POSIX host (see [Verification](verification.md#statechart)). |
| `docs/`, `AGENTS.md`, `CONTRIBUTING.md`, `SECURITY.md`, `CHANGELOG.md` | hand-written | Docs and contract. |
| `NOTICE.md` | hand-written | Attribution / third-party notices. Ships in the release ZIP; scanned as package content (`bans.PACKAGE_TOP_LEVEL`). |
| `.github/` | hand-written | CI workflows and templates. Action pins are bumped by Dependabot, not by hand. |
| `CLAUDE.md` | hand-written | Agent-instructions surface alongside `AGENTS.md`. |

Rule: edit the package surfaces directly, then validate with
`tools/validate.py`. Never reintroduce a rebuild step (`tools/convert.py`
was deleted in #156). The principles block in `poteto-mode/SKILL.md` and
the `config/models.json` mirror are the two derived exceptions; both are
enforced by `validate.py`.
