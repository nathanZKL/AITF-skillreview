import { StatusBadge } from "../../components/StatusBadge";
import type { Coverage, CoverageStatus } from "./types";

// A missing mention is a possible gap in the syllabus, never a claim that it is not taught.
export const COVERAGE_LABELS: Record<CoverageStatus, string> = {
  covered: "Covered",
  "needs verification": "Needs verification",
  "potential gap": "Potential gap",
  waiting: "Waiting for the model",
  "not checked": "Not checked",
};

/** What one coverage row says: status, quotes, where it came from and what to do about it. */
export function CoverageDetails({ row }: { row: Coverage }) {
  return (
    <div className="stack">
      <p>
        <StatusBadge status={COVERAGE_LABELS[row.status]} />
        {row.out_of_date && (
          <>
            {" "}
            <strong>Out of date</strong>: the syllabus was replaced, so this row does not count for scoring.
          </>
        )}
        {row.check_again && (
          <>
            {" "}
            <strong>Check again</strong>
          </>
        )}
      </p>
      {row.quote && <blockquote>{row.quote}</blockquote>}
      {row.assessment_quote && <p>Assessed: {row.assessment_quote}</p>}
      <p>
        <span>{row.source === "faculty" ? "Faculty" : "AI"}</span>
        {row.syllabus_id !== null && (
          <>
            {", from "}
            <span>Syllabus #{row.syllabus_id}</span>
          </>
        )}
      </p>
      {row.note && <p>Note: {row.note}</p>}
    </div>
  );
}
