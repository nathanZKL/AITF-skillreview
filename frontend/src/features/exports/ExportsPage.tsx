import { useEffect } from "react";
import { POLL_MS } from "../../api/useJob";
import { usePaged } from "../../api/usePaged";
import { useDepartment } from "../../app/department";
import { DepartmentSelect } from "../../components/DepartmentSelect";
import { EmptyState } from "../../components/EmptyState";
import { Page } from "../../components/Page";
import { StatusBadge } from "../../components/StatusBadge";
import { Table } from "../../components/Table";
import type { Export } from "./types";

const COLUMNS = [
  { label: "Created" },
  { label: "Kind" },
  { label: "Format" },
  { label: "Status" },
  { label: "File" },
];

function ExportRow({ item }: { item: Export }) {
  return (
    <tr>
      <td>
        <time dateTime={item.created_at}>{new Date(item.created_at).toLocaleString()}</time>
      </td>
      <td>{item.kind}</td>
      <td>{item.format}</td>
      <td>
        <StatusBadge status={item.status} />
      </td>
      <td>
        {item.status === "ready" ? (
          <a href={`/api/v2/exports/${item.id}/file`}>Download {item.filename}</a>
        ) : (
          item.message
        )}
      </td>
    </tr>
  );
}

export function ExportsPage() {
  const { departmentId } = useDepartment();
  const { data, error, page, setPage, reload } = usePaged<Export>(
    departmentId ? `/exports?department=${departmentId}` : null,
  );
  const waiting = data?.results.some((e) => e.status === "queued" || e.status === "running") ?? false;

  // Each loaded page with unfinished rows schedules one refresh. A new department or page clears
  // data, and a failed refresh leaves none, so the timer stops with them.
  useEffect(() => {
    if (!waiting) return;
    const timer = setTimeout(reload, POLL_MS);
    return () => clearTimeout(timer);
  }, [waiting, data, reload]);

  return (
    <Page title="Exports" description="Files prepared for sharing." actions={<DepartmentSelect />}>
      {error && (
        <div role="alert">
          <p>{error}</p>
          <button type="button" onClick={reload}>
            Try again
          </button>
        </div>
      )}
      {data && data.results.length === 0 && (
        <EmptyState title="No exports yet.">
          <p>Use an Export button on a screen to prepare a file.</p>
        </EmptyState>
      )}
      {data && data.results.length > 0 && (
        <Table caption="Exports" columns={COLUMNS}>
          {data.results.map((item) => (
            <ExportRow key={item.id} item={item} />
          ))}
        </Table>
      )}
      {data?.previous && (
        <button type="button" onClick={() => setPage(page - 1)}>
          Previous page
        </button>
      )}
      {data?.next && (
        <button type="button" onClick={() => setPage(page + 1)}>
          Next page
        </button>
      )}
    </Page>
  );
}
