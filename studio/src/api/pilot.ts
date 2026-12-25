import type { Policy, Signals } from "./styles";
import type { TradingFees } from "./fees";
import { api } from "./studio";

export type Kind = "reference" | "research" | "code";
export type Action = "enter" | "advance" | "sync" | "pause" | "resume" | "archive";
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
export interface ManagedAccount extends Summary {
  revision: number;
  created: string;
  deleted_at: string | null;
  capital: number;
  held: number;
}
export type ManagementAction = "trash" | "restore" | "purge";
export interface Index {
  accounts: ManagedAccount[];
  trash: ManagedAccount[];
  jobs: Finished[];
  docs: Document[];
  schedules: Schedule[];
  evaluation: Record<"rules" | "single" | "team", Stats>;
  db: string;
  queue: string;
  embed: boolean;
  rerank: boolean;
}
export interface Config extends TradingFees {
  job: string;
  capital: number;
  size: number;
  slip_bps: number;
  limit_pct: number;
  stop_pct: number;
  start: "replay" | "forward";
  auto: boolean;
}
export interface Evidence {
  industry20?: number;
  ret20?: number;
  ret60?: number;
  close_pe?: number;
  vol20?: number;
  ma20_gap?: number;
  rsi14?: number;
  macd_hist_pct?: number;
  volume_ratio?: number;
  roe?: number;
  growth?: number;
  revenue?: number;
  operating_cash?: number;
  debt_pct?: number;
  pe?: number;
  pb?: number;
  pe_percentile?: number;
  valuation_day?: string;
  notice_flags?: number;
  negative_news?: number;
  positive_news?: number;
  flags: string[];
  links?: { url: string; title: string; day: string }[];
}
type Market = { regime: string; breadth20: number | null; median20: number | null };
export interface Review {
  at: string;
  asof: string;
  model: string;
  market: Market;
  run: string;
  rows: Record<
    string,
    { action: "hold" | "watch" | "sell"; reason: string; trigger: string; pnl: number; live: boolean; flags: string[] }
  >;
}
export interface Account extends Summary {
  reviews?: Review[];
  comparison?: {
    id: string;
    arm: "A" | "B" | "C";
    held: number;
    asof: string;
    status: string;
    equity: number;
    note: string;
    capital: number;
    fees: number;
    max_dd: number;
    exits: number;
  }[];
  revision: number;
  config: Omit<Config, "job"> & { job: string | null };
  entered_at?: string;
  estimate?: {
    index_return: number | null;
    equity: number;
    marks: Record<string, number>;
    note: string;
    floating: number;
    realized: number;
    market_day: string;
    session: boolean;
  };
  selection?: {
    mode: "model" | "rules" | "manual" | "v7";
    market?: Market;
    policy?: Policy;
    veto?: number;
    analysed_at?: string;
    execution?: "now" | "close";
    entry_error?: string;
    max_price_fen?: number | null;
    model: string | null;
    date: string;
    pool: number;
    period: string | null;
    items: {
      symbol: string;
      name: string;
      industry: string;
      close_fen?: number | null;
      score?: number;
      reason?: string;
      exit_if?: string;
      evidence?: Evidence;
      signals?: Signals;
      focus?: "momentum" | "quality" | "low_vol";
      rank: number;
      breakdown?: Record<string, number>;
    }[];
  } | null;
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
    realized?: number;
    quote_fen?: number | null;
    quote_at?: string | null;
    close_fen?: number | null;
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
export const load = (id: string) => api<Account>(base + "/accounts/" + id + "?estimate=1");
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

export const sell = (book: Account, symbol: string) =>
  api<Account>(base + "/accounts/" + book.id, { action: "sell", symbol, revision: book.revision });

export const manageAccounts = (action: ManagementAction, targets: ManagedAccount[]) =>
  api<{ action: ManagementAction; count: number }>(base + "/accounts/manage", {
    action,
    targets: targets.map(({ id, revision }) => ({ id, revision })),
    confirm: true,
    permanent: action === "purge",
  });
