import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { AuthProvider } from "../../app/auth";
import { coverage, deferred, json, list, page, run, stubApi } from "./coverageTestKit";
import { POLL_MS, SkillsPage } from "./SkillsPage";

const CS = { id: 3, code: "CS", name: "Computer Science" };
const ME = { id: 4, code: "ME", name: "Mechanics" };
const USER = { username: "ada", name: "Ada", role: "faculty", departments: [CS, ME] };
const SKILL = {
  id: 88, key: "pytorch", name: "PyTorch", aliases: [], description: "", core: true, status: "active", version: 1, score: null,
};
const job = (status: string) => ({
  id: 51, kind: "skills.coverage", status, progress: 40, message: "Matching", department: 3,
  created_at: "2026-12-16T18:04:11Z", finished_at: status === "running" ? null : "2026-12-16T18:09:11Z",
});
const COVERAGE = "/api/v2/coverage?department=3&skill=88";

const renderPage = (entry = "/skills?department=3") =>
  render(
    <AuthProvider>
      <MemoryRouter initialEntries={[entry]}>
        <SkillsPage />
      </MemoryRouter>
    </AuthProvider>,
  );
const user = () => userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
const advance = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

const base = {
  "GET /api/v2/auth/me": () => json(USER),
  "GET /api/v2/skills?department=3": () => json(page([SKILL])),
  "GET /api/v2/runs?department=3": () => json(page([run()])),
  "GET /api/v2/skills/88": () => json(SKILL),
  "GET /api/v2/skills/88/scores": () => json(page([])),
  "GET /api/v2/skills/88/evidence": () => json(page([])),
  "GET /api/v2/suggestions?item_type=skill&item_id=88&status=pending": () => json(page([])),
};

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the page keeps the coverage refresh while a skill is open", () => {
  test("a refresh started in the list ends while a skill shows Waiting: the open panel reads coverage again", async () => {
    let state = "running";
    let reads = 0;
    stubApi({
      ...base,
      [`GET ${COVERAGE}`]: () => {
        reads += 1;
        return json(list([state === "running" ? coverage({ status: "waiting", quote: "" }) : coverage({ version: 2 })]));
      },
      "POST /api/v2/coverage/refresh": () => json({ job: 51 }, 202),
      "GET /api/v2/jobs/51": () => json(job(state)),
    });
    renderPage();
    await screen.findByRole("link", { name: "PyTorch" });
    await user().click(await screen.findByRole("button", { name: "Refresh coverage" }, { timeout: 5000 }));
    await screen.findByLabelText("Coverage progress", {}, { timeout: 5000 });
    await user().click(screen.getByRole("link", { name: "PyTorch" }));
    expect(await screen.findByText("Waiting for the model")).toBeTruthy();
    // The refresh is still shown and followed beside the open skill.
    expect(screen.getByLabelText("Coverage progress")).toBeTruthy();
    state = "succeeded";
    await advance(POLL_MS);
    expect(await screen.findByText("Covered", { selector: "span" })).toBeTruthy();
    expect(screen.queryByText("Waiting for the model")).toBeNull();
    await waitFor(() => expect(reads).toBe(2));
  });

  test("an unsaved note in the open panel survives the end of the refresh", async () => {
    let state = "running";
    stubApi({
      ...base,
      [`GET ${COVERAGE}`]: () => json(list([coverage({ status: "needs verification", quote: "" })])),
      "POST /api/v2/coverage/refresh": () => json({ job: 51 }, 202),
      "GET /api/v2/jobs/51": () => json(job(state)),
    });
    renderPage("/skills?department=3&skill=88");
    await user().click(await screen.findByRole("button", { name: "Refresh coverage" }, { timeout: 5000 }));
    await screen.findByLabelText("Coverage progress", {}, { timeout: 5000 });
    await user().type(await screen.findByLabelText("Note"), "Mine");
    state = "succeeded";
    await advance(POLL_MS);
    await screen.findByText(/Job: succeeded/);
    expect((screen.getByLabelText("Note") as HTMLInputElement).value).toBe("Mine");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("a failed poll while a skill is open does not leave Refresh disabled", async () => {
    let polls = 0;
    stubApi({
      ...base,
      [`GET ${COVERAGE}`]: () => json(list([coverage()])),
      "POST /api/v2/coverage/refresh": () => json({ job: 51 }, 202),
      "GET /api/v2/jobs/51": () => {
        polls += 1;
        if (polls === 2) return json({ error: { code: "x", message: "Job store is down." } }, 503);
        return json(job(polls === 1 ? "running" : "succeeded"));
      },
    });
    renderPage("/skills?department=3&skill=88");
    await user().click(await screen.findByRole("button", { name: "Refresh coverage" }, { timeout: 5000 }));
    await screen.findByLabelText("Coverage progress", {}, { timeout: 5000 });
    await advance(POLL_MS);
    await screen.findByText("Job store is down.");
    await advance(POLL_MS);
    await screen.findByText(/Job: succeeded/);
    expect(screen.getByRole("button", { name: "Refresh coverage" }).matches(":disabled")).toBe(false);
  });
});

