import { api } from "./studio";
import { submit } from "./loop";
export type Factor = "momentum" | "low_vol" | "reversal" | "quality";
export const factors: Record<Factor, string> = {
  momentum: "走势强劲",
  low_vol: "低波动",
  reversal: "超跌反转",
  quality: "基本面较好",
};
export const presets = [
  ["强势低波", "近20日强势、低波动的10只股票"],
  ["优质稳健", "近20日低波动、基本面较好的10只股票"],
  ["趋势与盈利", "近20日强势、低波动、基本面较好的10只股票"],
  ["超跌观察", "近10日超跌反转的5只股票"],
];
type Value = number | null;
export interface Instrument {
  symbol: string;
  name: string;
}
export interface Pick extends Instrument {
  score: Value;
  breakdown: Partial<Record<Factor, Value>>;
  change: Value;
  vol: Value;
  line: number[];
  risks: string[];
  available: boolean;
  report: { industry: string; notice: string; growth: Value; revenue: Value; roe: Value; profit: Value } | null;
  news: { day: string; title: string; tag: string; url: string }[] | null;
}
export interface Screen {
  snapshot: string;
  end: string;
  age: number;
  coverage: number;
  membership: string;
  quoteCount: number;
  period: string;
  fetched: string | null;
  eligible: number;
  market: { up: number; valid: number; median: Value; sectors: { name: string; change: number; count: number }[] };
  strategy: { window: number; count: number; factors: Factor[] };
  directory: Instrument[];
  picks: Pick[];
  watch: Pick[];
  question: string | null;
  history: {
    curves: [string, number, number][];
    periods: number;
    wins: number;
    missing: number;
    change: number;
    benchmark: number;
    drawdown: number;
  } | null;
}
export interface Chart {
  days: string[];
  line: number[];
  bars: number[][];
}
const base = "/studio/picks";
export const run = (question: string, ai = false) => api<Screen>(base, { question, ai });
export interface Update {
  running: boolean;
  auto: boolean;
  progress: string | null;
  end: string;
  snapshot: string;
  finished?: string;
  errors?: string[];
}
export const refresh = () => api<Update>(base + "/refresh/all", { confirm: true });
export const updateStatus = (auto?: boolean) =>
  api<Update>(base + "/updates", auto === undefined ? undefined : { auto });
export type Channel = "simulation" | "interpret" | "review";
export type SelectionMode = "rules" | "model" | "v7" | "compare";
export const modeName = { rules: "纯规则", model: "原版 AI", v7: "V7 综合研判", compare: "三组对照" };
export const affordable = (count: number) => Math.floor(10000 / (count * 1.0005 * 1.001)) / 100;

export type TaskInput =
  | {
      channel: "simulation";
      count: number;
      mode: SelectionMode;
      snapshot: string;
      max_price_fen?: number;
      execution: "now" | "close";
    }
  | { channel: "review"; account: string; revision: number }
  | { channel: "interpret"; question: string; ai: boolean };
export interface PickTask {
  run: string;
  account?: string | null;
  status: "running" | "completed" | "failed";
  mode: SelectionMode;
  day: string | null;
  stage: string;
  max_price_fen?: number | null;
  started: string;
  finished: string | null;
  error: string | null;
  result: { account?: string; strategy?: Screen["strategy"] } | null;
}
export const readTask = (channel: Channel) => api<{ task: PickTask | null }>(base + "/tasks/" + channel);
export const submitTask = (input: TaskInput) =>
  api<{ task: PickTask }>(
    base + "/tasks/" + input.channel,
    input.channel === "simulation"
      ? {
          mode: input.mode,
          count: input.count,
          snapshot: input.snapshot,
          max_price_fen: input.max_price_fen,
          execution: input.execution,
          confirm: true,
        }
      : input.channel === "review"
        ? { account: input.account, revision: input.revision, confirm: true }
        : { question: input.question, ai: input.ai },
  );
export const strategyText = (plan: Screen["strategy"]) =>
  "近" + plan.window + "日" + plan.factors.map((f) => factors[f]).join("、") + "的" + plan.count + "只股票";
export const elapsed = (task: PickTask, now: number) =>
  Math.max(0, Math.floor(((task.finished ? Date.parse(task.finished) : now) - Date.parse(task.started)) / 1000));
export const follow = (symbol: string, on: boolean) => api(base + "/watch/" + symbol, { follow: on });
export const chart = (symbol: string, snapshot: string) => api<Chart>(base + "/" + symbol + "/chart", { snapshot });
export const headlines = (symbol: string, snapshot: string) =>
  api<NonNullable<Pick["news"]>>(base + "/" + symbol + "/headlines", { snapshot });
export const news = (symbol: string, snapshot: string) => api(base + "/" + symbol + "/news", { snapshot });
export const research = (question: string, snapshot: string) =>
  submit({
    question,
    snapshot,
    universe: "csi300",
    mode: "rules",
    approval: false,
    objective: "rank_ic",
    target: null,
    rounds: 1,
    engine: "rules",
  });
export const pct = (n: Value, signed = true) => (n == null ? "—" : (signed && n > 0 ? "+" : "") + n.toFixed(2) + "%");
export const riskCount = (watch: Pick[]) => watch.filter((p) => p.risks.length > 0).length;
export function match(directory: Instrument[], input: string) {
  const text = input.trim().toUpperCase();
  return text ? directory.filter((d) => d.symbol.includes(text) || d.name.toUpperCase().includes(text)) : [];
}

// A blank cap is optional. Never coerce invalid prices to unlimited selection.
export function priceLimit(text: string): number | undefined | null {
  const raw = text.trim();
  if (!raw) return undefined;
  if (!/^\d{1,6}(?:\.\d{1,2})?$/.test(raw)) return null;
  const [whole, decimal = ""] = raw.split(".");
  const fen = Number(whole) * 100 + Number(decimal.padEnd(2, "0"));
  return fen > 0 ? fen : null;
}

export const manual = (snapshot: string, symbols: string[]) =>
  api<{ id: string }>(base + "/manual", { snapshot, symbols, confirm: true });
export function defaultEntry(now: Date): "now" | "close" {
  const china = new Date(now.getTime() + 8 * 3600000);
  const minute = china.getUTCHours() * 60 + china.getUTCMinutes();
  const day = china.getUTCDay();
  return day > 0 && day < 6 && ((minute >= 570 && minute < 690) || (minute >= 780 && minute < 897)) ? "now" : "close";
}
