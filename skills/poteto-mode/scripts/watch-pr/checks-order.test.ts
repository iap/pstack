import { describe, expect, test } from "bun:test";
import { isLaterRun, latestRun } from "./checks-order.ts";

describe("run ordering", () => {
  test("is a total order across mixed databaseId presence", () => {
    // Regression: comparing ids when both exist but falling back to
    // startedAt otherwise was not transitive - A(id 1, 03:00), B(id 2,
    // 01:00), C(no id, 02:00) gave B>A, C>B, A>C, so the surviving verdict
    // depended on input order.
    const a = { databaseId: 1, startedAt: "03:00" };
    const b = { databaseId: 2, startedAt: "01:00" };
    const c = { startedAt: "02:00" };
    const beats = (
      x: { databaseId?: number; startedAt?: string },
      y: { databaseId?: number; startedAt?: string }
    ) => isLaterRun(x, y, 0, 0);
    expect(beats(b, a)).toBe(true);
    expect(beats(b, c)).toBe(true);
    expect(beats(a, c)).toBe(true);
    expect(beats(c, a)).toBe(false);
    expect(beats(a, b)).toBe(false);
    expect(beats(c, b)).toBe(false);
  });

  test("every permutation picks the same latest run", () => {
    const runs = [
      { databaseId: 1, startedAt: "03:00" },
      { databaseId: 2, startedAt: "01:00" },
      { startedAt: "02:00" },
    ];
    const permutations = [
      [0, 1, 2],
      [0, 2, 1],
      [1, 0, 2],
      [1, 2, 0],
      [2, 0, 1],
      [2, 1, 0],
    ].map((order) => order.map((index) => runs[index] ?? {}));
    for (const permutation of permutations) {
      expect(latestRun(permutation)?.check).toEqual(runs[1] ?? {});
    }
  });

  test("falls back to startedAt only on equal ids, then rollup order", () => {
    expect(
      isLaterRun({ startedAt: "02:00" }, { startedAt: "01:00" }, 0, 0)
    ).toBe(true);
    expect(isLaterRun({}, {}, 2, 1)).toBe(true);
    expect(isLaterRun({}, {}, 1, 2)).toBe(false);
  });
});
