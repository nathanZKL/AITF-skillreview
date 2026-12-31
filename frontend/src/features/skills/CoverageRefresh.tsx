import { JobProgress } from "../../components/JobProgress";
import type { CoverageRefreshState } from "./useCoverageRefresh";

/** The button and progress of the department's coverage refresh, which the page tracks. */
export function CoverageRefresh({ refresh }: { refresh: CoverageRefreshState }) {
  const { job, jobError, problem, busy, cancelling } = refresh;
  return (
    <div className="stack">
      <div>
        <button type="button" disabled={busy} onClick={() => void refresh.start()}>
          Refresh coverage
        </button>
      </div>
      {problem && <p role="alert">{problem}</p>}
      {jobError && <p role="alert">{jobError}</p>}
      {job && <JobProgress job={job} label="Coverage progress" cancelling={cancelling} onCancel={refresh.cancel} />}
    </div>
  );
}
