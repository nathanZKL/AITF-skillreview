import { useEffect, useRef, useState } from "react";
import { ApiError, VersionConflictError, apiPost } from "../../api/client";
import { POLL_MS } from "../../api/useJob";
import { usePaged } from "../../api/usePaged";
import { EmptyState } from "../../components/EmptyState";
import { StatusBadge } from "../../components/StatusBadge";
import { Table } from "../../components/Table";
import type { Run } from "./types";

const COLUMNS = [
  { label: "Run" },
  { label: "Started" },
  { label: "Status" },
  { label: "Postings", numeric: true },
  { label: "Settings version", numeric: true },
  { label: "Actions" },
];

type Props = {
  departmentId: number;
  onStarted?: (run: Run) => void;
  /** Changes when the page starts or finishes a run, so the open history is read again. */
  refreshKey?: string | number;
};

function RunList({ departmentId, onStarted, refreshKey }: Props) {
  const list = usePaged<Run>(`/runs?department=${departmentId}`);
  const [pending, setPending] = useState(false);
  const [started, setStarted] = useState<Run | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  // Bumped when the department changes or the list unmounts, so a reply for the old one is ignored.
  const gen = useRef(0);
  const { reload } = list;
  const results = list.data?.results ?? [];
  const running = results.some((r) => r.status === "running");

  useEffect(() => {
    gen.current += 1;
    setPending(false);
    setStarted(null);
    setProblem(null);
    // A reply that arrives after the department changed or the list was closed is ignored.
    return () => {
      gen.current += 1;
    };
  }, [departmentId]);

  const seenKey = useRef(refreshKey);
  useEffect(() => {
    if (seenKey.current === refreshKey) return;
    seenKey.current = refreshKey;
    reload();
  }, [refreshKey, reload]);

  // A run in progress changes the list, so read it again until none is running.
  useEffect(() => {
    if (!running) return;
    const timer = setTimeout(reload, POLL_MS);
    return () => clearTimeout(timer);
  }, [running, results, reload]);

  const rescore = async (source: Run) => {
    const mine = gen.current;
    setProblem(null);
    setStarted(null);
    setPending(true);
    try {
      const next = await apiPost<Run>(`/runs/${source.id}/rescore`);
      if (mine !== gen.current) return;
      setStarted(next);
      reload();
      onStarted?.(next);
    } catch (e) {
      if (mine !== gen.current) return;
      setProblem(e instanceof ApiError ? e.message : "Could not re-score the run.");
      // Another run is active: follow that one, if it is this department's.
      if (e instanceof VersionConflictError && (e.current as Run | undefined)?.department === departmentId)
        onStarted?.(e.current as Run);
    } finally {
      if (mine === gen.current) setPending(false);
    }
  };

  return (
    <>
      {list.error && <p role="alert">{list.error}</p>}
      {problem && <p role="alert">{problem}</p>}
      {started && (
        <p role="status">
          Started run #{started.id}
          {started.source_run != null && `, a re-score of run #${started.source_run}`}.
        </p>
      )}
      {list.loading && <p className="loading">Loading runs…</p>}
      {list.data && results.length === 0 && <EmptyState title="No runs yet." />}
      {results.length > 0 && (
        <Table caption="Runs" columns={COLUMNS}>
          {results.map((r) => (
            <tr key={r.id}>
              <td>#{r.id}</td>
              <td>
                <time dateTime={r.started_at}>{new Date(r.started_at).toLocaleString()}</time>
              </td>
              <td>
                <StatusBadge status={r.status} />
                {r.source_run != null && <p>Re-score of run #{r.source_run}</p>}
              </td>
              <td className="num">{r.posting_count}</td>
              <td className="num">{r.settings.version}</td>
              <td>
                {r.status === "succeeded" && (
                  <button type="button" disabled={pending} onClick={() => void rescore(r)}>
                    Re-score with current settings
                  </button>
                )}
              </td>
            </tr>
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
    </>
  );
}

/** Closed until asked for, so the page does not read every run just to show its skills. */
export function RunHistory(props: Props) {
  const [open, setOpen] = useState(false);
  return (
    <section aria-labelledby="run-history-heading" className="panel">
      <h2 id="run-history-heading">Run history</h2>
      <p>
        <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          {open ? "Hide run history" : "Show run history"}
        </button>
      </p>
      {open && <RunList {...props} />}
    </section>
  );
}
