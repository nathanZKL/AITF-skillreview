import { useEffect, useRef, useState } from "react";
import { ApiError, VersionConflictError, apiGet, apiPatch, apiPost, apiUpload } from "../../api/client";
import { isActive, useJob } from "../../api/useJob";
import { usePaged } from "../../api/usePaged";
import { useDepartment } from "../../app/department";
import { ConflictNotice } from "../../components/ConflictNotice";
import { DepartmentSelect } from "../../components/DepartmentSelect";
import { Dialog } from "../../components/Dialog";
import { EmptyState } from "../../components/EmptyState";
import { Field } from "../../components/Field";
import { JobProgress } from "../../components/JobProgress";
import { Page } from "../../components/Page";
import { StatusBadge } from "../../components/StatusBadge";
import { Table } from "../../components/Table";
import { CourseSkills } from "./CourseSkills";
import type { Course, Syllabus, SyllabusDetail } from "./types";

const MAX_BYTES = 25 * 1024 * 1024;
const EXTENSIONS = [".pdf", ".docx", ".odt", ".doc"];
const COLUMNS = [
  { label: "File" },
  { label: "Course" },
  { label: "Term" },
  { label: "Status" },
  { label: "Current" },
  { label: "Uploaded" },
  { label: "Actions" },
];

const message = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);
// Field errors arrive in details as well as in the message.
function apiMessage(e: unknown, fallback: string) {
  if (!(e instanceof ApiError)) return fallback;
  const fields = e.details && typeof e.details === "object" ? Object.values(e.details).flat() : [];
  return [e.message, ...fields].join(" ");
}

/** The reason the file cannot be uploaded, or null when it can. */
function rejection(f: File): string | null {
  const name = f.name.toLowerCase();
  if (!EXTENSIONS.some((ext) => name.endsWith(ext))) return "Only .pdf, .docx, .odt or .doc files are accepted.";
  if (f.size > MAX_BYTES) return "The file is larger than 25 MB.";
  return null;
}

type FileStatus = { name: string; text: string };

/** False once the component is gone, so a late reply changes nothing on screen. */
function useMounted() {
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  return mounted;
}

