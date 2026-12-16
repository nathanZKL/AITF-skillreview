import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, apiPost } from "../../api/client";
import { useAuth } from "../../app/auth";
import type { Job, Page, Run, Skill } from "./types";

export const POLL_MS = 2000;

const DASH = "—";
const COLUMNS = ["Rank", "Skill", "Total", "Demand", "Growth", "Gap", "Expert"];
const isActive = (job: Job) => job.status === "queued" || job.status === "running";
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
      <td>{s ? s.rank : DASH}</td>
      <td>{skill.name}</td>
      <td>{s ? s.total.toFixed(2) : DASH}</td>
      <td>{s ? s.demand.toFixed(2) : DASH}</td>
      <td>{s ? `${s.growth.toFixed(2)} (${s.growth_label})` : DASH}</td>
      <td>{s ? s.gap.toFixed(2) : DASH}</td>
      <td>{s ? s.expert.toFixed(2) : DASH}</td>
    </tr>
  );
}

function LatestRun({ run }: { run: Run }) {
  const failed = Object.entries(run.source_results).flatMap(([key, r]) =>
    r.status === "failed" ? [[key, r.error]] : [],
  );
  return (
    <section aria-labelledby="latest-run-heading">
      <h2 id="latest-run-heading">Latest run</h2>
      <p>Status: {run.status}</p>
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
  const { user } = useAuth();
  const departments = user?.departments ?? [];
  const [selected, setSelected] = useState<number | null>(null);
  const departmentId = selected ?? departments[0]?.id;
  const [skills, setSkills] = useState<Skill[] | null>(null);
  // undefined until the runs list arrives; null when the department has no run.
  const [run, setRun] = useState<Run | null | undefined>(undefined);
  // The run whose job is being polled; cleared once the job reaches a final status.
  const [watch, setWatch] = useState<Run | null>(null);
  const [job, setJob] = useState<Job | null>(null);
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
    setWatch(null);
    setJob(null);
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
        if (latest?.status === "running") setWatch(latest);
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

  useEffect(() => {
    // After a switch this effect runs once more with the old watch before it is cleared.
    if (!watch || watch.department !== departmentId) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        const next = await apiGet<Job>(`/jobs/${watch.job}`);
        if (!active) return;
        setJob(next);
        if (isActive(next)) {
          timer = setTimeout(() => void poll(), POLL_MS);
          return;
        }
        const finished = await apiGet<Run>(`/runs/${watch.id}`);
        if (!active) return;
        setRun(finished);
        if (finished.status === "succeeded") {
          const rescored = await allSkills(watch.department, () => active);
          if (!active) return;
          setSkills(rescored);
          setSkillsError(null);
        }
        setWatch(null);
      } catch (e) {
        if (!active) return;
        setError(message(e, "Could not follow the run."));
        setWatch(null);
      }
    };
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [watch, departmentId]);

  const start = async () => {
    setStartError(null);
    setStarting(true);
    const load = loadCount.current;
    try {
      const started = await apiPost<Run>("/runs", { department: departmentId });
      if (load !== loadCount.current) return;
      setRun(started);
      setJob(null);
      setWatch(started);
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
      await apiPost(`/jobs/${job?.id}/cancel`);
    } catch (e) {
      if (load === loadCount.current) setError(message(e, "Could not cancel the run."));
    }
  };

  // A watched run blocks Start until it is finished, so a new start cannot drop the run detail or
  // the skills refresh of a succeeded job. A failed or cancelled job can be restarted at once.
  const restartable = job?.status === "failed" || job?.status === "cancelled";
  const busy = starting || (watch !== null && !restartable);

  return (
    <main>
      <h1>Skills</h1>
      <label>
        Department
        <select value={departmentId} onChange={(e) => setSelected(Number(e.target.value))}>
          {departments.map((d) => (
            <option key={d.id} value={d.id}>
              {d.code} - {d.name}
            </option>
          ))}
        </select>
      </label>
      <button type="button" disabled={busy || loading || departmentId === undefined} onClick={() => void start()}>
        Start run
      </button>
      {error && <p role="alert">{error}</p>}
      {skillsError && <p role="alert">{skillsError}</p>}
      {startError && (
        <div role="alert">
          {startError} <Link to="/settings">Edit job sources in Settings</Link>
        </div>
      )}
      {job && (
        <p>
          Job: {job.status}
          {job.message && ` - ${job.message}`}
        </p>
      )}
      {job && isActive(job) && (
        <>
          <progress max={100} value={job.progress} aria-label="Run progress" />
          <button type="button" onClick={() => void cancel()}>
            Cancel
          </button>
        </>
      )}
      {run ? <LatestRun run={run} /> : run === null && <p>No run yet.</p>}
      {skills && (
        <table>
          <caption>Skills by priority</caption>
          <thead>
            <tr>
              {COLUMNS.map((c) => (
                <th key={c} scope="col">
                  {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {skills.map((s) => (
              <SkillRow key={s.id} skill={s} />
            ))}
          </tbody>
        </table>
      )}
      <Link to="/">Back to home</Link>
    </main>
  );
}
