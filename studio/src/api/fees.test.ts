import { expect, it } from "vitest";
import { defaultFees, exitEstimate, feeLabel, parseFees } from "./fees";
import { affordable } from "./picks";

it("converts percentages to basis points and keeps zero rates", () => {
  expect(parseFees({ buy: "0.025", sell: "0", minimum: "5" })).toEqual({ fee_bps: 2.5, sell_fee_bps: 0, min_fee: 5 });
  expect(feeLabel({ fee_bps: 10 })).toContain("卖出 0.1%");
  expect(feeLabel({ fee_bps: 10, sell_fee_bps: 0 })).toContain("卖出 0%");
  for (const buy of ["", "-1", "0.00001", "1.1", "NaN"]) expect(parseFees({ ...defaultFees, buy })).toBeNull();
  expect(parseFees({ ...defaultFees, minimum: "0.001" })).toBeNull();
});

it("includes buy fees in the maximum price for one lot", () => {
  expect(affordable(5, { fee_bps: 0, min_fee: 5 })).toBe(19.94);
  expect(affordable(5, { fee_bps: 0 })).toBe(19.99);
});

it("estimates sell fees after slippage and uses the full entry cost", () => {
  const config = { fee_bps: 2.5, sell_fee_bps: 20, min_fee: 5, slip_bps: 5 };
  expect(exitEstimate(config, 4000, 4007).net).toBeCloseTo(-16.996);
  expect(exitEstimate(config, 1000, 1005).fee).toBe(5);
  expect(exitEstimate({ fee_bps: 10, slip_bps: 0 }, 1000, 1001).net).toBe(-2);
});
