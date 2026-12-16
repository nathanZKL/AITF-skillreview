export type Page<T> = { count: number; next: string | null; previous: string | null; results: T[] };
export type RunStatus = "running" | "succeeded" | "failed" | "cancelled";
export type SourceResult = { status: "ok"; postings: number } | { status: "failed"; error: string };
export type Sources = { greenhouse?: string[]; lever?: string[]; hn?: boolean };
export type Run = {
  id: number;
  department: number;
  status: RunStatus;
  message: string;
  job: number;
  started_at: string;
  finished_at: string | null;
  posting_count: number;
  source_results: Record<string, SourceResult>;
  settings: {
    weights: { demand: number; growth: number; gap: number; expert: number };
    thresholds: Record<string, unknown>;
    sources: Sources;
    version: number;
  };
};
export type GrowthLabel = "rising" | "flat" | "falling" | "not enough data";
export type Score = {
  run: number;
  scored_at: string;
  demand: number;
  growth: number;
  gap: number;
  expert: number;
  total: number;
  rank: number;
  growth_label: GrowthLabel;
};
export type Skill = {
  id: number;
  key: string;
  name: string;
  aliases: string[];
  description: string;
  core: boolean;
  status: "candidate" | "active" | "watch" | "retired";
  version: number;
  score: Score | null;
};
export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";
export type Job = {
  id: number;
  kind: string;
  status: JobStatus;
  progress: number;
  message: string;
  department: number;
  created_at: string;
  finished_at: string | null;
};
