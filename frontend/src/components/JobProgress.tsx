import { isActive } from "../api/useJob";
import type { Job } from "../api/client";

type Props = { job: Job; label: string; onCancel: () => void };

export function JobProgress({ job, label, onCancel }: Props) {
  return (
    <div className="job">
      <p>
        Job: {job.status}
        {job.message && ` - ${job.message}`}
      </p>
      {isActive(job) && (
        <div className="job-bar">
          <progress max={100} value={job.progress} aria-label={label} />
          <button type="button" onClick={onCancel}>
            Cancel
          </button>
        </div>
      )}
    </div>
  );
}
