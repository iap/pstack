export interface OrderedRun {
  readonly databaseId?: number;
  readonly startedAt?: string;
}

export interface LatestRun<T extends OrderedRun> {
  readonly check: T;
  readonly index: number;
}

// One total order for every run: (databaseId, startedAt, rollup index)
// compared as a tuple, with a missing id sorting below every real id.
// Mixing an id comparison with a startedAt fallback is not transitive
// (A(id 1, 03:00), B(id 2, 01:00), C(no id, 02:00) gives B>A, C>B, A>C),
// which would make the surviving verdict depend on input order.
export function isLaterRun<T extends OrderedRun>(
  candidate: T,
  current: T,
  candidateIndex: number,
  currentIndex: number
): boolean {
  const candidateId = candidate.databaseId ?? Number.NEGATIVE_INFINITY;
  const currentId = current.databaseId ?? Number.NEGATIVE_INFINITY;
  if (candidateId !== currentId) return candidateId > currentId;
  const candidateStartedAt = candidate.startedAt ?? "";
  const currentStartedAt = current.startedAt ?? "";
  if (candidateStartedAt !== currentStartedAt)
    return candidateStartedAt > currentStartedAt;
  return candidateIndex > currentIndex;
}

export function latestRun<T extends OrderedRun>(
  runs: readonly T[]
): LatestRun<T> | null {
  let latest: LatestRun<T> | null = null;
  runs.forEach((check, index) => {
    if (latest === null) {
      latest = { check, index };
      return;
    }
    if (isLaterRun(check, latest.check, index, latest.index)) {
      latest = { check, index };
    }
  });
  return latest;
}