describe("a re-score reply after the department changed", () => {
  test("does not replace the new department's run or leave Start run disabled", async () => {
    let finish: (r: Response) => void = () => {};
    stubApi({
      ...base,
      "GET /api/v2/skills?department=4": () => json(page([])),
      "GET /api/v2/runs?department=4": () => json(page([run({ id: 30, department: 4, job: 60 })])),
      "POST /api/v2/runs/12/rescore": () => new Promise<Response>((r) => (finish = r)),
    });
    renderPage();
    await user().click(await screen.findByRole("button", { name: "Show run history" }));
    await user().click(await screen.findByRole("button", { name: "Re-score with current settings" }));
    await user().selectOptions(screen.getByLabelText("Department"), "4");
    await waitFor(() => expect(screen.getByText("Postings: 120")).toBeTruthy());
    finish(json(run({ id: 20, department: 3, status: "running", job: 41, source_run: 12 }), 201));
    await advance(50);
    const latest = screen.getByRole("heading", { name: "Latest run" }).closest("section") as HTMLElement;
    expect(within(latest).getByText("succeeded")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Start run" }).matches(":disabled")).toBe(false);
  });
});

describe("run history after the page starts or ends a run", () => {
  test("a run started with Start run appears in the open history that had no running run", async () => {
    let started = false;
    stubApi({
      ...base,
      [`GET ${"/api/v2/runs?department=3"}`]: () =>
        json(page(started ? [run({ id: 20, status: "running", job: 70 }), run()] : [run()])),
      "POST /api/v2/runs": () => {
        started = true;
        return json(run({ id: 20, status: "running", job: 70 }), 201);
      },
      "GET /api/v2/jobs/70": () => json({ ...job("running"), id: 70, kind: "run" }),
    });
    renderPage();
    await user().click(await screen.findByRole("button", { name: "Show run history" }));
    await screen.findByText("#12", { selector: "td" });
    await user().click(screen.getByRole("button", { name: "Start run" }));
    expect(await screen.findByText("#20", { selector: "td" })).toBeTruthy();
  });
});

describe("Start run and re-score exclude each other", () => {
  const RESCORE = "Re-score with current settings";
  const openHistory = async () => user().click(await screen.findByRole("button", { name: "Show run history" }));

  test("Re-score is off, and sends nothing, until the page's first runs read has settled", async () => {
    const first = deferred();
    let reads = 0;
    const mock = stubApi({
      ...base,
      "GET /api/v2/runs?department=3": () => (++reads === 1 ? first.promise : json(page([run()]))),
    });
    renderPage();
    await openHistory();
    const button = (await screen.findByRole("button", { name: RESCORE })) as HTMLButtonElement;
    expect(button.matches(":disabled")).toBe(true);
    await user().click(button);
    expect(mock.mock.calls.some(([, i]) => i?.method === "POST")).toBe(false);
    // The late answer is a running run: the page follows it, and Re-score stays off while it runs.
    first.resolve(json(page([run({ status: "running", job: 41 })])));
    await waitFor(() => expect(screen.getByRole("button", { name: "Start run" }).matches(":disabled")).toBe(true));
    expect(mock.mock.calls.some(([, i]) => i?.method === "POST")).toBe(false);
  });

  test("Start run is off while a re-score is out", async () => {
    let finish: (r: Response) => void = () => {};
    stubApi({
      ...base,
      "POST /api/v2/runs/12/rescore": () => new Promise<Response>((r) => (finish = r)),
    });
    renderPage();
    await openHistory();
    await user().click(await screen.findByRole("button", { name: RESCORE }));
    expect(screen.getByRole("button", { name: "Start run" }).matches(":disabled")).toBe(true);
    finish(json(run({ id: 20, status: "failed", source_run: 12 }), 400));
    await waitFor(() => expect(screen.getByRole("button", { name: "Start run" }).matches(":disabled")).toBe(false));
  });

  test("Re-score is off while Start run is out", async () => {
    stubApi({
      ...base,
      "POST /api/v2/runs": () => new Promise<Response>(() => {}),
    });
    renderPage();
    await openHistory();
    const button = (await screen.findByRole("button", { name: RESCORE })) as HTMLButtonElement;
    await waitFor(() => expect(screen.getByRole("button", { name: "Start run" }).matches(":disabled")).toBe(false));
    await user().click(screen.getByRole("button", { name: "Start run" }));
    expect(button.matches(":disabled")).toBe(true);
  });
});
