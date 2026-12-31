import type { Paged } from "../../api/client";

export type { Job, JobStatus } from "../../api/client";
export type Page<T> = Paged<T>;
export type RunStatus = "running" | "succeeded" | "failed" | "cancelled";
export type SourceResult = { status: "ok"; postings: number } | { status: "failed"; error: string };
export type Sources = { greenhouse?: string[]; lever?: string[]; hn?: boolean };
export type Run = {
  id: number;
  department: number;
  status: RunStatus;
  message: string;
  job: number;
  /** Set on a re-score: the run whose postings it reads. */
  source_run?: number | null;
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
export type CoverageStatus = "covered" | "needs verification" | "potential gap" | "waiting" | "not checked";
export type Coverage = {
  id: number;
  skill: { id: number; key: string; name: string };
  course: { id: number; code: string; title: string };
  syllabus_id: number | null;
  /** The course's current syllabus now; a save sends it as the reviewer saw it. */
  current_syllabus_id: number | null;
  status: CoverageStatus;
  quote: string;
  assessment_quote: string;
  passage_text: string;
  source: "ai" | "faculty";
  note: string;
  check_again: boolean;
  out_of_date: boolean;
  version: number;
  updated_at: string;
};
export type GrowthLabel = "rising" | "flat" | "falling" | "not enough data";
export type Score = {
  id?: number;
  run: number;
  scored_at: string;
  demand: number;
  growth: number;
  gap: number;
  expert: number;
  total: number;
  rank: number;
  growth_label: GrowthLabel;
  override_total?: number | null;
  override_reason?: string;
  override_by?: string | null;
  override_at?: string | null;
  version?: number;
};
export type SkillStatus = "candidate" | "active" | "watch" | "retired";
export type Skill = {
  id: number;
  key: string;
  name: string;
  aliases: string[];
  description: string;
  core: boolean;
  status: SkillStatus;
  version: number;
  score: Score | null;
  expert?: number | null;
  edited?: boolean;
  dimension?: string | null;
  target_level?: string | null;
  target_depth?: string | null;
  actions?: string[];
};
export type Posting = {
  id: number;
  title: string;
  company: string;
  url: string;
  source: string;
  posted_at: string | null;
};

type Choice = { value: string; label: string };
export const STATUSES: SkillStatus[] = ["candidate", "active", "watch", "retired"];
export const DIMENSIONS: Choice[] = [
  { value: "application", label: "Application in the discipline" },
  { value: "technical_depth", label: "Technical depth" },
  { value: "judgment_validation", label: "Judgment and validation" },
];
export const LEVELS: Choice[] = [
  { value: "aware", label: "Aware" },
  { value: "applied", label: "Applied" },
  { value: "integrated", label: "Integrated" },
  { value: "specialist", label: "Specialist" },
];
export const DEPTHS: Choice[] = [
  { value: "encounter", label: "Encounter" },
  { value: "replicate", label: "Replicate" },
  { value: "compose", label: "Compose" },
  { value: "originate", label: "Originate" },
];
export const ACTIONS: Choice[] = [
  { value: "formulate", label: "Formulate" },
  { value: "validate", label: "Validate" },
  { value: "interrogate", label: "Interrogate" },
  { value: "recognize_failure_modes", label: "Recognize failure modes" },
];

export const NOT_SET = "not set";
export const labelOf = (choices: Choice[], value: string | null | undefined) =>
  choices.find((c) => c.value === value)?.label ?? NOT_SET;
