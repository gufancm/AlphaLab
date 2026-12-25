// API rates use basis points. Older accounts used fee_bps in both directions.
export interface TradingFees {
  fee_bps: number;
  sell_fee_bps?: number | null;
  min_fee?: number;
}

export const defaultFees = { buy: "0.1", sell: "0.1", minimum: "0" };

export function parseFees({ buy, sell, minimum }: typeof defaultFees): TradingFees | null {
  const rate = (v: string) => /^(?:\d+(?:\.\d{0,4})?|\.\d{1,4})$/.test(v) && Number(v) <= 1;
  if (!rate(buy) || !rate(sell) || !/^(?:\d+(?:\.\d{0,2})?|\.\d{1,2})$/.test(minimum) || Number(minimum) > 1000)
    return null;
  const bps = (v: string) => Math.round(Number(v) * 10000) / 100;
  return { fee_bps: bps(buy), sell_fee_bps: bps(sell), min_fee: Number(minimum) };
}

export function feeLabel(fees: TradingFees) {
  const percent = (bps: number) => Number((bps / 100).toFixed(4)) + "%";
  return (
    "买入 " +
    percent(fees.fee_bps) +
    " · 卖出 " +
    percent(fees.sell_fee_bps ?? fees.fee_bps) +
    (fees.min_fee ? " · 每笔最低 " + fees.min_fee + " 元" : " · 无最低费用")
  );
}

export function exitEstimate(config: TradingFees & { slip_bps: number }, value: number, cost: number) {
  const gross = value * (1 - config.slip_bps / 10000);
  const fee = Math.max(config.min_fee ?? 0, (gross * (config.sell_fee_bps ?? config.fee_bps)) / 10000);
  return { fee, net: gross - fee - cost };
}
