import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, apiGet } from "../../api/client";

export type SnapshotStatus = "loading" | "ready" | "failed";
type State<T> = { key: string; tick: number | string; data: T | null; status: SnapshotStatus; error: string | null };

/**
 * One read of one path, shown as one snapshot. The data is replaced only by a completed read. One
 * read is out at a time: the newest refresh wins, and an older reply changes nothing. A changed
 * `path` is a new key and drops everything. A changed `tick` starts a new read of the same path
 * and keeps the old data until the new one arrives. While a read is out or has failed the old
 * data stays visible and `locked` is true, so every write on the surface can take it as `disabled`.
 */
export function useCoverageSnapshot<T>(path: string, tick: number | string, fallback: string) {
  const [state, setState] = useState<State<T>>({ key: path, tick, data: null, status: "loading", error: null });
  const latest = useRef(0);
  const alive = useRef(true);
  const lastTick = useRef(tick);
  lastTick.current = tick;

  const refresh = useCallback(() => {
    if (!alive.current) return;
    const mine = ++latest.current;
    const tickNow = lastTick.current;
    setState((cur) => ({
      key: path,
      tick: tickNow,
      data: cur.key === path ? cur.data : null,
      status: "loading",
      error: null,
    }));
    apiGet<T>(path).then(
      (data) => {
        if (mine === latest.current) setState({ key: path, tick: tickNow, data, status: "ready", error: null });
      },
      (e: unknown) => {
        if (mine === latest.current)
          setState((cur) => ({
            key: path,
            tick: tickNow,
            data: cur.key === path ? cur.data : null,
            status: "failed",
            error: e instanceof ApiError ? e.message : fallback,
          }));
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
  }, [refresh, tick]);

  // Before the effect has started the read for a new key or tick, the screen is already loading.
  const own = state.key === path;
  const status: SnapshotStatus = !own || state.tick !== tick ? "loading" : state.status;
  return {
    data: own ? state.data : null,
    status,
    locked: status !== "ready",
    error: own && state.tick === tick ? state.error : null,
    refresh,
  };
}
