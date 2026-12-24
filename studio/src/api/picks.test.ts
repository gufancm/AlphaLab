import { describe, it, expect } from "vitest";
import { affordable, defaultEntry, elapsed, match, priceLimit, pct, riskCount, strategyText } from "./picks";
import type { Pick, PickTask } from "./picks";

describe("stock screener", () => {
  it("distinguishes unavailable metrics from flat performance", () => {
    expect(pct(null)).toBe("—");
    expect(pct(0)).toBe("0.00%");
    expect(pct(3.49)).toBe("+3.49%");
    expect(pct(-4.6)).toBe("-4.60%");
  });
  it("matches partial codes and names", () => {
    const list = [{ symbol: "SH600519", name: "贵州茅台" }];
    expect(match(list, " sh6005 ")).toEqual(list);
    expect(match(list, "茅台")).toEqual(list);
    expect(match(list, "")).toEqual([]);
  });
  it("counts affected stocks once each", () => {
    expect(riskCount([{ risks: ["a", "b"] }, { risks: [] }] as Pick[])).toBe(1);
  });
});

describe("restored screening task", () => {
  it("uses server start and finish times across navigation", () => {
    const task = { started: "2026-12-23T10:00:00Z" } as PickTask;
    expect(elapsed(task, Date.parse("2026-12-23T10:00:07Z"))).toBe(7);
    expect(elapsed({ ...task, finished: "2026-12-23T10:00:04Z" }, Date.parse("2026-12-23T11:00:00Z"))).toBe(4);
  });
  it("reconstructs a local query without calling the model again", () => {
    expect(strategyText({ window: 15, count: 8, factors: ["momentum", "low_vol"] })).toBe(
      "近15日走势强劲、低波动的8只股票",
    );
  });
});

describe("per-share price limit", () => {
  it("converts yuan to exact cents and keeps a blank limit optional", () => {
    expect(priceLimit(" ")).toBeUndefined();
    expect(priceLimit("20")).toBe(2000);
    expect(priceLimit("20.01")).toBe(2001);
    expect(priceLimit("0.29")).toBe(29);
    expect(priceLimit(" 0.1 ")).toBe(10);
    expect(priceLimit("999999.99")).toBe(99999999);
  });
  it("rejects invalid input instead of silently dropping the limit", () => {
    for (const raw of ["0", "-1", "1e3", "20.001", "NaN", "1000000", "20元"]) expect(priceLimit(raw)).toBeNull();
  });
});

describe("default simulated purchase", () => {
  it("uses Beijing trading windows irrespective of browser timezone", () => {
    expect(defaultEntry(new Date("2026-12-24T01:30:00Z"))).toBe("now");
    expect(defaultEntry(new Date("2026-12-24T03:30:00Z"))).toBe("close");
    expect(defaultEntry(new Date("2026-12-24T05:00:00Z"))).toBe("now");
    expect(defaultEntry(new Date("2026-12-24T06:57:00Z"))).toBe("close");
    expect(defaultEntry(new Date("2026-12-26T02:00:00Z"))).toBe("close");
  });
});

it("reserves the cost of a complete lot including charges", () => {
  expect(affordable(5)).toBe(19.97);
  expect(affordable(10)).toBe(9.98);
});
