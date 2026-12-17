# Ownership and post attribution

`CODEOWNERS` declares who owns the tree; the footer declares which agent posted
on the owner's behalf. One owner, many agent sessions.

## CODEOWNERS

`.github/CODEOWNERS` holds `* @iap` - a single maintainer owns every path. Last
matching pattern wins, so add a narrower line only when a second owner appears.

What it can and cannot express:

- CAN: map path patterns to GitHub users, teams with write access, or
  account-linked emails. Owners are auto-requested for review on PRs that touch
  their paths (not drafts).
- Ownership entries identify eligible GitHub accounts or teams, not agent
  applications, models, or operating systems. An automation account can own
  paths if it meets GitHub's requirements. An agent acting through @iap does
  not become a separate codeowner.

Code-owner review stays OFF (`require_code_owner_review=false` in the `Master`
ruleset): with a sole owner it would require the owner to approve their own PRs,
which GitHub does not count.

## Post attribution footer

Append one footer to each agent-authored issue body, pull request body, comment,
or review posted on the represented owner's behalf, except for exact-command
comments described below:

```html
<sub>Posted by: {agent} ({os}) on behalf of {codeowner}</sub>
```

The `({os})` segment is the structured **os label** of the posting agent -
the one machine-recognizable identity token in this system (agent app +
execution OS + represented codeowner). Claim comments carry it like every
other agent post. Do not invent parallel labels (GitHub `os:*` labels,
commit trailers): branch ownership, not OS, is the coordination key, and
the footer already says which OS the owning agent runs on.

- `{agent}` is the application performing the work, such as `Hermes`, not its
  underlying model, provider, or version. Switching models does not change it.
- `{os}` is the execution environment's OS, such as `macOS`, `Windows`, or
  `Linux`, without a version, build number, hostname, or architecture. Use the
  environment where the agent runs, not the user's desktop OS. For example,
  an agent running inside WSL uses `Linux`.
- `{codeowner}` is the GitHub handle of the owner the agent is authorized to
  represent, including `@`. This repository assigns every path to `@iap` in
  [CODEOWNERS](../../.github/CODEOWNERS). Ownership alone does not authorize a
  post; follow the user's task authorization and branch-ownership rules.

Replace all placeholders with verified values before posting. If the agent,
execution OS, or represented owner is unknown, resolve it before posting rather
than guessing. The footer identifies the posting agent; it is not a claim of
human authorship, approval, or review.

Examples:

```html
<sub>Posted by: Hermes (macOS) on behalf of @iap</sub>
<sub>Posted by: Hermes (Windows) on behalf of @iap</sub>
<sub>Posted by: Hermes (Linux) on behalf of @iap</sub>
```

Rules:

- Put the footer after a blank line at the end of the body, outside code fences
  and blockquotes. Do not wrap it in backticks. When editing your own post,
  update the existing footer rather than appending a duplicate.
- Use the real OS name; never a version string (`macOS 12.7.6`) and never the
  literal words "OS without version".
- Leave exact-command comments unchanged when the bot requires the entire
  comment to be a command, such as `@coderabbitai resolve`. Attribute the
  accompanying evidence reply instead. Follow
  [bot review command rules](bot-reviews.md#thread-resolution-mechanics).
- Do not add this footer to commit messages or another person's or bot's posts.
  When updating shared PR records, preserve others' content and bot-owned blocks.
- It is post metadata only: it never edits `LICENSE`, `NOTICE.md`, or the
  scanner exclusions (see [dev-ops.md](dev-ops.md)).
