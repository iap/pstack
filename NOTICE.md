# NOTICE

pstack-hermes — unofficial community port of Cursor's pstack agent method
to the Hermes Agent platform.

This file records attribution for the upstream work and for the platform
this port targets. It does not replace LICENSE, which governs the
distribution of this package.

## Upstream: pstack (Cursor plugins)

- Project: pstack v0.15.5
- Upstream repository: https://github.com/cursor/plugins
- Upstream path: pstack/
- Author: Lauren Tan
- License: MIT, copyright Lauren Tan (upstream). This package's LICENSE
  at the repository root carries the port distribution copyright
  (2019-present, Iko) with the adaptation line: "Adapted for Hermes
  Agent plugin compatibility from github.com/cursor/plugins pstack."
- This port was originally built from a pinned upstream clone
  (`c47b1284`, v0.15.5). The standalone refactor (#156) retired the
  upstream converter: the shipped package (plugin.json, skills/,
  config/, README.md, LICENSE, NOTICE.md) is now hand-written
  source in this repository, edited directly. The final upstream SHA
  survives as historical context in CHANGELOG.md.

## Adaptation: deslop (Cursor team kit)

- Upstream: `deslop` skill in cursor-team-kit (`cursor/plugins`), MIT,
  Copyright 2026 Cursor. Adapted for Hermes; the shipped
  `skills/deslop/SKILL.md` carries the derivation credit footer.

## Platform: Hermes Agent

- Runtime target: Hermes Agent (NousResearch/hermes-agent),
  https://github.com/NousResearch/hermes-agent
- Hermes Agent is a separate project and is not bundled in this
  package. This port adapts upstream Cursor vocabulary and mechanics
  to Hermes primitives (delegate_task, clarify, session_search,
  hermes cron). Cursor is upstream attribution only, not the
  implementation or verification path.
- Platform bugs that reproduce with this plugin disabled belong
  upstream at NousResearch/hermes-agent. Port-specific adaptations,
  tooling, and configuration belong to this repository.

## This port: pstack-hermes

- Repository: https://github.com/iap/pstack
- Package identity: pstack (plugin.json, agent-plugins-v1 manifest)
- Hand-written tooling and docs in this repository (tools/,
  tools/assets/, docs/, AGENTS.md, CONTRIBUTING.md, SECURITY.md,
  CHANGELOG.md, NOTICE.md) are this project's own additions to
  the upstream port. The package LICENSE names the port
  distribution copyright (2019-present, Iko); upstream pstack
  material remains copyright Lauren Tan, as recorded above.
- Deliberate exclusions from the shipped package, per the install
  scanner contract: directory exclusions are enforced by
  tools/validate.py (F-publish checks); banned content is enforced by
  tools/scanner_gate.py in CI, sharing definitions with
  tools/bans.py:
  automations/benny/ and skills/make-bot-ui/ are not shipped.
  The make-bot-ui slot is filled by the Hermes-native hermesbot
  skill (skills/hermesbot/SKILL.md).
- Stack tooling referenced by the skills (GitHub `gh`)
  is external and not bundled. Graphite and GitHub are trademarks
  of their respective owners.

## No warranty

The upstream material is provided "AS IS", without
warranty of any kind, as stated in LICENSE. The upstream
authors and copyright holders are not liable for any claim,
damages, or other liability arising from use of this package.
No warranty or liability statement for the port additions is
recorded in LICENSE; the port distribution is licensed under the
same MIT terms, including its warranty disclaimer.
