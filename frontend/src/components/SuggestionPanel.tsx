import { useCallback, useEffect, useState } from "react";
import { ApiError, apiGet, apiPost, VersionConflictError, type Paged } from "../api/client";
import { ConflictNotice } from "./ConflictNotice";
import { Table } from "./Table";

export type Suggestion = {
  id: number;
  item_version: number;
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
  const path = `/suggestions?item_type=${encodeURIComponent(itemType)}&item_id=${encodeURIComponent(String(itemId))}`;

  useEffect(() => {
    let active = true;
    apiGet<Paged<Suggestion>>(path).then(
      (data) => {
        if (!active) return;
        setSuggestions(data.results.filter((s) => s.status === "pending"));
        setError(null);
      },
      (e: unknown) => active && setError(messageOf(e, "Could not load suggestions.")),
    );
    return () => {
      active = false;
    };
  }, [path, reloadKey, reloads]);

  const resolve = async (id: number, verb: "accept" | "reject") => {
    setBusy(true);
    setError(null);
    setConflict(null);
    try {
      const result = await apiPost<unknown>(
        `${actionBase}/${id}/${verb}`,
        verb === "accept" ? { version } : undefined,
      );
      if (verb === "accept") onApplied(result);
      reload();
    } catch (e) {
      if (e instanceof VersionConflictError) setConflict(e.message);
      else setError(messageOf(e, `Could not ${verb} the suggestion.`));
    } finally {
      setBusy(false);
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
                <td>{formatValue(current[field])}</td>
                <td>{formatValue(s.proposed[field])}</td>
              </tr>
            ))}
          </Table>
          <div className="field-row">
            <button type="button" className="button-primary" disabled={busy} onClick={() => void resolve(s.id, "accept")}>
              Accept
            </button>
            <button type="button" disabled={busy} onClick={() => void resolve(s.id, "reject")}>
              Reject
            </button>
          </div>
        </div>
      ))}
    </section>
  );
}
