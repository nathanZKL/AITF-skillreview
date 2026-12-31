import { useEffect, useRef, useState } from "react";
import { ApiError, apiPost, type Job } from "../../api/client";
import { isActive, useJob } from "../../api/useJob";

const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);
// Each department gets a new token; a reply that carries an older one changes nothing.
const fresh = (department: number | undefined) => ({
  token: {},
  department,
  jobId: null as number | null,
  starting: false,
  // Cancel state belongs to the job it was sent for: another job never inherits it.
  cancelling: null as number | null,
  cancelProblem: null as { job: number; text: string } | null,
  problem: null as string | null,
});
type State = ReturnType<typeof fresh>;

/**
 * The coverage refresh of one department, kept by the page so it survives opening a skill. State
 * belongs to the department it was started in; a reply after a switch (even back to the same
 * department) or after leaving is ignored. `finished` counts ended jobs, so what shows coverage can
 * read it again.
 */
export function useCoverageRefresh(departmentId: number | undefined, onFinished?: () => void) {
  const [state, setState] = useState<State>(() => fresh(departmentId));
  const [finished, setFinished] = useState(0);
  // Adjusted while rendering, so no render and no click ever sees the previous department's state.
  if (state.department !== departmentId) setState(fresh(departmentId));
  const { job, error: jobError, cancel, restart } = useJob(state.jobId);
  const finishedJob = useRef<number | null>(null);
  const latest = useRef(state);
  useEffect(() => {
    latest.current = state;
  });

  const { token } = state;
  const patch = (next: Partial<State>) => setState((cur) => (cur.token === token ? { ...cur, ...next } : cur));

  useEffect(() => {
    if (!job || isActive(job) || finishedJob.current === job.id) return;
    finishedJob.current = job.id;
    setFinished((n) => n + 1);
    onFinished?.();
  }, [job, onFinished]);

  const start = async () => {
    if (departmentId === undefined) return;
    patch({ problem: null, cancelProblem: null, starting: true });
    try {
      const started = await apiPost<{ job: number | Job }>("/coverage/refresh", { department: departmentId });
      patch({ jobId: typeof started.job === "object" ? started.job.id : started.job });
      // The server may hand back the job already followed.
      if (latest.current.token === token) restart();
    } catch (e) {
      patch({ problem: message(e, "Could not start the refresh.") });
    } finally {
      patch({ starting: false });
    }
  };

  const cancelJob = () => {
    const id = state.jobId;
    if (id === null || state.cancelling === id) return;
    patch({ cancelling: id, cancelProblem: null });
    // A result counts only while its department and its job are still the ones shown.
    const done = (text: string | null) =>
      setState((cur) =>
        cur.token === token && cur.jobId === id
          ? {
              ...cur,
              cancelling: null,
              cancelProblem: text === null ? cur.cancelProblem : { job: id, text },
            }
          : cur,
      );
    cancel().then(
      () => done(null),
      (e: unknown) => done(message(e, "Could not cancel the refresh.")),
    );
  };

  return {
    job,
    jobError,
    problem: state.problem ?? (state.cancelProblem?.job === state.jobId ? state.cancelProblem.text : null),
    starting: state.starting,
    cancelling: state.jobId !== null && state.cancelling === state.jobId,
    busy: state.starting || (!!job && isActive(job)),
    finished,
    start,
    cancel: cancelJob,
  };
}

export type CoverageRefreshState = ReturnType<typeof useCoverageRefresh>;
