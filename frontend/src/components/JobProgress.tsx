import { isActive } from "../api/useJob";
import type { Job } from "../api/client";

/** `cancelling` keeps Cancel off while its request is out, so it is sent once. */
type Props = { job: Job; label: string; onCancel: () => void; cancelling?: boolean };

export function JobProgress({ job, label, onCancel, cancelling = false }: Props) {
  return (
    <div className="job">
      <p>
        Job: {job.status}
        {job.message && ` - ${job.message}`}
      </p>
      {isActive(job) && (
        <div className="job-bar">
          <progress max={100} value={job.progress} aria-label={label} />
          <button type="button" disabled={cancelling} onClick={onCancel}>
            Cancel
          </button>
        </div>
      )}
    </div>
  );
}
