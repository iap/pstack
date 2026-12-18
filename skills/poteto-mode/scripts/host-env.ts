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

export function hostEnv(
  overrides: HostEnvironment = {}
): HostEnvironment {
  const env: HostEnvironment = { ...process.env };
  for (const key of HOST_ENV_SCRUB_KEYS) {
    delete env[key];
  }
  return { ...env, ...overrides };
}
