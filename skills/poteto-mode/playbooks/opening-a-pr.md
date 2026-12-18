### Opening a PR

Invoked at the end of every other playbook.

**Worktree.** Discover the trunk remote's current default and fetch it with `git fetch <trunk-remote> +refs/heads/<branch>:refs/remotes/<trunk-remote>/<branch>`. Stop with an incomplete verdict if discovery or fetch fails. Base the worktree on that fetched `refs/remotes/<trunk-remote>/<branch>` ref, not a cached remote HEAD alias. Subagents inherit it. Multiple `delegate_task` calls on the same branch each get their own worktree. To reuse a worktree, preserve unrelated work first and require authorization before discarding edits. Resolve the feature branch's configured upstream remote and source ref from `branch.<branch>.remote` and `branch.<branch>.merge`; do not split an upstream name at a slash. Require a non-local remote and a `refs/heads/` source. Fetch that source with `git fetch <upstream-remote> +refs/heads/<upstream-branch>:refs/remotes/<upstream-remote>/<upstream-branch>` and only on success reset to `refs/remotes/<upstream-remote>/<upstream-branch>`. If upstream configuration is missing, local (`.`), ambiguous, or the fetch fails, stop with an incomplete verdict without resetting. Dirty branch with unrelated work: patch out, fresh worktree, apply. Snarled worktree: preserve work, then restart from the freshly fetched trunk.

**Commits.** Commit liberally. Rebase into small, ordered commits before opening PRs. Each commit is a future PR: landable, ordered to tell the story. Amend when the fix belongs in a just-made commit. New commit when separable.

**PRs.** Run an external slop-strip pass over the diff before commit (`/deslop` when installed); record it as incomplete when absent. Run `/no-comments` before review. Write every PR title, PR description, and commit body with `/technical-writing`, then apply `/unslop`. Apply every technical-writing layer except Diátaxis. Use one word for each action, keep articles, and avoid `-ing` when a plain verb works.

**Titles.** Use Conventional Commits in the form `type(scope): subject`. Use `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, or `perf` as the type. Use the changed area, such as `pstack` or `poteto-mode`, as the scope. Keep the subject short and imperative. Name a real symbol when one carries the change. For example, `fix(pstack): retarget opening-a-pr babysit trigger`. Do not add a trailing period.

**Descriptions.** The PR body is a briefing, not the lab notebook. A reviewer who has the diff should learn why the change exists, what is out of scope, and how you proved the change works. The squash commit is built from the PR's commit messages, not the PR body, so each commit message must stand alone. If the body would make the squash commit longer than about 40 lines, cut the body.

Use these sections in order. Drop a section when it has nothing to say.

- `## Why`. State the intent and approach in one or two short paragraphs. Do not list SHAs or rebase genealogy. Do not add a "based on main" preamble.
- `## Scope`. Use bullets to list real symbols and paths. Name both sides of a rename or retarget. State what is in and out only when the boundary matters. Do not write a file-by-file essay.
- `## Tradeoffs`. Name only rejected alternatives that a reviewer would otherwise ask about. Skip this section when there was no real choice.
- `## Blast Radius`. In one to three sentences, name who or what the change touches and why the change is safe or risky. State the continuing cost if trunk stays red without the fix.
- `## Verification`. Name each real run path and its outcome. For a performance change, report one primary number with its unit in `before → after` form. Link the arena or swarm directory for the remaining evidence. Do not include sample-size methodology, swarm recitals, or metric tables.

After these sections, attach videos or screenshots when they prove a claim. Do not paste full SHAs, swarm or arena lane recitals, lever-correction essays, file-by-file checklists, or "CLEAN" verdicts. Put these details in a linked artifact. Do not use `## Summary` or `## Test plan` boilerplate. A commit body does not restate its subject.

**Forge.** Resolve the stack from the panel `stack` field when present (`github`/`graphite`/`local`); absent means `github`, and a saved `graphite` value resolves as `github`; restacks are incomplete on `github`/`local`. `github` uses only `gh` and never invokes `gt`. PR operations use `gh` on forge-backed stacks. Under `local`, stay branch-only: no push or forge command; when a request has no local equivalent, stop and explain which action is unavailable. Origin opt-in uses `origin pr ...` for PR operations. Record the fallback.

**Size and stacks.** Prefer five narrow PRs to one large PR. A stack is a base-branch chain. The root PR targets trunk. Each child branch rebases onto its parent's exact tip and its PR targets the parent branch. Create a child with `gh pr create --base <parent-branch>`, or `origin pr create --status open --base <parent-branch>` only when the operator opted into Origin. Retarget an existing child with `gh pr edit <pr> --base <parent-branch>`, or `origin pr edit <pr> --base <parent-branch>` only on that opt-in. Branch from trunk only for independent work. Rebase on trunk before substantial stack work.

**Readiness.** Open every PR ready, never as a draft. With Origin, pass `--status open`. With `gh`, omit `--draft`. If a PR still opens as a draft, run `gh pr ready <number>`, or `origin pr ready <number>` only on the operator's Origin opt-in. Run `gh pr view <number>`, or `origin pr view <number>` on that opt-in, before you refer to PR status.

**Babysit.** Opening a PR does not start a babysit. Post the URL and keep building. Finish the phase or stack first. Run a separate babysit pass only when the user asks for one after the whole stack exists. A babysit for each new PR stalls the build and spends checks on commits that later waves restart. Push back when feedback drifts from intent.

A subagent that opens a PR runs `interrogate`, the external slop-strip pass (`/deslop` when installed), and `/no-comments`, and posts the URL. Then it returns to the parent without babysitting, unless it is an Autopilot-full or Autopilot-stack owner. That owner's brief assigns the babysit loop and is the ask `playbooks/babysit.md` waits for. The owner starts the loop after its code-ready report and reports merge-ready or STACK-READY as its playbook says. The rules here and in `playbooks/babysit.md` that hold babysitting until a whole stack is built do not apply to that owner.
