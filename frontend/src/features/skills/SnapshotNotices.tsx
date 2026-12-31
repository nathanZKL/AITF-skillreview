/** The loading line, the one error with Retry, and the truncation line of a coverage snapshot. */
export function SnapshotNotices({
  noun,
  loaded,
  loading,
  error,
  truncatedCount,
  onRetry,
}: {
  noun: string;
  loaded: boolean;
  loading: boolean;
  error: string | null;
  truncatedCount: number | null;
  onRetry: () => void;
}) {
  return (
    <>
      {!loaded && loading && <p className="loading">Loading {noun}…</p>}
      {error && (
        <div className="notice" aria-live="polite">
          <p>{error}</p>
          <button type="button" onClick={onRetry}>
            Retry
          </button>
        </div>
      )}
      {truncatedCount !== null && (
        <p>
          Only the first {truncatedCount} {noun} are shown.
        </p>
      )}
    </>
  );
}
