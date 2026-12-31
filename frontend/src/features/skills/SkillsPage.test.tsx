import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { AuthProvider } from "../../app/auth";
import { POLL_MS, SkillsPage } from "./SkillsPage";

const CS = { id: 3, code: "CS", name: "Computer Science" };
const ME = { id: 4, code: "ME", name: "Mechanics" };

const me = (departments: (typeof CS)[]) => ({
  username: "ada",
  name: "Ada Lovelace",
  role: "faculty",
  departments,
});

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

type Handler = (init?: RequestInit) => Response | Promise<Response>;

/** Routes fetch by "METHOD url"; csrf sets the cookie like the real server. */
function stubApi(handlers: Record<string, Handler>) {
  const mock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/v2/auth/csrf") {
      document.cookie = "csrftoken=tok123; path=/";
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    const key = `${init?.method ?? "GET"} ${url}`;
    const handler = handlers[key];
    if (!handler) throw new Error(`unexpected fetch ${key}`);
    return Promise.resolve(handler(init));
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

type Mock = ReturnType<typeof stubApi>;

const calls = (mock: Mock, method: string, url: string) =>
  mock.mock.calls.filter(([u, init]) => String(u) === url && (init?.method ?? "GET") === method);

const renderPage = (entry = "/skills") =>
  render(
    <AuthProvider>
      <MemoryRouter initialEntries={[entry]}>
        <SkillsPage />
      </MemoryRouter>
    </AuthProvider>,
  );

// Fixtures: small, synthetic, from the plan's examples.
const STARTED = "2026-12-16T18:04:11Z";
const SKILLS_3 = "/api/v2/skills?department=3";
const RUNS_3 = "/api/v2/runs?department=3";
const SKILLS_4 = "/api/v2/skills?department=4";
const RUNS_4 = "/api/v2/runs?department=4";
const JOB_41 = "/api/v2/jobs/41";
const RUN_12 = "/api/v2/runs/12";

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });

const MIXED_SOURCES = {
  "greenhouse:stripe": { status: "ok", postings: 1840 },
  "lever:acme": { status: "failed", error: "HTTP Error 404: Not Found" },
  hn: { status: "ok", postings: 312 },
};

const run = (overrides: Record<string, unknown> = {}) => ({
  id: 12,
  department: 3,
  status: "succeeded",
  message: "",
  job: 41,
  started_at: STARTED,
  finished_at: "2026-12-16T18:06:00Z",
  posting_count: 2152,
  source_results: MIXED_SOURCES,
  settings: {
    weights: { demand: 0.4, growth: 0.2, gap: 0.3, expert: 0.1 },
    thresholds: {},
    sources: { greenhouse: ["stripe"], lever: ["acme"], hn: true },
    version: 1,
  },
  ...overrides,
});

const RUNNING = run({ status: "running", finished_at: null, posting_count: 0, source_results: {} });

const score = (overrides: Record<string, unknown> = {}) => ({
  run: 12,
  scored_at: "2026-12-16T18:06:00Z",
  demand: 0.03125,
  growth: 0.5,
  gap: 0.5,
  expert: 0,
  total: 0.2625,
  rank: 4,
  growth_label: "not enough data",
  ...overrides,
});

const skill = (overrides: Record<string, unknown> = {}) => ({
  id: 88,
  key: "pytorch",
  name: "PyTorch",
  aliases: [],
  description: "",
  core: true,
  status: "active",
  version: 1,
  score: score(),
  ...overrides,
});

const PYTORCH = skill();
const KUBERNETES = skill({ id: 89, key: "kubernetes", name: "Kubernetes", score: null });
// Department 4 has no run, so its skill has no score.
const CAD = skill({ id: 90, key: "cad", name: "CAD", score: null });
const UNSCORED_PYTORCH = skill({ score: null });

const SKILLS_3_PAGE_2 = "/api/v2/skills?department=3&page=2";
/** Two skills pages for department 3, linked by an absolute `next` as the server sends it. */
const twoPages = (first: unknown, second: unknown): Record<string, Handler> => ({
  [`GET ${SKILLS_3}`]: () =>
    json({ count: 2, next: `http://testserver${SKILLS_3_PAGE_2}`, previous: null, results: [first] }),
  [`GET ${SKILLS_3_PAGE_2}`]: () =>
    json({ count: 2, next: null, previous: `http://testserver${SKILLS_3}`, results: [second] }),
});

const job = (overrides: Record<string, unknown> = {}) => ({
  id: 41,
  kind: "skills.run",
  status: "running",
  progress: 40,
  message: "Collected 2 of 5 sources",
  department: 3,
  created_at: STARTED,
  finished_at: null,
  ...overrides,
});

type Scene = {
  user: unknown;
  skills: unknown[];
  runs: unknown[];
  run: unknown;
  job: unknown;
  post: Handler;
};

/** Mutable server state; handlers read it lazily so a test can change it mid-flight. */
function scene(init: Partial<Scene> = {}, extra: Record<string, Handler> = {}) {
  const s: Scene = {
    user: me([CS]),
    skills: [PYTORCH, KUBERNETES],
    runs: [run()],
    run: run(),
    job: job({ status: "succeeded", progress: 100 }),
    post: () => json(RUNNING, 201),
    ...init,
  };
  const mock = stubApi({
    "GET /api/v2/auth/me": () => json(s.user),
    [`GET ${SKILLS_3}`]: () => json(page(s.skills)),
    [`GET ${RUNS_3}`]: () => json(page(s.runs)),
    [`GET ${RUN_12}`]: () => json(s.run),
    [`GET ${JOB_41}`]: () => json(s.job),
    [`POST ${JOB_41}/cancel`]: () => json(s.job),
    "POST /api/v2/runs": (req) => s.post(req),
    ...extra,
  });
  return { s, mock };
}

