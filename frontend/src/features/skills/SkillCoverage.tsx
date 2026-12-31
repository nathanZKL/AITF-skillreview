import { useEffect, useState } from "react";
import { ApiError, VersionConflictError, apiPatch } from "../../api/client";
import { ConflictNotice } from "../../components/ConflictNotice";
import { EmptyState } from "../../components/EmptyState";
import { Field } from "../../components/Field";
import { COVERAGE_LABELS, CoverageDetails } from "./CoverageDetails";
import { allPages } from "./paging";
import type { Coverage, CoverageStatus } from "./types";

const SETTABLE: CoverageStatus[] = ["covered", "needs verification", "potential gap"];
const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);
const draftOf = (r: Coverage) => ({
  status: SETTABLE.includes(r.status) ? r.status : "",
  note: r.note,
});

/** One row's form. A save sends the version the person saw; a 409 locks it until Reload. */
function RowForm({ row, onSaved }: { row: Coverage; onSaved: (r: Coverage) => void }) {
  const [base, setBase] = useState(row);
  const [draft, setDraft] = useState(draftOf(row));
  const [pending, setPending] = useState(false);
  const [theirs, setTheirs] = useState<{ row: Coverage; text: string } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const dirty = draft.status !== draftOf(base).status || draft.note !== base.note;
  const lock = pending || theirs !== null;

  const save = async () => {
    if (lock || !draft.status || !dirty) return;
    setProblem(null);
    setPending(true);
    try {
      const saved = await apiPatch<Coverage>(`/coverage/${base.id}`, { ...draft, version: base.version });
      setBase(saved);
      setDraft(draftOf(saved));
      onSaved(saved);
    } catch (e) {
      if (e instanceof VersionConflictError) setTheirs({ row: e.current as Coverage, text: e.message });
      else setProblem(message(e, "Could not save the status."));
    } finally {
      setPending(false);
    }
  };

  const reload = () => {
    if (!theirs) return;
    setBase(theirs.row);
    setDraft(draftOf(theirs.row));
    setTheirs(null);
    onSaved(theirs.row);
  };

  return (
    <>
      {theirs && <ConflictNotice message={`${theirs.text} Your draft is kept but cannot be saved.`} onReload={reload} />}
      {problem && <p role="alert">{problem}</p>}
      <fieldset className="form-lock stack" disabled={lock}>
        <div className="field-row">
          <Field label="Status">
            <select
              value={draft.status}
              onChange={(e) => setDraft((d) => ({ ...d, status: e.target.value as CoverageStatus }))}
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
            <input value={draft.note} onChange={(e) => setDraft((d) => ({ ...d, note: e.target.value }))} />
          </Field>
        </div>
        <div>
          <button type="button" disabled={!draft.status || !dirty} onClick={() => void save()}>
            Save status
          </button>
        </div>
      </fieldset>
    </>
  );
}

type Loaded = { path: string; rows: Coverage[] | null; error: string | null };

export function SkillCoverage({ skillId, departmentId }: { skillId: number; departmentId: number }) {
  const path = `/coverage?department=${departmentId}&skill=${skillId}`;
  const [loaded, setLoaded] = useState<Loaded | null>(null);

  useEffect(() => {
    let active = true;
    allPages<Coverage>(path, () => active).then(
      (rows) => active && setLoaded({ path, rows, error: null }),
      (e: unknown) => active && setLoaded({ path, rows: null, error: message(e, "Could not load the courses.") }),
    );
    return () => {
      active = false;
    };
  }, [path]);

  // A reply for another skill finds a different path here and changes nothing.
  const replaceRow = (next: Coverage) =>
    setLoaded((cur) =>
      cur?.path === path && cur.rows
        ? { ...cur, rows: cur.rows.map((r) => (r.id === next.id && r.version <= next.version ? next : r)) }
        : cur,
    );

  const now = loaded?.path === path ? loaded : null;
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
