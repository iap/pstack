### Authoring or modifying a skill

**You own the skill's voice.**

1. Use the `skill_manage` tool (action: `create`, hermes' authoring operation for SKILL.md files).
2. Validate the skill: frontmatter has `name` and `description`, referenced files exist, cross-skill links resolve.
3. Test cases if structural. Skip if subjective.
4. Run **Opening a PR**.

**Description pass** (a skill that exists but does not trigger when it should):
rewrite the frontmatter `description` so it states what the skill does AND the
situations that trigger it, in third person, front-loading the literal keywords,
filenames, and command names a user would say; gate adjacent topics with "Use
ONLY when" if it fires too broadly. Re-test by asking the triggering phrases
again, and keep the old description until the new one triggers better.

When in doubt, delete. Keep only prose that changes a decision. Tell it to do the thing and skip the reason. Explain only when the rule is confusing without one. Match tone to scope. Point at structural sources (types, READMEs, config) per the **encode-lessons-in-structure** principle skill. Delegate to other skills by path. Don't restate. A workflow you keep hitting but isn't captured → propose a new skill.

**Reply:** summary of the skill, key design decisions, validation notes.
