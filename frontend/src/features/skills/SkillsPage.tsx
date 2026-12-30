import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, apiPost } from "../../api/client";
import { isActive, useJob } from "../../api/useJob";
import { useDepartment } from "../../app/department";
import { DepartmentSelect } from "../../components/DepartmentSelect";
import { JobProgress } from "../../components/JobProgress";
import { Page as PageLayout } from "../../components/Page";
import { StatusBadge } from "../../components/StatusBadge";
import { Table } from "../../components/Table";
import type { Page, Run, Skill } from "./types";

export { POLL_MS } from "../../api/useJob";

const DASH = "—";
const COLUMNS = [
  { label: "Rank", numeric: true },
  { label: "Skill" },
  { label: "Total", numeric: true },
  { label: "Demand", numeric: true },
  { label: "Growth", numeric: true },
  { label: "Gap", numeric: true },
  { label: "Expert", numeric: true },
];
const message = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

// The table is one ranked list, so follow `next` to the last page, unless the caller is gone.
async function allSkills(departmentId: number, isActive: () => boolean): Promise<Skill[]> {
  const skills: Skill[] = [];
  let path: string | null = `/skills?department=${departmentId}`;
  while (path && isActive()) {
    const page: Page<Skill> = await apiGet<Page<Skill>>(path);
    skills.push(...page.results);
    // `next` is an absolute URL; apiGet takes the path under /api/v2.
    const next = page.next ? new URL(page.next, window.location.origin) : null;
    path = next && next.pathname.replace(/^\/api\/v2/, "") + next.search;
  }
  return skills;
}

function SkillRow({ skill }: { skill: Skill }) {
  const s = skill.score;
  return (
    <tr>
      <td className="num">{s ? s.rank : DASH}</td>
      <td>{skill.name}</td>
      <td className="num">{s ? s.total.toFixed(2) : DASH}</td>
      <td className="num">{s ? s.demand.toFixed(2) : DASH}</td>
      <td className="num">{s ? `${s.growth.toFixed(2)} (${s.growth_label})` : DASH}</td>
      <td className="num">{s ? s.gap.toFixed(2) : DASH}</td>
      <td className="num">{s ? s.expert.toFixed(2) : DASH}</td>
    </tr>
  );
}

function LatestRun({ run }: { run: Run }) {
  const failed = Object.entries(run.source_results).flatMap(([key, r]) =>
    r.status === "failed" ? [[key, r.error]] : [],
  );
  return (
    <section aria-labelledby="latest-run-heading" className="panel">
      <h2 id="latest-run-heading">Latest run</h2>
      <p>
        Status: <StatusBadge status={run.status} />
      </p>
      <p>
        Started: <time dateTime={run.started_at}>{new Date(run.started_at).toLocaleString()}</time>
      </p>
      <p>Postings: {run.posting_count}</p>
      <p>Failed sources: {failed.length}</p>
      {failed.length > 0 && (
        <details>
          <summary>Show failed sources</summary>
          <ul>
            {failed.map(([key, error]) => (
              <li key={key}>
                {key}: {error}
              </li>
            ))}
          </ul>
        </details>
      )}
      {run.message && <p>{run.message}</p>}
    </section>
  );
}

