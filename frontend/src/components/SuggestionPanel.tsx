import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, apiGet, apiPost, VersionConflictError, type Paged } from "../api/client";
import { ConflictNotice } from "./ConflictNotice";
import { Table } from "./Table";

export type Suggestion = {
  id: number;
  item_version: number;
  /** The suggestion's own version; sent back when it is accepted or rejected. */
  version: number;
  instruction: string;
  proposed: Record<string, unknown>;
  status: "pending" | "accepted" | "rejected";
  created_by: string | null;
  created_at: string;
};

type Props = {
  itemType: string;
  itemId: string | number;
  /** The item's current version; sent with Accept so a stale suggestion is refused. */
  version: number;
  /** The item's current values, shown as the old side of each field. */
  current: Record<string, unknown>;
  /** Display label per field; only fields the suggestion proposes are shown. */
  labels: Record<string, string>;
  /** Accept and Reject post to `${actionBase}/${id}/accept` and `/reject`. */
  actionBase: string;
  onApplied: (item: unknown) => void;
  /** Called when the person reloads after a conflict, so the owner can refetch the item. */
  onConflict?: () => void;
  /** Change it to reload the list, e.g. when a job that makes suggestions has finished. */
  reloadKey?: number;
};

const COLUMNS = [{ label: "Field" }, { label: "Current" }, { label: "Suggested" }];

export function formatValue(value: unknown): string {
  if (Array.isArray(value)) return value.length ? value.join(", ") : "not set";
  if (value === null || value === undefined || value === "") return "not set";
  return String(value);
}

// Lists show one item per entry, so a comma inside an entry is not mistaken for a separator.
function Value({ value }: { value: unknown }) {
  if (Array.isArray(value) && value.length)
    return (
      <ul>
        {value.map((v, i) => (
          <li key={i}>{String(v)}</li>
        ))}
      </ul>
    );
  return <>{formatValue(value)}</>;
}

const messageOf = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

export function SuggestionPanel({
  itemType,
  itemId,
  version,
  current,
  labels,
  actionBase,
  onApplied,
  onConflict,
  reloadKey = 0,
}: Props) {
  const [suggestions, setSuggestions] = useState<Suggestion[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [reloads, setReloads] = useState(0);
  const reload = useCallback(() => setReloads((n) => n + 1), []);
  // The item shown now. A reply for another item, or after the panel is gone, must not touch it.
  const shown = useRef<string | null>(null);
  const path = `/suggestions?item_type=${encodeURIComponent(itemType)}&item_id=${encodeURIComponent(String(itemId))}&status=pending`;

  useEffect(() => {
    shown.current = path;
    setBusy(false);
    setConflict(null);
    return () => {
      shown.current = null;
    };
  }, [path]);

  useEffect(() => {
    let active = true;
    // The server filters to pending before it pages; follow `next` so an older one is reachable.
    void (async () => {
      try {
        const all: Suggestion[] = [];
        let next: string | null = path;
        while (next && active) {
          const data: Paged<Suggestion> = await apiGet<Paged<Suggestion>>(next);
          all.push(...data.results);
          // `next` is an absolute URL; apiGet takes the path under /api/v2.
          const url: URL | null = data.next ? new URL(data.next, window.location.origin) : null;
          next = url && url.pathname.replace(/^\/api\/v2/, "") + url.search;
        }
        if (!active) return;
        setSuggestions(all.filter((s) => s.status === "pending"));
        setError(null);
      } catch (e) {
        if (!active) return;
        // A failed page must not look like an empty list.
        setSuggestions(null);
        setError(messageOf(e, "Could not load suggestions."));
      }
    })();
    return () => {
      active = false;
    };
  }, [path, reloadKey, reloads]);

  const resolve = async (s: Suggestion, verb: "accept" | "reject") => {
    const at = path;
    const current = () => shown.current === at;
    setBusy(true);
    setError(null);
    setConflict(null);
    try {
      const result = await apiPost<unknown>(
        `${actionBase}/${s.id}/${verb}`,
        verb === "accept" ? { version, suggestion_version: s.version } : { version: s.version },
      );
      // An accepted suggestion is a write the owner must hear about, whichever item is shown now.
      if (verb === "accept") onApplied(result);
      if (current()) reload();
    } catch (e) {
      if (!current()) return;
      if (e instanceof VersionConflictError) setConflict(e.message);
      else setError(messageOf(e, `Could not ${verb} the suggestion.`));
    } finally {
      if (current()) setBusy(false);
    }
  };

  return (
    <section aria-labelledby={`suggestions-${itemType}-${itemId}`} className="panel">
      <h2 id={`suggestions-${itemType}-${itemId}`}>Suggestions</h2>
      {error && <p role="alert">{error}</p>}
      {conflict && (
        <ConflictNotice
          message={conflict}
          onReload={() => {
            setConflict(null);
            reload();
            onConflict?.();
          }}
        />
      )}
      {suggestions?.length === 0 && <p>No suggestions waiting.</p>}
      {suggestions?.map((s, i) => (
        <div key={s.id} className="stack">
          <p>
            Request: {s.instruction}
            {s.created_by && ` (${s.created_by})`}
          </p>
          <Table caption={`Suggestion ${i + 1}`} columns={COLUMNS}>
            {Object.keys(s.proposed).map((field) => (
              <tr key={field}>
                <th scope="row">{labels[field] ?? field}</th>
                <td>
                  <Value value={current[field]} />
                </td>
                <td>
                  <Value value={s.proposed[field]} />
                </td>
              </tr>
            ))}
          </Table>
          <div className="field-row">
            <button type="button" className="button-primary" disabled={busy} onClick={() => void resolve(s, "accept")}>
              Accept
            </button>
            <button type="button" disabled={busy} onClick={() => void resolve(s, "reject")}>
              Reject
            </button>
          </div>
        </div>
      ))}
    </section>
  );
}
