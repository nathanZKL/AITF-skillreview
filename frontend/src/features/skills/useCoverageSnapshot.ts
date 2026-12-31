import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, apiGet } from "../../api/client";
import type { Coverage } from "./types";

type Snapshot = { rows: Coverage[]; truncated: boolean };
type State = { snapshot: Snapshot | null; error: string | null; loading: boolean };

/**
 * The coverage rows of one path, read whole in one response. The snapshot is replaced only by a
 * completed read; one read is out at a time (a new one makes the one before ignored), and a reply
 * after unmount is ignored. The old snapshot stays while a read is out or has failed. `key`
 * starts a new read. Give each path its own instance (a `key` on the component), so state never
 * crosses paths.
 */
export function useCoverageSnapshot(path: string, key: number | string, fallback: string) {
  const [state, setState] = useState<State>({ snapshot: null, error: null, loading: true });
  const latest = useRef(0);
  const alive = useRef(true);

  const refresh = useCallback(() => {
    if (!alive.current) return;
    const mine = ++latest.current;
    setState((cur) => ({ ...cur, error: null, loading: true }));
    apiGet<{ results: Coverage[]; truncated: boolean }>(path).then(
      (r) => {
        if (mine === latest.current) setState({ snapshot: { rows: r.results, truncated: r.truncated }, error: null, loading: false });
      },
      (e: unknown) => {
        if (mine === latest.current)
          setState((cur) => ({ ...cur, error: e instanceof ApiError ? e.message : fallback, loading: false }));
      },
    );
  }, [path, fallback]);

  useEffect(() => {
    alive.current = true;
    refresh();
    return () => {
      alive.current = false;
      latest.current += 1;
    };
  }, [refresh, key]);

  return { ...state, refresh };
}