export function SkillsPage() {
  const { departmentId, withDepartment } = useDepartment();
  const [skills, setSkills] = useState<Skill[] | null>(null);
  // undefined until the runs list arrives; null when the department has no run.
  const [run, setRun] = useState<Run | null | undefined>(undefined);
  // The run whose job is shown; kept after the job ends so its last state stays visible.
  const [followed, setFollowed] = useState<Run | null>(null);
  // True from the run starting until its final state and scores have landed.
  const [watching, setWatching] = useState(false);
  const { job, error: jobError, cancel: cancelJob, restart: restartJob } = useJob(followed?.job);
  const [error, setError] = useState<string | null>(null);
  // Kept apart from `error` so a successful refresh can clear it without hiding other errors.
  const [skillsError, setSkillsError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);
  // Start run waits for the first load, so a late runs list cannot replace a started run.
  const [loading, setLoading] = useState(true);
  // Bumped on every department load, so a Start run or Cancel that finishes after a switch is ignored.
  const loadCount = useRef(0);

  useEffect(() => {
    if (departmentId === undefined) return;
    let active = true;
    loadCount.current += 1;
    setSkills(null);
    setRun(undefined);
    setFollowed(null);
    setWatching(false);
    setError(null);
    setSkillsError(null);
    setStartError(null);
    setStarting(false);
    setLoading(true);
    // Skills and runs load independently, so one failing does not hide the other.
    const skillsLoad = allSkills(departmentId, () => active).then(
      (loaded) => {
        // A finished run's refresh may already hold newer scores.
        if (active) setSkills((current) => current ?? loaded);
      },
      (e: unknown) => {
        if (active) setSkillsError(message(e, "Could not load skills."));
      },
    );
    const runsLoad = apiGet<Page<Run>>(`/runs?department=${departmentId}`).then(
      (runPage) => {
        if (!active) return;
        const latest = runPage.results[0] ?? null;
        setRun(latest);
        if (latest?.status === "running") {
          setFollowed(latest);
          setWatching(true);
        }
      },
      (e: unknown) => {
        if (active) setError(message(e, "Could not load runs."));
      },
    );
    void Promise.all([skillsLoad, runsLoad]).then(() => {
      if (active) setLoading(false);
    });
    return () => {
      active = false;
    };
  }, [departmentId]);

  // On a final job: fetch the run, refresh the scores of a succeeded one, then stop watching.
  useEffect(() => {
    // After a switch this effect runs once more with the old run before it is cleared.
    if (!watching || !followed || followed.department !== departmentId) return;
    if (!job || isActive(job)) return;
    let active = true;
    void (async () => {
      try {
        const finished = await apiGet<Run>(`/runs/${followed.id}`);
        if (!active) return;
        setRun(finished);
        if (finished.status === "succeeded") {
          const rescored = await allSkills(followed.department, () => active);
          if (!active) return;
          setSkills(rescored);
          setSkillsError(null);
        }
      } catch (e) {
        if (!active) return;
        setError(message(e, "Could not follow the run."));
      }
      setWatching(false);
    })();
    return () => {
      active = false;
    };
  }, [job, watching, followed, departmentId]);

  const start = async () => {
    setStartError(null);
    setStarting(true);
    const load = loadCount.current;
    try {
      const started = await apiPost<Run>("/runs", { department: departmentId });
      if (load !== loadCount.current) return;
      setRun(started);
      setFollowed(started);
      setWatching(true);
      // The server may hand back the job already followed, whose polling stopped on an error.
      restartJob();
    } catch (e) {
      if (load !== loadCount.current) return;
      setStartError(message(e, "Could not start the run."));
    } finally {
      if (load === loadCount.current) setStarting(false);
    }
  };

  const cancel = async () => {
    const load = loadCount.current;
    try {
      await cancelJob();
    } catch (e) {
      if (load === loadCount.current) setError(message(e, "Could not cancel the run."));
    }
  };

  // A watched run blocks Start until it is finished, so a new start cannot drop the run detail or
  // the skills refresh of a succeeded job. A failed or cancelled job can be restarted at once.
  const restartable = job?.status === "failed" || job?.status === "cancelled";
  const busy = starting || (watching && !jobError && !restartable);

  return (
    <PageLayout
      title="Skills"
      description="Skills ranked by demand, growth, gap and expert input."
      actions={
        <>
          <DepartmentSelect />
          <button
            type="button"
            className="button-primary"
            disabled={busy || loading || departmentId === undefined}
            onClick={() => void start()}
          >
            Start run
          </button>
        </>
      }
    >
      {error && <p role="alert">{error}</p>}
      {jobError && <p role="alert">{jobError}</p>}
      {skillsError && <p role="alert">{skillsError}</p>}
      {startError && (
        <div role="alert">
          {startError} <Link to={withDepartment("/settings")}>Edit job sources in Settings</Link>
        </div>
      )}
      {job && <JobProgress job={job} label="Run progress" onCancel={() => void cancel()} />}
      {run ? <LatestRun run={run} /> : run === null && <p>No run yet.</p>}
      {skills && (
        <Table caption="Skills by priority" columns={COLUMNS}>
          {skills.map((s) => (
            <SkillRow key={s.id} skill={s} />
          ))}
        </Table>
      )}
    </PageLayout>
  );
}
