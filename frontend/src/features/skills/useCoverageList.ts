import { useEffect, useState } from "react";
import { ApiError } from "../../api/client";
import { allPages } from "./paging";
import type { Coverage } from "./types";

type Loaded = { path: string; rows: Coverage[] | null; error: string | null };

/**
 * Every coverage row of one path, read again whenever `key` changes. The rows stay on screen while a
 * re-read is out or has failed; a reply for another path or after unmount changes nothing.
 */
export function useCoverageList(path: string, key: number, fallback: string) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);

  useEffect(() => {
    let active = true;
    allPages<Coverage>(path, () => active).then(
      (rows) =>
        active &&
        setLoaded((cur) => {
          const have = cur?.path === path ? cur.rows : null;
          // A row saved while this read was out can be newer than what the read saw.
          const merged = rows.map((r) => {
            const mine = have?.find((h) => h.id === r.id);
            return mine && mine.version > r.version ? mine : r;
          });
          return { path, rows: merged, error: null };
        }),
      (e: unknown) =>
        active &&
        setLoaded((cur) => ({
          path,
          rows: cur?.path === path ? cur.rows : null,
          error: e instanceof ApiError ? e.message : fallback,
        })),
    );
    return () => {
      active = false;
    };
  }, [path, key, fallback]);

  // A reply for another path finds a different path here and changes nothing.
  const replaceRow = (next: Coverage) =>
    setLoaded((cur) =>
      cur?.path === path && cur.rows
        ? { ...cur, rows: cur.rows.map((r) => (r.id === next.id && r.version <= next.version ? next : r)) }
        : cur,
    );

  return { now: loaded?.path === path ? loaded : null, replaceRow };
}
