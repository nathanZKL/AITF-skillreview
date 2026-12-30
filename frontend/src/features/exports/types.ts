export type Export = {
  id: number;
  kind: string;
  format: string;
  department: number;
  params: Record<string, unknown>;
  status: "queued" | "running" | "ready" | "failed" | "cancelled";
  message: string;
  job: number | null;
  filename: string;
  meta: Record<string, unknown>;
  created_at: string;
  finished_at: string | null;
  version: number;
};
