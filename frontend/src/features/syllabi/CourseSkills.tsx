import { useEffect, useState } from "react";
import { ApiError } from "../../api/client";
import { EmptyState } from "../../components/EmptyState";
import { CoverageDetails } from "../skills/CoverageDetails";
import { allPages } from "../skills/paging";
import type { Coverage } from "../skills/types";

type Loaded = { path: string; rows: Coverage[] | null; error: string | null };

/** The skills one course is matched to, read-only. */
export function CourseSkills({ courseId, departmentId }: { courseId: number; departmentId: number }) {
  const path = `/coverage?department=${departmentId}&course=${courseId}`;
  const [loaded, setLoaded] = useState<Loaded | null>(null);

  useEffect(() => {
    let active = true;
    allPages<Coverage>(path, () => active).then(
      (rows) => active && setLoaded({ path, rows, error: null }),
      (e: unknown) =>
        active &&
        setLoaded({ path, rows: null, error: e instanceof ApiError ? e.message : "Could not load the skills." }),
    );
    return () => {
      active = false;
    };
  }, [path]);

  const now = loaded?.path === path ? loaded : null;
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
