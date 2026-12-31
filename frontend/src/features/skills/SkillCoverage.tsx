import { useState, type Dispatch, type SetStateAction } from "react";
import { ApiError, VersionConflictError, apiPatch } from "../../api/client";
import { ConflictNotice } from "../../components/ConflictNotice";
import { EmptyState } from "../../components/EmptyState";
import { Field } from "../../components/Field";
import { COVERAGE_LABELS, CoverageDetails } from "./CoverageDetails";
import type { Coverage, CoverageStatus } from "./types";
import { SnapshotNotices } from "./SnapshotNotices";
import { useCoverageSnapshot } from "./useCoverageSnapshot";

const SETTABLE: CoverageStatus[] = ["covered", "needs verification", "potential gap"];
const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);
type Base = { version: number; current: number | null; status: CoverageStatus | ""; note: string };
type Draft = { base: Base; status: CoverageStatus | ""; note: string };
const baseOf = (r: Coverage): Base => ({
  version: r.version,
  current: r.current_syllabus_id,
  status: SETTABLE.includes(r.status) ? r.status : "",
  note: r.note,
});

/** Sets or (with no value) clears the entry of one row id. */
const put = <T,>(set: Dispatch<SetStateAction<Record<number, T | undefined>>>, id: number, value?: T) =>
  set((cur) => ({ ...cur, [id]: value }));

const LOAD_FAILED = "Could not load the courses.";

function Panel({ path, coverageKey }: { path: string; coverageKey: number }) {
  const { data, status, locked, error, refresh } = useCoverageSnapshot<{ results: Coverage[]; truncated: boolean }>(
    path,
    coverageKey,
    LOAD_FAILED,
  );
  // Drafts sit beside the snapshot by row id: a refresh, or a row that is gone for a while, never
  // destroys one. Each remembers the version it started from and locks when the snapshot moves on.
  const [drafts, setDrafts] = useState<Record<number, Draft | undefined>>({});
  const [pending, setPending] = useState<Record<number, boolean | undefined>>({});
  const [problems, setProblems] = useState<Record<number, string | undefined>>({});
  // One rule for every write control of a row: the snapshot is not ready, the row is being saved,
  // its draft started from an older snapshot, or its course has no current syllabus to save against.
  const isMoved = (row: Coverage) => {
    const have = drafts[row.id];
    return have !== undefined && (row.version !== have.base.version || row.current_syllabus_id !== have.base.current);
  };
  const isOff = (row: Coverage) =>
    locked || pending[row.id] === true || isMoved(row) || row.current_syllabus_id === null;

  const change = (row: Coverage, patch: Partial<Pick<Draft, "status" | "note">>) => {
    const have = drafts[row.id];
    const base = have?.base ?? baseOf(row);
    const next = { status: have?.status ?? base.status, note: have?.note ?? base.note, ...patch };
    put(setProblems, row.id, undefined);
    put(setDrafts, row.id, next.status === base.status && next.note === base.note ? undefined : { ...next, base });
  };

  const save = async (row: Coverage) => {
    const have = drafts[row.id];
    const base = have?.base ?? baseOf(row);
    const status = have?.status ?? base.status;
    if (!status || isOff(row) || base.current === null) return;
    put(setProblems, row.id, undefined);
    put<boolean>(setPending, row.id, true);
    try {
      await apiPatch(`/coverage/${row.id}`, { status, note: have?.note ?? base.note, version: base.version, syllabus: base.current });
      put(setDrafts, row.id, undefined);
      refresh();
    } catch (e) {
      // A 409 is only a signal: the refresh decides what is shown.
      if (e instanceof VersionConflictError) refresh();
      else put(setProblems, row.id, message(e, "Could not save the status."));
    } finally {
      put<boolean>(setPending, row.id, undefined);
    }
  };

  const reload = (row: Coverage) => {
    put(setDrafts, row.id, undefined);
    refresh();
  };

  const rows = data?.results;
  return (
    <section aria-labelledby="coverage-heading" className="panel">
      <h2 id="coverage-heading">Courses</h2>
      <p>
        Only the 26 courses most similar to this skill are checked by the model; the others are shown as not checked.
      </p>
      <SnapshotNotices
        noun="courses"
        loaded={!!data}
        loading={status === "loading"}
        error={error}
        truncatedCount={data?.truncated ? (rows?.length ?? 0) : null}
        onRetry={refresh}
      />
      {rows && rows.length === 0 && <EmptyState title="No course has been matched to this skill yet." />}
      <ul className="stack">
        {rows?.map((row) => {
          const have = drafts[row.id];
          const base = have?.base ?? baseOf(row);
          const status = have?.status ?? base.status;
          const note = have?.note ?? base.note;
          const moved = isMoved(row);
          const writing = pending[row.id] === true;
          const noSyllabus = row.current_syllabus_id === null;
          const off = isOff(row);
          const offConfirm = (row.check_again || row.out_of_date) && row.current_syllabus_id !== null;
          return (
            <li key={row.id}>
              <h3>
                {row.course.code} - {row.course.title}
              </h3>
              <CoverageDetails row={row} />
              {moved && (
                <ConflictNotice
                  message="This course was updated while you were editing. Your draft is kept but cannot be saved."
                  disabled={locked || writing}
                  onReload={() => reload(row)}
                />
              )}
              {problems[row.id] && <p role="alert">{problems[row.id]}</p>}
              {noSyllabus && <p>This course has no current syllabus, so its status cannot be set.</p>}
              <fieldset className="form-lock stack" disabled={off}>
                <div className="field-row">
                  <Field label="Status">
                    <select value={status} onChange={(e) => change(row, { status: e.target.value as CoverageStatus })}>
                      <option value="">Choose a status</option>
                      {SETTABLE.map((s) => (
                        <option key={s} value={s}>
                          {COVERAGE_LABELS[s]}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Note">
                    <input value={note} onChange={(e) => change(row, { note: e.target.value })} />
                  </Field>
                </div>
                <div>
                  <button type="button" disabled={off || !status || !have} onClick={() => void save(row)}>
                    Save status
                  </button>
                  {offConfirm && (
                    <button type="button" disabled={off || !status} onClick={() => void save(row)}>
                      Confirm against the current syllabus
                    </button>
                  )}
                </div>
              </fieldset>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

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
  return <Panel key={path} path={path} coverageKey={coverageKey} />;
}
