import { spawn, spawnSync } from "node:child_process";

export const DEFAULT_TOOL_TIMEOUT_MS = 120_000;
export const DEFAULT_RUN_TIMEOUT_MS = 30 * 60_000;
const KILL_TIMEOUT_MS = 5_000;
// How long a timeout handler waits for the process tree before settling
// anyway: killGroup can spend KILL_TIMEOUT_MS waiting on taskkill.
export const KILL_GRACE_MS = KILL_TIMEOUT_MS + 1_000;

// setTimeout overflows above 2^31-1 ms (it fires almost immediately instead),
// so a configured value must be a positive integer inside the timer range.
const MAX_TIMER_MS = 2 ** 31 - 1;

export function envTimeoutMs(name: string, fallbackMs: number): number {
  for (const key of [name, "STATECHART_TIMEOUT_MS"]) {
    const raw = process.env[key]?.trim();
    if (!raw) continue;
    const value = Number(raw);
    if (Number.isInteger(value) && value > 0 && value <= MAX_TIMER_MS) {
      return value;
    }
  }
  return fallbackMs;
}

export const timeoutError = (
  file: string,
  args: readonly string[],
  timeoutMs: number,
): Error =>
  Object.assign(
    new Error(
      `${file}${args.length ? ` ${args.join(" ")}` : ""} timed out after ${timeoutMs}ms`,
    ),
    { code: "ETIMEDOUT" },
  );

function descendants(pid: number): number[] {
  const result = spawnSync("ps", ["-axo", "pid=,ppid="], { encoding: "utf8" });
  if (result.status !== 0 || !result.stdout) return [];
  const children = new Map<number, number[]>();
  for (const line of result.stdout.split("\n")) {
    const match = /^\s*(\d+)\s+(\d+)\s*$/.exec(line);
    if (!match) continue;
    const child = Number(match[1]);
    const parent = Number(match[2]);
    const siblings = children.get(parent);
    if (siblings) siblings.push(child);
    else children.set(parent, [child]);
  }
  const found: number[] = [];
  const queue = [pid];
  while (queue.length) {
    for (const child of children.get(queue.shift()!) ?? []) {
      if (child === pid || found.includes(child)) continue;
      found.push(child);
      queue.push(child);
    }
  }
  return found;
}

export const killGroup = (pid: number) =>
  new Promise<void>((resolve) => {
    if (process.platform === "win32") {
      let settled = false;
      let timer: NodeJS.Timeout | undefined;
      const finish = () => {
        if (settled) return;
        settled = true;
        if (timer) clearTimeout(timer);
        resolve();
      };
      try {
        const child = spawn("taskkill", ["/pid", String(pid), "/t", "/f"], {
          stdio: "ignore",
          windowsHide: true,
        });
        timer = setTimeout(() => {
          try {
            child.kill("SIGKILL");
          } catch {}
          try {
            process.kill(pid, "SIGKILL");
          } catch {}
          finish();
        }, KILL_TIMEOUT_MS);
        child.on("error", finish);
        child.on("exit", finish);
      } catch {
        finish();
      }
      return;
    }
    try {
      process.kill(-pid, "SIGKILL");
    } catch {
      for (const child of descendants(pid)) {
        try {
          process.kill(child, "SIGKILL");
        } catch {}
      }
      try {
        process.kill(pid, "SIGKILL");
      } catch {}
    }
    resolve();
  });