/** A latest run that is already running, with its job running. */
const runningScene = (init: Partial<Scene> = {}, extra: Record<string, Handler> = {}) =>
  scene({ runs: [RUNNING], run: RUNNING, job: job(), ...init }, extra);

const region = () => screen.getByRole("region", { name: "Latest run" });
const startButton = () => screen.getByRole("button", { name: "Start run" }) as HTMLButtonElement;

const cellTexts = (row: HTMLElement) =>
  [...row.querySelectorAll("td, th")].map((c) => c.textContent);

/** Body rows of the skills table as arrays of cell text. */
const tableRows = () =>
  within(screen.getByRole("table")).getAllByRole("row").slice(1).map(cellTexts);

const PYTORCH_ROW = ["1", "PyTorch", "0.26", "0.03", "0.50 (not enough data)", "0.50", "0.00"];
const KUBERNETES_ROW = ["—", "Kubernetes", "—", "—", "—", "—", "—"];

const pickMechanics = (user: ReturnType<typeof userEvent.setup>) =>
  user.selectOptions(
    screen.getByLabelText("Department"),
    screen.getByRole("option", { name: /Mechanics/ }),
  );

describe("SkillsPage", () => {
  test("shows the Skills heading and a department picker with the one department selected", async () => {
    scene();

    renderPage();

    expect(await screen.findByRole("heading", { name: "Skills", level: 1 })).toBeTruthy();
    const select = (await screen.findByLabelText("Department")) as HTMLSelectElement;
    expect(select.tagName).toBe("SELECT");
    expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "CS - Computer Science",
    ]);
    expect(select.value).toBe("3");
  });

  test("lists every department of a user with two departments and preselects the first", async () => {
    scene({ user: me([CS, ME]) });

    renderPage();

    const select = (await screen.findByLabelText("Department")) as HTMLSelectElement;
    expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "CS - Computer Science",
      "ME - Mechanics",
    ]);
    expect(select.value).toBe("3");
  });

  test("loads skills and runs for the selected department", async () => {
    const { mock } = scene();

    renderPage();

    await screen.findByText("PyTorch");
    expect(calls(mock, "GET", SKILLS_3)).toHaveLength(1);
    expect(calls(mock, "GET", RUNS_3)).toHaveLength(1);
  });

  test("the skills table has a caption, the seven column headers and one row per skill in API order", async () => {
    scene();

    renderPage();

    await screen.findByText("PyTorch");
    expect(screen.getByRole("table", { name: "Skills by priority" })).toBeTruthy();
    expect(screen.getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Rank",
      "Skill",
      "Total",
      "Demand",
      "Growth",
      "Gap",
      "Expert",
    ]);
    expect(tableRows()).toEqual([PYTORCH_ROW, KUBERNETES_ROW]);
  });

  test("a skill without a score shows em dashes in rank and every score cell", async () => {
    scene({ skills: [KUBERNETES] });

    renderPage();

    await screen.findByText("Kubernetes");
    expect(tableRows()).toEqual([KUBERNETES_ROW]);
  });

  test("says there is no run yet when the department has no runs, and still lists skills", async () => {
    scene({ runs: [], skills: [UNSCORED_PYTORCH, KUBERNETES] });

    renderPage();

    expect((await screen.findByText("No run yet.")).tagName).toBe("P");
    await screen.findByText("PyTorch");
    expect(tableRows()).toEqual([
      ["—", "PyTorch", "—", "—", "—", "—", "—"],
      KUBERNETES_ROW,
    ]);
    expect(startButton().matches(":disabled")).toBe(false);
  });

  test("follows next to load every skills page, in order", async () => {
    const { mock } = scene({}, twoPages(PYTORCH, KUBERNETES));

    renderPage();

    await screen.findByText("Kubernetes");
    expect(tableRows()).toEqual([PYTORCH_ROW, KUBERNETES_ROW]);
    expect(calls(mock, "GET", SKILLS_3_PAGE_2)).toHaveLength(1);
  });

  test("Start run stays disabled until the first load settles, so a late runs list cannot replace a started run", async () => {
    const user = userEvent.setup();
    let finishRuns: (res: Response) => void = () => {};
    // The run is shown as the server reads it, so the server has it running once it is started.
    const { mock } = scene(
      { job: job(), run: RUNNING, skills: [UNSCORED_PYTORCH, KUBERNETES] },
      {
        [`GET ${RUNS_3}`]: () =>
          new Promise<Response>((resolve) => {
            finishRuns = resolve;
          }),
      },
    );
    renderPage();
    await waitFor(() => expect(calls(mock, "GET", RUNS_3)).toHaveLength(1));

    expect(startButton().matches(":disabled")).toBe(true);
    await act(async () => finishRuns(json(page([]))));
    await screen.findByText("No run yet.");
    expect(startButton().matches(":disabled")).toBe(false);

    await user.click(startButton());

    expect(await screen.findByText(/Job: running/)).toBeTruthy();
    expect(region().textContent).toContain("Status: running");
    expect(screen.queryByText("No run yet.")).toBeNull();
  });

  test("shows the latest run's status, start time, postings and failed sources", async () => {
    const user = userEvent.setup();
    scene();

    renderPage();

    await screen.findByRole("region", { name: "Latest run" });
    expect(screen.getByRole("heading", { name: "Latest run", level: 2 })).toBeTruthy();
    const text = region().textContent ?? "";
    expect(text).toContain("Status: succeeded");
    expect(text).toContain("Postings: 2152");
    expect(text).toContain("Failed sources: 1");
    const time = region().querySelector("time");
    expect(time?.getAttribute("datetime")).toBe(STARTED);
    expect(time?.textContent).toBe(new Date(STARTED).toLocaleString());

    await user.click(screen.getByText("Show failed sources"));
    expect(screen.getByText("lever:acme: HTTP Error 404: Not Found")).toBeTruthy();
  });

  test("shows no failed-sources list when every source succeeded", async () => {
    scene({
      runs: [run({ source_results: { hn: { status: "ok", postings: 312 } } })],
    });

    renderPage();

    await screen.findByRole("region", { name: "Latest run" });
    expect(region().textContent).toContain("Failed sources: 0");
    expect(screen.queryByText("Show failed sources")).toBeNull();
  });

  test("shows the run's message when it is not empty", async () => {
    scene({ runs: [run({ status: "failed", message: "Every source failed." })] });

    renderPage();

    await screen.findByText(/Every source failed\./);
  });

  test("a failing skills request shows its message in an alert", async () => {
    scene(
      {},
      {
        [`GET ${SKILLS_3}`]: () =>
          json({ error: { code: "server_error", message: "Skills are down.", details: {} } }, 500),
      },
    );

    renderPage();

    expect((await screen.findByRole("alert")).textContent).toContain("Skills are down.");
  });

  test("the department select, the table and the buttons are reachable by role and label", async () => {
    scene();

    renderPage();

    await screen.findByText("PyTorch");
    expect(screen.getByLabelText("Department").tagName).toBe("SELECT");
    expect(screen.getByRole("table", { name: "Skills by priority" })).toBeTruthy();
    expect(screen.getAllByRole("columnheader")).toHaveLength(7);
    expect(startButton().type).toBe("button");
    expect(startButton().matches(":disabled")).toBe(false);
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
  });

  test("a 400 from Start run shows the server message in an alert with a link to Settings", async () => {
    const user = userEvent.setup();
    const { mock } = scene({
      post: () =>
        json(
          { error: { code: "invalid_sources", message: "Unknown job source: indeed.", details: {} } },
          400,
        ),
    });
    renderPage();
    await screen.findByRole("region", { name: "Latest run" });

    await user.click(startButton());

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Unknown job source: indeed.");
    const link = within(alert).getByRole("link", { name: "Edit job sources in Settings" });
    expect(link.getAttribute("href")).toBe("/settings");
    expect(calls(mock, "POST", "/api/v2/runs")).toHaveLength(1);
    expect(startButton().matches(":disabled")).toBe(false);
  });
});

