import { useCallback, useEffect, useState } from "react";
import { ApiError, apiGet, apiPost, type Job } from "./client";

export const POLL_MS = 2000;
export const isActive = (job: Job) => job.status === "queued" || job.status === "running";

type Followed = { id: number; job: Job | null; error: string | null };

export function useJob(jobId: number | null | undefined) {
  // Stored with its id so a different id never shows the previous job or error.
  const [followed, setFollowed] = useState<Followed | null>(null);
  // Bumped by restart, so the same id can be followed again after polling stopped.
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (jobId == null) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        const next = await apiGet<Job>(`/jobs/${jobId}`);
        if (!active) return;
        setFollowed({ id: jobId, job: next, error: null });
        if (isActive(next)) timer = setTimeout(() => void poll(), POLL_MS);
      } catch (e) {
        if (!active) return;
        const error = e instanceof ApiError ? e.message : "Could not follow the job.";
        setFollowed((cur) => ({ id: jobId, job: cur?.id === jobId ? cur.job : null, error }));
        // One failed poll must not strand the job: try again until it reaches a final status.
        timer = setTimeout(() => void poll(), POLL_MS);
      }
    };
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [jobId, attempt]);

  const restart = useCallback(() => {
    setFollowed(null);
    setAttempt((n) => n + 1);
  }, []);

  const cancel = useCallback(async () => {
    await apiPost(`/jobs/${jobId}/cancel`);
  }, [jobId]);

  const mine = followed?.id === jobId ? followed : null;
  return { job: mine?.job ?? null, error: mine?.error ?? null, cancel, restart };
}
