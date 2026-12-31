import { apiGet } from "../../api/client";
import type { Page } from "./types";

/** Reads a list to its last page, in order, and stops early once the caller is gone. */
export async function allPages<T>(path: string, isActive: () => boolean): Promise<T[]> {
  const items: T[] = [];
  let next: string | null = path;
  while (next && isActive()) {
    const page: Page<T> = await apiGet<Page<T>>(next);
    items.push(...page.results);
    // `next` is an absolute URL; apiGet takes the path under /api/v2.
    const url: URL | null = page.next ? new URL(page.next, window.location.origin) : null;
    next = url && url.pathname.replace(/^\/api\/v2/, "") + url.search;
  }
  return items;
}
