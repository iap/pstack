import { createHash } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const scriptsDirectory = import.meta.dir;
// After the poteto tooling moved under skills/poteto-mode/scripts/, the
// package.json/bun.lock/node_modules live alongside this file, not in its parent.
const packageRoot = scriptsDirectory;
const nodeModulesDirectory = join(packageRoot, "node_modules");
const commanderPackagePath = join(
  nodeModulesDirectory,
  "commander",
  "package.json"
);
const installKeyPath = join(
  nodeModulesDirectory,
  ".poteto-mode-tools-install-key"
);
// First-run `bun install` on a slow network can legitimately take minutes;
// cap it so a hung install cannot wedge every entrypoint forever.
export const INSTALL_TIMEOUT_MS = 300_000;

function currentInstallKey(): string {
  return createHash("sha256")
    .update(readFileSync(join(packageRoot, "package.json")))
    .update("\0")
    .update(readFileSync(join(packageRoot, "bun.lock")))
    .digest("hex");
}

export function ensureDependenciesInstalled(): void {
  const installKey = currentInstallKey();
  if (
    existsSync(commanderPackagePath) &&
    existsSync(installKeyPath) &&
    readFileSync(installKeyPath, "utf8").trim() === installKey
  ) {
    return;
  }

  const result = Bun.spawnSync(
    [process.execPath, "install", "--frozen-lockfile"],
    { cwd: packageRoot, timeout: INSTALL_TIMEOUT_MS, killSignal: "SIGKILL" }
  );
  // Bun spawnSync omits signalCode on success; exitCode is null only when
  // the child was killed (timeout cap or external signal — indistinguishable,
  // so report the signal without asserting the deadline elapsed).
  if (result.exitCode === null) {
    process.stdout.write(result.stdout);
    process.stderr.write(result.stderr);
    throw new Error(
      `bun install --frozen-lockfile terminated by signal ${result.signalCode ?? "unknown"} (timeout cap ${INSTALL_TIMEOUT_MS}ms)`
    );
  }
  if (result.exitCode !== 0) {
    process.stdout.write(result.stdout);
    process.stderr.write(result.stderr);
    throw new Error(
      `bun install --frozen-lockfile exited with status ${result.exitCode}`
    );
  }
  if (!existsSync(commanderPackagePath)) {
    throw new Error(
      "bun install --frozen-lockfile completed without installing commander"
    );
  }

  writeFileSync(installKeyPath, `${installKey}\n`);

  const restarted = Bun.spawnSync([process.execPath, ...process.argv.slice(1)], {
    cwd: process.cwd(),
    env: process.env,
    stdin: "inherit",
    stdout: "inherit",
    stderr: "inherit",
  });
  process.exit(restarted.exitCode ?? 1);
}
