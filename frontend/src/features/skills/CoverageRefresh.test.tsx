import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { POLL_MS } from "../../api/useJob";
import { CoverageRefresh } from "./CoverageRefresh";
import { bodyOf, json, stubApi } from "./coverageTestKit";
import { useCoverageRefresh } from "./useCoverageRefresh";

afterEach(() => vi.unstubAllGlobals());

const job = (overrides: Record<string, unknown> = {}) => ({
  id: 51,
  kind: "skills.coverage",
  status: "running",
  progress: 40,
  message: "Matching",
  department: 3,
  created_at: "2026-12-16T18:04:11Z",
  finished_at: null,
  ...overrides,
});
const done = () => job({ status: "succeeded", progress: 100, finished_at: "2026-12-16T18:09:11Z" });

function Harness({ department = 3, onFinished }: { department?: number; onFinished?: () => void }) {
  const refresh = useCoverageRefresh(department, onFinished);
  return (
    <>
      <CoverageRefresh refresh={refresh} />
      <output aria-label="finished">{refresh.finished}</output>
    </>
  );
}
const click = () => userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(screen.getByRole("button", { name: "Refresh coverage" }));
const settle = () => act(async () => void (await vi.advanceTimersByTimeAsync(20)));
const advance = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
afterEach(() => vi.useRealTimers());

