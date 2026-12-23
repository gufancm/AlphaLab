import type { Citation } from "./pilot";
import { api } from "./studio";
import type { TeamMode } from "./team";
import type { Universe, Snapshot } from "./lab";

export type Status = "queued" | "running" | "pausing" | "paused" | "approval" | "cancelled" | "completed" | "failed";
export type Command = "pause" | "continue" | "cancel";
export type Objective = "rank_ic" | "ratio";
export interface Study {
  question: string;
  snapshot: string;
  universe: Universe;
  mode: TeamMode;
  approval: boolean;
  objective: Objective;
  target: number | null;
  rounds: number;
  engine: "rules" | "docker";
  explore?: boolean;
  rag?: boolean;
  hybrid?: boolean;
  strategy?: "single" | "team";
}

interface Metrics {
  start: string;
  end: string;
  days: number;
  net: number;
  drawdown: number;
  ratio: number | null;
  rank_ic: number;
  curve: [string, number][];
  trades: number;
  missing: number;
}

interface Plan {
  ideas: { factor: string; lookback: number }[];
  horizon: number;
}
export interface Trial {
  number: number;
  lookback: number;
  label: string;
  metrics: Metrics;
  source: string;
  plan: Plan;
  review: string;
  note: string;
  reused: string | null;
}
export interface Job {
  id: string;
  revision: number;
  created: string;
  query: Study;
  model: string | null;
  status: Status;
  phase: "plan" | "trial" | "reflect" | "validate" | "done";
  seed: Plan | null;
  references?: Citation[];
  running_role?: string;
  proposal: { plan?: Plan; lookback: number; note: string } | null;
  best: number | null;
  test: Metrics | null;
  rows: Trial[];
  previous: number;
  calls: number;
  tokens: number;
  unknown: number;
  trace: {
    role: string;
    ms: number;
    tokens?: number;
    error?: string;
    lookback?: number;
    engine: "stage" | "model" | "user" | "audit";
    ok: boolean;
    at: string;
  }[];
  note: string;
  error: string;
}

export interface Index {
  history: { id: string; status: Status; question: string; updated: string; done: number; rounds: number }[];
  snapshots: Snapshot[];
  model: string | null;
  docker: boolean;
  embed?: boolean;
}

const base = "/studio/loop";
export const overview = () => api<Index>(base);
export const submit = (study: Study) => api<Job>(base + "/runs", study);
export const read = (id: string) => api<Job>(base + "/" + id);
export const control = (job: Job, action: Command, lookback?: number) =>
  api<Job>(base + "/" + job.id + "/control", { revision: job.revision, action, lookback });

export const active = (status: Status) => ["queued", "running", "pausing"].includes(status);
export function mergeJob(current: Job | undefined, incoming: Job) {
  return current?.id === incoming.id && incoming.revision > current.revision ? incoming : current;
}

export function subscribe(id: string, update: (job: Job) => void, disconnected: (value: boolean) => void) {
  const stream = new EventSource(base + "/" + id + "/events");
  stream.onopen = () => disconnected(false);
  stream.onerror = () => disconnected(true);
  stream.onmessage = (e) => {
    const job = JSON.parse(e.data) as Job;
    if (!active(job.status)) stream.close();
    update(job);
  };
  return () => stream.close();
}
