---
name: architect
description: "Sketch types, signatures, and module structure before code, then stay in the loop while implementation fills in. Use for /architect, 'architect this', 'design this', or non-trivial work where jumping to code would lock in the wrong shape."
disable-model-invocation: true
---

# Architect

Before writing code, account for every system the change touches, then sketch two different shapes for it (types, signatures, module boundaries) and pick the one where each piece of state has one owner, each task has one way to do it, and callers need to know least. Redesign instead of patching if workarounds repeat.

When the **Feature** playbook calls you, use the revision SHA, scope, affected files, assumptions and traced `how` findings it passes. Do not repeat discovery when that evidence still matches the current revision, dependencies and assumptions; refresh it with the `how` skill only when one of them changed. Return the chosen sketch, the rejected shape and open decisions to one implementation owner named by Feature. Keep the independent review step in Feature; a design approval is not the review.

For a large or contested design, run the **arena** skill instead of sketching alone. Standalone, sketch in the caller's session and stay in the loop while implementation fills in.
