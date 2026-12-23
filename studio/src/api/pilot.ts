import { api } from "./studio";

export type Kind = "reference" | "research" | "code";
export type Action = "advance" | "sync" | "pause" | "resume" | "archive";
export interface Citation {
  id: string;
  title: string;
  kind: Kind;
  text: string;
  part: number;
  method: string;
  score: number;
}
export interface Document {
  id: string;
  revision: number;
  kind: Kind;
  title: string;
  enabled: boolean;
}
export interface Finished {
  id: string;
  label: string;
  question: string;
  created: string;
  mode: string;
  best: number;
  universe: string;
}
export interface Schedule {
  id: string;
  revision: number;
  question: string;
  time: string;
  enabled: boolean;
  latest: string | null;
  message: string;
  status?: string;
  checked: string | null;
}
export interface Stats {
  jobs: number;
  completed: number;
  failed: number;
  terminal: number;
  mean_ms: number | null;
  calls: number;
  tokens: number;
  unknown: number;
  audits: number;
  first: number;
  retried: number;
  repaired: number;
  reused: number;
  cost: number | null;
}
export interface Summary {
  id: string;
  label: string;
  version: number;
  universe: string;
  status: "active" | "paused" | "archived";
  asof: string;
}
export interface Index {
  accounts: Summary[];
  jobs: Finished[];
  docs: Document[];
  schedules: Schedule[];
  evaluation: Record<"rules" | "single" | "team", Stats>;
  db: string;
  queue: string;
  embed: boolean;
  rerank: boolean;
}
export interface Config {
  job: string;
  capital: number;
  size: number;
  fee_bps: number;
  slip_bps: number;
  limit_pct: number;
  stop_pct: number;
  start: "replay" | "forward";
  auto: boolean;
}
export interface Account extends Summary {
  revision: number;
  config: Config;
  cash: number;
  remaining: number;
  blocked: number;
  fees: number;
  order_count: number;
  positions: Record<string, { units: number; cost: number; mark: number; stale: boolean }>;
  curve: { date: string; equity: number; drawdown: number; benchmark: number }[];
  orders: {
    date: string;
    symbol: string;
    side: "buy" | "sell";
    units: number;
    price: number | null;
    fee: number;
    reason: string;
  }[];
  alerts: { date: string; message: string }[];
}
export interface Fold {
  start: string;
  end: string;
  window: number;
  train: number;
  net: number;
  drawdown: number;
  benchmark: number;
}

const base = "/studio/pilot";
export const index = () => api<Index>(base);
export const load = (id: string) => api<Account>(base + "/accounts/" + id);
export const open = (config: Config) => api<Account>(base + "/accounts", config);
export const control = (account: Account, action: Action, sessions = 1) =>
  api<Account>(base + "/accounts/" + account.id, { revision: account.revision, action, sessions });
export const search = (text: string, kind: Kind | null, remote: boolean) =>
  api<Citation[]>(base + "/search", { text, kind, remote });
export const add = (body: FormData | { title: string; kind: Kind; text: string }) =>
  api<Document>(base + "/documents", body);
export const toggle = (doc: Document) =>
  api<Document>(base + "/documents/" + doc.id, { revision: doc.revision, enabled: !doc.enabled });
export const validation = (id: string) => api<Fold[]>(base + "/validation/" + id);
export const schedule = (job: string, time: string) => api<Schedule>(base + "/schedules", { job, time });
export const update = (item: Schedule, action: "run" | "disable" | "enable") =>
  api<Schedule>(base + "/schedules/" + item.id, { revision: item.revision, action });
export const ratio = (n: number, d: number) => (d ? ((n / d) * 100).toFixed(1) + "%" : "—");
export const pct = (v: number) => (v * 100).toFixed(2) + "%";
export const money = (v: number) => v.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const unitCurve = (a: Account, field: "equity" | "benchmark") =>
  a.curve.map<[string, number]>((r) => [r.date, r[field] / a.config.capital]);
