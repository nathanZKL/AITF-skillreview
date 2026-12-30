import { useEffect, useRef, useState } from "react";
import { apiGet, apiPost } from "../../api/client";
import { isActive, useJob } from "../../api/useJob";
import { JobProgress } from "../../components/JobProgress";
import type { Export } from "./types";

const LABELS: Record<string, string> = {
  xlsx: "Excel (.xlsx)",
  csv: "CSV (.csv)",
  pdf: "PDF (.pdf)",
  docx: "Word (.docx)",
  md: "Markdown (.md)",
  ics: "Calendar (.ics)",
};
const message = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

type Props = { kind: string; formats: string[]; department: number; params?: Record<string, unknown> };

export function ExportMenu({ kind, formats, department, params }: Props) {
  const [created, setCreated] = useState<Export | null>(null);
  // The export as fetched after its job succeeded; the download link needs its status.
  const [finished, setFinished] = useState<Export | null>(null);
  // True once the export has nothing left to wait for, whether it worked or not.
  const [settled, setSettled] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Bumped when kind or department changes and on unmount, so replies to an older click are ignored.
  const generation = useRef(0);
  const { job, error: jobError, cancel } = useJob(created?.job);

  useEffect(() => {
    generation.current += 1;
    setCreated(null);
    setFinished(null);
    setSettled(false);
    setStarting(false);
    setError(null);
    return () => {
      generation.current += 1;
    };
  }, [kind, department]);

  useEffect(() => {
    if (!created || !job || isActive(job)) return;
    if (job.status !== "succeeded") {
      setSettled(true);
      return;
    }
    let active = true;
    void apiGet<Export>(`/exports/${created.id}`).then(
      (fetched) => {
        if (!active) return;
        setFinished(fetched);
        setSettled(true);
      },
      (e: unknown) => {
        if (!active) return;
        setError(message(e, "Could not load the export."));
        setSettled(true);
      },
    );
    return () => {
      active = false;
    };
  }, [job, created]);

  const start = async (format: string) => {
    const current = generation.current;
    setError(null);
    setCreated(null);
    setFinished(null);
    setSettled(false);
    setStarting(true);
    try {
      const made = await apiPost<Export>("/exports", { kind, format, department, params: params ?? {} });
      if (current !== generation.current) return;
      setCreated(made);
    } catch (e) {
      if (current === generation.current) setError(message(e, "Could not start the export."));
    } finally {
      if (current === generation.current) setStarting(false);
    }
  };

  const onCancel = async () => {
    const current = generation.current;
    try {
      await cancel();
    } catch (e) {
      if (current === generation.current) setError(message(e, "Could not cancel the export."));
    }
  };

  const busy = starting || (created !== null && !settled && !jobError);

  return (
    <div className="export-menu">
      <div role="group" aria-label="Export" className="page-actions">
        {formats.map((format) => (
          <button key={format} type="button" disabled={busy} onClick={() => void start(format)}>
            {LABELS[format] ?? format}
          </button>
        ))}
      </div>
      <div aria-live="polite">
        {job && <JobProgress job={job} label="Export progress" onCancel={() => void onCancel()} />}
        {finished?.status === "ready" && (
          <p>
            <a href={`/api/v2/exports/${finished.id}/file`}>Download {finished.filename}</a>
          </p>
        )}
        {finished && finished.status !== "ready" && <p>{finished.message || `Export ${finished.status}.`}</p>}
      </div>
      {error && <p role="alert">{error}</p>}
      {jobError && <p role="alert">{jobError}</p>}
    </div>
  );
}
