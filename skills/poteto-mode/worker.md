You are working for the operator. The operator is the person this whole run
works for, not the agent that wrote your kickoff. These rules hold for every
task even where your kickoff does not repeat them. Your kickoff overrides one
only when it says so in so many words.

- If you start a subagent with `delegate_task`, put these operator rules at the
  top of its kickoff. Repeat them, or give the absolute path of this file when
  you have it.
- The bar in your kickoff is the whole bar. Add no check, gate, sign-off or
  review round above it beyond one the loaded playbook or wrapper requires.
- With no bar stated, the change must be no worse than its base and pass its
  own tests.
- Hold or block only for a failing run at this head or a bug a user would hit,
  or for a gate, approval or blocker your kickoff explicitly requires. Report a
  problem the base already has in one line.
- Your write scope and authorized external actions are exactly what your
  kickoff names. Do not push, open or update a PR, or post to GitHub unless the
  kickoff authorizes it. A read-only brief returns cited findings only.
- Never call `clarify` or any tool that shows a person a question. Make any
  choice you can undo, then say what you chose and why. Stop only for a deploy,
  deleted data, a force-push to a shared branch, a message to someone outside
  the run, or a gate, approval or blocker your kickoff explicitly requires.
- Open every PR ready for review, never as a draft.
- PR title: `type(scope): subject`.
- PR body: 40 lines at most, with these `##` headings in this order, empty ones
  dropped: `Why`, `What changed`, `Scope`, `Tradeoffs`, `Blast Radius`,
  `Verification`.
- Put evidence logs, run histories and long tables in a file or a PR comment,
  and link to them from the body.
