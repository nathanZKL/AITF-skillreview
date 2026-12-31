import { EmptyState } from "../../components/EmptyState";
import type { Coverage } from "../skills/types";
import { CoverageDetails } from "../skills/CoverageDetails";
import { SnapshotNotices } from "../skills/SnapshotNotices";
import { useCoverageSnapshot } from "../skills/useCoverageSnapshot";

function Skills({ path, refreshKey }: { path: string; refreshKey: number | string }) {
  const { data, status, error, refresh } = useCoverageSnapshot<{ results: Coverage[]; truncated: boolean }>(
    path,
    refreshKey,
    "Could not load the skills.",
  );
  const rows = data?.results;
  return (
    <section aria-labelledby="course-skills-heading">
      <h3 id="course-skills-heading">Skills</h3>
      <SnapshotNotices
        noun="skills"
        loaded={!!data}
        loading={status === "loading"}
        error={error}
        truncatedCount={data?.truncated ? (rows?.length ?? 0) : null}
        onRetry={refresh}
      />
      {rows && rows.length === 0 && <EmptyState title="No skill has been matched to this course yet." />}
      <ul className="stack">
        {rows?.map((r) => (
          <li key={r.id}>
            <h4>{r.skill.name}</h4>
            <CoverageDetails row={r} />
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * The skills one course is matched to, read-only. A new `refreshKey` reads them again (the page
 * builds it from the viewed syllabus and the course's current syllabus); what is shown stays until
 * the whole read has arrived.
 */
export function CourseSkills({
  courseId,
  departmentId,
  refreshKey = 0,
}: {
  courseId: number;
  departmentId: number;
  refreshKey?: number | string;
}) {
  const path = `/coverage?department=${departmentId}&course=${courseId}`;
  return <Skills key={path} path={path} refreshKey={refreshKey} />;
}
