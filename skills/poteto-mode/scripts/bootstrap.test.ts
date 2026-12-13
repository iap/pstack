import { afterEach, describe, expect, spyOn, test } from "bun:test";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { ensureDependenciesInstalled, INSTALL_TIMEOUT_MS } from "./bootstrap.ts";

const installKeyPath = join(
  import.meta.dir,
  "node_modules",
  ".poteto-mode-tools-install-key"
);
const originalSpawnSync = Bun.spawnSync;
let savedKey: string | null = null;

function breakInstallKey(): void {
  savedKey = existsSync(installKeyPath)
    ? readFileSync(installKeyPath, "utf8")
    : null;
  writeFileSync(installKeyPath, "stale-key\n", "utf8");
}

afterEach(() => {
  Bun.spawnSync = originalSpawnSync;
  if (savedKey !== null) writeFileSync(installKeyPath, savedKey, "utf8");
  savedKey = null;
});

describe("ensureDependenciesInstalled spawn timeout", () => {
  test("install spawn carries the timeout cap and timeout kills surface clearly", () => {
    breakInstallKey();
    const calls: unknown[] = [];
    Bun.spawnSync = ((...args: unknown[]) => {
      calls.push(args);
      return {
        exitCode: null,
        signalCode: "SIGTERM",
        success: false,
        stdout: Buffer.alloc(0),
        stderr: Buffer.alloc(0),
      };
    }) as typeof Bun.spawnSync;

    expect(() => ensureDependenciesInstalled()).toThrow(
      new RegExp(`killed by signal SIGTERM after ${INSTALL_TIMEOUT_MS}ms timeout`)
    );
    expect(calls).toHaveLength(1);
    expect(calls[0]).toEqual([
      [process.execPath, "install", "--frozen-lockfile"],
      { cwd: import.meta.dir, timeout: INSTALL_TIMEOUT_MS },
    ]);
  });

  test("successful install restarts via spawnSync and exits with its code", () => {
    breakInstallKey();
    const calls: unknown[][] = [];
    Bun.spawnSync = ((...args: unknown[]) => {
      calls.push(args);
      const isInstall = Array.isArray(args[0]) && args[0].includes("install");
      return {
        exitCode: isInstall ? 0 : 7,
        signalCode: null,
        success: true,
        stdout: Buffer.alloc(0),
        stderr: Buffer.alloc(0),
      };
    }) as typeof Bun.spawnSync;
    const exitSpy = spyOn(process, "exit").mockImplementation((() => {
      throw new Error("process.exit called");
    }) as never);

    expect(() => ensureDependenciesInstalled()).toThrow("process.exit called");
    expect(exitSpy).toHaveBeenCalledWith(7);
    expect(calls).toHaveLength(2);
    expect(calls[0][1]).toMatchObject({ timeout: INSTALL_TIMEOUT_MS });
    exitSpy.mockRestore();
  });
});
