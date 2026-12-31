import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { ApiError, apiGet, apiPatch, apiPost, VersionConflictError } from "../../api/client";
import { isActive, useJob } from "../../api/useJob";
import { ConflictNotice } from "../../components/ConflictNotice";
import { EmptyState } from "../../components/EmptyState";
import { Field } from "../../components/Field";
import { JobProgress } from "../../components/JobProgress";
import { StatusBadge } from "../../components/StatusBadge";
import { SuggestionPanel } from "../../components/SuggestionPanel";
import { Table } from "../../components/Table";
import { allPages } from "./paging";
import { SkillCoverage } from "./SkillCoverage";
import { SkillForm } from "./SkillForm";
import { ACTIONS, DEPTHS, DIMENSIONS, LEVELS, NOT_SET, labelOf, type Posting, type Score, type Skill } from "./types";

type Props = {
  skillId: number;
  /** Where "Back to skills" goes; keeps the department. */
  backTo: string;
  /** Called after a write, so the list behind the detail can refresh. */
  onChanged: () => void;
  /** Change it when a run has finished, so the score, history and evidence are read again. */
  rescoreKey?: number;
  /** Changes when a coverage job ended, so the Courses panel reads its rows again. */
  coverageKey?: number;
  /** The department the skill is shown in; the courses panel needs it. */
  departmentId?: number;
};

const HISTORY_COLUMNS = [
  { label: "Run", numeric: true },
  { label: "Date" },
  { label: "Total", numeric: true },
  { label: "Override", numeric: true },
  { label: "Reason" },
  { label: "Demand", numeric: true },
  { label: "Growth", numeric: true },
  { label: "Gap", numeric: true },
  { label: "Expert", numeric: true },
  { label: "Rank", numeric: true },
];
const SUGGESTION_LABELS = {
  name: "Name",
  aliases: "Aliases",
  description: "Description",
};
const DASH = "—";
const fmt = (n: number) => n.toFixed(2);
const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

/**
 * One state per form, derived during render. Fields and submit work only in "editable".
 * saving: its own write is out. loading: the score of a finished run is not here yet (or its read
 * failed). stale: the draft's base is not what the screen shows, or a 409 said so.
 */
type FormState = "saving" | "loading" | "stale" | "editable";

/** A typed override. It exists only from a keystroke on a fresh score, so it always has a base. */
type OverrideDraft = {
  id: number;
  total: string;
  reason: string;
  base: Score;
  /** Set by the draft's own 409: the server's score and message. */
  theirs?: { score: Score; text: string };
};
/** One edit session; `theirs` is set by its own 409. */
type EditSession = { id: number; base: Fields; pending: boolean; theirs?: { fields: Fields; text: string } };
/** The skill's own fields. The score is kept apart, so a skill reply can never set it. */
type Fields = Omit<Skill, "score">;

const fieldsOf = (s: Skill): Fields => {
  const fields: Partial<Skill> = { ...s };
  delete fields.score;
  return fields as Fields;
};

const shownTotal = (score: Score | null) => (score?.override_total == null ? "" : String(score.override_total));
const sameScore = (a: Score, b: Score | null) => !!b && a.run === b.run && a.id === b.id && a.version === b.version;

function OverrideForm({
  draft,
  current,
  state,
  onChange,
  onSave,
}: {
  draft: OverrideDraft | null;
  /** The latest score, or null when the latest run did not score this skill. */
  current: Score | null;
  state: FormState;
  onChange: (field: "total" | "reason", value: string) => void;
  /** total null clears the override. */
  onSave: (total: number | null, reason: string) => void;
}) {
  const [errors, setErrors] = useState<{ total?: string; reason?: string }>({});
  const base = draft?.base ?? current;
  const total = draft ? draft.total : shownTotal(current);
  const reason = draft?.reason ?? "";
  const editable = state === "editable";

  const save = (e: FormEvent) => {
    e.preventDefault();
    if (!editable) return;
    const value = total.trim() === "" ? NaN : Number(total);
    const problems: typeof errors = {};
    if (!(value >= 0 && value <= 1)) problems.total = "Enter a total between 0 and 1.";
    if (!reason.trim()) problems.reason = "Give a reason for the override.";
    setErrors(problems);
    if (problems.total || problems.reason) return;
    onSave(value, reason.trim());
  };

  return (
    <form onSubmit={save} noValidate>
      <fieldset className="form-lock stack" disabled={!editable}>
        <Field label="Override total" hint="0 to 1. The computed total is kept." error={errors.total}>
          <input value={total} onChange={(e) => onChange("total", e.target.value)} inputMode="decimal" />
        </Field>
        <Field label="Override reason" error={errors.reason}>
          <input value={reason} onChange={(e) => onChange("reason", e.target.value)} />
        </Field>
        <div className="field-row">
          <button type="submit" className="button-primary">
            Save override
          </button>
          <button
            type="button"
            disabled={base?.override_total == null}
            onClick={() => editable && onSave(null, reason.trim())}
          >
            Clear override
          </button>
        </div>
      </fieldset>
    </form>
  );
}

