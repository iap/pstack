import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { killGroup } from "../kill.ts";
import { extractFacts } from "../lean/run.ts";

const here = path.dirname(fileURLToPath(import.meta.url));
const scripts = path.join(here, "..");

function hangingScript(file: string, pidFile: string): void {
  fs.writeFileSync(
    file,
    `#!/bin/sh
sleep 30 &
echo $$ $! > ${JSON.stringify(pidFile)}
wait
`,
    { mode: 0o755 },
  );
}

function pidAlive(pid: number): boolean {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return (error as NodeJS.ErrnoException).code === "EPERM";
  }
}

async function waitForPids(file: string): Promise<number[]> {
  for (let attempt = 0; attempt < 400; attempt++) {
    if (fs.existsSync(file)) {
      const pids = fs
        .readFileSync(file, "utf8")
        .trim()
        .split(/\s+/)
        .map(Number)
        .filter((pid) => Number.isInteger(pid) && pid > 0);
      if (pids.length === 2) return pids;
    }
    await new Promise((resolve) => setTimeout(resolve, 25));
  }
  return [];
}

async function assertDead(pids: number[]): Promise<void> {
  assert.equal(pids.length, 2, "hanging process did not record its pid and child pid");
  for (let attempt = 0; attempt < 80; attempt++) {
    if (pids.every((pid) => !pidAlive(pid))) return;
    await new Promise((resolve) => setTimeout(resolve, 25));
  }
  assert.fail(`killed process group survived: ${pids.join(", ")}`);
}

test("killGroup kills a child process tree that is not its own group", async () => {
  if (process.platform === "win32") return;
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "statechart-killgroup-"));
  try {
    const pidFile = path.join(dir, "pids");
    const script = path.join(dir, "hang.sh");
    hangingScript(script, pidFile);
    const child = spawn(script, [], { stdio: "ignore" });
    try {
      const pids = await waitForPids(pidFile);
      assert.equal(pids.length, 2, "hanging process did not start");
      await killGroup(child.pid!);
      await assertDead(pids);
    } finally {
      if (child.pid !== undefined) {
        try {
          process.kill(child.pid, "SIGKILL");
        } catch {}
      }
    }
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("TLA+ tool probe timeout kills a stalled child and reports the timeout", () => {
  if (process.platform === "win32") return;
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "statechart-timeout-"));
  try {
    const spec = path.join(dir, "Tiny.tla");
    const cfg = path.join(dir, "Tiny.cfg");
    fs.writeFileSync(spec, "---- MODULE Tiny ----\nVARIABLE x\nInit == x = 0\nNext == x' = x\n====\n");
    fs.writeFileSync(cfg, "INIT Init\nNEXT Next\n");
    const fakeJava = path.join(dir, "fake-java.sh");
    fs.writeFileSync(fakeJava, "#!/bin/sh\nsleep 30\n", { mode: 0o755 });
    const jar = path.join(dir, "tla2tools.jar");
    fs.writeFileSync(jar, "");
    const result = spawnSync(
      process.execPath,
      [
        "--disable-warning=ExperimentalWarning",
        path.join(scripts, "statechart.ts"),
        spec,
        "--out",
        path.join(dir, "out"),
      ],
      {
        encoding: "utf8",
        env: {
          ...process.env,
          TLA2TOOLS: jar,
          JAVA: fakeJava,
          STATECHART_TOOL_TIMEOUT_MS: "300",
          STATECHART_TIMEOUT_MS: "",
        },
        timeout: 15_000,
      },
    );
    assert.equal(result.error, undefined);
    assert.equal(result.status, 2, result.stderr);
    assert.match(result.stderr, /timed out after 300ms/);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("Lean version probe timeout kills a stalled child and rejects with the timeout", async () => {
  if (process.platform === "win32") return;
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "statechart-lean-timeout-"));
  const saved = {
    sysroot: process.env.LEAN_SYSROOT,
    tool: process.env.STATECHART_TOOL_TIMEOUT_MS,
    all: process.env.STATECHART_TIMEOUT_MS,
  };
  try {
    const sysroot = path.join(dir, "sysroot");
    const bin = path.join(sysroot, "bin");
    fs.mkdirSync(bin, { recursive: true });
    fs.writeFileSync(path.join(bin, "lean"), "#!/bin/sh\nsleep 30\n", { mode: 0o755 });
    fs.writeFileSync(path.join(bin, "lake"), "#!/bin/sh\necho 'Lake version 5.0.0'\n", {
      mode: 0o755,
    });
    const leanFile = path.join(dir, "T.lean");
    fs.writeFileSync(leanFile, "theorem t : True := trivial\n");
    process.env.LEAN_SYSROOT = sysroot;
    process.env.STATECHART_TOOL_TIMEOUT_MS = "300";
    delete process.env.STATECHART_TIMEOUT_MS;
    await assert.rejects(extractFacts({ file: leanFile, theorem: "t" }), /timed out after 300ms/);
  } finally {
    if (saved.sysroot === undefined) delete process.env.LEAN_SYSROOT;
    else process.env.LEAN_SYSROOT = saved.sysroot;
    if (saved.tool === undefined) delete process.env.STATECHART_TOOL_TIMEOUT_MS;
    else process.env.STATECHART_TOOL_TIMEOUT_MS = saved.tool;
    if (saved.all === undefined) delete process.env.STATECHART_TIMEOUT_MS;
    else process.env.STATECHART_TIMEOUT_MS = saved.all;
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("envTimeoutMs rejects values outside the setTimeout range", async () => {
  const { envTimeoutMs } = await import("../kill.ts");
  const saved = {
    probe: process.env.STATECHART_TOOL_TIMEOUT_MS,
    all: process.env.STATECHART_TIMEOUT_MS,
  };
  try {
    delete process.env.STATECHART_TIMEOUT_MS;
    for (const raw of ["3000000000", "0.5", "abc", "0", "-1"]) {
      process.env.STATECHART_TOOL_TIMEOUT_MS = raw;
      assert.equal(envTimeoutMs("STATECHART_TOOL_TIMEOUT_MS", 120_000), 120_000, raw);
    }
    process.env.STATECHART_TOOL_TIMEOUT_MS = "2147483647";
    assert.equal(envTimeoutMs("STATECHART_TOOL_TIMEOUT_MS", 120_000), 2_147_483_647);
    process.env.STATECHART_TOOL_TIMEOUT_MS = "2500";
    assert.equal(envTimeoutMs("STATECHART_TOOL_TIMEOUT_MS", 120_000), 2500);
  } finally {
    if (saved.probe === undefined) delete process.env.STATECHART_TOOL_TIMEOUT_MS;
    else process.env.STATECHART_TOOL_TIMEOUT_MS = saved.probe;
    if (saved.all === undefined) delete process.env.STATECHART_TIMEOUT_MS;
    else process.env.STATECHART_TIMEOUT_MS = saved.all;
  }
});
