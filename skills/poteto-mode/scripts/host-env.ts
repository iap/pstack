export type HostEnvironment = Record<string, string | undefined>;

// Mirrors tools/bans.py `_GIT_ENV_OVERRIDES` plus GH_REPO: repo-local
// overrides inherited from hooks/CI must not redirect git/gh away from the
// repository selected by -C/--repo.
export const HOST_ENV_SCRUB_KEYS = [
  "GIT_DIR",
  "GIT_WORK_TREE",
  "GIT_INDEX_FILE",
  "GIT_OBJECT_DIRECTORY",
  "GIT_ALTERNATE_OBJECT_DIRECTORIES",
  "GIT_COMMON_DIR",
  "GIT_NAMESPACE",
  "GH_REPO",
] as const;

// Command-scoped Git config (git -c / GIT_CONFIG_COUNT + KEY/VALUE pairs)
// can rewrite URLs (url.*.insteadOf) and redirect repository discovery, so
// it is scrubbed with the same rule as the env overrides above. On-disk
// configuration is untouched.
const COMMAND_SCOPED_CONFIG = /^GIT_CONFIG_(?:COUNT|PARAMETERS|KEY_\d+|VALUE_\d+)$/;

export function hostEnv(
  overrides: HostEnvironment = {}
): HostEnvironment {
  const env: HostEnvironment = { ...process.env };
  for (const key of Object.keys(env)) {
    if (
      COMMAND_SCOPED_CONFIG.test(key) ||
      (HOST_ENV_SCRUB_KEYS as readonly string[]).includes(key)
    ) {
      delete env[key];
    }
  }
  return { ...env, ...overrides };
}
