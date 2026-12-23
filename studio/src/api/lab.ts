import { api } from "./studio";

export type Universe = "csi300" | "sample16";
export type Factor = "momentum" | "reversal" | "low_vol";

export interface Plan {
  factor: Factor;
  lookback: number;
  horizon: number;
}

export interface Snapshot {
  id: string;
  universe: Universe;
  start: string;
  end: string;
  sessions: number;
  tickers: string[];
  latest_count: number;
  missing: number;
  source: string;
  downloaded: string;
}

export interface Segment {
  start: string;
  end: string;
  days: number;
  pairs: number;
  ic: number | null;
  rank_ic: number | null;
  positive: number | null;
  series: [string, number][];
}

export interface Run {
  id: string;
  created: string;
  plan: Plan;
  verdict: "blocked" | "insufficient" | "changed" | "neutral" | "positive" | "negative";
}

export interface Report extends Run {
  snapshot: Snapshot;
  version: string;
  checks: Record<string, boolean>;
  trace: { name: string; ms: number }[];
  train?: Segment;
  test?: Segment;
  replay: string | null;
}

export interface Overview {
  snapshots: Snapshot[];
  runs: Run[];
}

const base = "/studio/lab";
export const overview = () => api<Overview>(base);
export const refresh = () => api<Snapshot>(base + "/refresh", { confirm: true });
export const getReport = (id: string) => api<Report>(base + "/runs/" + id);
export const replay = (id: string) => api<Report>(base + "/runs", { replay: id });
export const study = (plan: Plan, snapshot: Snapshot) =>
  api<Report>(base + "/runs", { ...plan, snapshot: snapshot.id, universe: snapshot.universe });
