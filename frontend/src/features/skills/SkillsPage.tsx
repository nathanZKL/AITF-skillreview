import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { apiGet, apiPost } from "../../api/client";
import { isActive, useJob } from "../../api/useJob";
import { useDepartment } from "../../app/department";
import { DepartmentSelect } from "../../components/DepartmentSelect";
import { Dialog } from "../../components/Dialog";
import { Field } from "../../components/Field";
import { JobProgress } from "../../components/JobProgress";
import { Page as PageLayout } from "../../components/Page";
import { StatusBadge } from "../../components/StatusBadge";
import { Table } from "../../components/Table";
import { ExportMenu } from "../exports/ExportMenu";
import { CoverageRefresh } from "./CoverageRefresh";
import { RunHistory } from "./RunHistory";
import { SkillDetail } from "./SkillDetail";
import { allPages } from "./paging";
import { SkillForm } from "./SkillForm";
import { useCoverageRefresh } from "./useCoverageRefresh";
import { STATUSES, type Page, type Run, type Skill } from "./types";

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
const allSkills = (departmentId: number, isActive: () => boolean) =>
  allPages<Skill>(`/skills?department=${departmentId}`, isActive);

// The override sits next to the computed total, so both numbers stay visible.
const totalText = (s: Skill["score"]) =>
  !s
    ? DASH
    : s.override_total == null
      ? s.total.toFixed(2)
      : `${s.override_total.toFixed(2)} (computed ${s.total.toFixed(2)})`;

const matches = (skill: Skill, status: string, text: string) =>
  (status === "" || skill.status === status) &&
  [skill.name, skill.key, ...skill.aliases].some((v) => v.toLowerCase().includes(text.toLowerCase()));

