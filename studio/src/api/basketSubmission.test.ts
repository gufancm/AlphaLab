import { afterEach, expect, it, vi } from "vitest";
import { defaultFees, parseFees } from "./fees";
import { manual, submitTask } from "./picks";
import { previewStyle } from "./styles";

const snapshot = "a".repeat(64);
const basket = { mode: "v7", count: 5, snapshot, max_price_fen: 2000, execution: "now" } as const;
const fees = parseFees(defaultFees)!;
const custom = { fee_bps: 10, sell_fee_bps: 0, min_fee: 5 };

function capture(status = 200, error = "") {
  const requests: { path: string; body: object }[] = [];
  vi.stubGlobal("fetch", async (path: string, init: RequestInit) => {
    requests.push({ path, body: JSON.parse(String(init.body)) });
    return new Response(JSON.stringify({ error }), { status });
  });
  return requests;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

it("sends the original V7 and manual request shapes for default fees", async () => {
  const requests = capture();
  await submitTask({ channel: "simulation", ...basket, fees });
  await manual(snapshot, ["SH600000"], fees);
  expect(requests).toEqual([
    { path: "/studio/picks/tasks/simulation", body: { ...basket, confirm: true } },
    { path: "/studio/picks/manual", body: { snapshot, symbols: ["SH600000"], confirm: true } },
  ]);
});

it("preserves custom fees including zero without silently retrying on a legacy server", async () => {
  const requests = capture(422, "请检查模拟模式、行情日期和每股价格上限。");
  await expect(submitTask({ channel: "simulation", ...basket, fees: custom })).rejects.toThrow("自定义手续费");
  expect(requests).toHaveLength(1);
  expect(requests[0].body).toEqual({ ...basket, ...custom, confirm: true });
});

it("limits strategy changes to V7 and comparison and keeps preview read-only", async () => {
  const requests = capture();
  for (const mode of ["v7", "compare", "model", "rules"] as const)
    await submitTask({ channel: "simulation", ...basket, fees, mode, style: "growth" });
  expect(requests.map(({ body }) => "style" in body && body.style)).toEqual(["growth", "growth", false, false]);
  await previewStyle({ fees: custom, style: "quality", snapshot, count: 5 });
  expect(requests[4]).toEqual({
    path: "/studio/picks/styles/preview",
    body: { ...custom, style: "quality", snapshot, count: 5, mode: "v7" },
  });
});

it("keeps custom manual fees and preserves unrelated errors", async () => {
  const requests = capture(409, "行情已更新。请重新筛选。");
  await expect(manual(snapshot, ["SH600000"], custom)).rejects.toThrow("行情已更新");
  expect(requests[0].body).toEqual({ snapshot, symbols: ["SH600000"], ...custom, confirm: true });
});
