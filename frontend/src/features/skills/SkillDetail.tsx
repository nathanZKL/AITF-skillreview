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
import { SkillForm } from "./SkillForm";
import {
  ACTIONS,
  DEPTHS,
  DIMENSIONS,
  LEVELS,
  NOT_SET,
  labelOf,
  type Posting,
  type Score,
  type Skill,
} from "./types";

type Props = {
  skillId: number;
  /** Where "Back to skills" goes; keeps the department. */
  backTo: string;
  /** Called after a write, so the list behind the detail can refresh. */
  onChanged: () => void;
  /** Change it when a run has finished, so the score, history and evidence are read again. */
  rescoreKey?: number;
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
const SUGGESTION_LABELS = { name: "Name", aliases: "Aliases", description: "Description" };
const DASH = "—";
const fmt = (n: number) => n.toFixed(2);
const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);
type Form = "edit" | "override";

function OverrideForm({
  score,
  disabled,
  onSave,
}: {
  score: Score;
  /** True while the score shown may be older than the last finished run. */
  disabled: boolean;
  /** Receives the score the draft started from, so a concurrent change is refused by the server. */
  onSave: (base: Score, total: number | null, reason: string) => Promise<void>;
}) {
  const [total, setTotal] = useState(score.override_total == null ? "" : String(score.override_total));
  const [reason, setReason] = useState("");
  const [errors, setErrors] = useState<{ total?: string; reason?: string }>({});
  const [saving, setSaving] = useState(false);
  // The score this draft started from. Only a newer run moves it; a refresh of the same run does not.
  const [base, setBase] = useState(score);
  if (score.run !== base.run) setBase(score);
  const has = base.override_total != null;

  // One request at a time, so a second click cannot send the same version twice.
  const send = async (value: number | null, why: string) => {
    setSaving(true);
    try {
      await onSave(base, value, why);
    } finally {
      setSaving(false);
    }
  };

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (disabled) return;
    const value = total.trim() === "" ? NaN : Number(total);
    const problems: typeof errors = {};
    if (!(value >= 0 && value <= 1)) problems.total = "Enter a total between 0 and 1.";
    if (!reason.trim()) problems.reason = "Give a reason for the override.";
    setErrors(problems);
    if (problems.total || problems.reason) return;
    await send(value, reason.trim());
  };

  return (
    <form onSubmit={(e) => void save(e)} className="stack" noValidate>
      <Field label="Override total" hint="0 to 1. The computed total is kept." error={errors.total}>
        <input value={total} onChange={(e) => setTotal(e.target.value)} inputMode="decimal" />
      </Field>
      <Field label="Override reason" error={errors.reason}>
        <input value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <div className="field-row">
        <button type="submit" className="button-primary" disabled={saving || disabled}>
          Save override
        </button>
        <button type="button" disabled={!has || saving || disabled} onClick={() => void send(null, reason.trim())}>
          Clear override
        </button>
      </div>
    </form>
  );
}

