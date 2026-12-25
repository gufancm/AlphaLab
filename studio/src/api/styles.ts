import type { TradingFees } from "./fees";
import { api } from "./studio";

export const styleNames = {
  adaptive: "动态组合",
  quality: "质量稳健 · 巴菲特",
  growth: "成长强势 · 欧奈尔",
  value_momentum: "价值动量 · 阿斯内斯等",
  classic: "经典等权 · 原 V7",
} as const;
export type Style = keyof typeof styleNames;
export type Signal = Exclude<Style, "adaptive" | "classic">;
export type Signals = Record<Signal, number | null>;

export interface Policy {
  name: string;
  style: Style;
  weights: Record<Signal, number>;
  breadth20: number | null;
  eligible: number;
  coverage: Record<Signal, number>;
}
export interface Preview {
  day: string;
  policy: Policy;
  items: {
    symbol: string;
    name: string;
    score: number;
    signals: Signals;
    close_pe: number | null;
    ret60: number | null;
  }[];
}

export interface PreviewInput {
  style: Style;
  count: number;
  snapshot: string;
  max_price_fen?: number;
  fees: TradingFees;
}

export const previewStyle = ({ fees, ...params }: PreviewInput) =>
  api<Preview>("/studio/picks/styles/preview", { ...params, ...fees, mode: "v7" });

export function policyText(policy: Policy) {
  const { quality, growth, value_momentum } = policy.weights;
  const breadth = policy.breadth20 == null ? "暂无数据" : policy.breadth20 + "%";
  return policy.style === "adaptive"
    ? `近 20 日上涨占比 ${breadth} · 质量 ${quality}% / 成长 ${growth}% / 价值动量 ${value_momentum}%`
    : styleNames[policy.style];
}
