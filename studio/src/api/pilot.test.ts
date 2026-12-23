import { describe, it, expect } from "vitest";
import { ratio, unitCurve } from "./pilot";
import type { Account } from "./pilot";
describe("paper and audit summaries", () => {
  it("distinguishes missing denominators from zero successes", () => {
    expect(ratio(0, 0)).toBe("—");
    expect(ratio(0, 3)).toBe("0.0%");
  });
  it("normalizes both curves against the original funding", () => {
    const a = { config: { capital: 100 }, curve: [{ date: "2026-01-02", equity: 98, benchmark: 102 }] } as Account;
    expect(unitCurve(a, "benchmark")).toEqual([["2026-01-02", 1.02]]);
    expect(unitCurve(a, "equity")).toEqual([["2026-01-02", 0.98]]);
  });
});