describe("SkillsPage Start run and polling", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  const tick = (ms: number) =>
    act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  const setup = () => userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

  test.each([201, 200])(
    "Start run posts the department with the CSRF header; a %i response shows the run in progress",
    async (status) => {
      const user = setup();
      const { mock } = scene({ job: job(), run: RUNNING, post: () => json(RUNNING, status) });
      renderPage();
      await screen.findByRole("region", { name: "Latest run" });
      expect(region().textContent).toContain("Status: succeeded");
      expect(startButton().matches(":disabled")).toBe(false);

      await user.click(startButton());

      const bar = await screen.findByRole("progressbar", { name: "Run progress" });
      expect(bar.getAttribute("value")).toBe("40");
      expect(screen.getByText(/Job: running/)).toBeTruthy();
      expect(screen.getByText(/Collected 2 of 5 sources/)).toBeTruthy();
      expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
      expect(startButton().matches(":disabled")).toBe(true);
      expect(region().textContent).toContain("Status: running");

      const posts = calls(mock, "POST", "/api/v2/runs");
      expect(posts).toHaveLength(1);
      expect(new Headers(posts[0][1]?.headers).get("X-CSRFToken")).toBe("tok123");
      expect(JSON.parse(String(posts[0][1]?.body))).toEqual({ department: 3 });
      expect(calls(mock, "GET", JOB_41).length).toBeGreaterThanOrEqual(1);
    },
  );

  test("after Start run the job is polled again every POLL_MS", async () => {
    const user = setup();
    const { mock } = scene({ job: job() });
    renderPage();
    await screen.findByRole("region", { name: "Latest run" });
    await user.click(startButton());
    await screen.findByText(/Job: running/);
    const before = calls(mock, "GET", JOB_41).length;

    await tick(POLL_MS + 100);

    expect(calls(mock, "GET", JOB_41).length).toBeGreaterThan(before);
  });

  test("when the latest run is running, polling starts on load without a click", async () => {
    const { mock } = runningScene();

    renderPage();

    expect(await screen.findByText(/Job: running/)).toBeTruthy();
    expect(calls(mock, "GET", JOB_41)).toHaveLength(1);
    expect(screen.getByRole("progressbar", { name: "Run progress" })).toBeTruthy();
    expect(startButton().matches(":disabled")).toBe(true);
    expect(calls(mock, "POST", "/api/v2/runs")).toHaveLength(0);
  });

  test("polls about every POLL_MS and shows the new progress and message", async () => {
    const { s, mock } = runningScene();
    expect(POLL_MS).toBe(2000);
    renderPage();
    await screen.findByText(/Collected 2 of 5 sources/);
    expect(calls(mock, "GET", JOB_41)).toHaveLength(1);

    s.job = job({ progress: 70, message: "Collected 4 of 5 sources" });
    await tick(POLL_MS / 2);
    expect(calls(mock, "GET", JOB_41)).toHaveLength(1);
    await tick(POLL_MS);

    expect(await screen.findByText(/Collected 4 of 5 sources/)).toBeTruthy();
    expect(screen.getByRole("progressbar", { name: "Run progress" }).getAttribute("value")).toBe(
      "70",
    );
    expect(calls(mock, "GET", JOB_41).length).toBeGreaterThanOrEqual(2);
  });

  test("Cancel posts to the job's cancel endpoint with the CSRF header and polling goes on", async () => {
    const user = setup();
    const { mock } = runningScene();
    renderPage();
    await screen.findByText(/Job: running/);

    await user.click(screen.getByRole("button", { name: "Cancel" }));

    await waitFor(() => expect(calls(mock, "POST", `${JOB_41}/cancel`)).toHaveLength(1));
    const [cancel] = calls(mock, "POST", `${JOB_41}/cancel`);
    expect(new Headers(cancel[1]?.headers).get("X-CSRFToken")).toBe("tok123");
    const before = calls(mock, "GET", JOB_41).length;
    await tick(POLL_MS + 100);
    expect(calls(mock, "GET", JOB_41).length).toBeGreaterThan(before);
  });

  test.each(["succeeded", "failed", "cancelled"])(
    "a %s job refetches the run, shows it, and stops polling",
    async (status) => {
      const finalRun = run({
        status,
        message: "Finished.",
        posting_count: 2300,
        source_results: MIXED_SOURCES,
      });
      const { s, mock } = runningScene();
      renderPage();
      await screen.findByText(/Job: running/);
      // The followed run is read from the server as soon as it is followed.
      await waitFor(() => expect(calls(mock, "GET", RUN_12)).toHaveLength(1));

      s.run = finalRun;
      s.job = job({ status, progress: 100, message: "Done" });
      await tick(POLL_MS + 100);

      await waitFor(() => expect(region().textContent).toContain(`Status: ${status}`));
      expect(region().textContent).toContain("Postings: 2300");
      expect(region().textContent).toContain("Failed sources: 1");
      expect(screen.getByText(/Job: /).textContent).toContain(status);
      expect(calls(mock, "GET", RUN_12)).toHaveLength(2);
      await waitFor(() =>
        expect(calls(mock, "GET", SKILLS_3)).toHaveLength(status === "succeeded" ? 2 : 1),
      );
      expect(screen.queryByRole("progressbar")).toBeNull();
      expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
      expect(startButton().matches(":disabled")).toBe(false);

      const jobCalls = calls(mock, "GET", JOB_41).length;
      await tick(5 * POLL_MS);
      expect(calls(mock, "GET", JOB_41)).toHaveLength(jobCalls);
      expect(calls(mock, "GET", RUN_12)).toHaveLength(2);
    },
  );

  test("a succeeded run refetches the skills and redraws the table with the new values", async () => {
    const rescored = skill({
      score: score({ rank: 1, total: 0.9, demand: 0.8, growth: 0.7, gap: 0.6, expert: 0.5, growth_label: "rising" }),
    });
    const { s } = runningScene();
    renderPage();
    await screen.findByText(/Job: running/);
    expect(tableRows()).toEqual([PYTORCH_ROW, KUBERNETES_ROW]);

    s.run = run({ posting_count: 2300 });
    s.skills = [rescored, KUBERNETES];
    s.job = job({ status: "succeeded", progress: 100 });
    await tick(POLL_MS + 100);

    await waitFor(() =>
      expect(tableRows()).toEqual([
        ["1", "PyTorch", "0.90", "0.80", "0.70 (rising)", "0.60", "0.50"],
        KUBERNETES_ROW,
      ]),
    );
  });

  test("a succeeded run reloads every skills page, in order", async () => {
    const { s, mock } = runningScene({}, twoPages(UNSCORED_PYTORCH, KUBERNETES));
    renderPage();
    await screen.findByText(/Job: running/);
    await screen.findByText("Kubernetes");
    expect(calls(mock, "GET", SKILLS_3_PAGE_2)).toHaveLength(1);

    s.run = run();
    s.job = job({ status: "succeeded", progress: 100 });
    await tick(POLL_MS + 100);

    await waitFor(() => expect(calls(mock, "GET", SKILLS_3_PAGE_2)).toHaveLength(2));
    await waitFor(() => expect(region().textContent).toContain("Status: succeeded"));
    expect(calls(mock, "GET", SKILLS_3)).toHaveLength(2);
    expect(tableRows().map((r) => r[1])).toEqual(["PyTorch", "Kubernetes"]);
  });

  test("a run detail that arrives after unmount fetches nothing more", async () => {
    let finishRun: (res: Response) => void = () => {};
    const { mock } = runningScene(
      { job: job({ status: "succeeded", progress: 100 }) },
      {
        [`GET ${RUN_12}`]: () =>
          new Promise<Response>((resolve) => {
            finishRun = resolve;
          }),
      },
    );
    const { unmount } = renderPage();
    await waitFor(() => expect(calls(mock, "GET", RUN_12)).toHaveLength(1));
    // The succeeded job refreshes the list at once, without waiting for the run detail.
    await waitFor(() => expect(calls(mock, "GET", SKILLS_3)).toHaveLength(2));

    unmount();
    const before = mock.mock.calls.length;
    await act(async () => finishRun(json(run())));
    await tick(100);

    expect(mock.mock.calls.length).toBe(before);
  });

  test("a skills refresh stops following next after unmount", async () => {
    let skillCalls = 0;
    let finishRefresh: (res: Response) => void = () => {};
    const { mock } = runningScene(
      { job: job({ status: "succeeded", progress: 100 }), run: run() },
      {
        [`GET ${SKILLS_3}`]: () =>
          ++skillCalls === 1
            ? json(page([UNSCORED_PYTORCH, KUBERNETES]))
            : new Promise<Response>((resolve) => {
                finishRefresh = resolve;
              }),
        [`GET ${SKILLS_3_PAGE_2}`]: () => json(page([KUBERNETES])),
      },
    );
    const { unmount } = renderPage();
    await waitFor(() => expect(skillCalls).toBe(2));

    unmount();
    await act(async () => finishRefresh(json({ count: 2, next: `http://testserver${SKILLS_3_PAGE_2}`, previous: null, results: [UNSCORED_PYTORCH] })));
    await tick(100);

    expect(calls(mock, "GET", SKILLS_3_PAGE_2)).toHaveLength(0);
  });

  test("a failed second skills page still shows a running run, polls its job and offers Cancel", async () => {
    const { mock } = runningScene(
      {},
      {
        ...twoPages(UNSCORED_PYTORCH, KUBERNETES),
        [`GET ${SKILLS_3_PAGE_2}`]: () =>
          json({ error: { code: "error", message: "Page two is down.", details: {} } }, 500),
      },
    );
    renderPage();

    expect((await screen.findByRole("alert")).textContent).toContain("Page two is down.");
    expect(await screen.findByText(/Job: running/)).toBeTruthy();
    expect(calls(mock, "GET", JOB_41).length).toBeGreaterThanOrEqual(1);
    expect(region().textContent).toContain("Status: running");
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
    expect(startButton().matches(":disabled")).toBe(true);
  });

  test("a late first skills load does not replace the scores from a finished run's refresh", async () => {
    let skillCalls = 0;
    let finishInitial: (res: Response) => void = () => {};
    runningScene(
      { job: job({ status: "succeeded", progress: 100 }), run: run() },
      {
        [`GET ${SKILLS_3}`]: () =>
          ++skillCalls === 1
            ? new Promise<Response>((resolve) => {
                finishInitial = resolve;
              })
            : json(page([PYTORCH, KUBERNETES])),
      },
    );
    renderPage();
    await waitFor(() => expect(tableRows()).toEqual([PYTORCH_ROW, KUBERNETES_ROW]));

    await act(async () => finishInitial(json(page([UNSCORED_PYTORCH, KUBERNETES]))));
    await tick(100);

    expect(tableRows()).toEqual([PYTORCH_ROW, KUBERNETES_ROW]);
  });

  test("Start run stays disabled until a succeeded run's scores land, so no start can drop them", async () => {
    const user = setup();
    let skillCalls = 0;
    let finishRefresh: (res: Response) => void = () => {};
    const { mock } = runningScene(
      { job: job({ status: "succeeded", progress: 100 }), run: run() },
      {
        [`GET ${SKILLS_3}`]: () =>
          ++skillCalls === 1
            ? json(page([UNSCORED_PYTORCH, KUBERNETES]))
            : new Promise<Response>((resolve) => {
                finishRefresh = resolve;
              }),
      },
    );
    renderPage();
    await waitFor(() => expect(skillCalls).toBe(2));
    await waitFor(() => expect(region().textContent).toContain("Status: succeeded"));

    expect(startButton().matches(":disabled")).toBe(true);
    await user.click(startButton());
    expect(calls(mock, "POST", "/api/v2/runs")).toHaveLength(0);

    await act(async () => finishRefresh(json(page([PYTORCH, KUBERNETES]))));

    await waitFor(() => expect(tableRows()).toEqual([PYTORCH_ROW, KUBERNETES_ROW]));
    expect(startButton().matches(":disabled")).toBe(false);
  });

  test("Start run is disabled while its POST is pending, so a double click sends one POST", async () => {
    const user = setup();
    let finishPost: (res: Response) => void = () => {};
    const { mock } = scene({
      job: job(),
      post: () =>
        new Promise<Response>((resolve) => {
          finishPost = resolve;
        }),
    });
    renderPage();
    await screen.findByRole("region", { name: "Latest run" });

    await user.click(startButton());
    await user.click(startButton());

    expect(calls(mock, "POST", "/api/v2/runs")).toHaveLength(1);
    expect(startButton().matches(":disabled")).toBe(true);
    await act(async () => finishPost(json(RUNNING, 201)));
    expect(await screen.findByText(/Job: running/)).toBeTruthy();
    expect(calls(mock, "POST", "/api/v2/runs")).toHaveLength(1);
  });

  test("a successful skills refresh clears the error of a failed first skills load", async () => {
    let skillCalls = 0;
    runningScene(
      { job: job({ status: "succeeded", progress: 100 }), run: run() },
      {
        [`GET ${SKILLS_3}`]: () =>
          ++skillCalls === 1
            ? json({ error: { code: "error", message: "Skills are down.", details: {} } }, 500)
            : json(page([PYTORCH, KUBERNETES])),
      },
    );
    renderPage();

    await waitFor(() => expect(tableRows()).toEqual([PYTORCH_ROW, KUBERNETES_ROW]));
    expect(skillCalls).toBe(2);
    expect(screen.queryByText(/Skills are down\./)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("a successful skills refresh keeps an unrelated Cancel error", async () => {
    const user = setup();
    const { s } = runningScene(
      {},
      {
        [`POST ${JOB_41}/cancel`]: () =>
          json({ error: { code: "error", message: "Cancel failed.", details: {} } }, 500),
      },
    );
    renderPage();
    await screen.findByText(/Job: running/);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Cancel failed.");

    s.run = run();
    s.skills = [skill({ score: score({ rank: 1, total: 0.9 }) }), KUBERNETES];
    s.job = job({ status: "succeeded", progress: 100 });
    await tick(POLL_MS + 100);

    await waitFor(() => expect(tableRows()[0][0]).toBe("1"));
    expect(screen.getByRole("alert").textContent).toContain("Cancel failed.");
  });

  test("a failed skills refresh still shows the final run, with an alert", async () => {
    let skillCalls = 0;
    let failSkills: (res: Response) => void = () => {};
    runningScene(
      { job: job({ status: "succeeded", progress: 100 }), run: run() },
      {
        [`GET ${SKILLS_3}`]: () =>
          ++skillCalls === 1
            ? json(page([PYTORCH, KUBERNETES]))
            : new Promise<Response>((resolve) => {
                failSkills = resolve;
              }),
      },
    );
    renderPage();
    await waitFor(() => expect(skillCalls).toBe(2));

    await act(async () =>
      failSkills(json({ error: { code: "error", message: "Skills are down.", details: {} } }, 500)),
    );

    expect((await screen.findByRole("alert")).textContent).toContain("Skills are down.");
    expect(region().textContent).toContain("Status: succeeded");
    expect(screen.getByText(/Job: succeeded/)).toBeTruthy();
    expect(startButton().matches(":disabled")).toBe(false);
  });

  test("a lost worker stops polling, shows the failed job and its message, and re-enables Start run", async () => {
    const { s, mock } = runningScene();
    s.job = job({ status: "failed", progress: 40, message: "The worker stopped." });
    renderPage();

    expect(await screen.findByText(/Job: failed/)).toBeTruthy();
    expect(screen.getByText(/The worker stopped\./)).toBeTruthy();
    await waitFor(() => expect(calls(mock, "GET", RUN_12)).toHaveLength(2));
    expect(region().textContent).toContain("Status: running");
    expect(startButton().matches(":disabled")).toBe(false);
    expect(screen.queryByRole("progressbar")).toBeNull();

    const jobCalls = calls(mock, "GET", JOB_41).length;
    await tick(5 * POLL_MS);
    expect(calls(mock, "GET", JOB_41)).toHaveLength(jobCalls);
  });

  test("after a 503 on the job, a start that returns the same job polls it again and clears the alert", async () => {
    const user = setup();
    let jobCalls = 0;
    const { s, mock } = runningScene(
      { post: () => json(RUNNING, 200) },
      {
        [`GET ${JOB_41}`]: () =>
          ++jobCalls === 1
            ? json({ error: { code: "unavailable", message: "Jobs are down.", details: {} } }, 503)
            : json(s.job),
      },
    );
    renderPage();
    expect((await screen.findByRole("alert")).textContent).toContain("Jobs are down.");
    await waitFor(() => expect(startButton().matches(":disabled")).toBe(false));

    await user.click(startButton());

    expect(await screen.findByText(/Job: running/)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("progressbar", { name: "Run progress" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
    expect(startButton().matches(":disabled")).toBe(true);

    s.run = run({ posting_count: 2300 });
    s.skills = [skill({ score: score({ rank: 1, total: 0.9 }) }), KUBERNETES];
    s.job = job({ status: "succeeded", progress: 100 });
    await tick(POLL_MS + 100);

    await waitFor(() => expect(region().textContent).toContain("Postings: 2300"));
    await waitFor(() => expect(tableRows()[0][0]).toBe("1"));
    expect(calls(mock, "GET", SKILLS_3)).toHaveLength(2);
    expect(startButton().matches(":disabled")).toBe(false);
  });

  test("unmounting stops polling", async () => {
    const { mock } = runningScene();
    const { unmount } = renderPage();
    await screen.findByText(/Job: running/);
    await tick(POLL_MS + 100);
    const jobCalls = calls(mock, "GET", JOB_41).length;
    expect(jobCalls).toBeGreaterThanOrEqual(2);

    unmount();
    await tick(5 * POLL_MS);

    expect(calls(mock, "GET", JOB_41)).toHaveLength(jobCalls);
  });

  describe("switching department", () => {
    const meExtras = (): Record<string, Handler> => ({
      [`GET ${SKILLS_4}`]: () => json(page([CAD])),
      [`GET ${RUNS_4}`]: () => json(page([])),
    });
    const flush = () => tick(100);

    test("stops the old department's polling, and a late job response changes nothing", async () => {
      const user = setup();
      let finishLateJob: (res: Response) => void = () => {};
      let jobCalls = 0;
      const { mock } = runningScene(
        { user: me([CS, ME]) },
        {
          ...meExtras(),
          [`GET ${JOB_41}`]: () =>
            ++jobCalls === 1
              ? json(job())
              : new Promise<Response>((resolve) => {
                  finishLateJob = resolve;
                }),
        },
      );
      renderPage();
      await screen.findByText(/Job: running/);
      await tick(POLL_MS + 100);
      expect(jobCalls).toBe(2);
      const beforeSwitch = calls(mock, "GET", JOB_41).length;
      const runReads = calls(mock, "GET", RUN_12).length;

      await pickMechanics(user);
      await screen.findByText("CAD");
      await screen.findByText("No run yet.");
      expect(calls(mock, "GET", JOB_41)).toHaveLength(beforeSwitch);
      await act(async () => finishLateJob(json(job({ status: "succeeded", progress: 100 }))));
      await flush();

      expect(screen.queryByText(/Job: /)).toBeNull();
      expect(screen.queryByRole("progressbar")).toBeNull();
      expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
      expect(calls(mock, "GET", RUN_12)).toHaveLength(runReads);
      expect(calls(mock, "GET", SKILLS_3)).toHaveLength(1);
      expect(screen.queryByText("PyTorch")).toBeNull();
      expect(tableRows()).toHaveLength(1);
      const before = calls(mock, "GET", JOB_41).length;
      await tick(5 * POLL_MS);
      expect(calls(mock, "GET", JOB_41)).toHaveLength(before);
    });

    test("loads the other department's skills and runs", async () => {
      const user = setup();
      const { mock } = scene({ user: me([CS, ME]) }, meExtras());
      renderPage();
      await screen.findByText("PyTorch");

      await pickMechanics(user);

      await screen.findByText("CAD");
      expect(calls(mock, "GET", SKILLS_4)).toHaveLength(1);
      expect(calls(mock, "GET", RUNS_4)).toHaveLength(1);
      expect(screen.queryByText("PyTorch")).toBeNull();
      expect(await screen.findByText("No run yet.")).toBeTruthy();
    });

    test("a late skills response for the old department changes nothing", async () => {
      const user = setup();
      let finishSkills: (res: Response) => void = () => {};
      const { mock } = scene(
        { user: me([CS, ME]), runs: [] },
        {
          ...meExtras(),
          [`GET ${SKILLS_3}`]: () =>
            new Promise<Response>((resolve) => {
              finishSkills = resolve;
            }),
        },
      );
      renderPage();
      await waitFor(() => expect(calls(mock, "GET", SKILLS_3)).toHaveLength(1));

      await pickMechanics(user);
      await screen.findByText("CAD");
      await act(async () => finishSkills(json(page([UNSCORED_PYTORCH]))));
      await flush();

      expect(screen.queryByText("PyTorch")).toBeNull();
      expect(tableRows()).toHaveLength(1);
      expect(screen.getByText("CAD")).toBeTruthy();
    });

    test("a late runs response for the old department changes nothing and starts no polling", async () => {
      const user = setup();
      let finishRuns: (res: Response) => void = () => {};
      const { mock } = scene(
        { user: me([CS, ME]) },
        {
          ...meExtras(),
          [`GET ${RUNS_3}`]: () =>
            new Promise<Response>((resolve) => {
              finishRuns = resolve;
            }),
        },
      );
      renderPage();
      await waitFor(() => expect(calls(mock, "GET", RUNS_3)).toHaveLength(1));

      await pickMechanics(user);
      await screen.findByText("No run yet.");
      await act(async () => finishRuns(json(page([RUNNING]))));
      await flush();

      expect(screen.getByText("No run yet.")).toBeTruthy();
      expect(screen.queryByRole("region", { name: "Latest run" })).toBeNull();
      expect(screen.queryByText(/Job: /)).toBeNull();
      expect(calls(mock, "GET", JOB_41)).toHaveLength(0);
    });

    test("a late Start run response for the old department changes nothing and starts no polling", async () => {
      const user = setup();
      let finishPost: (res: Response) => void = () => {};
      const { mock } = scene(
        {
          user: me([CS, ME]),
          post: () =>
            new Promise<Response>((resolve) => {
              finishPost = resolve;
            }),
        },
        meExtras(),
      );
      renderPage();
      await screen.findByRole("region", { name: "Latest run" });
      await user.click(startButton());
      await waitFor(() => expect(calls(mock, "POST", "/api/v2/runs")).toHaveLength(1));

      await pickMechanics(user);
      await screen.findByText("No run yet.");
      await act(async () => finishPost(json(RUNNING, 201)));
      await flush();

      expect(screen.getByText("No run yet.")).toBeTruthy();
      expect(screen.queryByText(/Job: /)).toBeNull();
      expect(screen.queryByRole("progressbar")).toBeNull();
      expect(calls(mock, "GET", JOB_41)).toHaveLength(0);
    });

    test("an initial skills load stops following next after switching department", async () => {
      const user = setup();
      let finishFirst: (res: Response) => void = () => {};
      const { mock } = scene(
        { user: me([CS, ME]), runs: [] },
        {
          ...meExtras(),
          [`GET ${SKILLS_3}`]: () =>
            new Promise<Response>((resolve) => {
              finishFirst = resolve;
            }),
          [`GET ${SKILLS_3_PAGE_2}`]: () => json(page([KUBERNETES])),
        },
      );
      renderPage();
      await waitFor(() => expect(calls(mock, "GET", SKILLS_3)).toHaveLength(1));

      await pickMechanics(user);
      await screen.findByText("CAD");
      await act(async () => finishFirst(json({ count: 2, next: `http://testserver${SKILLS_3_PAGE_2}`, previous: null, results: [UNSCORED_PYTORCH] })));
      await flush();

      expect(calls(mock, "GET", SKILLS_3_PAGE_2)).toHaveLength(0);
      expect(screen.queryByText("PyTorch")).toBeNull();
    });

    test("a late Cancel error for the old department shows no alert", async () => {
      const user = setup();
      let finishCancel: (res: Response) => void = () => {};
      const { mock } = runningScene(
        { user: me([CS, ME]) },
        {
          ...meExtras(),
          [`POST ${JOB_41}/cancel`]: () =>
            new Promise<Response>((resolve) => {
              finishCancel = resolve;
            }),
        },
      );
      renderPage();
      await screen.findByText(/Job: running/);
      await user.click(screen.getByRole("button", { name: "Cancel" }));
      await waitFor(() => expect(calls(mock, "POST", `${JOB_41}/cancel`)).toHaveLength(1));

      await pickMechanics(user);
      await screen.findByText("No run yet.");
      await act(async () =>
        finishCancel(json({ error: { code: "error", message: "Cancel failed.", details: {} } }, 500)),
      );
      await flush();

      expect(screen.getByText("No run yet.")).toBeTruthy();
      expect(screen.queryByRole("alert")).toBeNull();
    });

    test("a late skills refresh after a create does not replace the other department's list", async () => {
      const user = setup();
      const created = skill({ id: 91, key: "docker", name: "Docker", score: null });
      let skillCalls = 0;
      let finishRefresh: (res: Response) => void = () => {};
      scene(
        { user: me([CS, ME]), runs: [] },
        {
          ...meExtras(),
          [`GET ${SKILLS_3}`]: () =>
            skillCalls++ === 0
              ? json(page([PYTORCH]))
              : new Promise<Response>((resolve) => {
                  finishRefresh = resolve;
                }),
          "POST /api/v2/skills": () => json(created, 201),
          "GET /api/v2/skills/91": () => json(created),
          "GET /api/v2/skills/91/scores": () => json(page([])),
          "GET /api/v2/skills/91/evidence": () => json({ run: null, count: 0, next: null, previous: null, results: [], courses: [] }),
          "GET /api/v2/suggestions?item_type=skill&item_id=91&status=pending": () => json(page([])),
        },
      );
      renderPage();
      await screen.findByText("PyTorch");
      await user.click(screen.getByRole("button", { name: "New skill" }));
      await user.type(within(screen.getByRole("dialog")).getByLabelText("Name"), "Docker");
      await user.click(screen.getByRole("button", { name: "Create skill" }));
      await waitFor(() => expect(skillCalls).toBe(2));

      await pickMechanics(user);
      await screen.findByText("CAD");
      await act(async () => finishRefresh(json(page([PYTORCH, created]))));
      await flush();

      expect(tableRows()).toHaveLength(1);
      expect(screen.getByText("CAD")).toBeTruthy();
    });

    test("a create that finishes after the department changed opens nothing and refreshes nothing", async () => {
      const user = setup();
      let finishPost: (res: Response) => void = () => {};
      const { mock } = scene(
        { user: me([CS, ME]), runs: [] },
        {
          ...meExtras(),
          "POST /api/v2/skills": () =>
            new Promise<Response>((resolve) => {
              finishPost = resolve;
            }),
        },
      );
      renderPage();
      await screen.findByText("PyTorch");
      await user.click(screen.getByRole("button", { name: "New skill" }));
      await user.type(within(screen.getByRole("dialog")).getByLabelText("Name"), "Docker");
      await user.click(screen.getByRole("button", { name: "Create skill" }));
      await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills")).toHaveLength(1));

      await pickMechanics(user);
      await screen.findByText("CAD");
      await act(async () => finishPost(json(skill({ id: 91, key: "docker", name: "Docker", score: null }), 201)));
      await flush();

      expect(screen.queryByRole("dialog")).toBeNull();
      expect(screen.queryByRole("heading", { name: "Docker", level: 2 })).toBeNull();
      expect(calls(mock, "GET", SKILLS_3)).toHaveLength(1);
      expect(tableRows()).toHaveLength(1);
    });
  });

  test("a run that finishes while a skill is open reloads that skill, its history and evidence", async () => {
    const { s, mock } = runningScene(
      {},
      {
        "GET /api/v2/skills/88": () => json(PYTORCH),
        "GET /api/v2/skills/88/scores": () => json(page([PYTORCH.score])),
        "GET /api/v2/skills/88/evidence": () => json({ run: 12, count: 0, next: null, previous: null, results: [], courses: [] }),
        "GET /api/v2/suggestions?item_type=skill&item_id=88&status=pending": () => json(page([])),
      },
    );
    renderPage("/skills?department=3&skill=88");
    await screen.findByRole("heading", { name: "PyTorch", level: 2 });
    expect(calls(mock, "GET", "/api/v2/skills/88")).toHaveLength(1);

    s.run = run({ posting_count: 2300 });
    s.job = job({ status: "succeeded", progress: 100 });
    await tick(POLL_MS + 100);

    await waitFor(() => expect(calls(mock, "GET", "/api/v2/skills/88")).toHaveLength(2));
    expect(calls(mock, "GET", "/api/v2/skills/88/scores")).toHaveLength(2);
    expect(calls(mock, "GET", "/api/v2/skills/88/evidence")).toHaveLength(2);
  });
});
