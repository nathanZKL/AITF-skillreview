import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { ApiError, type Job, type JobStatus } from "./client";
import { POLL_MS, useJob } from "./useJob";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const job = (id: number, status: JobStatus, message = ""): Job => ({
  id,
  kind: "run",
  status,
  progress: 10,
  message,
  department: 3,
  created_at: "2026-12-16T18:04:11Z",
  finished_at: null,
});

type Handler = (init?: RequestInit) => Response | Promise<Response>;

function stubApi(handlers: Record<string, Handler>) {
  const mock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/v2/auth/csrf") {
      document.cookie = "csrftoken=tok123; path=/";
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    const handler = handlers[`${init?.method ?? "GET"} ${url}`];
    if (!handler) throw new Error(`unexpected fetch ${init?.method ?? "GET"} ${url}`);
    return Promise.resolve(handler(init));
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

const count = (mock: ReturnType<typeof stubApi>, url: string) =>
  mock.mock.calls.filter(([u]) => String(u) === url).length;

const advance = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });

const JOB7 = "/api/v2/jobs/7";

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
afterEach(() => vi.useRealTimers());

describe("useJob", () => {
  test("fetches at once and again every POLL_MS while the job is active", async () => {
    let n = 0;
    const mock = stubApi({ [`GET ${JOB7}`]: () => json(job(7, ++n < 3 ? "running" : "queued")) });
    const { result } = renderHook(() => useJob(7));

    await advance(0);
    expect(count(mock, JOB7)).toBe(1);
    expect(result.current.job?.status).toBe("running");

    await advance(POLL_MS);
    expect(count(mock, JOB7)).toBe(2);
    await advance(POLL_MS);
    expect(count(mock, JOB7)).toBe(3);
    expect(result.current.job?.status).toBe("queued");
  });

  test.each<JobStatus>(["succeeded", "failed", "cancelled"])("stops polling on %s", async (status) => {
    const mock = stubApi({ [`GET ${JOB7}`]: () => json(job(7, status)) });
    const { result } = renderHook(() => useJob(7));

    await advance(0);
    expect(result.current.job?.status).toBe(status);
    await advance(5 * POLL_MS);

    expect(count(mock, JOB7)).toBe(1);
  });

  test("a reply that arrives after unmount changes nothing and schedules no poll", async () => {
    let release: (r: Response) => void = () => undefined;
    const mock = stubApi({
      [`GET ${JOB7}`]: () => new Promise<Response>((resolve) => (release = resolve)),
    });
    const { unmount } = renderHook(() => useJob(7));
    await advance(0);
    expect(count(mock, JOB7)).toBe(1);

    unmount();
    await act(async () => release(json(job(7, "running"))));
    await advance(5 * POLL_MS);

    expect(count(mock, JOB7)).toBe(1);
  });

  test("changing the id returns null at once, stops the old polling and ignores its late reply", async () => {
    let release: (r: Response) => void = () => undefined;
    const mock = stubApi({
      [`GET ${JOB7}`]: () => new Promise<Response>((resolve) => (release = resolve)),
      "GET /api/v2/jobs/8": () => json(job(8, "succeeded", "eight")),
    });
    const { result, rerender } = renderHook(({ id }: { id: number | null }) => useJob(id), {
      initialProps: { id: 7 as number | null },
    });
    await advance(0);

    rerender({ id: 8 });
    expect(result.current.job).toBeNull();
    expect(result.current.error).toBeNull();
    await advance(0);
    expect(result.current.job?.id).toBe(8);

    await act(async () => release(json(job(7, "running"))));
    await advance(5 * POLL_MS);

    expect(result.current.job?.id).toBe(8);
    expect(count(mock, JOB7)).toBe(1);
  });

  test("a null id makes no request and returns null", async () => {
    const mock = stubApi({});
    const { result } = renderHook(() => useJob(null));

    await advance(2 * POLL_MS);

    expect(mock).not.toHaveBeenCalled();
    expect(result.current.job).toBeNull();
    expect(result.current.error).toBeNull();
  });

  test("a failed GET sets the server message as error and polls again on the normal interval", async () => {
    const mock = stubApi({
      [`GET ${JOB7}`]: () => json({ error: { code: "server_error", message: "Job store is down." } }, 500),
    });
    const { result } = renderHook(() => useJob(7));

    await advance(0);
    expect(result.current.error).toBe("Job store is down.");
    expect(count(mock, JOB7)).toBe(1);
    await advance(POLL_MS);

    expect(count(mock, JOB7)).toBe(2);
  });

  test("after one good poll a failed poll keeps the job, keeps polling, and the next success clears the error", async () => {
    let calls = 0;
    const mock = stubApi({
      [`GET ${JOB7}`]: () =>
        ++calls === 2
          ? json({ error: { code: "unavailable", message: "Job store is down." } }, 503)
          : json(job(7, calls < 4 ? "running" : "succeeded")),
    });
    const { result } = renderHook(() => useJob(7));
    await advance(0);
    expect(result.current.job?.status).toBe("running");

    await advance(POLL_MS);
    expect(result.current.error).toBe("Job store is down.");
    expect(result.current.job?.status).toBe("running");

    await advance(POLL_MS);
    expect(result.current.error).toBeNull();
    await advance(POLL_MS);
    expect(result.current.job?.status).toBe("succeeded");
    await advance(5 * POLL_MS);
    expect(count(mock, JOB7)).toBe(4);
  });

  test("a failed poll after unmount neither sets state nor schedules a retry", async () => {
    let release: (r: Response) => void = () => undefined;
    const mock = stubApi({
      [`GET ${JOB7}`]: () => new Promise<Response>((resolve) => (release = resolve)),
    });
    const { unmount } = renderHook(() => useJob(7));
    await advance(0);
    unmount();
    await act(async () => release(json({ error: { code: "x", message: "down" } }, 500)));
    await advance(5 * POLL_MS);
    expect(count(mock, JOB7)).toBe(1);
  });

  test("restart polls the same id again and clears its error", async () => {
    let calls = 0;
    const mock = stubApi({
      [`GET ${JOB7}`]: () =>
        ++calls === 1
          ? json({ error: { code: "unavailable", message: "Job store is down." } }, 503)
          : json(job(7, "running")),
    });
    const { result } = renderHook(() => useJob(7));
    await advance(0);
    expect(result.current.error).toBe("Job store is down.");

    act(() => result.current.restart());
    await advance(0);

    expect(result.current.error).toBeNull();
    expect(result.current.job?.status).toBe("running");
    await advance(POLL_MS + 100);
    expect(count(mock, JOB7)).toBe(3);
  });

  test("cancel posts with the CSRF header and polling continues", async () => {
    const mock = stubApi({
      [`GET ${JOB7}`]: () => json(job(7, "running")),
      [`POST ${JOB7}/cancel`]: () => json(job(7, "running")),
    });
    const { result } = renderHook(() => useJob(7));
    await advance(0);

    await act(async () => {
      await result.current.cancel();
    });

    const post = mock.mock.calls.find(([u]) => String(u) === `${JOB7}/cancel`);
    expect(post?.[1]?.method).toBe("POST");
    expect(new Headers(post?.[1]?.headers).get("X-CSRFToken")).toBe("tok123");
    await advance(POLL_MS);
    expect(count(mock, JOB7)).toBe(2);
  });

  test("cancel rejects with the ApiError on failure", async () => {
    stubApi({
      [`GET ${JOB7}`]: () => json(job(7, "running")),
      [`POST ${JOB7}/cancel`]: () => json({ error: { code: "conflict", message: "Already finished." } }, 400),
    });
    const { result } = renderHook(() => useJob(7));
    await advance(0);

    const err = await act(() => result.current.cancel().catch((e: unknown) => e));

    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).message).toBe("Already finished.");
  });
});
