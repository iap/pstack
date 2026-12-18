export interface OrderedRun {
  readonly databaseId?: number;
  readonly startedAt?: string;
}

export interface LatestRun<T extends OrderedRun> {
  readonly check: T;
  readonly index: number;
}

export function isLaterRun<T extends OrderedRun>(
  candidate: T,
  current: T,
  candidateIndex: number,
  currentIndex: number
): boolean {
  if (
    candidate.databaseId !== undefined &&
    current.databaseId !== undefined &&
    candidate.databaseId !== current.databaseId
  ) {
    return candidate.databaseId > current.databaseId;
  }
  const candidateStartedAt = candidate.startedAt ?? "";
  const currentStartedAt = current.startedAt ?? "";
  if (candidateStartedAt !== currentStartedAt) {
    return candidateStartedAt > currentStartedAt;
  }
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
