import { EmptyState } from "../../components/EmptyState";
import { CoverageDetails } from "../skills/CoverageDetails";
import { useCoverageList } from "../skills/useCoverageList";

/** The skills one course is matched to, read-only. A new `refreshKey` reads them again. */
export function CourseSkills({
  courseId,
  departmentId,
  refreshKey = 0,
}: {
  courseId: number;
  departmentId: number;
  refreshKey?: number;
}) {
  const path = `/coverage?department=${departmentId}&course=${courseId}`;
  const { now } = useCoverageList(path, refreshKey, "Could not load the skills.");
  return (
    <section aria-labelledby="course-skills-heading">
      <h3 id="course-skills-heading">Skills</h3>
      {!now && <p className="loading">Loading skills…</p>}
      {now?.error && <p className="notice" aria-live="polite">{now.error}</p>}
      {now?.rows && now.rows.length === 0 && <EmptyState title="No skill has been matched to this course yet." />}
      <ul className="stack">
        {now?.rows?.map((r) => (
          <li key={r.id}>
            <h4>{r.skill.name}</h4>
            <CoverageDetails row={r} />
          </li>
        ))}
      </ul>
    </section>
  );
}
