import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, test, vi } from "vitest";
import { deferred, json, page, run, stubApi } from "./coverageTestKit";
import { RunHistory } from "./RunHistory";

afterEach(() => vi.unstubAllGlobals());

const RUNS = "/api/v2/runs?department=3";
const open = async () => {
  await userEvent.setup().click(screen.getByRole("button", { name: "Show run history" }));
};
const rowOf = (id: number) => screen.getByText(`#${id}`, { selector: "td" }).closest("tr") as HTMLElement;

describe("RunHistory", () => {
  test("lists runs with status, postings and settings version, and marks a re-score", async () => {
    stubApi({
      [`GET ${RUNS}`]: () =>
        json(page([run({ id: 13, source_run: 12, posting_count: 120 }), run({ id: 12, posting_count: 99 })])),
    });
    render(<RunHistory departmentId={3} />);
    await open();
    const row = await screen.findByText("#13", { selector: "td" });
    const cells = within(row.closest("tr") as HTMLElement);
    expect(cells.getByText("Re-score of run #12")).toBeTruthy();
    expect(cells.getByText("120")).toBeTruthy();
    expect(cells.getByText("3")).toBeTruthy();
    expect(within(rowOf(12)).queryByText(/Re-score of/)).toBeNull();
  });

  test("offers the re-score button on succeeded runs only", async () => {
    stubApi({
      [`GET ${RUNS}`]: () =>
        json(
          page([
            run({ id: 14, status: "running" }),
            run({ id: 13, status: "failed" }),
            run({ id: 12, status: "cancelled" }),
            run({ id: 11, status: "succeeded" }),
          ]),
        ),
    });
    render(<RunHistory departmentId={3} />);
    await open();
    await screen.findByText("#11", { selector: "td" });
    expect(screen.getAllByRole("button", { name: "Re-score with current settings" })).toHaveLength(1);
    expect(within(rowOf(11)).getByRole("button", { name: "Re-score with current settings" })).toBeTruthy();
  });

  test("re-score posts, shows the new run and calls onStarted", async () => {
    const started = run({ id: 20, status: "running", source_run: 12 });
    let posted = false;
    const mock = stubApi({
      [`GET ${RUNS}`]: () => json(page(posted ? [started, run({ id: 12 })] : [run({ id: 12 })])),
      "POST /api/v2/runs/12/rescore": () => {
        posted = true;
        return json(started, 201);
      },
    });
    const onStarted = vi.fn();
    render(<RunHistory departmentId={3} onStarted={onStarted} />);
    await open();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Re-score with current settings" }));
    expect(await screen.findByText("Started run #20, a re-score of run #12.")).toBeTruthy();
    await waitFor(() => expect(onStarted).toHaveBeenCalledWith(started));
    expect(mock.mock.calls.some(([u, i]) => String(u) === "/api/v2/runs/12/rescore" && i?.method === "POST")).toBe(true);
  });

  test("buttons are disabled while the re-score is pending", async () => {
    let finish: (r: Response) => void = () => {};
    let posted = false;
    stubApi({
      [`GET ${RUNS}`]: () => json(page(posted ? [run({ id: 20, status: "running", source_run: 12 }), run({ id: 12 })] : [run({ id: 12 })])),
      "POST /api/v2/runs/12/rescore": () => {
        posted = true;
        return new Promise<Response>((r) => (finish = r));
      },
    });
    render(<RunHistory departmentId={3} />);
    await open();
    const user = userEvent.setup();
    const button = await screen.findByRole("button", { name: "Re-score with current settings" });
    await user.click(button);
    expect(button.matches(":disabled")).toBe(true);
    finish(json(run({ id: 20, status: "running", source_run: 12 }), 201));
    await screen.findByText(/Started run #20/);
  });

  test("shows the 400 message", async () => {
    stubApi({
      [`GET ${RUNS}`]: () => json(page([run({ id: 12 })])),
      "POST /api/v2/runs/12/rescore": () =>
        json({ error: { code: "bad_request", message: "That run has no postings to re-score." } }, 400),
    });
    render(<RunHistory departmentId={3} />);
    await open();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Re-score with current settings" }));
    expect((await screen.findByRole("alert")).textContent).toContain("That run has no postings to re-score.");
  });

  test("reads no runs until it is opened", () => {
    const mock = stubApi({});
    render(<RunHistory departmentId={3} />);
    expect(mock).not.toHaveBeenCalled();
  });

  test("a failed load shows an error, not an empty history", async () => {
    stubApi({ [`GET ${RUNS}`]: () => json({ error: { code: "x", message: "Runs are down." } }, 500) });
    render(<RunHistory departmentId={3} />);
    await open();
    expect((await screen.findByRole("alert")).textContent).toContain("Runs are down.");
    expect(screen.queryByText("No runs yet.")).toBeNull();
  });

  describe("the snapshot after a write", () => {
    const RESCORE = "Re-score with current settings";
    const rescoreButton = () => screen.getByRole("button", { name: RESCORE }) as HTMLButtonElement;
    const start = async () => {
      await open();
      await userEvent.setup().click(await screen.findByRole("button", { name: RESCORE }));
    };

    test("after a successful re-score Re-score stays off until the next read arrives, then onStarted gets the run from that read", async () => {
      const second = deferred();
      let n = 0;
      const refreshed = run({ id: 20, status: "running", source_run: 12, posting_count: 77 });
      stubApi({
        [`GET ${RUNS}`]: () => (++n === 1 ? json(page([run({ id: 12 })])) : second.promise),
        "POST /api/v2/runs/12/rescore": () => json(run({ id: 20, status: "running", source_run: 12, posting_count: 1 }), 201),
      });
      const onStarted = vi.fn();
      render(<RunHistory departmentId={3} onStarted={onStarted} />);
      await start();
      await waitFor(() => expect(n).toBe(2));
      expect(rescoreButton().matches(":disabled")).toBe(true);
      expect(onStarted).not.toHaveBeenCalled();
      second.resolve(json(page([refreshed, run({ id: 12 })])));
      await waitFor(() => expect(onStarted).toHaveBeenCalledWith(refreshed));
      await new Promise((r) => setTimeout(r, 20));
      expect(onStarted).toHaveBeenCalledTimes(1);
      await waitFor(() => expect(rescoreButton().matches(":disabled")).toBe(false));
    });

    test("a failed read after a re-score keeps the rows, shows one error with Retry and keeps Re-score off", async () => {
      let n = 0;
      stubApi({
        [`GET ${RUNS}`]: () =>
          ++n === 2 ? json({ error: { code: "x", message: "Runs are down." } }, 500) : json(page([run({ id: 12 })])),
        "POST /api/v2/runs/12/rescore": () => json(run({ id: 20, status: "running", source_run: 12 }), 201),
      });
      const onStarted = vi.fn();
      render(<RunHistory departmentId={3} onStarted={onStarted} />);
      await start();
      expect(await screen.findByText("Runs are down.")).toBeTruthy();
      expect(screen.getAllByText("Runs are down.")).toHaveLength(1);
      expect(rowOf(12)).toBeTruthy();
      expect(rescoreButton().matches(":disabled")).toBe(true);
      await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
      await waitFor(() => expect(screen.queryByText("Runs are down.")).toBeNull());
      await waitFor(() => expect(rescoreButton().matches(":disabled")).toBe(false));
    });

    test("a 409 refreshes the page and follows the active run that the refreshed list shows, never the 409 body", async () => {
      let n = 0;
      const active = run({ id: 21, status: "running", job: 55, posting_count: 5 });
      stubApi({
        [`GET ${RUNS}`]: () => json(page(++n === 1 ? [run({ id: 12 })] : [active, run({ id: 12 })])),
        "POST /api/v2/runs/12/rescore": () =>
          json(
            { error: { code: "run_in_progress", message: "Another run is already active." }, current: { ...active, posting_count: 999 } },
            409,
          ),
      });
      const onStarted = vi.fn();
      render(<RunHistory departmentId={3} onStarted={onStarted} />);
      await start();
      expect((await screen.findByRole("alert")).textContent).toContain("Another run is already active.");
      await waitFor(() => expect(onStarted).toHaveBeenCalledWith(active));
      await new Promise((r) => setTimeout(r, 20));
      expect(onStarted).toHaveBeenCalledTimes(1);
    });

    const PAGE2 = `${RUNS}&page=2`;
    const NEXT = "http://x/api/v2/runs?department=3&page=2";
    const onPageTwo = async () => {
      await open();
      await screen.findByText("#12", { selector: "td" });
      await userEvent.setup().click(screen.getByRole("button", { name: "Next page" }));
      await screen.findByText("#5", { selector: "td" });
    };

    test("a re-score from page 2 goes to page 1 and follows the new run from that snapshot, with no read of the run itself", async () => {
      let posted = false;
      const fresh = run({ id: 100, status: "running", source_run: 5, posting_count: 42 });
      const mock = stubApi({
        [`GET ${RUNS}`]: () =>
          json({ count: 3, next: NEXT, previous: null, results: posted ? [fresh, run({ id: 12 })] : [run({ id: 12 })] }),
        [`GET ${PAGE2}`]: () => json({ count: 2, next: null, previous: "http://x/api/v2/runs?department=3", results: [run({ id: 5 })] }),
        "POST /api/v2/runs/5/rescore": () => {
          posted = true;
          return json(run({ id: 100, status: "running", source_run: 5, posting_count: 1 }), 201);
        },
      });
      const onStarted = vi.fn();
      render(<RunHistory departmentId={3} onStarted={onStarted} />);
      await onPageTwo();
      await userEvent.setup().click(rescoreButton());
      await waitFor(() => expect(onStarted).toHaveBeenCalledWith(fresh));
      expect(rowOf(100)).toBeTruthy();
      expect(mock.mock.calls.some(([u]) => String(u).startsWith("/api/v2/runs/100"))).toBe(false);
      await new Promise((r) => setTimeout(r, 20));
      expect(onStarted).toHaveBeenCalledTimes(1);
    });

    test("a failed page 1 read after a re-score shows one error with Retry, keeps Re-score and paging off, and Retry follows the run", async () => {
      let posted = false;
      let reads = 0;
      const fresh = run({ id: 100, status: "running", source_run: 5 });
      stubApi({
        [`GET ${RUNS}`]: () => {
          if (!posted) return json({ count: 3, next: NEXT, previous: null, results: [run({ id: 12 })] });
          return ++reads === 1
            ? json({ error: { code: "x", message: "Runs are down." } }, 500)
            : json({ count: 3, next: NEXT, previous: null, results: [fresh, run({ id: 12 })] });
        },
        [`GET ${PAGE2}`]: () => json({ count: 2, next: null, previous: "http://x/api/v2/runs?department=3", results: [run({ id: 5 })] }),
        "POST /api/v2/runs/5/rescore": () => {
          posted = true;
          return json(run({ id: 100, status: "running", source_run: 5 }), 201);
        },
      });
      const onStarted = vi.fn();
      render(<RunHistory departmentId={3} onStarted={onStarted} />);
      await onPageTwo();
      await userEvent.setup().click(rescoreButton());
      expect(await screen.findByText("Runs are down.")).toBeTruthy();
      expect(screen.getAllByText("Runs are down.")).toHaveLength(1);
      expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
      // Page 1 has not been read, so there is no row to re-score and no page to move to.
      expect(screen.queryByRole("button", { name: RESCORE })).toBeNull();
      expect(screen.queryByRole("button", { name: "Next page" })).toBeNull();
      expect(onStarted).not.toHaveBeenCalled();
      await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
      await waitFor(() => expect(onStarted).toHaveBeenCalledWith(fresh));
      expect(screen.queryByText("Runs are down.")).toBeNull();
    });

    test("a 409 from page 2 goes to page 1 and follows the active run from that snapshot", async () => {
      let posted = false;
      const active = run({ id: 21, status: "running", job: 55 });
      stubApi({
        [`GET ${RUNS}`]: () =>
          json({ count: 3, next: NEXT, previous: null, results: posted ? [active, run({ id: 12 })] : [run({ id: 12 })] }),
        [`GET ${PAGE2}`]: () => json({ count: 2, next: null, previous: "http://x/api/v2/runs?department=3", results: [run({ id: 5 })] }),
        "POST /api/v2/runs/5/rescore": () => {
          posted = true;
          return json({ error: { code: "run_in_progress", message: "Another run is already active." }, current: active }, 409);
        },
      });
      const onStarted = vi.fn();
      render(<RunHistory departmentId={3} onStarted={onStarted} />);
      await onPageTwo();
      await userEvent.setup().click(rescoreButton());
      await waitFor(() => expect(onStarted).toHaveBeenCalledWith(active));
      expect(rowOf(21)).toBeTruthy();
      expect(screen.queryByText(/Started run/)).toBeNull();
    });

    test("a started run missing from page 1 says so in the one error place and stops waiting", async () => {
      stubApi({
        [`GET ${RUNS}`]: () => json({ count: 2, next: NEXT, previous: null, results: [run({ id: 12 })] }),
        "POST /api/v2/runs/12/rescore": () => json(run({ id: 100, status: "running", source_run: 12 }), 201),
      });
      const onStarted = vi.fn();
      render(<RunHistory departmentId={3} onStarted={onStarted} />);
      await start();
      expect((await screen.findByRole("alert")).textContent).toContain("not on the first page");
      expect(screen.getAllByRole("alert")).toHaveLength(1);
      expect(onStarted).not.toHaveBeenCalled();
      expect(screen.queryByText(/Started run/)).toBeNull();
      await waitFor(() => expect(rescoreButton().matches(":disabled")).toBe(false));
      expect((screen.getByRole("button", { name: "Next page" }) as HTMLButtonElement).matches(":disabled")).toBe(false);
    });

    test("re-scoring a run that is itself a re-score names the collecting run in the notice, as the list does", async () => {
      let posted = false;
      stubApi({
        [`GET ${RUNS}`]: () =>
          json(
            page(
              posted
                ? [run({ id: 100, status: "running", source_run: 1 }), run({ id: 12, source_run: 1 })]
                : [run({ id: 12, source_run: 1 })],
            ),
          ),
        "POST /api/v2/runs/12/rescore": () => {
          posted = true;
          return json(run({ id: 100, status: "running", source_run: 12 }), 201);
        },
      });
      render(<RunHistory departmentId={3} onStarted={vi.fn()} />);
      await start();
      expect(await screen.findByText("Started run #100, a re-score of run #1.")).toBeTruthy();
      expect(within(rowOf(100)).getByText("Re-score of run #1")).toBeTruthy();
    });

    test("Re-score stays off while the page says so, and reports busy from the POST until the run is followed", async () => {
      const second = deferred();
      let n = 0;
      stubApi({
        [`GET ${RUNS}`]: () => (++n === 1 ? json(page([run({ id: 12 })])) : second.promise),
        "POST /api/v2/runs/12/rescore": () => json(run({ id: 20, status: "running", source_run: 12 }), 201),
      });
      const onBusy = vi.fn();
      const view = render(<RunHistory departmentId={3} disabled onBusy={onBusy} />);
      await open();
      await screen.findByText("#12", { selector: "td" });
      expect(rescoreButton().matches(":disabled")).toBe(true);
      view.rerender(<RunHistory departmentId={3} onBusy={onBusy} onStarted={vi.fn()} />);
      await userEvent.setup().click(rescoreButton());
      await waitFor(() => expect(n).toBe(2));
      expect(onBusy).toHaveBeenLastCalledWith(true);
      second.resolve(json(page([run({ id: 20, status: "running", source_run: 12 }), run({ id: 12 })])));
      await waitFor(() => expect(onBusy).toHaveBeenLastCalledWith(false));
    });

    test("the history cannot be hidden while a re-score is out, so the page never loses track of it", async () => {
      const post = deferred();
      stubApi({
        [`GET ${RUNS}`]: () => json(page([run({ id: 12 })])),
        "POST /api/v2/runs/12/rescore": () => post.promise,
      });
      const onBusy = vi.fn();
      render(<RunHistory departmentId={3} onBusy={onBusy} onStarted={vi.fn()} />);
      await open();
      await screen.findByText("#12", { selector: "td" });
      await userEvent.setup().click(rescoreButton());
      const hide = screen.getByRole("button", { name: "Hide run history" }) as HTMLButtonElement;
      await waitFor(() => expect(hide.matches(":disabled")).toBe(true));
      post.resolve(json({ error: { code: "bad_request", message: "That run has no postings." } }, 400));
      await waitFor(() => expect(hide.matches(":disabled")).toBe(false));
      expect(onBusy).toHaveBeenLastCalledWith(false);
    });
  });

  describe("pages", () => {
    const twoPages = (extra: Record<string, () => Response | Promise<Response>> = {}) =>
      stubApi({
        [`GET ${RUNS}`]: () => json({ count: 2, next: "http://x/api/v2/runs?department=3&page=2", previous: null, results: [run({ id: 12 })] }),
        [`GET ${RUNS}&page=2`]: () =>
          json({ count: 2, next: null, previous: "http://x/api/v2/runs?department=3", results: [run({ id: 5 })] }),
        ...extra,
      });
    const next = () => screen.getByRole("button", { name: "Next page" }) as HTMLButtonElement;

    test("paging is off while a re-score is pending, so its error cannot land beside another page", async () => {
      let finish: (r: Response) => void = () => {};
      twoPages({ "POST /api/v2/runs/12/rescore": () => new Promise<Response>((r) => (finish = r)) });
      render(<RunHistory departmentId={3} />);
      await open();
      await userEvent.setup().click(await screen.findByRole("button", { name: "Re-score with current settings" }));
      expect(next().matches(":disabled")).toBe(true);
      finish(json({ error: { code: "bad_request", message: "That run has no postings." } }, 400));
      expect((await screen.findByRole("alert")).textContent).toContain("That run has no postings.");
      expect(rowOf(12)).toBeTruthy();
      await waitFor(() => expect(next().matches(":disabled")).toBe(false));
    });

    test("a message about one page is gone once another page is opened", async () => {
      twoPages({
        "POST /api/v2/runs/12/rescore": () => json({ error: { code: "bad_request", message: "That run has no postings." } }, 400),
      });
      render(<RunHistory departmentId={3} />);
      await open();
      await userEvent.setup().click(await screen.findByRole("button", { name: "Re-score with current settings" }));
      await screen.findByRole("alert");
      await userEvent.setup().click(next());
      await screen.findByText("#5", { selector: "td" });
      expect(screen.queryByRole("alert")).toBeNull();
    });
  });

  describe("while a re-score is pending", () => {
    const pendingRescore = () => {
      let finish: (r: Response) => void = () => {};
      stubApi({
        [`GET ${RUNS}`]: () => json(page([run({ id: 12 })])),
        "GET /api/v2/runs?department=4": () => json(page([run({ id: 30, department: 4 })])),
        "POST /api/v2/runs/12/rescore": () => new Promise<Response>((r) => (finish = r)),
      });
      return (r: Response) => finish(r);
    };
    const startRescore = async () => {
      await open();
      await userEvent.setup().click(await screen.findByRole("button", { name: "Re-score with current settings" }));
    };
    const settle = () => new Promise((r) => setTimeout(r, 20));

    test("switching departments (the list is keyed by department) never calls onStarted with the late reply", async () => {
      const finish = pendingRescore();
      const onStarted = vi.fn();
      const view = render(<RunHistory key={3} departmentId={3} onStarted={onStarted} />);
      await startRescore();
      view.rerender(<RunHistory key={4} departmentId={4} onStarted={onStarted} />);
      finish(json(run({ id: 20, status: "running", source_run: 12 }), 201));
      await settle();
      expect(onStarted).not.toHaveBeenCalled();
    });

    test("switching departments on the same mount drops the late reply", async () => {
      const finish = pendingRescore();
      const onStarted = vi.fn();
      const view = render(<RunHistory departmentId={3} onStarted={onStarted} />);
      await startRescore();
      view.rerender(<RunHistory departmentId={4} onStarted={onStarted} />);
      finish(json(run({ id: 20, status: "running", source_run: 12 }), 201));
      await settle();
      expect(onStarted).not.toHaveBeenCalled();
      expect(screen.queryByText(/Started run #20/)).toBeNull();
    });

    test("hiding the history (the item closed) drops the late reply", async () => {
      const finish = pendingRescore();
      const onStarted = vi.fn();
      render(<RunHistory departmentId={3} onStarted={onStarted} />);
      await startRescore();
      await userEvent.setup().click(screen.getByRole("button", { name: "Hide run history" }));
      finish(json(run({ id: 20, status: "running", source_run: 12 }), 201));
      await settle();
      expect(onStarted).not.toHaveBeenCalled();
    });

    test("leaving the page drops the late reply without an error", async () => {
      const finish = pendingRescore();
      const spy = vi.spyOn(console, "error").mockImplementation(() => {});
      const onStarted = vi.fn();
      const view = render(<RunHistory departmentId={3} onStarted={onStarted} />);
      await startRescore();
      view.unmount();
      finish(json(run({ id: 20, status: "running", source_run: 12 }), 201));
      await settle();
      expect(onStarted).not.toHaveBeenCalled();
      expect(spy).not.toHaveBeenCalled();
      spy.mockRestore();
    });
  });

  describe("when another run is already active (409 run_in_progress)", () => {
    const conflict = (current: unknown) =>
      json({ error: { code: "run_in_progress", message: "Another run is already active." }, current }, 409);
    const rescore = async () => {
      await open();
      await userEvent.setup().click(await screen.findByRole("button", { name: "Re-score with current settings" }));
    };
    const settle = () => new Promise((r) => setTimeout(r, 20));

    test("shows the message and follows the active run through onStarted", async () => {
      const active = run({ id: 21, status: "running", job: 55 });
      let posted = false;
      stubApi({
        [`GET ${RUNS}`]: () => json(page(posted ? [active, run({ id: 12 })] : [run({ id: 12 })])),
        "POST /api/v2/runs/12/rescore": () => {
          posted = true;
          return conflict(active);
        },
      });
      const onStarted = vi.fn();
      render(<RunHistory departmentId={3} onStarted={onStarted} />);
      await rescore();
      expect((await screen.findByRole("alert")).textContent).toContain("Another run is already active.");
      await waitFor(() => expect(onStarted).toHaveBeenCalledWith(active));
      expect(screen.queryByText(/Started run/)).toBeNull();
      expect(screen.getByRole("button", { name: "Re-score with current settings" }).matches(":disabled")).toBe(false);
    });

    test("an active run of another department is not followed", async () => {
      stubApi({
        [`GET ${RUNS}`]: () => json(page([run({ id: 12 })])),
        "POST /api/v2/runs/12/rescore": () => conflict(run({ id: 21, department: 4, status: "running" })),
      });
      const onStarted = vi.fn();
      render(<RunHistory departmentId={3} onStarted={onStarted} />);
      await rescore();
      await screen.findByRole("alert");
      expect(onStarted).not.toHaveBeenCalled();
    });

    test("the conflict reply after the department changed is ignored", async () => {
      let finish: (r: Response) => void = () => {};
      stubApi({
        [`GET ${RUNS}`]: () => json(page([run({ id: 12 })])),
        "POST /api/v2/runs/12/rescore": () => new Promise<Response>((r) => (finish = r)),
      });
      const onStarted = vi.fn();
      const view = render(<RunHistory key={3} departmentId={3} onStarted={onStarted} />);
      await rescore();
      view.rerender(<RunHistory key={4} departmentId={4} onStarted={onStarted} />);
      finish(conflict(run({ id: 21, status: "running" })));
      await settle();
      expect(onStarted).not.toHaveBeenCalled();
    });
  });

  describe("when the page starts or finishes a run", () => {
    test("a new refreshKey reads the open history again, even when no run is running", async () => {
      let rows = [run({ id: 12 })];
      const mock = stubApi({ [`GET ${RUNS}`]: () => json(page(rows)) });
      const view = render(<RunHistory departmentId={3} refreshKey="a" />);
      await open();
      await screen.findByText("#12", { selector: "td" });
      rows = [run({ id: 20, status: "running", source_run: 12 }), run({ id: 12 })];
      view.rerender(<RunHistory departmentId={3} refreshKey="b" />);
      expect(await screen.findByText("#20", { selector: "td" })).toBeTruthy();
      expect(mock.mock.calls.filter(([u]) => String(u) === RUNS)).toHaveLength(2);
    });

    test("a failed re-read shows the error, never an empty history, and the next key recovers", async () => {
      let fail = false;
      stubApi({
        [`GET ${RUNS}`]: () =>
          fail ? json({ error: { code: "x", message: "Runs are down." } }, 500) : json(page([run({ id: 12 })])),
      });
      const view = render(<RunHistory departmentId={3} refreshKey="a" />);
      await open();
      await screen.findByText("#12", { selector: "td" });
      fail = true;
      view.rerender(<RunHistory departmentId={3} refreshKey="b" />);
      expect((await screen.findByRole("alert")).textContent).toContain("Runs are down.");
      expect(screen.queryByText("No runs yet.")).toBeNull();
      fail = false;
      view.rerender(<RunHistory departmentId={3} refreshKey="c" />);
      expect(await screen.findByText("#12", { selector: "td" })).toBeTruthy();
    });
  });
});
