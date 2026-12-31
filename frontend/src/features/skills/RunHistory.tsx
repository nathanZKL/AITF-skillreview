import { useEffect, useState } from "react";
import type { Paged } from "../../api/client";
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
  /** The run the page follows; when it changes the list goes back to page 1 and reads again. */
  followedId?: number | null;
  /** Changes when the page starts or finishes a run, so the open history is read again. */
  refreshKey?: string | number;
  /** The page is not ready for a write: loading, a request out, or a run being followed. */
  disabled?: boolean;
  onRescore?: (run: Run) => void;
  /** The run the page announced after an accepted re-score; the notice is read from its row. */
  announcedId?: number | null;
  /** The run that blocked a re-score; its row says whether it is still running. */
  blockedId?: number | null;
  /** Any other failure of a re-score, shown beside the list. */
  problem?: string | null;
  /** Called when the person changes page, so the page drops the messages of the old one. */
  onPage?: () => void;
};

function RunList({ departmentId, followedId = null, refreshKey, disabled, onRescore, announcedId, blockedId, onPage, problem }: Props) {
  // The snapshot is one page of runs, keyed by department and page; a new followed run starts at page 1.
  const [chosen, setChosen] = useState({ department: departmentId, followed: followedId, n: 1 });
  const page = chosen.department === departmentId && chosen.followed === followedId ? chosen.n : 1;
  const path = `/runs?department=${departmentId}${page > 1 ? `&page=${page}` : ""}`;
  const { data, status, locked, error, refresh } = useCoverageSnapshot<Paged<Run>>(
    path,
    refreshKey ?? "",
    "Could not load the runs.",
  );
  const results = data?.results ?? [];
  const running = results.some((r) => r.status === "running");
  // One rule for every write control: the page is not ready, or the snapshot is not.
  const off = !!disabled || locked;
  // The two notices are read from the rows of a list that was read, never kept as text.
  const rowOf = (id: number | null | undefined) =>
    status === "ready" && id != null ? results.find((r) => r.id === id) : undefined;
  const announced = rowOf(announcedId);
  const blocking = rowOf(blockedId);

  // A run in progress changes the list, so read it again until none is running.
  useEffect(() => {
    if (!running) return;
    const timer = setTimeout(refresh, POLL_MS);
    return () => clearTimeout(timer);
  }, [running, data, refresh]);

  const goTo = (n: number) => {
    onPage?.();
    setChosen({ department: departmentId, followed: followedId, n });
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
      {!error && problem && <p role="alert">{problem}</p>}
      {blocking?.status === "running" && (
        <p role="alert">Another run is already active: run #{blocking.id} is still in progress.</p>
      )}
      {announced?.source_run != null && (
        <p role="status">
          Started run #{announced.id}, a re-score of run #{announced.source_run}.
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
                  <button type="button" disabled={off} onClick={() => onRescore?.(r)}>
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
          <button type="button" disabled={!!disabled || !data.previous} onClick={() => goTo(page - 1)}>
            Previous page
          </button>{" "}
          <button type="button" disabled={!!disabled || !data.next} onClick={() => goTo(page + 1)}>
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
      {open ? <RunList {...props} /> : props.problem && <p role="alert">{props.problem}</p>}
    </section>
  );
}
