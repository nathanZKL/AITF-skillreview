import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, test, vi } from "vitest";
import { deferred, json, page, run, stubApi } from "./coverageTestKit";
import { RunHistory } from "./RunHistory";

afterEach(() => vi.unstubAllGlobals());

const RUNS = "/api/v2/runs?department=3";
const PAGE2 = `${RUNS}&page=2`;
const NEXT = "http://x/api/v2/runs?department=3&page=2";
const RESCORE = "Re-score with current settings";
const open = async () => {
  await userEvent.setup().click(screen.getByRole("button", { name: "Show run history" }));
};
const rowOf = (id: number) => screen.getByText(`#${id}`, { selector: "td" }).closest("tr") as HTMLElement;
const rescoreButton = () => screen.getByRole("button", { name: RESCORE }) as HTMLButtonElement;
const twoPages = (extra: Record<string, () => Response | Promise<Response>> = {}) =>
  stubApi({
    [`GET ${RUNS}`]: () => json({ count: 2, next: NEXT, previous: null, results: [run({ id: 12 })] }),
    [`GET ${PAGE2}`]: () => json({ count: 2, next: null, previous: "http://x/api/v2/runs?department=3", results: [run({ id: 5 })] }),
    ...extra,
  });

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
    expect(screen.getAllByRole("button", { name: RESCORE })).toHaveLength(1);
    expect(within(rowOf(11)).getByRole("button", { name: RESCORE })).toBeTruthy();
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

  test("Show and Hide are never off, whatever the page says", async () => {
    stubApi({ [`GET ${RUNS}`]: () => json(page([run({ id: 12 })])) });
    render(<RunHistory departmentId={3} disabled />);
    await open();
    await screen.findByText("#12", { selector: "td" });
    const hide = screen.getByRole("button", { name: "Hide run history" }) as HTMLButtonElement;
    expect(hide.matches(":disabled")).toBe(false);
    await userEvent.setup().click(hide);
    expect(screen.queryByText("#12", { selector: "td" })).toBeNull();
  });

  describe("re-score", () => {
    test("a click hands the row's run to the page, which does the request", async () => {
      const mock = stubApi({ [`GET ${RUNS}`]: () => json(page([run({ id: 12 })])) });
      const onRescore = vi.fn();
      render(<RunHistory departmentId={3} onRescore={onRescore} />);
      await open();
      await userEvent.setup().click(await screen.findByRole("button", { name: RESCORE }));
      expect(onRescore).toHaveBeenCalledTimes(1);
      expect(onRescore.mock.calls[0][0]).toMatchObject({ id: 12 });
      expect(mock.mock.calls.some(([, i]) => i?.method === "POST")).toBe(false);
    });

    test("Re-score is off while the page says so, and on once it does not", async () => {
      stubApi({ [`GET ${RUNS}`]: () => json(page([run({ id: 12 })])) });
      const view = render(<RunHistory departmentId={3} disabled />);
      await open();
      await screen.findByText("#12", { selector: "td" });
      expect(rescoreButton().matches(":disabled")).toBe(true);
      view.rerender(<RunHistory departmentId={3} />);
      expect(rescoreButton().matches(":disabled")).toBe(false);
    });

    test("Re-score is off while the list is read again, and keeps its rows", async () => {
      const second = deferred();
      let n = 0;
      stubApi({ [`GET ${RUNS}`]: () => (++n === 1 ? json(page([run({ id: 12 })])) : second.promise) });
      const view = render(<RunHistory departmentId={3} refreshKey="a" />);
      await open();
      await screen.findByText("#12", { selector: "td" });
      view.rerender(<RunHistory departmentId={3} refreshKey="b" />);
      await waitFor(() => expect(n).toBe(2));
      expect(rescoreButton().matches(":disabled")).toBe(true);
      second.resolve(json(page([run({ id: 12 })])));
      await waitFor(() => expect(rescoreButton().matches(":disabled")).toBe(false));
    });
  });

  describe("the two notices are read from the list, not kept as text", () => {
    const rows = [run({ id: 100, status: "running", source_run: 12 }), run({ id: 12 })];

    test("the announced run's row gives the notice, with the run it re-scores", async () => {
      stubApi({ [`GET ${RUNS}`]: () => json(page(rows)) });
      render(<RunHistory departmentId={3} announcedId={100} />);
      await open();
      expect(await screen.findByText("Started run #100, a re-score of run #12.")).toBeTruthy();
    });

    test("re-scoring a run that is itself a re-score names the run it collects from, as the list does", async () => {
      stubApi({
        [`GET ${RUNS}`]: () =>
          json(page([run({ id: 100, status: "running", source_run: 1 }), run({ id: 12, source_run: 1 })])),
      });
      render(<RunHistory departmentId={3} announcedId={100} />);
      await open();
      expect(await screen.findByText("Started run #100, a re-score of run #1.")).toBeTruthy();
      expect(within(rowOf(100)).getByText("Re-score of run #1")).toBeTruthy();
    });

    test("no notice while the announced run is not on the list that was read", async () => {
      stubApi({ [`GET ${RUNS}`]: () => json(page([run({ id: 12 })])) });
      render(<RunHistory departmentId={3} announcedId={100} />);
      await open();
      await screen.findByText("#12", { selector: "td" });
      expect(screen.queryByText(/Started run/)).toBeNull();
    });

    test("the blocked text shows while the blocking run's row is running, and goes when the row says it is done", async () => {
      let status = "running";
      stubApi({ [`GET ${RUNS}`]: () => json(page([run({ id: 21, status, job: 55 }), run({ id: 12 })])) });
      const view = render(<RunHistory departmentId={3} blockedId={21} refreshKey="a" />);
      await open();
      expect((await screen.findByRole("alert")).textContent).toMatch(/Another run is already active.*#21/);
      status = "succeeded";
      view.rerender(<RunHistory departmentId={3} blockedId={21} refreshKey="b" />);
      await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    });

    test("neither notice shows while the list is being read or has failed: a failed read is one error with Retry", async () => {
      let n = 0;
      stubApi({
        [`GET ${RUNS}`]: () => (++n === 2 ? json({ error: { code: "x", message: "Runs are down." } }, 500) : json(page(rows))),
      });
      const view = render(<RunHistory departmentId={3} announcedId={100} refreshKey="a" />);
      await open();
      await screen.findByText(/Started run #100/);
      view.rerender(<RunHistory departmentId={3} announcedId={100} blockedId={100} refreshKey="b" />);
      expect(await screen.findByText("Runs are down.")).toBeTruthy();
      expect(screen.getAllByRole("alert")).toHaveLength(1);
      expect(screen.queryByText(/Started run/)).toBeNull();
      expect(screen.queryByText(/Another run/)).toBeNull();
      await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
      await screen.findByText(/Started run #100/);
      expect(screen.queryByText("Runs are down.")).toBeNull();
    });
  });

  describe("a failure of the request, shown beside the list", () => {
    test("shows next to the list, and is hidden while the list's own read has failed", async () => {
      let fail = false;
      stubApi({
        [`GET ${RUNS}`]: () =>
          fail ? json({ error: { code: "x", message: "Runs are down." } }, 500) : json(page([run({ id: 12 })])),
      });
      const view = render(<RunHistory departmentId={3} problem="That run has no postings." refreshKey="a" />);
      await open();
      await screen.findByText("#12", { selector: "td" });
      expect(screen.getAllByRole("alert")).toHaveLength(1);
      expect(screen.getByText("That run has no postings.")).toBeTruthy();
      fail = true;
      view.rerender(<RunHistory departmentId={3} problem="That run has no postings." refreshKey="b" />);
      await screen.findByText("Runs are down.");
      expect(screen.getAllByRole("alert")).toHaveLength(1);
      expect(screen.queryByText("That run has no postings.")).toBeNull();
    });

    test("shows while the history is hidden", () => {
      stubApi({});
      render(<RunHistory departmentId={3} problem="That run has no postings." />);
      expect(screen.getByText("That run has no postings.")).toBeTruthy();
    });
  });

  describe("pages", () => {
    const next = () => screen.getByRole("button", { name: "Next page" }) as HTMLButtonElement;
    const previous = () => screen.getByRole("button", { name: "Previous page" }) as HTMLButtonElement;

    test("paging is off while the page says so, so no message can land beside another page", async () => {
      twoPages();
      const view = render(<RunHistory departmentId={3} disabled />);
      await open();
      await screen.findByText("#12", { selector: "td" });
      expect(next().matches(":disabled")).toBe(true);
      view.rerender(<RunHistory departmentId={3} />);
      expect(next().matches(":disabled")).toBe(false);
    });

    test("opening another page tells the page, so it drops the messages of the old one", async () => {
      twoPages();
      const onPage = vi.fn();
      render(<RunHistory departmentId={3} onPage={onPage} />);
      await open();
      await screen.findByText("#12", { selector: "td" });
      await userEvent.setup().click(next());
      await screen.findByText("#5", { selector: "td" });
      expect(onPage).toHaveBeenCalledTimes(1);
      await userEvent.setup().click(previous());
      await screen.findByText("#12", { selector: "td" });
      expect(onPage).toHaveBeenCalledTimes(2);
    });

    test("a new followed run goes back to page 1 and reads it again", async () => {
      const mock = twoPages();
      const view = render(<RunHistory departmentId={3} followedId={null} />);
      await open();
      await screen.findByText("#12", { selector: "td" });
      await userEvent.setup().click(next());
      await screen.findByText("#5", { selector: "td" });
      view.rerender(<RunHistory departmentId={3} followedId={100} />);
      await screen.findByText("#12", { selector: "td" });
      expect(screen.queryByText("#5", { selector: "td" })).toBeNull();
      expect(mock.mock.calls.filter(([u]) => String(u) === RUNS).length).toBeGreaterThanOrEqual(2);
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