export function SkillDetail({ skillId, backTo, onChanged, rescoreKey = 0 }: Props) {
  const [skill, setSkill] = useState<Skill | null>(null);
  const [scores, setScores] = useState<Score[] | null>(null);
  const [evidence, setEvidence] = useState<Posting[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // A failed request is its own message; it must never look like an empty list.
  const [scoresError, setScoresError] = useState<string | null>(null);
  const [evidenceError, setEvidenceError] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [conflict, setConflict] = useState<{ text: string; forms: Form[] } | null>(null);
  const [editing, setEditing] = useState(false);
  // The skill the edit form started from. Its version is the one a save sends, whatever refreshed since.
  const [editBase, setEditBase] = useState<Skill | null>(null);
  // Changing a key starts the form again from the values it was given.
  const [editKey, setEditKey] = useState(0);
  const [overrideKey, setOverrideKey] = useState(0);
  // Forms to start again once the next skill read lands: set by Reload and by a save, never by a refresh.
  const resetForms = useRef({ edit: false, override: false });
  // The rescoreKey the skill on screen was read for; behind it, the shown score may be out of date.
  const [loadedKey, setLoadedKey] = useState<number | null>(null);
  const [reloads, setReloads] = useState(0);
  const [instruction, setInstruction] = useState("");
  const [instructionError, setInstructionError] = useState<string | null>(null);
  const [improving, setImproving] = useState(false);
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
        setSkill(s);
        setLoadedKey(rescoreKey);
        setError(null);
        if (resetForms.current.edit) {
          setEditBase(s);
          setEditKey((n) => n + 1);
        }
        if (resetForms.current.override) setOverrideKey((n) => n + 1);
        resetForms.current = { edit: false, override: false };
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

  // Runs a write; a stale version shows the conflict notice, any other failure an alert.
  // `forms` start again from the new values after a successful write, or when Reload follows a conflict.
  const write = async (action: () => Promise<unknown>, fallback: string, forms: Form[] = []) => {
    setProblem(null);
    setConflict(null);
    try {
      await action();
      for (const f of forms) resetForms.current[f] = true;
      reload();
      onChanged();
      return true;
    } catch (e) {
      if (e instanceof VersionConflictError) setConflict({ text: e.message, forms });
      else setProblem(message(e, fallback));
      return false;
    }
  };

  const save = async (payload: Record<string, unknown>) => {
    if (!editBase) return;
    const ok = await write(
      () => apiPatch(`/skills/${skillId}`, { version: editBase.version, ...payload }),
      "Could not save the skill.",
      ["edit"],
    );
    if (ok) setEditing(false);
  };

  const override = async (base: Score, total: number | null, reason: string) => {
    await write(
      () => apiPost(`/skills/${skillId}/override`, { run: base.run, total, reason, version: base.version ?? 1 }),
      "Could not save the override.",
      ["override"],
    );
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

  const latest = skill.score;
  // A run finished but its score has not been read yet: the one shown is for an older run.
  const stale = loadedKey !== rescoreKey;
  return (
    <div className="stack">
      <p>
        <Link to={backTo}>Back to skills</Link>
      </p>
      {error && <p role="alert">{error}</p>}
      {problem && <p role="alert">{problem}</p>}
      {conflict && (
        <ConflictNotice
          message={conflict.text}
          onReload={() => {
            for (const f of conflict.forms) resetForms.current[f] = true;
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
        {editing && editBase ? (
          <SkillForm key={editKey} skill={editBase} submitLabel="Save skill" onSubmit={save} onCancel={() => setEditing(false)} />
        ) : (
          <button
            type="button"
            onClick={() => {
              setEditBase(skill);
              setEditing(true);
            }}
          >
            Edit
          </button>
        )}
      </section>

      <section aria-labelledby="override-heading" className="panel">
        <h2 id="override-heading">Override the total</h2>
        {latest ? (
          <>
            <p>
              Computed total {fmt(latest.total)}
              {latest.override_total != null ? `, override ${fmt(latest.override_total)}` : ", no override"}
            </p>
            {stale && (
              <p>
                {error ? "The score could not be reloaded, so overrides are off. " : "Loading the score of the finished run. "}
                {error && (
                  <button type="button" onClick={reload}>
                    Reload the score
                  </button>
                )}
              </p>
            )}
            <OverrideForm key={overrideKey} score={latest} disabled={stale} onSave={override} />
          </>
        ) : (
          <p>Not scored yet.</p>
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

      <section aria-labelledby="improve-heading" className="panel">
        <h2 id="improve-heading">Improve with AI</h2>
        <Field label="Instruction" hint="What should change, for example: make the description shorter." error={instructionError ?? undefined}>
          <textarea value={instruction} onChange={(e) => setInstruction(e.target.value)} rows={3} maxLength={2000} />
        </Field>
        <button type="button" disabled={improving} onClick={() => void improve()}>
          Improve with AI
        </button>
        {jobError && <p role="alert">{jobError}</p>}
        {job && <JobProgress job={job} label="Improve progress" onCancel={() => void cancel()} />}
      </section>

      <SuggestionPanel
        itemType="skill"
        itemId={skill.id}
        version={skill.version}
        current={{ name: skill.name, aliases: skill.aliases, description: skill.description }}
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
