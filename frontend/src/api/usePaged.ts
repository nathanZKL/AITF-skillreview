import { useCallback, useEffect, useState } from "react";
import { ApiError, apiGet, type Paged } from "./client";

type Result<T> = { url: string; data: Paged<T> | null; error: string | null };

export function usePaged<T>(path: string | null) {
  // The page belongs to a path, so a new path starts at page 1.
  const [chosen, setChosen] = useState<{ path: string | null; n: number }>({ path, n: 1 });
  const [result, setResult] = useState<Result<T> | null>(null);
  const [reloads, setReloads] = useState(0);

  // Reset on every path change, so coming back to a path does not reuse its old page.
  if (chosen.path !== path) setChosen({ path, n: 1 });
  const page = chosen.path === path ? chosen.n : 1;
  const url =
    path === null ? null : page === 1 ? path : `${path}${path.includes("?") ? "&" : "?"}page=${page}`;

  useEffect(() => {
    if (url === null) return;
    let active = true;
    apiGet<Paged<T>>(url).then(
      (data) => active && setResult({ url, data, error: null }),
      (e: unknown) =>
        active &&
        setResult({ url, data: null, error: e instanceof ApiError ? e.message : "Could not load the list." }),
    );
    return () => {
      active = false;
    };
  }, [url, reloads]);

  const current = result?.url === url ? result : null;
  return {
    data: current?.data ?? null,
    error: current?.error ?? null,
    loading: url !== null && current === null,
    page,
    setPage: useCallback((n: number) => setChosen({ path, n }), [path]),
    reload: useCallback(() => setReloads((n) => n + 1), []),
  };
}
