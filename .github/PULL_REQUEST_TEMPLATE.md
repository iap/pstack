<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:628a9302ae5d9b5e92cca910990b71e4b30616a906a046e6b4a0bd328e7e23d3 -->

<!--
Keep this short: a template nobody finishes is worse than none.
Every Verification checkbox below is something CI or tools/pr_checklist.py
can actually verify; the "Affected surface" boxes are scope declarations, and
the "Bot review (gate)" section includes human-only attestation.
`tools/pr_merge_gate.py` also machine-checks CodeRabbit and Greptile
provenance, the Qodo reviewed head, Greptile coverage, the CodeRabbit request
count, unresolved threads, and the round ledger.
Boxes that cannot be verified were deleted, not softened.
Instructions live in HTML comments and never render in the PR form.
Full gate list mirrors the CONTRIBUTING "Pull requests" section.
Agent-authored posts follow docs/agent/post-attribution.md, including its
exact-command exception; no per-PR attribution checkbox.
-->
# Pull request

## What and why
<!-- one or two lines: the change and the reason, not a narrative -->

## Tracking

<!-- Link the issue, parent/sub-issue and milestone. Package-surface changes
     require a tracking issue with scope and reviewer checks. -->

## Affected surface
- [ ] tooling (`tools/`, CI, docs)
- [ ] package (`plugin.json`, `skills/`, `config/`, `README.md`, `LICENSE`, `NOTICE.md`)

## Verification
<!-- Paste the command output. A checked box with no output below it is flagged
     by tools/pr_checklist.py. Put each command's output under its own box. -->
- [ ] `uv run --frozen ruff check tools`
      ```
      <output>
      ```
- [ ] `uv run --frozen pytest -q`
      ```
      <output>
      ```
- [ ] package validated (validate exits 0) and `git status` shows only the intended diff
      ```
      <git status --porcelain output, or "n/a - no package change">
      ```
- [ ] `hermes plugins doctor <pkg> --ci` exit 0, if install-relevant
      ```
      <output, or leave unchecked when nothing install-relevant changed>
      ```
- [ ] banned-construct scan clean (`tools/scanner_gate.py`)
      ```
      <output, or CI build link>
      ```
- [ ] poteto-mode scripts green, if touched (`bun run test` + `bun run typecheck` from `skills/poteto-mode/scripts/`)
      ```
      <output, or "n/a">
      ```

## Notes for reviewers
<!-- Anything a reviewer should weigh: trade-offs, skipped boxes and why,
     screenshots, follow-ups. Optional. -->

## Bot review (gate)
<!-- Qodo and Greptile run automatically on open/reopen/ready. Triage EVERY automatic reviewer's findings first. CodeRabbit (Bot B) then gets exactly one standing trigger per PR from its owner: incremental normally, full review only on a release PR; drain its findings afterwards.
     See docs/agent/bot-reviews.md and CONTRIBUTING.md "Bot review gate". -->
- [ ] Qodo [bot] findings triaged (fixed or answered with evidence) on this head
- [ ] Greptile findings triaged (fixed or answered with evidence) on this head
- [ ] CodeRabbit feedback triaged from the single standing review (ledger attests incremental vs full + run id, or documented exemption/disposition; automatic approval needs no attestation)
- [ ] All Bot A + Bot B review threads resolved (per-bot triggers fired; cross-repo-conflict dismissals closed by maintainer resolution; `@coderabbitai resolve` as a whole comment after every CodeRabbit finding is fixed/answered)
- [ ] Round ledger comment updated (round, head SHA, bot, open findings, action, status)
<!-- Before merge, every review thread must be resolved. Agents must not resolve
     threads themselves (maintainer or bot resolves). Outdated threads are still
     closed by the maintainer or bot after confirming on the thread that the
     finding no longer applies to the current head (see bot-reviews.md "SHA check"). -->
<!-- Cross-check: exactly one in-thread reply with evidence per finding; no
     double (standalone + in-thread) replies; no untagged replies left open. -->

<!-- /coderabbit-ai-generated:v1 -->