function UploadPanel({
  departmentId,
  onDone,
}: {
  departmentId: number;
  onDone: () => void;
}) {
  const [files, setFiles] = useState<File[]>([]);
  const [statuses, setStatuses] = useState<FileStatus[]>([]);
  const [busy, setBusy] = useState(false);
  const [inputKey, setInputKey] = useState(0);
  const mounted = useMounted();

  const upload = async () => {
    const batch = files;
    const set = (i: number, text: string) =>
      setStatuses((cur) => cur.map((s, n) => (n === i ? { ...s, text } : s)));
    setBusy(true);
    setStatuses(batch.map((f) => ({ name: f.name, text: rejection(f) ?? "waiting" })));
    for (const [i, f] of batch.entries()) {
      // Leaving the page or its department ends the batch.
      if (!mounted.current) return;
      if (rejection(f)) continue;
      set(i, "uploading");
      const form = new FormData();
      form.append("department", String(departmentId));
      form.append("file", f);
      try {
        const created = await apiUpload<Syllabus & { duplicate: boolean }>("/syllabi", form);
        set(i, created.duplicate ? "already uploaded" : "uploaded");
      } catch (e) {
        set(i, message(e, "Upload failed."));
      }
    }
    if (!mounted.current) return;
    setBusy(false);
    setFiles([]);
    setInputKey((n) => n + 1);
    onDone();
  };

  return (
    <section aria-labelledby="upload-heading" className="panel">
      <h2 id="upload-heading">Upload syllabi</h2>
      <Field label="Syllabus files" hint="PDF, DOCX or ODT, up to 25 MB each.">
        <input
          key={inputKey}
          type="file"
          multiple
          accept={EXTENSIONS.join(",")}
          onChange={(e) => setFiles([...(e.target.files ?? [])])}
        />
      </Field>
      <p>
        <button
          type="button"
          className="button-primary"
          disabled={busy || files.length === 0}
          onClick={() => void upload()}
        >
          Upload
        </button>
      </p>
      <div role="status" aria-label="Upload status">
        {statuses.length > 0 && (
          <ul>
            {statuses.map((s, i) => (
              <li key={i}>{`${s.name}: ${s.text}`}</li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

function EditDialog({
  syllabus,
  departmentId,
  onClose,
  onSaved,
  onReload,
}: {
  syllabus: Syllabus;
  departmentId: number;
  onClose: () => void;
  onSaved: () => void;
  onReload: () => void;
}) {
  const [courses, setCourses] = useState<Course[] | null>(null);
  // What the user last saw from the server; a 409 followed by Reload replaces it.
  const [base, setBase] = useState<Syllabus>(syllabus);
  const [choice, setChoice] = useState(syllabus.course ? String(syllabus.course.id) : "");
  const [code, setCode] = useState("");
  const [title, setTitle] = useState("");
  const [term, setTerm] = useState(syllabus.term);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState<Syllabus | null>(null);
  const [saving, setSaving] = useState(false);
  // Bumped on Reload, so a course another person created is listed too.
  const [coursesLoad, setCoursesLoad] = useState(0);
  // Closing the dialog or opening another one ends this edit; its replies are dropped.
  const mounted = useMounted();

  useEffect(() => {
    let active = true;
    apiGet<Course[]>(`/courses?department=${departmentId}`).then(
      (list) => active && setCourses(list),
      (e: unknown) => active && setError(message(e, "Could not load the courses.")),
    );
    return () => {
      active = false;
    };
  }, [departmentId, coursesLoad]);

  const courseChanged = choice === "new" || (choice !== "" && Number(choice) !== base.course?.id);
  const dirty = courseChanged || term !== base.term;

  const save = async () => {
    setError(null);
    setConflict(null);
    setSaving(true);
    try {
      let courseId = courseChanged ? Number(choice) : undefined;
      if (choice === "new") {
        const created = await apiPost<Course>("/courses", { department: departmentId, code, title });
        if (!mounted.current) return;
        // Selected from here on, so a retry after a failed PATCH does not create it twice.
        setCourses((cur) => [...(cur ?? []), created]);
        setChoice(String(created.id));
        courseId = created.id;
      }
      await apiPatch<SyllabusDetail>(`/syllabi/${syllabus.id}`, {
        version: base.version,
        ...(courseId !== undefined && { course: courseId }),
        ...(term !== base.term && { term }),
      });
      if (mounted.current) onSaved();
    } catch (e) {
      if (e instanceof VersionConflictError) {
        setConflict((e.current as Syllabus | undefined) ?? base);
      } else setError(apiMessage(e, "Could not save."));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open title={`Edit ${syllabus.filename}`} onClose={onClose}>
      <Field label="Course">
        <select value={choice} disabled={courses === null} onChange={(e) => setChoice(e.target.value)}>
          <option value="">Choose a course</option>
          {(courses ?? []).map((c) => (
            <option key={c.id} value={c.id}>
              {c.code} - {c.title}
            </option>
          ))}
          <option value="new">Create a new course</option>
        </select>
      </Field>
      {choice === "new" && (
        <div className="field-row">
          <Field label="Course code" hint="Like CSCI 1301.">
            <input value={code} onChange={(e) => setCode(e.target.value)} />
          </Field>
          <Field label="Course title">
            <input value={title} onChange={(e) => setTitle(e.target.value)} />
          </Field>
        </div>
      )}
      <Field label="Term (optional)" hint="Like 2025-fall, 2026-spring or 2026-summer. Leave empty for none.">
        <input value={term} onChange={(e) => setTerm(e.target.value)} />
      </Field>
      {error && <p role="alert">{error}</p>}
      {conflict !== null && (
        <ConflictNotice
          message="Another person changed this syllabus."
          onReload={() => {
            // Show the other edit and start from it; Save waits for a new change.
            setBase(conflict);
            setChoice(conflict.course ? String(conflict.course.id) : "");
            setTerm(conflict.term);
            setConflict(null);
            setCoursesLoad((n) => n + 1);
            onReload();
          }}
        />
      )}
      <p>
        <button type="button" className="button-primary" disabled={!dirty || saving} onClick={() => void save()}>
          Save
        </button>
      </p>
    </Dialog>
  );
}

/** Shows the row as the list has it now, and loads it again when its version changes. */
function ViewDialog({ syllabus, currentId, onClose }: { syllabus: Syllabus; currentId: number | null; onClose: () => void }) {
  const [detail, setDetail] = useState<SyllabusDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    // What was shown stays until the new version arrives, or with the error if it does not.
    apiGet<SyllabusDetail>(`/syllabi/${syllabus.id}`).then(
      (d) => {
        if (!active) return;
        setDetail(d);
        setError(null);
      },
      (e: unknown) => active && setError(message(e, "Could not load the syllabus.")),
    );
    return () => {
      active = false;
    };
  }, [syllabus.id, syllabus.version]);

  return (
    <Dialog open title={syllabus.filename} onClose={onClose}>
      {error && <p role="alert">{error}</p>}
      {!detail && !error && <p className="loading">Loading the text…</p>}
      {detail && (
        <>
          <p>
            {detail.course ? `${detail.course.code} - ${detail.course.title}` : "No course"}
            {detail.term && `, ${detail.term}`}. {detail.passage_count} passages.{" "}
            <a href={`/api/v2/syllabi/${detail.id}/file`} download>
              Download original file
            </a>
          </p>
          {/* Focusable so keyboard users can scroll it. */}
          <pre
            aria-label="Parsed text"
            tabIndex={0}
            style={{ whiteSpace: "pre-wrap", maxHeight: "50vh", overflow: "auto" }}
          >
            {detail.text}
          </pre>
          {!detail.text && <p>No text was extracted from this file.</p>}
          {detail.course && <CourseSkills courseId={detail.course.id} departmentId={detail.department} refreshKey={`${syllabus.id}:${syllabus.version}:${currentId}`} />}
        </>
      )}
    </Dialog>
  );
}

function SyllabusRow({
  s,
  onEdit,
  onView,
  onRetry,
  onFinished,
}: {
  s: Syllabus;
  onEdit: () => void;
  onView: () => void;
  onRetry: () => void;
  onFinished: () => void;
}) {
  const following = (s.status === "uploaded" || s.status === "parsing") && s.job !== null;
  const { job, cancel } = useJob(following ? s.job : null);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const fired = useRef<number | null>(null);
  // Its job ended without finishing it: show it failed, as the server does after a reload.
  // A succeeded job is only the list catching up, never a failure.
  const stranded = following && job !== null && (job.status === "failed" || job.status === "cancelled");
  const status = stranded ? "failed" : s.status;
  const reason = stranded
    ? job.status === "cancelled"
      ? "Indexing was cancelled before it finished. Try again."
      : "Indexing stopped before it finished. Try again."
    : s.message;

  useEffect(() => {
    // Once per job: the reloaded row may briefly still show the old status.
    if (job && !isActive(job) && fired.current !== job.id) {
      fired.current = job.id;
      onFinished();
    }
  }, [job, onFinished]);

  return (
    <tr>
      <td>{s.filename}</td>
      <td>{s.course ? `${s.course.code} - ${s.course.title}` : "No course"}</td>
      <td>{s.term || "—"}</td>
      <td>
        <StatusBadge status={status} />
        {reason && <p>{reason}</p>}
        {following && job && !stranded && (
          <JobProgress
            job={job}
            label={`Progress of ${s.filename}`}
            onCancel={() => cancel().catch((e: unknown) => setCancelError(message(e, "Could not cancel.")))}
          />
        )}
        {cancelError && <p role="alert">{cancelError}</p>}
      </td>
      <td>{s.is_current ? "Current" : "—"}</td>
      <td>
        <time dateTime={s.uploaded_at}>{new Date(s.uploaded_at).toLocaleDateString()}</time>
      </td>
      <td>
        <button type="button" onClick={onView}>
          View
        </button>{" "}
        <button type="button" onClick={onEdit}>
          Edit
        </button>
        {status === "failed" && (
          <>
            {" "}
            <button type="button" onClick={onRetry}>
              Try again
            </button>
          </>
        )}
      </td>
    </tr>
  );
}

export function SyllabiPage() {
  const { departmentId } = useDepartment();
  return (
    <Page title="Syllabi" description="Course syllabi and the skills they teach." actions={<DepartmentSelect />}>
      {/* Keyed, so a department change drops every dialog, draft, notice and pending reply. */}
      {departmentId !== undefined && <DepartmentSyllabi key={departmentId} departmentId={departmentId} />}
    </Page>
  );
}

function DepartmentSyllabi({ departmentId }: { departmentId: number }) {
  const list = usePaged<Syllabus>(`/syllabi?department=${departmentId}`);
  const [editing, setEditing] = useState<Syllabus | null>(null);
  const [viewing, setViewing] = useState<Syllabus | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const { reload } = list;

  const retry = async (s: Syllabus) => {
    setError(null);
    setConflict(false);
    setNotice(null);
    try {
      await apiPost(`/syllabi/${s.id}/retry`, { version: s.version });
      setNotice(`Trying ${s.filename} again.`);
      reload();
    } catch (e) {
      if (e instanceof VersionConflictError) setConflict(true);
      else setError(apiMessage(e, "Could not try again."));
    }
  };

  const results = list.data?.results ?? [];
  const viewed = viewing && (results.find((r) => r.id === viewing.id) ?? viewing);
  return (
    <>
      <UploadPanel departmentId={departmentId} onDone={reload} />
      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert">{error}</p>}
      {list.error && <p role="alert">{list.error}</p>}
      {conflict && (
        <ConflictNotice
          message="Another person changed this syllabus."
          onReload={() => {
            setConflict(false);
            reload();
          }}
        />
      )}
      {list.loading && <p className="loading">Loading syllabi…</p>}
      {list.data && results.length === 0 && (
        <EmptyState title="No syllabi yet.">
          <p>Upload a syllabus above to get started.</p>
        </EmptyState>
      )}
      {results.length > 0 && (
        <Table caption="Syllabi" columns={COLUMNS}>
          {results.map((s) => (
            <SyllabusRow
              key={s.id}
              s={s}
              onEdit={() => setEditing(s)}
              onView={() => setViewing(s)}
              onRetry={() => void retry(s)}
              onFinished={reload}
            />
          ))}
        </Table>
      )}
      {list.data && (list.data.previous || list.data.next) && (
        <p>
          <button type="button" disabled={!list.data.previous} onClick={() => list.setPage(list.page - 1)}>
            Previous page
          </button>{" "}
          <button type="button" disabled={!list.data.next} onClick={() => list.setPage(list.page + 1)}>
            Next page
          </button>
        </p>
      )}
      {editing && (
        <EditDialog
          key={editing.id}
          syllabus={editing}
          departmentId={departmentId}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setNotice(`Saved ${editing.filename}.`);
            setEditing(null);
            reload();
          }}
          onReload={reload}
        />
      )}
      {viewed && <ViewDialog key={viewed.id} syllabus={viewed} currentId={results.find((r) => r.is_current && r.course?.id === viewed.course?.id)?.id ?? null} onClose={() => setViewing(null)} />}
    </>
  );
}
