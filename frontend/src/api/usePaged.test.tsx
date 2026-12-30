import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import { usePaged } from "./usePaged";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const page = (...results: string[]) => ({ count: results.length, next: null, previous: null, results });

type Handler = () => Response | Promise<Response>;

function stubApi(handlers: Record<string, Handler>) {
  const mock = vi.fn((input: RequestInfo | URL) => {
    const handler = handlers[String(input)];
    if (!handler) throw new Error(`unexpected fetch ${String(input)}`);
    return Promise.resolve(handler());
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

const urls = (mock: ReturnType<typeof stubApi>) => mock.mock.calls.map(([u]) => String(u));

describe("usePaged", () => {
  test("page 1 fetches the path as is", async () => {
    const mock = stubApi({ "/api/v2/syllabi?department=3": () => json(page("a")) });
    const { result } = renderHook(() => usePaged<string>("/syllabi?department=3"));

    await waitFor(() => expect(result.current.data?.results).toEqual(["a"]));

    expect(urls(mock)).toEqual(["/api/v2/syllabi?department=3"]);
    expect(result.current.page).toBe(1);
    expect(result.current.loading).toBe(false);
  });

  test("setPage(2) appends &page=2 to a path with a query", async () => {
    const mock = stubApi({
      "/api/v2/syllabi?department=3": () => json(page("a")),
      "/api/v2/syllabi?department=3&page=2": () => json(page("b")),
    });
    const { result } = renderHook(() => usePaged<string>("/syllabi?department=3"));
    await waitFor(() => expect(result.current.data?.results).toEqual(["a"]));

    act(() => result.current.setPage(2));

    await waitFor(() => expect(result.current.data?.results).toEqual(["b"]));
    expect(result.current.page).toBe(2);
    expect(urls(mock)).toContain("/api/v2/syllabi?department=3&page=2");
  });

  test("setPage(2) appends ?page=2 to a path without a query", async () => {
    const mock = stubApi({
      "/api/v2/syllabi": () => json(page("a")),
      "/api/v2/syllabi?page=2": () => json(page("b")),
    });
    const { result } = renderHook(() => usePaged<string>("/syllabi"));
    await waitFor(() => expect(result.current.data?.results).toEqual(["a"]));

    act(() => result.current.setPage(2));

    await waitFor(() => expect(result.current.data?.results).toEqual(["b"]));
    expect(urls(mock)).toContain("/api/v2/syllabi?page=2");
  });

  test("going to another path and back starts again at page 1", async () => {
    const mock = stubApi({
      "/api/v2/syllabi?department=3": () => json(page("cs1")),
      "/api/v2/syllabi?department=3&page=2": () => json(page("cs2")),
      "/api/v2/syllabi?department=4": () => json(page("me1")),
    });
    const { result, rerender } = renderHook(({ p }: { p: string }) => usePaged<string>(p), {
      initialProps: { p: "/syllabi?department=3" },
    });
    await waitFor(() => expect(result.current.data?.results).toEqual(["cs1"]));
    act(() => result.current.setPage(2));
    await waitFor(() => expect(result.current.data?.results).toEqual(["cs2"]));

    rerender({ p: "/syllabi?department=4" });
    await waitFor(() => expect(result.current.data?.results).toEqual(["me1"]));
    rerender({ p: "/syllabi?department=3" });

    await waitFor(() => expect(result.current.data?.results).toEqual(["cs1"]));
    expect(result.current.page).toBe(1);
    expect(urls(mock).filter((u) => u === "/api/v2/syllabi?department=3&page=2")).toHaveLength(1);
  });

  test("changing the path resets to page 1 and data is null until the new reply", async () => {
    let release: (r: Response) => void = () => undefined;
    stubApi({
      "/api/v2/a": () => json(page("a1")),
      "/api/v2/a?page=2": () => json(page("a2")),
      "/api/v2/b": () => new Promise<Response>((resolve) => (release = resolve)),
    });
    const { result, rerender } = renderHook(({ p }: { p: string }) => usePaged<string>(p), {
      initialProps: { p: "/a" },
    });
    await waitFor(() => expect(result.current.data?.results).toEqual(["a1"]));
    act(() => result.current.setPage(2));
    await waitFor(() => expect(result.current.data?.results).toEqual(["a2"]));

    rerender({ p: "/b" });

    expect(result.current.page).toBe(1);
    expect(result.current.data).toBeNull();
    await act(async () => release(json(page("b1"))));
    await waitFor(() => expect(result.current.data?.results).toEqual(["b1"]));
  });

  test("reload fetches the current page again", async () => {
    let n = 0;
    const mock = stubApi({ "/api/v2/a": () => json(page(`v${++n}`)) });
    const { result } = renderHook(() => usePaged<string>("/a"));
    await waitFor(() => expect(result.current.data?.results).toEqual(["v1"]));

    act(() => result.current.reload());

    await waitFor(() => expect(result.current.data?.results).toEqual(["v2"]));
    expect(urls(mock)).toEqual(["/api/v2/a", "/api/v2/a"]);
  });

  test("a failed request sets the error message and leaves data null", async () => {
    stubApi({ "/api/v2/a": () => json({ error: { code: "server_error", message: "List store is down." } }, 500) });
    const { result } = renderHook(() => usePaged<string>("/a"));

    await waitFor(() => expect(result.current.error).toBe("List store is down."));

    expect(result.current.data).toBeNull();
    expect(result.current.loading).toBe(false);
  });

  test("a null path makes no request", async () => {
    const mock = stubApi({});
    const { result } = renderHook(() => usePaged<string>(null));

    await act(async () => undefined);

    expect(mock).not.toHaveBeenCalled();
    expect(result.current.data).toBeNull();
    expect(result.current.loading).toBe(false);
  });

  test("a late reply for an old path is ignored", async () => {
    let releaseA: (r: Response) => void = () => undefined;
    stubApi({
      "/api/v2/a": () => new Promise<Response>((resolve) => (releaseA = resolve)),
      "/api/v2/b": () => json(page("b1")),
    });
    const { result, rerender } = renderHook(({ p }: { p: string }) => usePaged<string>(p), {
      initialProps: { p: "/a" },
    });
    rerender({ p: "/b" });
    await waitFor(() => expect(result.current.data?.results).toEqual(["b1"]));

    await act(async () => releaseA(json(page("a1"))));

    expect(result.current.data?.results).toEqual(["b1"]);
  });
});