function SkillRow({ skill, rank, to }: { skill: Skill; rank: number | undefined; to: string }) {
  const s = skill.score;
  return (
    <tr>
      <td className="num">{rank ?? DASH}</td>
      <td>
        <Link to={to}>{skill.name}</Link>
      </td>
      <td className="num">{totalText(s)}</td>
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
  const [params, setParams] = useSearchParams();
  const { pathname } = useLocation();
  const [statusFilter, setStatusFilter] = useState("");
  const [textFilter, setTextFilter] = useState("");
  const [creating, setCreating] = useState(false);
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
  // A re-score from the run history is out or waiting for its run; Start run waits for it.
  const [rescoring, setRescoring] = useState(false);
  const [starting, setStarting] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);
  // Start run waits for the first load, so a late runs list cannot replace a started run.
  const [loading, setLoading] = useState(true);
  // Bumped on every department load, so a Start run or Cancel that finishes after a switch is ignored.
  const loadCount = useRef(0);
  // Bumped by every skills read that may replace the list; only the newest one is applied.
  const skillsRead = useRef(0);
  // Told to the open skill when a run ends, so its score, history and evidence are read again.
  const [rescored, setRescored] = useState(0);
  const shownDepartment = useRef<number | undefined>(undefined);
  // Bumped when the New skill dialog closes, another skill is opened, the department changes or the
  // page is left; a create that was started before any of these must not navigate or refresh.
  const createGen = useRef(0);
  // False once the page is left, so a late write reply cannot start a list read.
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      createGen.current += 1;
    };
  }, []);

  useEffect(() => {
    if (departmentId === undefined) return;
    // An open skill belongs to the department it was opened in.
    if (shownDepartment.current !== undefined && shownDepartment.current !== departmentId)
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          next.delete("skill");
          return next;
        },
        { replace: true },
      );
    shownDepartment.current = departmentId;
    let active = true;
    loadCount.current += 1;
    skillsRead.current += 1;
    createGen.current += 1;
    setCreating(false);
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

  // On a final job the run detail reads again; on a succeeded one, the open skill and the list too,
  // each on its own, so a failing run read cannot leave old scores on screen. Watching (which blocks
  // Start run) stops once every read has settled.
  useEffect(() => {
    // After a switch this effect runs once more with the old run before it is cleared.
    if (!watching || !followed || followed.department !== departmentId) return;
    if (!job || isActive(job)) return;
    let active = true;
    const reads: Promise<unknown>[] = [
      apiGet<Run>(`/runs/${followed.id}`).then(
        (finished) => active && setRun(finished),
        (e: unknown) => active && setError(message(e, "Could not follow the run.")),
      ),
    ];
    if (job.status === "succeeded") {
      setRescored((n) => n + 1);
      const read = ++skillsRead.current;
      // A department switch or a newer refresh bumps the counter, and a left page clears `alive`.
      const fresh = () => alive.current && read === skillsRead.current;
      reads.push(
        allSkills(followed.department, fresh).then(
          (latest) => {
            if (!fresh()) return;
            setSkills(latest);
            setSkillsError(null);
          },
          (e: unknown) => fresh() && setSkillsError(message(e, "Could not load skills.")),
        ),
      );
    }
    void Promise.all(reads).then(() => active && setWatching(false));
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
    if (cancelling) return;
    const load = loadCount.current;
    setCancelling(true);
    try {
      await cancelJob();
    } catch (e) {
      if (load === loadCount.current) setError(message(e, "Could not cancel the run."));
    } finally {
      if (alive.current) setCancelling(false);
    }
  };

  // A watched run blocks Start until it is finished, so a new start cannot drop the run detail or
  // the skills refresh of a succeeded job. A failed or cancelled job can be restarted at once.
  const skillParam = Number(params.get("skill"));
  const openId = Number.isInteger(skillParam) && skillParam > 0 ? skillParam : null;
  // Links keep every query parameter (the department) and only add or drop `skill`.
  const linkWith = (id: number | null) => {
    const next = new URLSearchParams(params);
    if (id === null) next.delete("skill");
    else next.set("skill", String(id));
    const query = next.toString();
    return query ? `${pathname}?${query}` : pathname;
  };

  // Ignored when the department has changed since the caller was built, or a newer read started.
  const refreshSkills = () => {
    if (!alive.current || departmentId === undefined || departmentId !== shownDepartment.current) return;
    const load = loadCount.current;
    const read = ++skillsRead.current;
    const fresh = () => alive.current && load === loadCount.current && read === skillsRead.current;
    allSkills(departmentId, fresh).then(
      (latest) => {
        if (fresh()) {
          setSkills(latest);
          setSkillsError(null);
        }
      },
      (e: unknown) => {
        if (fresh()) setSkillsError(message(e, "Could not load skills."));
      },
    );
  };

  // Kept here, not in the list, so it is still followed while a skill is open.
  const coverageRefresh = useCoverageRefresh(departmentId, refreshSkills);

  // Another skill, another department, a closed dialog or a left page: the reply is no longer wanted.
  useEffect(() => {
    createGen.current += 1;
  }, [openId]);

  const closeCreate = () => {
    createGen.current += 1;
    setCreating(false);
  };

  const createSkill = async (payload: Record<string, unknown>) => {
    const gen = createGen.current;
    const created = await apiPost<Skill>("/skills", { department: departmentId, ...payload });
    if (gen !== createGen.current) return;
    setCreating(false);
    refreshSkills();
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set("skill", String(created.id));
        return next;
      },
      { replace: true },
    );
  };

  // The rank is the position among scored skills in the whole server-ordered list, before filtering.
  const ranks = new Map<number, number>();
  skills?.forEach((s) => s.score && ranks.set(s.id, ranks.size + 1));
  const shown = skills?.filter((s) => matches(s, statusFilter, textFilter)) ?? [];

  const restartable = job?.status === "failed" || job?.status === "cancelled";
  const busy = starting || (watching && !jobError && !restartable);

  return (
    <PageLayout
      title="Skills"
      description="Skills ranked by demand, growth, gap and expert input."
      actions={
        <>
          <DepartmentSelect />
          <button type="button" disabled={departmentId === undefined} onClick={() => setCreating(true)}>
            New skill
          </button>
          <button
            type="button"
            className="button-primary"
            disabled={busy || loading || rescoring || departmentId === undefined}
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
      {job && <JobProgress job={job} label="Run progress" onCancel={() => void cancel()} cancelling={cancelling} />}
      <Dialog open={creating} title="New skill" onClose={closeCreate}>
        <SkillForm submitLabel="Create skill" onSubmit={createSkill} />
      </Dialog>
      {departmentId !== undefined && <CoverageRefresh refresh={coverageRefresh} />}
      {openId !== null ? (
        <SkillDetail
          key={openId}
          skillId={openId}
          backTo={linkWith(null)}
          onChanged={refreshSkills}
          rescoreKey={rescored}
          departmentId={departmentId}
          coverageKey={coverageRefresh.finished}
        />
      ) : (
        <>
          {departmentId !== undefined && (
            <ExportMenu kind="skills" formats={["xlsx", "csv", "pdf"]} department={departmentId} />
          )}
          {run ? <LatestRun run={run} /> : run === null && <p>No run yet.</p>}
          {departmentId !== undefined && (
            <RunHistory
              key={departmentId}
              departmentId={departmentId}
              refreshKey={`${followed?.id}:${job?.status}`}
              disabled={busy || loading}
              onBusy={setRescoring}
              onStarted={(started) => {
                if (!alive.current || started.department !== shownDepartment.current) return;
                setRun(started);
                setFollowed(started);
                setWatching(true);
                restartJob();
              }}
            />
          )}
          {skills && (
            <>
              <div className="field-row">
                <Field label="Status">
                  <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
                    <option value="">All</option>
                    {STATUSES.map((s) => (
                      <option key={s} value={s}>
                        {s}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Search skills" hint="Name, key or alias.">
                  <input type="search" value={textFilter} onChange={(e) => setTextFilter(e.target.value)} />
                </Field>
              </div>
              {skills.length > 0 && shown.length === 0 && <p>No skills match.</p>}
              <Table caption="Skills by priority" columns={COLUMNS}>
                {shown.map((s) => (
                  <SkillRow key={s.id} skill={s} rank={ranks.get(s.id)} to={linkWith(s.id)} />
                ))}
              </Table>
            </>
          )}
        </>
      )}
    </PageLayout>
  );
}
