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
  cancelling: false,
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
    patch({ problem: null, starting: true });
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
    if (state.cancelling) return;
    patch({ cancelling: true });
    cancel().then(
      () => patch({ cancelling: false }),
      (e: unknown) => patch({ cancelling: false, problem: message(e, "Could not cancel the refresh.") }),
    );
  };

  return {
    job,
    jobError,
    problem: state.problem,
    starting: state.starting,
    cancelling: state.cancelling,
    busy: state.starting || (!!job && isActive(job)),
    finished,
    start,
    cancel: cancelJob,
  };
}

export type CoverageRefreshState = ReturnType<typeof useCoverageRefresh>;
