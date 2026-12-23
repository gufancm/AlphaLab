import { api } from "./studio";
import type { Segment, Snapshot } from "./lab";

export type TeamMode = "rules" | "model";
export type Role = "planner" | "coder" | "reviewer" | "experiment" | "analyst";
export interface TeamRun {
  id: string;
  created: string;
  mode: TeamMode;
  decision: "completed" | "blocked";
  question: string;
}
export interface TeamOverview {
  snapshots: Snapshot[];
  model: string | null;
  history: TeamRun[];
}
export interface TeamReport extends TeamRun {
  model: string | null;
  snapshot: Snapshot;
  version: string;
  attempts: number;
  plan: { horizon: number; ideas: { factor: string; lookback: number }[] };
  conclusion: string;
  trace: { role: Role; ms: number; engine: "model" | "local"; note: string; decision: string }[];
  checks?: Record<string, boolean>[];
  results?: { label: string; train: Segment; test: Segment; verdict: string }[];
  source?: string;
}

const base = "/studio/team";
export const overview = () => api<TeamOverview>(base);
export const report = (id: string) => api<TeamReport>(base + "/" + id);
export const verify = (id: string) => api<{ match: boolean }>(base + "/" + id + "/verify", {});
export const run = (question: string, mode: TeamMode, snapshot: Snapshot) =>
  api<TeamReport>(base + "/runs", { question, mode, universe: snapshot.universe, snapshot: snapshot.id });