describe("CoverageRefresh", () => {
  test("posts the department and shows progress with cancel", async () => {
    const mock = stubApi({
      "POST /api/v2/coverage/refresh": () => json({ job: job() }, 202),
      "GET /api/v2/jobs/51": () => json(job()),
    });
    render(<Harness />);
    await click();
    expect(await screen.findByLabelText("Coverage progress")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
    const post = mock.mock.calls.find(([, i]) => i?.method === "POST");
    expect(bodyOf(post as [string, RequestInit])).toEqual({ department: 3 });
  });

  test("calls onFinished once when the job ends and counts it", async () => {
    stubApi({
      "POST /api/v2/coverage/refresh": () => json({ job: 51 }, 202),
      "GET /api/v2/jobs/51": () => json(done()),
    });
    const onFinished = vi.fn();
    render(<Harness onFinished={onFinished} />);
    await click();
    await screen.findByText(/Job: succeeded/);
    await waitFor(() => expect(onFinished).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByLabelText("finished").textContent).toBe("1"));
  });

  test("shows the error when the refresh cannot start", async () => {
    stubApi({
      "POST /api/v2/coverage/refresh": () => json({ error: { code: "x", message: "Already running." } }, 409),
    });
    render(<Harness />);
    await click();
    expect((await screen.findByRole("alert")).textContent).toContain("Already running.");
  });

  test("one failed poll after a good one keeps following the job: Refresh frees up when it ends", async () => {
    let polls = 0;
    stubApi({
      "POST /api/v2/coverage/refresh": () => json({ job: 51 }, 202),
      "GET /api/v2/jobs/51": () => {
        polls += 1;
        if (polls === 2) return json({ error: { code: "x", message: "Job store is down." } }, 503);
        return json(polls === 1 ? job() : done());
      },
    });
    const onFinished = vi.fn();
    render(<Harness onFinished={onFinished} />);
    await click();
    await screen.findByLabelText("Coverage progress");
    await advance(POLL_MS);
    expect((await screen.findByRole("alert")).textContent).toContain("Job store is down.");
    expect(screen.getByRole("button", { name: "Refresh coverage" }).matches(":disabled")).toBe(true);
    await advance(POLL_MS);
    await screen.findByText(/Job: succeeded/);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("button", { name: "Refresh coverage" }).matches(":disabled")).toBe(false);
    await waitFor(() => expect(onFinished).toHaveBeenCalledTimes(1));
  });

  describe("while the start is pending or the job is running", () => {
    test("another department opened: the late start reply is ignored and nothing is followed", async () => {
      let release: (r: Response) => void = () => {};
      const mock = stubApi({
        "POST /api/v2/coverage/refresh": () => new Promise<Response>((r) => (release = r)),
      });
      const view = render(<Harness department={3} />);
      await click();
      view.rerender(<Harness department={4} />);
      expect(screen.getByRole("button", { name: "Refresh coverage" }).matches(":disabled")).toBe(false);
      release(json({ job: 51 }, 202));
      await settle();
      expect(screen.queryByLabelText("Coverage progress")).toBeNull();
      expect(mock.mock.calls.some(([u]) => String(u) === "/api/v2/jobs/51")).toBe(false);
    });

    test("another department and back again: the first start reply is still ignored", async () => {
      let release: (r: Response) => void = () => {};
      const mock = stubApi({
        "POST /api/v2/coverage/refresh": () => new Promise<Response>((r) => (release = r)),
      });
      const view = render(<Harness department={3} />);
      await click();
      view.rerender(<Harness department={4} />);
      view.rerender(<Harness department={3} />);
      release(json({ job: 51 }, 202));
      await settle();
      expect(screen.queryByLabelText("Coverage progress")).toBeNull();
      expect(mock.mock.calls.some(([u]) => String(u) === "/api/v2/jobs/51")).toBe(false);
      expect(screen.getByRole("button", { name: "Refresh coverage" }).matches(":disabled")).toBe(false);
    });

    test("another department opened: the old job is not shown and its end does not call onFinished", async () => {
      let status = job();
      stubApi({
        "POST /api/v2/coverage/refresh": () => json({ job: 51 }, 202),
        "GET /api/v2/jobs/51": () => json(status),
      });
      const onFinished = vi.fn();
      const view = render(<Harness department={3} onFinished={onFinished} />);
      await click();
      await screen.findByLabelText("Coverage progress");
      view.rerender(<Harness department={4} onFinished={onFinished} />);
      expect(screen.queryByLabelText("Coverage progress")).toBeNull();
      status = done();
      await advance(3 * POLL_MS);
      expect(onFinished).not.toHaveBeenCalled();
      expect(screen.getByRole("button", { name: "Refresh coverage" }).matches(":disabled")).toBe(false);
    });

    test("the page is left: a late start reply raises no error and follows nothing", async () => {
      let release: (r: Response) => void = () => {};
      const spy = vi.spyOn(console, "error").mockImplementation(() => {});
      const mock = stubApi({
        "POST /api/v2/coverage/refresh": () => new Promise<Response>((r) => (release = r)),
      });
      const view = render(<Harness />);
      await click();
      view.unmount();
      release(json({ job: 51 }, 202));
      await settle();
      expect(mock.mock.calls.some(([u]) => String(u) === "/api/v2/jobs/51")).toBe(false);
      expect(spy).not.toHaveBeenCalled();
      spy.mockRestore();
    });

    test("A is cancelled and ends before the cancel reply, B is started: B can be cancelled and A's late error is not shown", async () => {
      let failA: (r: Response) => void = () => {};
      let a = job({ id: 51 });
      let startedJob = 51;
      const cancelled: string[] = [];
      stubApi({
        "POST /api/v2/coverage/refresh": () => json({ job: startedJob }, 202),
        "GET /api/v2/jobs/51": () => json(a),
        "GET /api/v2/jobs/52": () => json(job({ id: 52 })),
        "POST /api/v2/jobs/51/cancel": () => new Promise<Response>((r) => (failA = r)),
        "POST /api/v2/jobs/52/cancel": () => {
          cancelled.push("52");
          return json({}, 202);
        },
      });
      render(<Harness />);
      await click();
      await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(await screen.findByRole("button", { name: "Cancel" }));
      a = { ...done(), id: 51 };
      await advance(POLL_MS);
      await screen.findByText(/Job: succeeded/);
      startedJob = 52;
      await click();
      await screen.findByText(/Job: running/);
      expect((screen.getByRole("button", { name: "Cancel" }) as HTMLButtonElement).matches(":disabled")).toBe(false);
      failA(json({ error: { code: "x", message: "Cannot cancel A." } }, 400));
      await settle();
      expect(screen.queryByText("Cannot cancel A.")).toBeNull();
      expect((screen.getByRole("button", { name: "Cancel" }) as HTMLButtonElement).matches(":disabled")).toBe(false);
      await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(screen.getByRole("button", { name: "Cancel" }));
      await waitFor(() => expect(cancelled).toEqual(["52"]));
    });

    test("A's cancel is still out when B's cancel fails: A's later failure does not replace B's error", async () => {
      let failA: (r: Response) => void = () => {};
      let a = job({ id: 51 });
      let startedJob = 51;
      stubApi({
        "POST /api/v2/coverage/refresh": () => json({ job: startedJob }, 202),
        "GET /api/v2/jobs/51": () => json(a),
        "GET /api/v2/jobs/52": () => json(job({ id: 52 })),
        "POST /api/v2/jobs/51/cancel": () => new Promise<Response>((r) => (failA = r)),
        "POST /api/v2/jobs/52/cancel": () => json({ error: { code: "x", message: "Cannot cancel B." } }, 400),
      });
      render(<Harness />);
      await click();
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      await user.click(await screen.findByRole("button", { name: "Cancel" }));
      a = { ...done(), id: 51 };
      await advance(POLL_MS);
      await screen.findByText(/Job: succeeded/);
      startedJob = 52;
      await click();
      await screen.findByText(/Job: running/);
      await user.click(screen.getByRole("button", { name: "Cancel" }));
      expect((await screen.findByRole("alert")).textContent).toContain("Cannot cancel B.");
      failA(json({ error: { code: "x", message: "Cannot cancel A." } }, 400));
      await settle();
      expect(screen.getByRole("alert").textContent).toContain("Cannot cancel B.");
      expect(screen.queryByText("Cannot cancel A.")).toBeNull();
    });

    test("a cancel of the job that is shown fails: its error shows, and Cancel is back", async () => {
      stubApi({
        "POST /api/v2/coverage/refresh": () => json({ job: 51 }, 202),
        "GET /api/v2/jobs/51": () => json(job()),
        "POST /api/v2/jobs/51/cancel": () => json({ error: { code: "x", message: "Cannot cancel." } }, 400),
      });
      render(<Harness />);
      await click();
      await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(await screen.findByRole("button", { name: "Cancel" }));
      expect((await screen.findByRole("alert")).textContent).toContain("Cannot cancel.");
      expect((screen.getByRole("button", { name: "Cancel" }) as HTMLButtonElement).matches(":disabled")).toBe(false);
    });

    test("another department opened during a pending cancel: the late cancel failure shows nowhere", async () => {
      let fail: (r: Response) => void = () => {};
      stubApi({
        "POST /api/v2/coverage/refresh": () => json({ job: 51 }, 202),
        "GET /api/v2/jobs/51": () => json(job()),
        "POST /api/v2/jobs/51/cancel": () => new Promise<Response>((r) => (fail = r)),
      });
      const view = render(<Harness department={3} />);
      await click();
      await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(await screen.findByRole("button", { name: "Cancel" }));
      view.rerender(<Harness department={4} />);
      fail(json({ error: { code: "x", message: "Cannot cancel." } }, 400));
      await settle();
      await waitFor(() => expect(screen.queryByText("Cannot cancel.")).toBeNull());
    });
  });
});