export function SkillDetail({ skillId, backTo, onChanged, rescoreKey = 0, coverageKey = 0, departmentId }: Props) {
  const [skill, setSkill] = useState<Fields | null>(null);
  // The latest score (null: the latest run did not score this skill) and the rescoreKey of the read
  // that supplied it. Behind rescoreKey it is out of date. Only a detail read or an override reply
  // for this same score sets it.
  const [scored, setScored] = useState<{
    score: Score | null;
    key: number;
  } | null>(null);
  const [scores, setScores] = useState<Score[] | null>(null);
  const [evidence, setEvidence] = useState<Posting[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // A failed request is its own message; it must never look like an empty list.
  const [scoresError, setScoresError] = useState<string | null>(null);
  const [evidenceError, setEvidenceError] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  // A 409 from starting an improvement; the forms keep their own.
  const [conflict, setConflict] = useState<string | null>(null);
  // One edit session: the skill it started from, whose version a save sends. Only Cancel, its own
  // successful save or Reload ends or restarts it; a reply touches only the session that sent it.
  const [edit, setEdit] = useState<EditSession | null>(null);
  const sessions = useRef(0);
  // The override draft lives here, so a score that changes or disappears never unmounts it.
  // Its base changes only by a click: "Use this draft for run N", or Reload.
  const [draft, setDraft] = useState<OverrideDraft | null>(null);
  const drafts = useRef(0);
  // The id of the override draft whose write is out.
  const [overridePending, setOverridePending] = useState<number | null>(null);
  const [reloads, setReloads] = useState(0);
  const [instruction, setInstruction] = useState("");
  const [instructionError, setInstructionError] = useState<string | null>(null);
  const [improving, setImproving] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [jobId, setJobId] = useState<number | null>(null);
  const [suggestionKey, setSuggestionKey] = useState(0);
  const { job, error: jobError, cancel } = useJob(jobId);
  const finishedJob = useRef<number | null>(null);

  const reload = () => setReloads((n) => n + 1);

  useEffect(() => {
    let active = true;
    const path = `/skills/${skillId}`;
    apiGet<Skill>(path).then(
      (s) => {
        if (!active) return;
        setSkill(fieldsOf(s));
        setScored({ score: s.score, key: rescoreKey });
        setError(null);
      },
      (e: unknown) => active && setError(message(e, "Could not load the skill.")),
    );
    allPages<Score>(`${path}/scores`, () => active).then(
      (all) => {
        if (!active) return;
        setScores(all);
        setScoresError(null);
      },
      (e: unknown) => {
        if (!active) return;
        setScores(null);
        setScoresError(message(e, "Could not load the score history."));
      },
    );
    // The server pages the postings of one run, 50 at a time; read them all.
    allPages<Posting>(`${path}/evidence`, () => active).then(
      (ev) => {
        if (!active) return;
        setEvidence(ev);
        setEvidenceError(null);
      },
      (e: unknown) => {
        if (!active) return;
        setEvidence(null);
        setEvidenceError(message(e, "Could not load the evidence."));
      },
    );
    return () => {
      active = false;
    };
  }, [skillId, reloads, rescoreKey]);

  // A finished improve job may have left a suggestion; load the list once per job.
  useEffect(() => {
    if (!job || isActive(job) || finishedJob.current === job.id) return;
    finishedJob.current = job.id;
    setSuggestionKey((n) => n + 1);
  }, [job]);

  const latest = scored?.score ?? null;
  // Fresh: the score on screen was read for the latest finished run.
  const fresh = scored?.key === rescoreKey;
  const editState: FormState | null = !edit
    ? null
    : edit.pending
      ? "saving"
      : edit.theirs || (skill && edit.base.version !== skill.version)
        ? "stale"
        : "editable";
  const overrideState: FormState =
    overridePending !== null
      ? "saving"
      : !fresh
        ? "loading"
        : draft && (draft.theirs || !sameScore(draft.base, latest))
          ? "stale"
          : "editable";
  // A draft started on an older run can be moved to the latest one, by a click.
  const olderRun = fresh && draft && latest && draft.base.run !== latest.run ? latest : null;
  // Typing is possible only while editable, so the first keystroke always fixes the draft's base.
  const changeDraft = (field: "total" | "reason", value: string) => {
    if (overrideState !== "editable" || !latest) return;
    setDraft((d) => ({
      ...(d ?? { id: ++drafts.current, total: shownTotal(latest), reason: "", base: latest }),
      [field]: value,
    }));
  };
  const staleText = !draft
    ? ""
    : draft.theirs
      ? `${draft.theirs.text} Reload to start again from the current values.`
      : !latest
        ? "This skill is not scored in the latest run, so the draft cannot be saved. Reload discards it."
        : olderRun
          ? `This draft was started for run ${draft.base.run}, and run ${olderRun.run} has finished since. Move it to run ${olderRun.run}, or Reload to start from run ${olderRun.run}'s values.`
          : "The score changed after you started this draft, so it cannot be saved. Reload to start again from the current values.";

  // Runs a write; a 409 goes to the form that sent it, any other failure to an alert.
  // The action applies the server's reply itself, so a form opened before the next read starts from it.
  const write = async (
    action: () => Promise<unknown>,
    fallback: string,
    onConflict: (e: VersionConflictError) => void = (e) => setConflict(e.message),
  ) => {
    setProblem(null);
    setConflict(null);
    try {
      await action();
      reload();
      onChanged();
      return true;
    } catch (e) {
      if (e instanceof VersionConflictError) onConflict(e);
      else setProblem(message(e, fallback));
      return false;
    }
  };

  // A skill reply never moves the screen back to an older version than the one shown.
  const showFields = (next: Fields) => setSkill((s) => (s && s.version > next.version ? s : next));

  const save = async (payload: Record<string, unknown>) => {
    if (!edit || editState !== "editable") return;
    const { id, base } = edit;
    setEdit((e) => (e?.id === id ? { ...e, pending: true } : e));
    const ok = await write(
      async () =>
        showFields(fieldsOf(await apiPatch<Skill>(`/skills/${skillId}`, { version: base.version, ...payload }))),
      "Could not save the skill.",
      (e) =>
        setEdit((x) =>
          x?.id === id ? { ...x, theirs: { fields: fieldsOf(e.current as Skill), text: e.message } } : x,
        ),
    );
    setEdit((x) => (x?.id !== id ? x : ok ? null : { ...x, pending: false }));
  };

  // Reload: the newest values on screen or from the session's own 409 become the new base.
  const reloadEdit = () => {
    if (!edit || !skill) return;
    const theirs = edit.theirs?.fields;
    const newest = theirs && theirs.version > skill.version ? theirs : skill;
    if (newest !== skill) setSkill(newest);
    setEdit({ id: ++sessions.current, base: newest, pending: false });
  };

  // An override reply or 409 sets the score only if it is for the score on screen.
  const replaceScore = (next: Score) => (s: typeof scored) =>
    s && s.score && s.score.run === next.run && s.score.id === next.id ? { ...s, score: next } : s;

  const override = async (total: number | null, reason: string) => {
    if (overrideState !== "editable" || !latest) return;
    // Clear on an untouched form submits the values on screen, as a draft of its own.
    const created = !draft;
    const d = draft ?? { id: ++drafts.current, total: shownTotal(latest), reason: "", base: latest };
    if (created) setDraft(d);
    setOverridePending(d.id);
    const ok = await write(
      async () => {
        const saved = await apiPost<Score>(`/skills/${skillId}/override`, {
          run: d.base.run,
          total,
          reason,
          version: d.base.version,
        });
        setScored(replaceScore(saved));
      },
      "Could not save the override.",
      (e) => setDraft((x) => (x?.id === d.id ? { ...x, theirs: { score: e.current as Score, text: e.message } } : x)),
    );
    // Only the draft that was submitted is cleared; one made just for this submit goes on failure too.
    setDraft((x) => (x?.id === d.id && (ok || (created && !x.theirs)) ? null : x));
    setOverridePending(null);
  };

  const reloadOverride = () => {
    if (draft?.theirs) setScored(replaceScore(draft.theirs.score));
    setDraft(null);
  };

  const improve = async () => {
    if (!skill) return;
    if (!instruction.trim()) {
      setInstructionError("Write an instruction first.");
      return;
    }
    setInstructionError(null);
    setImproving(true);
    await write(async () => {
      const started = await apiPost<{ id?: number; job?: number }>(`/skills/${skillId}/improve`, {
        instruction: instruction.trim(),
        version: skill.version,
      });
      setJobId(started.job ?? started.id ?? null);
    }, "Could not start the improvement.");
    setImproving(false);
  };

  if (!skill) {
    return (
      <>
        {error ? <p role="alert">{error}</p> : <p className="loading">Loading skill…</p>}
        <Link to={backTo}>Back to skills</Link>
      </>
    );
  }

  return (
    <div className="stack">
      <p>
        <Link to={backTo}>Back to skills</Link>
      </p>
      {error && <p role="alert">{error}</p>}
      {problem && <p role="alert">{problem}</p>}
      {conflict && (
        <ConflictNotice
          message={conflict}
          onReload={() => {
            setConflict(null);
            reload();
          }}
        />
      )}
      <section aria-labelledby="skill-heading" className="panel">
        <h2 id="skill-heading">{skill.name}</h2>
        <dl>
          <dt>Key</dt>
          <dd>{skill.key}</dd>
          <dt>Status</dt>
          <dd>
            <StatusBadge status={skill.status} />
          </dd>
          <dt>Description</dt>
          <dd>{skill.description || NOT_SET}</dd>
          <dt>Aliases</dt>
          <dd>
            {skill.aliases.length ? (
              <ul>
                {skill.aliases.map((a, i) => (
                  <li key={i}>{a}</li>
                ))}
              </ul>
            ) : (
              NOT_SET
            )}
          </dd>
          <dt>Expert</dt>
          <dd>{skill.expert == null ? NOT_SET : String(skill.expert)}</dd>
          <dt>Dimension</dt>
          <dd>{labelOf(DIMENSIONS, skill.dimension)}</dd>
          <dt>Target level</dt>
          <dd>{labelOf(LEVELS, skill.target_level)}</dd>
          <dt>Target depth</dt>
          <dd>{labelOf(DEPTHS, skill.target_depth)}</dd>
          <dt>Actions</dt>
          <dd>{skill.actions?.length ? skill.actions.map((a) => labelOf(ACTIONS, a)).join(", ") : NOT_SET}</dd>
        </dl>
        {edit && editState === "stale" && (
          <ConflictNotice
            message={`${edit.theirs ? `${edit.theirs.text} ` : ""}This skill changed after you started editing (now version ${Math.max(skill.version, edit.theirs?.fields.version ?? 0)}). Your draft is kept but cannot be saved: Reload to start again from the current values, or Cancel.`}
            onReload={reloadEdit}
          />
        )}
        {edit ? (
          <SkillForm
            key={edit.id}
            skill={edit.base}
            submitLabel="Save skill"
            onSubmit={save}
            onCancel={() => setEdit(null)}
            locked={editState !== "editable"}
          />
        ) : (
          <button type="button" onClick={() => setEdit({ id: ++sessions.current, base: skill, pending: false })}>
            Edit
          </button>
        )}
      </section>

      <section aria-labelledby="override-heading" className="panel">
        <h2 id="override-heading">Override the total</h2>
        {latest ? (
          <p>
            Computed total {fmt(latest.total)}
            {latest.override_total != null ? `, override ${fmt(latest.override_total)}` : ", no override"}
          </p>
        ) : (
          <p>Not scored yet.</p>
        )}
        {overrideState === "loading" && (latest || draft) && (
          <p>
            {error
              ? "The score could not be reloaded, so the override is locked. "
              : "Loading the score of the finished run; the override is locked until it arrives. "}
            {error && (
              <button type="button" onClick={reload}>
                Reload the score
              </button>
            )}
          </p>
        )}
        {overrideState === "stale" && <ConflictNotice message={staleText} onReload={reloadOverride} />}
        {olderRun && (
          <p>
            <button
              type="button"
              disabled={overrideState !== "stale"}
              onClick={() => setDraft((d) => d && { ...d, base: olderRun, theirs: undefined })}
            >
              Use this draft for run {olderRun.run}
            </button>
          </p>
        )}
        {(latest || draft) && (
          <OverrideForm
            draft={draft}
            current={latest}
            state={overrideState}
            onChange={changeDraft}
            onSave={(total, reason) => void override(total, reason)}
          />
        )}
      </section>

      {scoresError && <p role="alert">{scoresError}</p>}
      {scores &&
        (scores.length ? (
          <Table caption="Score history" columns={HISTORY_COLUMNS}>
            {scores.map((s) => (
              <tr key={s.run}>
                <td className="num">{s.run}</td>
                <td>
                  <time dateTime={s.scored_at}>{new Date(s.scored_at).toLocaleDateString()}</time>
                </td>
                <td className="num">{fmt(s.total)}</td>
                <td className="num">{s.override_total == null ? DASH : fmt(s.override_total)}</td>
                <td>{s.override_reason || DASH}</td>
                <td className="num">{fmt(s.demand)}</td>
                <td className="num">{`${fmt(s.growth)} (${s.growth_label})`}</td>
                <td className="num">{fmt(s.gap)}</td>
                <td className="num">{fmt(s.expert)}</td>
                <td className="num">{s.rank}</td>
              </tr>
            ))}
          </Table>
        ) : (
          <EmptyState title="No scores yet">Start a run to score this skill.</EmptyState>
        ))}

      <section aria-labelledby="evidence-heading" className="panel">
        <h2 id="evidence-heading">Evidence</h2>
        {evidenceError && <p role="alert">{evidenceError}</p>}
        {evidence && evidence.length === 0 && <p>No postings for this skill yet.</p>}
        <ul>
          {evidence?.map((p) => (
            <li key={p.id}>
              <a href={p.url} target="_blank" rel="noopener noreferrer">
                {p.title}
              </a>
              {p.company && (
                <>
                  {" — "}
                  <span>{p.company}</span>
                </>
              )}
            </li>
          ))}
        </ul>
      </section>

      {departmentId !== undefined && <SkillCoverage skillId={skillId} departmentId={departmentId} coverageKey={coverageKey} />}

      <section aria-labelledby="improve-heading" className="panel">
        <h2 id="improve-heading">Improve with AI</h2>
        {/* Locked while the start is out, so the instruction sent is the one on screen. */}
        <fieldset className="form-lock stack" disabled={improving}>
          <Field
            label="Instruction"
            hint="What should change, for example: make the description shorter."
            error={instructionError ?? undefined}
          >
            <textarea value={instruction} onChange={(e) => setInstruction(e.target.value)} rows={3} maxLength={2000} />
          </Field>
          <button type="button" onClick={() => void improve()}>
            Improve with AI
          </button>
        </fieldset>
        {jobError && <p role="alert">{jobError}</p>}
        {job && (
          <JobProgress
            job={job}
            label="Improve progress"
            cancelling={cancelling}
            onCancel={() => {
              if (cancelling) return;
              setCancelling(true);
              cancel().then(
                () => setCancelling(false),
                (e: unknown) => {
                  setCancelling(false);
                  setProblem(message(e, "Could not cancel the improvement."));
                },
              );
            }}
          />
        )}
      </section>

      <SuggestionPanel
        itemType="skill"
        itemId={skill.id}
        version={skill.version}
        current={{
          name: skill.name,
          aliases: skill.aliases,
          description: skill.description,
        }}
        labels={SUGGESTION_LABELS}
        actionBase={`/skills/${skill.id}/suggestions`}
        reloadKey={suggestionKey}
        onApplied={() => {
          reload();
          onChanged();
        }}
        onConflict={reload}
      />
    </div>
  );
}
