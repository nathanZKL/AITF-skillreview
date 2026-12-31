import { useEffect, useRef, useState } from "react";
import { ApiError, apiPost, type Job } from "../../api/client";
import { isActive, useJob } from "../../api/useJob";
import { JobProgress } from "../../components/JobProgress";

type Props = {
  departmentId: number;
  /** Called once when the refresh has ended, so what depends on coverage can be read again. */
  onFinished?: () => void;
};

const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

/** Mount with a key of the department: another department starts with a clean slate. */
export function CoverageRefresh({ departmentId, onFinished }: Props) {
  const [jobId, setJobId] = useState<number | null>(null);
  const [starting, setStarting] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const { job, error: jobError, cancel, restart } = useJob(jobId);
  const finished = useRef<number | null>(null);

  useEffect(() => {
    if (!job || isActive(job) || finished.current === job.id) return;
    finished.current = job.id;
    onFinished?.();
  }, [job, onFinished]);

  const start = async () => {
    setProblem(null);
    setStarting(true);
    try {
      const started = await apiPost<{ job: number | Job }>("/coverage/refresh", { department: departmentId });
      setJobId(typeof started.job === "object" ? started.job.id : started.job);
      // The server may hand back the job already followed.
      restart();
    } catch (e) {
      setProblem(message(e, "Could not start the refresh."));
    } finally {
      setStarting(false);
    }
  };

  const onCancel = () => {
    if (cancelling) return;
    setCancelling(true);
    cancel().then(
      () => setCancelling(false),
      (e: unknown) => {
        setCancelling(false);
        setProblem(message(e, "Could not cancel the refresh."));
      },
    );
  };

  const busy = starting || (!!job && isActive(job));
  return (
    <div className="stack">
      <div>
        <button type="button" disabled={busy} onClick={() => void start()}>
          Refresh coverage
        </button>
      </div>
      {problem && <p role="alert">{problem}</p>}
      {jobError && <p role="alert">{jobError}</p>}
      {job && <JobProgress job={job} label="Coverage progress" cancelling={cancelling} onCancel={onCancel} />}
    </div>
  );
}
