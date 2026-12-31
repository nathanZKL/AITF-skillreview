import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { ApiError, VersionConflictError, apiGet, apiPost } from "../../api/client";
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
import { useCoverageSnapshot } from "./useCoverageSnapshot";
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

function LatestRun({ run, error, onRetry }: { run: Run | null; error?: string | null; onRetry?: () => void }) {
  const failed = Object.entries(run?.source_results ?? {}).flatMap(([key, r]) =>
    r.status === "failed" ? [[key, r.error]] : [],
  );
  return (
    <section aria-labelledby="latest-run-heading" className="panel">
      <h2 id="latest-run-heading">Latest run</h2>
      {error && (
        <div role="alert">
          <p>{error}</p>
          <button type="button" onClick={onRetry}>
            Retry
          </button>
        </div>
      )}
      {!run && !error && <p className="loading">Loading the run…</p>}
      {run && (
        <>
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
        </>
      )}
    </section>
  );
}

// The followed run is read from the server, one snapshot per run; it is read again when its job ends.
function FollowedRun({ id, tick }: { id: number; tick: string }) {
  const { data, error, refresh } = useCoverageSnapshot<Run>(`/runs/${id}`, tick, "Could not load the run.");
  return <LatestRun run={data} error={error} onRetry={refresh} />;
}

type Followed = { id: number; job: number; department: number };

