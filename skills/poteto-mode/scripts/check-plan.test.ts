import { describe, expect, it } from "bun:test";
import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

// Every case spawns node, which can exceed bun's 5 s default on a loaded
// runner (observed on the Windows lane at 5128 ms).
const test = (name: string, fn: () => void) => it(name, fn, 30_000);

const here = dirname(fileURLToPath(import.meta.url));
const CHECK_PLAN = join(here, "check-plan.mjs");
const RULE =
  "Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.";

function plan(options: { frontmatter?: string; extra?: string } = {}): string {
  const lanes = Array.from(
    { length: 10 },
    (_, index) =>
      `- [ ] Lane ${index + 1}. Save \`lane-${index + 1}.png\`. Pass when the marker is shown.`
  ).join("\n");
  const body = [
    "# Marker plan",
    "",
    "A plan used to check the plan checker.",
    "",
    "## How to read this",
    "",
    "One box is one unit of work.",
    "Each names the evidence.",
    "Check a box only when its evidence exists.",
    "See playbooks/ for the rules.",
    RULE,
    "",
    "## Program checklist",
    "",
    "### Arm the program",
    "- [ ] Write `goal.md` with the plan path and the status message.",
    "- [ ] Read `git show refs/remotes/<trunk-remote>/HEAD:skills/poteto-mode/playbooks/opening-a-pr.md` at program start.",
    "- [ ] Arm a 30-minute tick.",
    "",
    "### Spawn owners",
    "- [ ] One owner per PR starts a decision trail.",
    "",
    "### PR mechanics",
    "- [ ] Resolve the forge before the first PR operation.",
    "",
    "### Verdict and merge",
    "- [ ] Record each verdict at the PR head.",
    "",
    "### Boot recipe",
    "- [ ] Start the surface and wait until ready.",
    "",
    "## PR 1 Add the marker",
    "",
    ...(options.extra ? [options.extra, ""] : []),
    "**Depends on.** None",
    "",
    "**Files.**",
    "- [ ] One file changed.",
    "",
    "**Build.**",
    "- [ ] The build passed.",
    "",
    "**You see.**",
    "- [ ] The marker appears in the plan.",
    "",
    `**Verify, unit.** ${RULE}`,
    "- [ ] Unit tests passed.",
    "",
    `**Verify, live.** ${RULE} Ten lanes on \`delegation\` at the PR head.`,
    lanes,
    "",
    `**Verify, perf.** ${RULE}`,
    "- [ ] Metric. Seconds.",
    "- [ ] Probe. Twice.",
    "- [ ] Baseline. Trunk.",
    "- [ ] Rule. Under ten.",
    "",
    "**Review gate.** None. PR 1 is not review-gated.",
    "",
    "**Merge.**",
    "- [ ] Squash landed.",
    "",
    "## Close the program",
    "",
    "Record the final verdict.",
    "",
    "## Appendix A Prototype evidence",
    "",
    "No prototype evidence was needed.",
    "",
  ].join("\n");
  return `${options.frontmatter ?? ""}${body}`;
}

function check(text: string) {
  const dir = mkdtempSync(join(tmpdir(), "check-plan-"));
  try {
    const file = join(dir, "plan.md");
    writeFileSync(file, text, "utf8");
    return spawnSync("node", [CHECK_PLAN, file], { encoding: "utf8" });
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

describe("check-plan.mjs", () => {
  test("accepts a valid plan with frontmatter unchanged", () => {
    const result = check(plan({ frontmatter: "---\ntitle: Marker plan\n---\n" }));
    expect(result.status).toBe(0);
    expect(result.stderr).toBe("");
    expect(result.stdout).toContain("1 PR sections, 0 problems");
  });

  test("fails explicitly on unclosed frontmatter without linting YAML as prose", () => {
    const result = check(plan({ frontmatter: "---\ntitle: Marker plan\n" }));
    expect(result.status).toBe(1);
    expect(result.stderr).toContain("unclosed frontmatter");
    expect(result.stderr).not.toContain("mid-sentence colon");
  });

  test("ignores prose rules inside a list-nested fence", () => {
    const block = [
      "- example",
      "",
      "    ```text: an info string is not prose",
      "    Title: This has \u2013 a dash, \u201ccurly quotes\u201d, and colon: yes",
      "    ```",
    ].join("\n");
    const result = check(plan({ extra: block }));
    expect(result.status).toBe(0);
    expect(result.stderr).toBe("");
  });

  test("a deeper fence-like run does not close an outer fence", () => {
    const block = [
      "```text",
      "    ```",
      "    Title: example with colon: yes",
      "```",
    ].join("\n");
    const result = check(plan({ extra: block }));
    expect(result.status).toBe(0);
    expect(result.stderr).toBe("");
  });

  test("a tab-indented fence-like run does not close an outer fence", () => {
    const block = [
      "```text",
      "\t```",
      "    Title: example with colon: yes",
      "```",
    ].join("\n");
    const result = check(plan({ extra: block }));
    expect(result.status).toBe(0);
    expect(result.stderr).toBe("");
  });

  test("reports an unreadable plan path without a stack trace", () => {
    const result = spawnSync(
      "node",
      [CHECK_PLAN, join(tmpdir(), "check-plan-missing", "plan.md")],
      { encoding: "utf8" }
    );
    expect(result.status).toBe(2);
    expect(result.stderr).toContain("cannot read");
    expect(result.stderr).toContain("ENOENT");
    expect(result.stderr.trim().split("\n")).toHaveLength(1);
  });

  test("ignores prose rules inside indented backtick fences and on the fence lines", () => {
    const block = [
      "  ```text: an info string is not prose",
      "   Title: This has \u2013 a dash, \u201ccurly quotes\u201d, and colon: yes",
      "  ```",
    ].join("\n");
    const result = check(plan({ extra: block }));
    expect(result.status).toBe(0);
    expect(result.stderr).toBe("");
  });

  test("ignores prose rules inside indented tilde fences and on the fence lines", () => {
    const block = [
      "   ~~~text: an info string is not prose",
      "   Title: This has \u2014 a dash, \u2018curly quotes\u2019, and colon: yes",
      "   ~~~",
    ].join("\n");
    const result = check(plan({ extra: block }));
    expect(result.status).toBe(0);
    expect(result.stderr).toBe("");
  });

  test("a tilde line inside a backtick fence does not close it", () => {
    // Regression: any fence-like line toggled the fence, so ~~~ inside a
    // ``` block reopened prose linting on the block's remaining example.
    const block = [
      "```text",
      "~~~ still inside the backtick block",
      "Title: This has \u2013 a dash and colon: yes",
      "```",
    ].join("\n");
    const result = check(plan({ extra: block }));
    expect(result.status).toBe(0);
    expect(result.stderr).toBe("");
  });

  test("a shorter closing run does not close a longer fence", () => {
    const block = ["````text", "```", "Title: still code, colon: yes", "````"].join("\n");
    const result = check(plan({ extra: block }));
    expect(result.status).toBe(0);
    expect(result.stderr).toBe("");
  });
});
