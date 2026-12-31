import { useState } from "react";
import { ApiError, VersionConflictError, apiPatch } from "../../api/client";
import { ConflictNotice } from "../../components/ConflictNotice";
import { EmptyState } from "../../components/EmptyState";
import { Field } from "../../components/Field";
import { COVERAGE_LABELS, CoverageDetails } from "./CoverageDetails";
import type { Coverage, CoverageStatus } from "./types";
import { useCoverageList } from "./useCoverageList";

const SETTABLE: CoverageStatus[] = ["covered", "needs verification", "potential gap"];
const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);
type Draft = { status: CoverageStatus | ""; note: string };
const draftOf = (r: Coverage): Draft => ({
  status: SETTABLE.includes(r.status) ? r.status : "",
  note: r.note,
});

/**
 * One row's form. A save sends the version and syllabus the reviewer saw. While a draft is unsaved
 * the row it started from is kept; if the server row moves on meanwhile (a 409 or a re-read), the
 * form shows the notice and stays locked until Reload. Without a draft it follows the server row.
 */
function RowForm({ row, onSaved }: { row: Coverage; onSaved: (r: Coverage) => void }) {
  const [edit, setEdit] = useState<{ base: Coverage; draft: Draft } | null>(null);
  const [pending, setPending] = useState(false);
  const [theirs, setTheirs] = useState<{ row: Coverage; text: string } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const dirty = edit !== null && (edit.draft.status !== draftOf(edit.base).status || edit.draft.note !== edit.base.note);
  const base = dirty ? edit.base : row;
  const draft = dirty ? edit.draft : draftOf(row);
  const moved = dirty && (row.version !== base.version || row.current_syllabus_id !== base.current_syllabus_id);
  const incoming = theirs ? theirs : moved ? { row, text: "This course was updated while you were editing." } : null;
  const lock = pending || incoming !== null;
  const reconfirm = row.check_again || row.out_of_date;

  const change = (patch: Partial<Draft>) => setEdit({ base, draft: { ...draft, ...patch } });

  const save = async () => {
    if (lock || !draft.status) return;
    setProblem(null);
    setPending(true);
    try {
      const saved = await apiPatch<Coverage>(`/coverage/${base.id}`, {
        ...draft,
        version: base.version,
        syllabus: base.current_syllabus_id,
      });
      setEdit(null);
      onSaved(saved);
    } catch (e) {
      if (e instanceof VersionConflictError) setTheirs({ row: e.current as Coverage, text: e.message });
      else setProblem(message(e, "Could not save the status."));
    } finally {
      setPending(false);
    }
  };

  const reload = () => {
    if (!incoming) return;
    setEdit(null);
    setTheirs(null);
    onSaved(incoming.row);
  };

  return (
    <>
      {incoming && <ConflictNotice message={`${incoming.text} Your draft is kept but cannot be saved.`} onReload={reload} />}
      {problem && <p role="alert">{problem}</p>}
      <fieldset className="form-lock stack" disabled={lock}>
        <div className="field-row">
          <Field label="Status">
            <select
              value={draft.status}
              onChange={(e) => change({ status: e.target.value as CoverageStatus })}
            >
              <option value="">Choose a status</option>
              {SETTABLE.map((s) => (
                <option key={s} value={s}>
                  {COVERAGE_LABELS[s]}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Note">
            <input value={draft.note} onChange={(e) => change({ note: e.target.value })} />
          </Field>
        </div>
        <div>
          <button type="button" disabled={!draft.status || !dirty} onClick={() => void save()}>
            Save status
          </button>
          {reconfirm && (
            <button type="button" disabled={!draft.status} onClick={() => void save()}>
              Confirm against the current syllabus
            </button>
          )}
        </div>
      </fieldset>
    </>
  );
}

const LOAD_FAILED = "Could not load the courses.";

/** `coverageKey` changes when a coverage job ended: the rows are read again, drafts are kept. */
export function SkillCoverage({
  skillId,
  departmentId,
  coverageKey = 0,
}: {
  skillId: number;
  departmentId: number;
  coverageKey?: number;
}) {
  const path = `/coverage?department=${departmentId}&skill=${skillId}`;
  const { now, replaceRow } = useCoverageList(path, coverageKey, LOAD_FAILED);

  return (
    <section aria-labelledby="coverage-heading" className="panel">
      <h2 id="coverage-heading">Courses</h2>
      <p>
        Only the 26 courses most similar to this skill are checked by the model; the others are shown as not checked.
      </p>
      {!now && <p className="loading">Loading courses…</p>}
      {now?.error && <p className="notice" aria-live="polite">{now.error}</p>}
      {now?.rows && now.rows.length === 0 && (
        <EmptyState title="No course has been matched to this skill yet." />
      )}
      <ul className="stack">
        {now?.rows?.map((r) => (
          <li key={r.id}>
            <h3>
              {r.course.code} - {r.course.title}
            </h3>
            <CoverageDetails row={r} />
            <RowForm row={r} onSaved={replaceRow} />
          </li>
        ))}
      </ul>
    </section>
  );
}
