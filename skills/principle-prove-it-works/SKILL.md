---
name: principle-prove-it-works
description: "Apply after completing a task, before declaring done. Verify against the real artifact (run the feature, read the actual value, inspect the diff), not a proxy, self-report, or 'it compiles.'"
disable-model-invocation: true
---

# Prove It Works

Verify every output by checking the real thing directly: run the feature, read the actual value, inspect the diff. Proxies (file mtimes, self-reports, cached output, "it compiles") do not count. When a check fails, suspect the observation method before the system.

Script the check when you can. A deterministic script that reruns the comparison beats a one-time look. Keep its output where the human can see it, and commit it only when the trail must be auditable later.

Run the final check bare and last. No pipe, redirect, fallback, quotes around the whole command, or trailing command after it. `pytest -q 2>&1 | tail -20` reports `tail`'s exit, not the test's. `set -o pipefail` does not rescue a pipeline. Quotes around a single argument are fine. They change how that argument parses, not whose exit code you read. Read the exit code from the tool result and cite it in the claim. Output too long to read whole is fine. The shown tail still carries the summary, and the exit code still belongs to the check.