export function SkillsPage() {
  const { departmentId, withDepartment } = useDepartment();
  const [params, setParams] = useSearchParams();
  const { pathname } = useLocation();
  const [statusFilter, setStatusFilter] = useState("");
  const [textFilter, setTextFilter] = useState("");
  const [creating, setCreating] = useState(false);
  const [skills, setSkills] = useState<Skill[] | null>(null);
  // The newest run of the first runs read: undefined until it arrives, null when there is none.
  // Once a run is followed, the panel shows that run's own read instead.
  const [run, setRun] = useState<Run | null | undefined>(undefined);
  // The run whose job is shown; kept after the job ends so its last state stays visible.
  const [followed, setFollowed] = useState<Followed | null>(null);
  // True from the run being followed until its job has ended and the scores have landed.
  const [watching, setWatching] = useState(false);
  const watchingNow = useRef(false);
  // The highest run id known for the shown department; no read or reply can move the page below it.
  const highest = useRef(0);
  // True while the followed job cannot be read, so naming the run again starts its polling over.
  const jobFailing = useRef(false);
  const { job, error: jobError, cancel: cancelJob, restart: restartJob } = useJob(followed?.job);
  useEffect(() => {
    jobFailing.current = !!jobError;
  }, [jobError]);
  const [error, setError] = useState<string | null>(null);
  // Kept apart from `error` so a successful refresh can clear it without hiding other errors.
  const [skillsError, setSkillsError] = useState<string | null>(null);
  // Start run and re-score requests that are out, by the department they were sent for.
  const [outbox, setOutbox] = useState<Record<number, number>>({});
  // What the run history shows about a re-score: the run it announced, the run that blocked it,
  // and any other failure.
  const [announced, setAnnounced] = useState<number | null>(null);
  const [blocked, setBlocked] = useState<number | null>(null);
  const [rescoreProblem, setRescoreProblem] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);
  // Start run waits for the first load, so a late runs list cannot replace a started run.
  const [loading, setLoading] = useState(true);
  // Bumped on every department load, so a Cancel that finishes after a switch is ignored.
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

  // Follows a run the server named, unless it is not for the shown department or older than one known.
  // A run that is already watched is left alone, so its job is not polled twice.
  const follow = useCallback(
    (r: { id: number; job: number }, department: number) => {
      if (!alive.current || department !== shownDepartment.current || r.id < highest.current) return;
      if (r.id === highest.current && watchingNow.current && !jobFailing.current) return;
      highest.current = r.id;
      setFollowed({ id: r.id, job: r.job, department });
      watchingNow.current = true;
      setWatching(true);
      // The same job again, after its polling ended, has to start over.
      restartJob();
    },
    [restartJob],
  );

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
    highest.current = 0;
    setFollowed(null);
    watchingNow.current = false;
    setWatching(false);
    setAnnounced(null);
    setBlocked(null);
    setRescoreProblem(null);
    setError(null);
    setSkillsError(null);
    setStartError(null);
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
        // A run that was followed meanwhile is newer than this read.
        if (latest && latest.id < highest.current) return;
        setRun(latest);
        if (latest) highest.current = latest.id;
        if (latest?.status === "running") follow(latest, departmentId);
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
  }, [departmentId, follow]);

  // On a succeeded job the open skill and the list read again, each on its own, so a failing read
  // cannot leave old scores on screen. Watching (which blocks Start run and Re-score) stops once the
  // job has ended and that read has settled. The page does this whatever the run history is doing.
  useEffect(() => {
    // After a switch this effect runs once more with the old run before it is cleared.
    if (!watching || !followed || followed.department !== departmentId) return;
    if (!job || isActive(job)) return;
    if (job.status !== "succeeded") {
      watchingNow.current = false;
      setWatching(false);
      return;
    }
    let active = true;
    setRescored((n) => n + 1);
    const read = ++skillsRead.current;
    // A department switch or a newer refresh bumps the counter, and a left page clears `alive`.
    const fresh = () => alive.current && read === skillsRead.current;
    void allSkills(followed.department, fresh)
      .then(
        (latest) => {
          if (!fresh()) return;
          setSkills(latest);
          setSkillsError(null);
        },
        (e: unknown) => fresh() && setSkillsError(message(e, "Could not load skills.")),
      )
      .then(() => {
        if (active) {
          watchingNow.current = false;
          setWatching(false);
        }
      });
    return () => {
      active = false;
    };
  }, [job, watching, followed, departmentId]);

  // True while a Start run or re-score request for this department is out.
  const send = async <T,>(department: number, request: () => Promise<T>) => {
    setOutbox((o) => ({ ...o, [department]: (o[department] ?? 0) + 1 }));
    try {
      return await request();
    } finally {
      if (alive.current) setOutbox((o) => ({ ...o, [department]: o[department] - 1 }));
    }
  };
  // A reply is for the department it was sent for: dropped if another is shown, followed if it is back.
  const isShown = (department: number) => alive.current && shownDepartment.current === department;

  const start = async () => {
    const department = departmentId;
    if (department === undefined) return;
    setStartError(null);
    try {
      const started = await send(department, () => apiPost<Run>("/runs", { department }));
      follow(started, department);
    } catch (e) {
      if (isShown(department)) setStartError(message(e, "Could not start the run."));
    }
  };

  const rescore = async (source: Run) => {
    const department = departmentId;
    if (department === undefined) return;
    clearRescoreNotes();
    try {
      const started = await send(department, () => apiPost<Run>(`/runs/${source.id}/rescore`));
      if (!isShown(department)) return;
      setAnnounced(started.id);
      follow(started, department);
    } catch (e) {
      if (!isShown(department)) return;
      // Another run is active: follow it. The history says so while that run is on its list.
      const active = e instanceof VersionConflictError ? (e.current as Run | undefined) : undefined;
      if (active?.department === department) {
        setBlocked(active.id);
        follow(active, department);
      } else setRescoreProblem(e instanceof ApiError ? e.message : "Could not re-score the run.");
    }
  };
  const clearRescoreNotes = () => {
    setAnnounced(null);
    setBlocked(null);
    setRescoreProblem(null);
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
  const posting = departmentId !== undefined && (outbox[departmentId] ?? 0) > 0;
  // One expression for Start run and Re-score: loading, a request out, or a run being followed.
  const busy = loading || posting || (watching && !jobError && !restartable);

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
            disabled={busy || departmentId === undefined}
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
          {followed ? (
            <FollowedRun key={followed.id} id={followed.id} tick={job && !isActive(job) ? job.status : ""} />
          ) : run ? (
            <LatestRun run={run} />
          ) : (
            run === null && <p>No run yet.</p>
          )}
          {departmentId !== undefined && (
            <RunHistory
              key={departmentId}
              departmentId={departmentId}
              followedId={followed?.id ?? null}
              refreshKey={`${followed?.id}:${job?.status}`}
              disabled={busy}
              onRescore={(r) => void rescore(r)}
              announcedId={announced}
              blockedId={blocked}
              problem={rescoreProblem}
              onPage={clearRescoreNotes}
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
