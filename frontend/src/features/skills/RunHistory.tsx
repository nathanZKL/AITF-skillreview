import { useEffect, useRef, useState } from "react";
import { ApiError, VersionConflictError, apiGet, apiPost, type Paged } from "../../api/client";
import { POLL_MS } from "../../api/useJob";
import { EmptyState } from "../../components/EmptyState";
import { StatusBadge } from "../../components/StatusBadge";
import { Table } from "../../components/Table";
import type { Run } from "./types";
import { useCoverageSnapshot } from "./useCoverageSnapshot";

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
  // The snapshot is one page of runs, keyed by department and page.
  const [chosen, setChosen] = useState({ department: departmentId, n: 1 });
  const page = chosen.department === departmentId ? chosen.n : 1;
  const path = `/runs?department=${departmentId}${page > 1 ? `&page=${page}` : ""}`;
  const { data, status, locked, error, refresh } = useCoverageSnapshot<Paged<Run>>(
    path,
    refreshKey ?? "",
    "Could not load the runs.",
  );
  const [pending, setPending] = useState(false);
  const [started, setStarted] = useState<{ id: number; source: number } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  // The run to hand to the page once the refreshed snapshot is in: followed by what that read shows.
  const follow = useRef<number | null>(null);
  // Bumped when the department changes or the list unmounts, so a reply for the old one is ignored.
  const gen = useRef(0);
  const results = data?.results ?? [];
  const running = results.some((r) => r.status === "running");
  // One rule for every write control: the snapshot is not ready, or a write is out. Paging waits
  // for a write too, so a reply never lands beside another page.
  const off = locked || pending;

  useEffect(() => {
    gen.current += 1;
    follow.current = null;
    setPending(false);
    setStarted(null);
    setProblem(null);
    // A reply that arrives after the department changed or the list was closed is ignored.
    return () => {
      gen.current += 1;
    };
  }, [departmentId]);

  // A run in progress changes the list, so read it again until none is running.
  useEffect(() => {
    if (!running) return;
    const timer = setTimeout(refresh, POLL_MS);
    return () => clearTimeout(timer);
  }, [running, data, refresh]);

  useEffect(() => {
    const id = follow.current;
    if (id === null || status !== "ready" || !data) return;
    follow.current = null;
    const listed = data.results.find((r) => r.id === id);
    if (listed) return onStarted?.(listed);
    const mine = gen.current;
    apiGet<Run>(`/runs/${id}`).then(
      (fresh) => mine === gen.current && onStarted?.(fresh),
      (e: unknown) => mine === gen.current && setProblem(e instanceof ApiError ? e.message : "Could not read the run."),
    );
  }, [status, data, onStarted]);

  const goTo = (n: number) => {
    setProblem(null);
    setStarted(null);
    setChosen({ department: departmentId, n });
  };

  const rescore = async (source: Run) => {
    const mine = gen.current;
    setProblem(null);
    setStarted(null);
    setPending(true);
    try {
      const next = await apiPost<Run>(`/runs/${source.id}/rescore`);
      if (mine !== gen.current) return;
      setStarted({ id: next.id, source: source.id });
      follow.current = next.id;
      refresh();
    } catch (e) {
      if (mine !== gen.current) return;
      setProblem(e instanceof ApiError ? e.message : "Could not re-score the run.");
      if (e instanceof VersionConflictError) {
        // Another run is active. The reply only says which one: the page is read again and shows it.
        const active = e.current as Run | undefined;
        if (active?.department === departmentId) follow.current = active.id;
        refresh();
      }
    } finally {
      if (mine === gen.current) setPending(false);
    }
  };

  return (
    <>
      {error && (
        <div role="alert">
          <p>{error}</p>
          <button type="button" onClick={refresh}>
            Retry
          </button>
        </div>
      )}
      {problem && <p role="alert">{problem}</p>}
      {started && (
        <p role="status">
          Started run #{started.id}, a re-score of run #{started.source}.
        </p>
      )}
      {!data && status === "loading" && <p className="loading">Loading runs…</p>}
      {data && results.length === 0 && <EmptyState title="No runs yet." />}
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
                  <button type="button" disabled={off} onClick={() => void rescore(r)}>
                    Re-score with current settings
                  </button>
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
      {data && (data.previous || data.next) && (
        <p>
          <button type="button" disabled={pending || !data.previous} onClick={() => goTo(page - 1)}>
            Previous page
          </button>{" "}
          <button type="button" disabled={pending || !data.next} onClick={() => goTo(page + 1)}>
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
