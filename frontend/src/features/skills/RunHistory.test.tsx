import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, test, vi } from "vitest";
import { json, page, run, stubApi } from "./coverageTestKit";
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
    const mock = stubApi({
      [`GET ${RUNS}`]: () => json(page([run({ id: 12 })])),
      "POST /api/v2/runs/12/rescore": () => json(started, 201),
    });
    const onStarted = vi.fn();
    render(<RunHistory departmentId={3} onStarted={onStarted} />);
    await open();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Re-score with current settings" }));
    expect(await screen.findByText("Started run #20, a re-score of run #12.")).toBeTruthy();
    expect(onStarted).toHaveBeenCalledWith(started);
    expect(mock.mock.calls.some(([u, i]) => String(u) === "/api/v2/runs/12/rescore" && i?.method === "POST")).toBe(true);
  });

  test("buttons are disabled while the re-score is pending", async () => {
    let finish: (r: Response) => void = () => {};
    stubApi({
      [`GET ${RUNS}`]: () => json(page([run({ id: 12 })])),
      "POST /api/v2/runs/12/rescore": () => new Promise<Response>((r) => (finish = r)),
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
});
