import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, test, vi, type MockInstance } from "vitest";
import { AuthProvider } from "../../app/auth";
import { POLL_MS, SkillsPage } from "./SkillsPage";

// Every surface of the Skills screen (list, open skill, New skill dialog, edit form, override form,
// suggestion panel) against every event that can arrive while a request is pending or a draft is
// unsaved: dialog closed, another skill opened, department switched, page left, run finished and
// list request failed.

const CS = { id: 3, code: "CS", name: "Computer Science" };
const ME = { id: 4, code: "ME", name: "Mechanics" };
const USER = { username: "ada", name: "Ada Lovelace", role: "faculty", departments: [CS, ME] };

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const down = (message: string) => json({ error: { code: "unavailable", message } }, 503);
const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });

type Handler = (init?: RequestInit) => Response | Promise<Response>;
const deferred = () => {
  let resolve: (r: Response) => void = () => {};
  const promise = new Promise<Response>((r) => (resolve = r));
  return { promise, resolve: (r: Response) => act(async () => resolve(r)) };
};

const score = (overrides: Record<string, unknown> = {}) => ({
  id: 700,
  run: 12,
  scored_at: "2026-12-16T18:06:00Z",
  demand: 0.5,
  growth: 0.5,
  gap: 0.5,
  expert: 0,
  total: 0.2625,
  rank: 1,
  growth_label: "flat",
  override_total: null,
  override_reason: "",
  override_by: null,
  override_at: null,
  version: 1,
  ...overrides,
});
const SCORE_12 = score();
const SCORE_13 = score({ id: 701, run: 13, total: 0.5 });
const skill = (overrides: Record<string, unknown> = {}) => ({
  id: 88,
  key: "pytorch",
  name: "PyTorch",
  aliases: ["torch"],
  description: "Deep learning.",
  core: true,
  status: "active",
  version: 2,
  expert: null,
  edited: false,
  dimension: null,
  target_level: null,
  target_depth: null,
  actions: [],
  score: SCORE_12,
  ...overrides,
});
const KUBERNETES = skill({ id: 89, key: "kubernetes", name: "Kubernetes", aliases: [], description: "", score: null });
const CAD = skill({ id: 90, key: "cad", name: "CAD", aliases: [], description: "", score: null });
const DOCKER = skill({ id: 91, key: "docker", name: "Docker", aliases: [], description: "", score: null });

const run = (overrides: Record<string, unknown> = {}) => ({
  id: 13,
  department: 3,
  status: "running",
  message: "",
  job: 42,
  started_at: "2026-12-17T10:00:00Z",
  finished_at: null,
  posting_count: 0,
  source_results: {},
  settings: { weights: { demand: 0.4, growth: 0.2, gap: 0.3, expert: 0.1 }, thresholds: {}, sources: {}, version: 1 },
  ...overrides,
});
const job = (overrides: Record<string, unknown> = {}) => ({
  id: 42,
  kind: "skills.run",
  status: "running",
  progress: 40,
  message: "",
  department: 3,
  created_at: "2026-12-17T10:00:00Z",
  finished_at: null,
  ...overrides,
});
const POSTING = {
  id: 5,
  title: "ML Engineer",
  company: "Acme",
  url: "https://example.com/5",
  source: "hn",
  posted_at: null,
};
const SUGGESTION = {
  id: 9,
  item_version: 2,
  version: 1,
  instruction: "Rename",
  proposed: { name: "PyTorch 2" },
  status: "pending",
  created_by: "ada",
  created_at: "2026-12-17T10:00:00Z",
};

const SKILLS_3 = "/api/v2/skills?department=3";
const SKILLS_4 = "/api/v2/skills?department=4";
const sugg = (id: number) => `/api/v2/suggestions?item_type=skill&item_id=${id}&status=pending`;

/** Mutable server state. Handlers read it lazily so a test can change it while a request is open. */
function world(extra: Record<string, Handler> = {}) {
  const w = {
    list: [skill(), KUBERNETES] as unknown[],
    listHandler: (() => json(page(w.list))) as Handler,
    run: run(),
    job: job(),
    s88: skill() as Record<string, unknown>,
    detail88: (() => json(w.s88)) as Handler,
    scores88: [SCORE_12] as unknown[],
    suggestions88: [] as unknown[],
    /** The server finishes run 13: new score, new job and run state. */
    finish(overrides: Record<string, unknown> = {}) {
      w.s88 = { ...w.s88, score: SCORE_13, ...overrides };
      w.scores88 = [SCORE_13, SCORE_12];
      w.list = [w.s88, KUBERNETES];
      w.run = run({ status: "succeeded", finished_at: "2026-12-17T10:05:00Z" });
      w.job = job({ status: "succeeded", progress: 100 });
    },
  };
  const detail = (item: Record<string, unknown>) => ({
    [`GET /api/v2/skills/${item.id}`]: () => json(item),
    [`GET /api/v2/skills/${item.id}/scores`]: () => json(page([])),
    [`GET /api/v2/skills/${item.id}/evidence`]: () =>
      json({ run: null, count: 0, next: null, previous: null, results: [], courses: [] }),
    [`GET ${sugg(Number(item.id))}`]: () => json(page([])),
  });
  const mock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/v2/auth/csrf") {
      document.cookie = "csrftoken=tok123; path=/";
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    const handlers: Record<string, Handler> = {
      "GET /api/v2/auth/me": () => json(USER),
      [`GET ${SKILLS_3}`]: () => w.listHandler(),
      [`GET ${SKILLS_4}`]: () => json(page([CAD])),
      "GET /api/v2/runs?department=3": () => json(page([w.run])),
      "GET /api/v2/runs?department=4": () => json(page([])),
      "GET /api/v2/runs/13": () => json(w.run),
      "GET /api/v2/jobs/42": () => json(w.job),
      "GET /api/v2/skills/88": () => w.detail88(),
      "GET /api/v2/skills/88/scores": () => json(page(w.scores88)),
      "GET /api/v2/skills/88/evidence": () =>
        json({ run: 12, count: 1, next: null, previous: null, results: [POSTING], courses: [] }),
      [`GET ${sugg(88)}`]: () => json(page(w.suggestions88)),
      ...detail(KUBERNETES),
      ...detail(CAD),
      ...detail(DOCKER),
      ...extra,
    };
    const handler = handlers[`${init?.method ?? "GET"} ${url}`];
    if (!handler) throw new Error(`unexpected fetch ${init?.method ?? "GET"} ${url}`);
    return Promise.resolve(handler(init));
  });
  vi.stubGlobal("fetch", mock);
  return { w, mock };
}

const calls = (mock: ReturnType<typeof world>["mock"], method: string, url: string) =>
  mock.mock.calls.filter(([u, init]) => String(u) === url && (init?.method ?? "GET") === method);
const bodyOf = (call: unknown[]) => JSON.parse(String((call[1] as RequestInit).body)) as Record<string, unknown>;

/** Test-only buttons that change the URL the way a link or the back button would. */
function Go() {
  const navigate = useNavigate();
  return (
    <>
      <button onClick={() => navigate("/skills?department=3&skill=89", { replace: true })}>go skill 89</button>
      <button onClick={() => navigate("/skills?department=3&skill=88", { replace: true })}>go skill 88</button>
    </>
  );
}

const renderPage = (entry = "/skills?department=3&skill=88") =>
  render(
    <AuthProvider>
      <MemoryRouter initialEntries={[entry]}>
        <Go />
        <SkillsPage />
      </MemoryRouter>
    </AuthProvider>,
  );

let errors: MockInstance;
beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  errors = vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => {
  // No late reply may leave a React warning behind.
  expect(errors).not.toHaveBeenCalled();
  errors.mockRestore();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const tick = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
const flush = () => tick(100);
const finishRun = async (w: ReturnType<typeof world>["w"], overrides: Record<string, unknown> = {}) => {
  // The screen must have read the running run and started polling before the server finishes it.
  await flush();
  w.finish(overrides);
  await tick(POLL_MS + 100);
};
const setup = () => userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
type User = ReturnType<typeof setup>;

const heading = (name: string) => screen.findByRole("heading", { name, level: 2 });
const field = (label: string) => screen.getByLabelText(label) as HTMLInputElement;
const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;
const dialog = () => within(screen.getByRole("dialog"));
const pickMechanics = (user: User) =>
  user.selectOptions(screen.getByLabelText("Department"), screen.getByRole("option", { name: /Mechanics/ }));

const startEdit = async (user: User, text = " Draft.") => {
  await user.click(await screen.findByRole("button", { name: "Edit" }));
  await user.type(field("Description"), text);
};
const openCreate = async (user: User) => {
  // The department load resets the dialog, so let it start before the dialog is opened.
  await flush();
  await waitFor(() => expect(button("New skill").matches(":disabled")).toBe(false));
  await user.click(button("New skill"));
  await screen.findByRole("dialog");
};
const startCreate = async (user: User) => {
  await openCreate(user);
  await user.type(dialog().getByLabelText("Name"), "Docker");
  await user.click(dialog().getByRole("button", { name: "Create skill" }));
};
const closeDialog = (user: User) => user.click(dialog().getByRole("button", { name: "Close" }));
const typeOverride = async (user: User) => {
  await user.type(await screen.findByLabelText("Override total"), "0.9");
  await user.type(field("Override reason"), "Board asked");
};

describe("interactions: list", () => {
  test("closing the New skill dialog while the list is loading still fills the list", async () => {
    const user = setup();
    const list = deferred();
    const { w } = world();
    w.listHandler = () => list.promise;
    renderPage("/skills?department=3");
    await openCreate(user);
    await closeDialog(user);
    await list.resolve(json(page([skill(), KUBERNETES])));
    expect(await screen.findByRole("link", { name: "Kubernetes" })).toBeTruthy();
  });

  test("opening a skill while the list is loading keeps the skill open and the list fills behind it", async () => {
    const user = setup();
    const list = deferred();
    const { w } = world();
    w.listHandler = () => list.promise;
    renderPage("/skills?department=3&skill=88");
    await heading("PyTorch");
    await list.resolve(json(page([skill(), KUBERNETES])));
    expect(screen.getByRole("heading", { name: "PyTorch", level: 2 })).toBeTruthy();
    await user.click(screen.getByRole("link", { name: "Back to skills" }));
    expect(await screen.findByRole("link", { name: "Kubernetes" })).toBeTruthy();
  });

  test("a failed list request shows an alert and leaves the open skill in place", async () => {
    const { w } = world();
    w.listHandler = () => down("Skills are down.");
    renderPage("/skills?department=3&skill=88");
    expect((await screen.findByRole("alert")).textContent).toContain("Skills are down.");
    expect(await heading("PyTorch")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Edit" })).toBeTruthy();
  });

  test("a failed list refresh after a run finished keeps the open skill and shows its new score", async () => {
    const { w } = world();
    let reads = 0;
    w.listHandler = () => (reads++ === 0 ? json(page(w.list)) : down("Skills are down."));
    renderPage();
    await heading("PyTorch");
    await finishRun(w);
    expect((await screen.findAllByRole("alert")).map((a) => a.textContent).join(" ")).toContain("Skills are down.");
    expect(await screen.findByText(/Computed total 0\.50/)).toBeTruthy();
    expect(screen.getByRole("heading", { name: "PyTorch", level: 2 })).toBeTruthy();
  });
});

describe("interactions: open skill", () => {
  test("opening and closing the dialog while the skill loads still shows the skill", async () => {
    const user = setup();
    const detail = deferred();
    const { w } = world();
    w.detail88 = () => detail.promise;
    renderPage();
    await openCreate(user);
    await closeDialog(user);
    await detail.resolve(json(w.s88));
    expect(await heading("PyTorch")).toBeTruthy();
  });

  test("a skill reply that arrives after another skill was opened does not replace it", async () => {
    const user = setup();
    const detail = deferred();
    const { w } = world();
    w.detail88 = () => detail.promise;
    renderPage();
    await flush();
    await user.click(button("go skill 89"));
    expect(await heading("Kubernetes")).toBeTruthy();
    await detail.resolve(json(w.s88));
    await flush();
    expect(screen.getByRole("heading", { name: "Kubernetes", level: 2 })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "PyTorch", level: 2 })).toBeNull();
  });

  test("a skill reply that arrives after the department changed is dropped", async () => {
    const user = setup();
    const detail = deferred();
    const { w, mock } = world();
    w.detail88 = () => detail.promise;
    renderPage();
    await flush();
    await pickMechanics(user);
    await screen.findByRole("link", { name: "CAD" });
    await detail.resolve(json(w.s88));
    await flush();
    expect(screen.queryByRole("heading", { name: "PyTorch", level: 2 })).toBeNull();
    expect(screen.getByRole("link", { name: "CAD" })).toBeTruthy();
    expect(calls(mock, "GET", SKILLS_4)).toHaveLength(1);
  });

  test("a skill reply that arrives after the page was left changes nothing", async () => {
    const detail = deferred();
    const { w } = world();
    w.detail88 = () => detail.promise;
    const view = renderPage();
    await flush();
    view.unmount();
    await detail.resolve(json(w.s88));
    await flush();
  });

  test("a skill read from before a run finished never replaces the newer score", async () => {
    const stale = deferred();
    const { w } = world();
    let reads = 0;
    // The first read is slow; the read after the run finished is fast.
    w.detail88 = () => (reads++ === 0 ? stale.promise : json(w.s88));
    renderPage();
    await finishRun(w);
    await screen.findByText(/Computed total 0\.50/);
    await stale.resolve(json(skill()));
    await flush();
    expect(screen.getByText(/Computed total 0\.50/)).toBeTruthy();
    expect(screen.queryByText(/Computed total 0\.26/)).toBeNull();
  });

  test("a failed reload after a run finished keeps the old skill visible with an alert", async () => {
    const { w } = world();
    let reads = 0;
    w.detail88 = () => (reads++ === 0 ? json(w.s88) : down("Skill is down."));
    renderPage();
    await heading("PyTorch");
    await finishRun(w);
    expect((await screen.findAllByRole("alert")).map((a) => a.textContent).join(" ")).toContain("Skill is down.");
    expect(screen.getByRole("heading", { name: "PyTorch", level: 2 })).toBeTruthy();
  });

  test("the improve instruction survives a finished run and a failed list refresh", async () => {
    const user = setup();
    const { w } = world();
    let reads = 0;
    w.listHandler = () => (reads++ === 0 ? json(page(w.list)) : down("Skills are down."));
    renderPage();
    await user.type(await screen.findByLabelText("Instruction"), "Make it shorter");
    await finishRun(w);
    await screen.findByText(/Computed total 0\.50/);
    expect(field("Instruction").value).toBe("Make it shorter");
  });

  test("a run finishing refreshes the skill, its history, its evidence and the list", async () => {
    const { w, mock } = world();
    renderPage();
    await heading("PyTorch");
    await finishRun(w);
    await screen.findByText(/Computed total 0\.50/);
    expect(calls(mock, "GET", "/api/v2/skills/88/scores")).toHaveLength(2);
    expect(calls(mock, "GET", "/api/v2/skills/88/evidence")).toHaveLength(2);
    expect(calls(mock, "GET", SKILLS_3)).toHaveLength(2);
  });
});

describe("interactions: New skill dialog", () => {
  test("closing the dialog during a pending create, then editing another skill, keeps that draft", async () => {
    const user = setup();
    const post = deferred();
    const { mock } = world({ "POST /api/v2/skills": () => post.promise });
    renderPage("/skills?department=3&skill=89");
    await heading("Kubernetes");
    await startCreate(user);
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills")).toHaveLength(1));
    await closeDialog(user);
    await startEdit(user, "Draft text");
    const listReads = calls(mock, "GET", SKILLS_3).length;

    await post.resolve(json(DOCKER, 201));
    await flush();

    expect(screen.getByRole("heading", { name: "Kubernetes", level: 2 })).toBeTruthy();
    expect(field("Description").value).toBe("Draft text");
    expect(calls(mock, "GET", "/api/v2/skills/91")).toHaveLength(0);
    expect(calls(mock, "GET", SKILLS_3)).toHaveLength(listReads);
  });

  test("a create that finishes after another skill was opened does not navigate or refresh", async () => {
    const user = setup();
    const post = deferred();
    const { mock } = world({ "POST /api/v2/skills": () => post.promise });
    renderPage("/skills?department=3&skill=88");
    await heading("PyTorch");
    await startCreate(user);
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills")).toHaveLength(1));
    await user.click(button("go skill 89"));
    await heading("Kubernetes");
    const listReads = calls(mock, "GET", SKILLS_3).length;

    await post.resolve(json(DOCKER, 201));
    await flush();

    expect(screen.getByRole("heading", { name: "Kubernetes", level: 2 })).toBeTruthy();
    expect(calls(mock, "GET", "/api/v2/skills/91")).toHaveLength(0);
    expect(calls(mock, "GET", SKILLS_3)).toHaveLength(listReads);
  });

  test("a create that finishes after the page was left navigates and refreshes nothing", async () => {
    const user = setup();
    const post = deferred();
    const { mock } = world({ "POST /api/v2/skills": () => post.promise });
    const view = renderPage("/skills?department=3");
    await startCreate(user);
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills")).toHaveLength(1));
    const reads = mock.mock.calls.length;
    view.unmount();

    await post.resolve(json(DOCKER, 201));
    await flush();

    expect(mock.mock.calls.length).toBe(reads);
  });

  test("a create that finishes after the department changed opens nothing", async () => {
    const user = setup();
    const post = deferred();
    const { mock } = world({ "POST /api/v2/skills": () => post.promise });
    renderPage("/skills?department=3");
    await startCreate(user);
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills")).toHaveLength(1));
    await pickMechanics(user);
    await screen.findByRole("link", { name: "CAD" });

    await post.resolve(json(DOCKER, 201));
    await flush();

    expect(screen.queryByRole("heading", { name: "Docker", level: 2 })).toBeNull();
    expect(calls(mock, "GET", SKILLS_3)).toHaveLength(1);
    expect(calls(mock, "GET", SKILLS_4)).toHaveLength(1);
  });

  test("a create that fails after the dialog was closed shows nothing", async () => {
    const user = setup();
    const post = deferred();
    world({ "POST /api/v2/skills": () => post.promise });
    renderPage("/skills?department=3");
    await startCreate(user);
    await closeDialog(user);
    await post.resolve(json({ error: { code: "validation_error", message: "Duplicate key." } }, 400));
    await flush();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("a run finishing during a pending create still lets the create open the new skill", async () => {
    const user = setup();
    const post = deferred();
    const { w, mock } = world({ "POST /api/v2/skills": () => post.promise });
    renderPage("/skills?department=3");
    await screen.findByRole("link", { name: "PyTorch" });
    await startCreate(user);
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills")).toHaveLength(1));
    await finishRun(w);
    await post.resolve(json(DOCKER, 201));
    expect(await heading("Docker")).toBeTruthy();
  });

  test("a failed list refresh after a create still opens the created skill and shows the alert", async () => {
    const user = setup();
    const { w } = world({ "POST /api/v2/skills": () => json(DOCKER, 201) });
    let reads = 0;
    w.listHandler = () => (reads++ === 0 ? json(page(w.list)) : down("Skills are down."));
    renderPage("/skills?department=3");
    await startCreate(user);
    expect(await heading("Docker")).toBeTruthy();
    expect((await screen.findByRole("alert")).textContent).toContain("Skills are down.");
  });
});

describe("interactions: edit form", () => {
  test("an unsaved edit survives opening and closing the New skill dialog", async () => {
    const user = setup();
    world();
    renderPage();
    await startEdit(user, " Keep me.");
    await openCreate(user);
    await closeDialog(user);
    expect(field("Description").value).toBe("Deep learning. Keep me.");
  });

  test("a save reply that arrives after another skill was opened does not touch it", async () => {
    const user = setup();
    const patch = deferred();
    const { mock } = world({ "PATCH /api/v2/skills/88": () => patch.promise });
    renderPage();
    await startEdit(user);
    await user.click(button("Save skill"));
    await waitFor(() => expect(calls(mock, "PATCH", "/api/v2/skills/88")).toHaveLength(1));
    await user.click(button("go skill 89"));
    await heading("Kubernetes");

    await patch.resolve(json(skill({ name: "Renamed", version: 3 })));
    await flush();

    expect(screen.getByRole("heading", { name: "Kubernetes", level: 2 })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Renamed", level: 2 })).toBeNull();
    expect(screen.getByRole("button", { name: "Edit" })).toBeTruthy();
  });

  test("a save reply that arrives after the department changed refreshes nothing", async () => {
    const user = setup();
    const patch = deferred();
    const { mock } = world({ "PATCH /api/v2/skills/88": () => patch.promise });
    renderPage();
    await startEdit(user);
    await user.click(button("Save skill"));
    await waitFor(() => expect(calls(mock, "PATCH", "/api/v2/skills/88")).toHaveLength(1));
    await pickMechanics(user);
    await screen.findByRole("link", { name: "CAD" });

    await patch.resolve(json(skill({ version: 3 })));
    await flush();

    expect(calls(mock, "GET", SKILLS_3)).toHaveLength(1);
    expect(calls(mock, "GET", SKILLS_4)).toHaveLength(1);
    expect(screen.getByRole("link", { name: "CAD" })).toBeTruthy();
  });

  test("a save reply that arrives after the page was left sends no further request", async () => {
    const user = setup();
    const patch = deferred();
    const { mock } = world({ "PATCH /api/v2/skills/88": () => patch.promise });
    const view = renderPage();
    await startEdit(user);
    await user.click(button("Save skill"));
    await waitFor(() => expect(calls(mock, "PATCH", "/api/v2/skills/88")).toHaveLength(1));
    view.unmount();
    const reads = mock.mock.calls.length;

    await patch.resolve(json(skill({ version: 3 })));
    await flush();

    expect(mock.mock.calls.length).toBe(reads);
  });

  test("a run finishing with a concurrent rename keeps the unsaved edit locked as stale until Reload", async () => {
    const user = setup();
    const { w, mock } = world({
      "PATCH /api/v2/skills/88": () =>
        json({ error: { code: "version_conflict", message: "Skill changed." }, current: skill({ version: 3 }) }, 409),
    });
    renderPage();
    await startEdit(user, " Mine.");
    // Another reviewer renamed the skill while the run was going.
    await finishRun(w, { name: "PyTorch 2", version: 3 });
    expect(await heading("PyTorch 2")).toBeTruthy();
    expect(field("Description").value).toBe("Deep learning. Mine.");
    expect((await screen.findByRole("alert")).textContent).toMatch(/changed after you started editing/);
    expect(button("Save skill").matches(":disabled")).toBe(true);
    await user.click(button("Save skill"));
    expect(calls(mock, "PATCH", "/api/v2/skills/88")).toHaveLength(0);
    await user.click(button("Reload"));
    expect(field("Name").value).toBe("PyTorch 2");
    await user.type(field("Description"), " Again.");
    await user.click(button("Save skill"));
    await waitFor(() => expect(calls(mock, "PATCH", "/api/v2/skills/88")).toHaveLength(1));
    expect(bodyOf(calls(mock, "PATCH", "/api/v2/skills/88")[0])).toEqual({
      version: 3,
      description: "Deep learning. Again.",
    });
  });

  test("a failed list request keeps the unsaved edit", async () => {
    const user = setup();
    const { w } = world();
    let reads = 0;
    w.listHandler = () => (reads++ === 0 ? json(page(w.list)) : down("Skills are down."));
    renderPage();
    await startEdit(user, " Mine.");
    await finishRun(w);
    expect((await screen.findAllByRole("alert")).map((a) => a.textContent).join(" ")).toContain("Skills are down.");
    expect(field("Description").value).toBe("Deep learning. Mine.");
  });
});

describe("interactions: override form", () => {
  test("an unsaved override survives opening and closing the New skill dialog", async () => {
    const user = setup();
    world();
    renderPage();
    await typeOverride(user);
    await openCreate(user);
    await closeDialog(user);
    expect(field("Override total").value).toBe("0.9");
    expect(field("Override reason").value).toBe("Board asked");
  });

  test("an override reply that arrives after another skill was opened does not touch it", async () => {
    const user = setup();
    const post = deferred();
    const { mock } = world({ "POST /api/v2/skills/88/override": () => post.promise });
    renderPage();
    await typeOverride(user);
    await user.click(button("Save override"));
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills/88/override")).toHaveLength(1));
    await user.click(button("go skill 89"));
    await heading("Kubernetes");

    await post.resolve(json(score({ version: 2 })));
    await flush();

    expect(screen.getByRole("heading", { name: "Kubernetes", level: 2 })).toBeTruthy();
    expect(screen.getByText("Not scored yet.")).toBeTruthy();
  });

  test("an override reply that arrives after the department changed refreshes nothing", async () => {
    const user = setup();
    const post = deferred();
    const { mock } = world({ "POST /api/v2/skills/88/override": () => post.promise });
    renderPage();
    await typeOverride(user);
    await user.click(button("Save override"));
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills/88/override")).toHaveLength(1));
    await pickMechanics(user);
    await screen.findByRole("link", { name: "CAD" });

    await post.resolve(json(score({ version: 2 })));
    await flush();

    expect(calls(mock, "GET", SKILLS_3)).toHaveLength(1);
    expect(calls(mock, "GET", SKILLS_4)).toHaveLength(1);
  });

  test("an override reply that arrives after the page was left sends no further request", async () => {
    const user = setup();
    const post = deferred();
    const { mock } = world({ "POST /api/v2/skills/88/override": () => post.promise });
    const view = renderPage();
    await typeOverride(user);
    await user.click(button("Save override"));
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills/88/override")).toHaveLength(1));
    view.unmount();
    const reads = mock.mock.calls.length;

    await post.resolve(json(score({ version: 2 })));
    await flush();

    expect(mock.mock.calls.length).toBe(reads);
  });

  test("a run finished but the list refresh failed: the override waits for the new score and then uses the new run", async () => {
    const user = setup();
    const reload = deferred();
    const { w, mock } = world({ "POST /api/v2/skills/88/override": () => json(SCORE_13) });
    let reads = 0;
    w.listHandler = () => (reads++ === 0 ? json(page(w.list)) : down("Skills are down."));
    let detailReads = 0;
    w.detail88 = () => (detailReads++ === 0 ? json(w.s88) : reload.promise);
    renderPage();
    await typeOverride(user);

    await finishRun(w);
    await waitFor(() => expect(detailReads).toBe(2));
    // The list failed and the new score has not landed: the old run must not be overridden.
    expect((await screen.findAllByRole("alert")).map((a) => a.textContent).join(" ")).toContain("Skills are down.");
    expect(button("Save override").matches(":disabled")).toBe(true);
    expect(button("Clear override").matches(":disabled")).toBe(true);
    await user.click(button("Save override"));
    expect(calls(mock, "POST", "/api/v2/skills/88/override")).toHaveLength(0);

    await reload.resolve(json(w.s88));
    await screen.findByText(/Computed total 0\.50/);
    // The draft is kept for run 12 until the reviewer moves it to the finished run.
    expect(field("Override total").value).toBe("0.9");
    expect(button("Save override").matches(":disabled")).toBe(true);
    await user.click(button("Use this draft for run 13"));
    await user.click(button("Save override"));
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills/88/override")).toHaveLength(1));
    expect(bodyOf(calls(mock, "POST", "/api/v2/skills/88/override")[0])).toMatchObject({
      run: 13,
      total: 0.9,
      version: 1,
    });
  });

  test("when the reload of the finished run failed, the override stays off until a reload succeeds", async () => {
    const user = setup();
    const { w, mock } = world({ "POST /api/v2/skills/88/override": () => json(SCORE_13) });
    let detailReads = 0;
    w.detail88 = () => (detailReads++ === 1 ? down("Skill is down.") : json(w.s88));
    renderPage();
    await typeOverride(user);
    await finishRun(w);
    expect((await screen.findAllByRole("alert")).map((a) => a.textContent).join(" ")).toContain("Skill is down.");
    expect(button("Save override").matches(":disabled")).toBe(true);

    await user.click(button("Reload the score"));
    await screen.findByText(/Computed total 0\.50/);
    expect(button("Save override").matches(":disabled")).toBe(true);
    await user.click(button("Use this draft for run 13"));
    expect(button("Save override").matches(":disabled")).toBe(false);
    await user.click(button("Save override"));
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills/88/override")).toHaveLength(1));
    expect(bodyOf(calls(mock, "POST", "/api/v2/skills/88/override")[0])).toMatchObject({ run: 13 });
  });

  test("a concurrent override on the same run keeps the draft locked as stale until Reload", async () => {
    const user = setup();
    const { w, mock } = world({
      "POST /api/v2/skills/88/override": () =>
        json({ error: { code: "version_conflict", message: "Score changed." }, current: score({ version: 2 }) }, 409),
    });
    renderPage();
    await typeOverride(user);
    // Another reviewer overrode run 12 while this run was going (the new run is the same score row id).
    w.s88 = { ...w.s88, score: score({ override_total: 0.7, override_reason: "Other", version: 2 }) };
    w.job = job({ status: "succeeded", progress: 100 });
    w.run = run({ status: "succeeded" });
    await tick(POLL_MS + 100);
    await screen.findByText(/override 0\.70/);
    expect(field("Override total").value).toBe("0.9");
    expect(field("Override reason").value).toBe("Board asked");
    expect((await screen.findAllByRole("alert")).map((a) => a.textContent).join(" ")).toMatch(
      /score changed after you started/,
    );
    await user.click(button("Save override"));
    expect(calls(mock, "POST", "/api/v2/skills/88/override")).toHaveLength(0);
  });
});

describe("interactions: suggestion panel", () => {
  const withSuggestion = (w: ReturnType<typeof world>["w"]) => {
    w.suggestions88 = [SUGGESTION];
  };

  test("an accept that was started before the dialog opened and closed still applies", async () => {
    const user = setup();
    const accept = deferred();
    const { w, mock } = world({ "POST /api/v2/skills/88/suggestions/9/accept": () => accept.promise });
    withSuggestion(w);
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Accept" }));
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills/88/suggestions/9/accept")).toHaveLength(1));
    await openCreate(user);
    await closeDialog(user);
    w.s88 = skill({ name: "PyTorch 2", version: 3 });
    await accept.resolve(json(w.s88));
    expect(await heading("PyTorch 2")).toBeTruthy();
  });

  test("an accept reply that arrives after another skill was opened does not touch it", async () => {
    const user = setup();
    const accept = deferred();
    const { w, mock } = world({ "POST /api/v2/skills/88/suggestions/9/accept": () => accept.promise });
    withSuggestion(w);
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Accept" }));
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills/88/suggestions/9/accept")).toHaveLength(1));
    await user.click(button("go skill 89"));
    await heading("Kubernetes");

    await accept.resolve(json(skill({ name: "PyTorch 2", version: 3 })));
    await flush();

    expect(screen.getByRole("heading", { name: "Kubernetes", level: 2 })).toBeTruthy();
    expect(screen.getByText("No suggestions waiting.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
  });

  test("an accept reply that arrives after the department changed leaves the other department alone", async () => {
    const user = setup();
    const accept = deferred();
    const { w, mock } = world({ "POST /api/v2/skills/88/suggestions/9/accept": () => accept.promise });
    withSuggestion(w);
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Accept" }));
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills/88/suggestions/9/accept")).toHaveLength(1));
    await pickMechanics(user);
    await screen.findByRole("link", { name: "CAD" });

    await accept.resolve(json(skill({ version: 3 })));
    await flush();

    expect(calls(mock, "GET", SKILLS_3)).toHaveLength(1);
    expect(calls(mock, "GET", SKILLS_4)).toHaveLength(1);
    expect(screen.getByRole("link", { name: "CAD" })).toBeTruthy();
  });

  test("an accept reply that arrives after the page was left sends no further request", async () => {
    const user = setup();
    const accept = deferred();
    const { w, mock } = world({ "POST /api/v2/skills/88/suggestions/9/accept": () => accept.promise });
    withSuggestion(w);
    const view = renderPage();
    await user.click(await screen.findByRole("button", { name: "Accept" }));
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills/88/suggestions/9/accept")).toHaveLength(1));
    view.unmount();
    const reads = mock.mock.calls.length;

    await accept.resolve(json(skill({ version: 3 })));
    await flush();

    expect(mock.mock.calls.length).toBe(reads);
  });

  test("a run finishing while an accept is pending leaves the accept to finish once", async () => {
    const user = setup();
    const accept = deferred();
    const { w, mock } = world({ "POST /api/v2/skills/88/suggestions/9/accept": () => accept.promise });
    withSuggestion(w);
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Accept" }));
    await finishRun(w);
    await screen.findByText(/Computed total 0\.50/);
    w.suggestions88 = [];
    w.s88 = { ...w.s88, name: "PyTorch 2", version: 3 };
    await accept.resolve(json(w.s88));
    expect(await heading("PyTorch 2")).toBeTruthy();
    expect(calls(mock, "POST", "/api/v2/skills/88/suggestions/9/accept")).toHaveLength(1);
  });

  test("a failed list request leaves the suggestions in place", async () => {
    const { w } = world();
    withSuggestion(w);
    w.listHandler = () => down("Skills are down.");
    renderPage();
    expect(await screen.findByRole("button", { name: "Accept" })).toBeTruthy();
    expect((await screen.findAllByRole("alert")).map((a) => a.textContent).join(" ")).toContain("Skills are down.");
    expect(screen.getByRole("button", { name: "Accept" })).toBeTruthy();
  });
});

describe("interactions: a finished run and the forms that depend on it", () => {
  test("a run whose own read fails still refreshes the list and the open skill, and the override waits for it", async () => {
    const user = setup();
    const reload = deferred();
    const { w, mock } = world({
      "GET /api/v2/runs/13": () => down("Runs are down."),
      "POST /api/v2/skills/88/override": () => json(SCORE_13),
    });
    let detailReads = 0;
    w.detail88 = () => (detailReads++ === 0 ? json(w.s88) : reload.promise);
    renderPage();
    await heading("PyTorch");
    const listReads = () => calls(mock, "GET", SKILLS_3).length;
    await waitFor(() => expect(listReads()).toBe(1));

    await finishRun(w);
    await waitFor(() => expect(detailReads).toBe(2));
    await waitFor(() => expect(listReads()).toBe(2));
    // The failed run read belongs to the Latest run panel, which is not on screen beside an open skill.
    expect(screen.queryByRole("heading", { name: "Latest run" })).toBeNull();
    // The score of run 12 is out of date: the override is locked, so nothing can be sent for it.
    expect(field("Override total").matches(":disabled")).toBe(true);
    expect(button("Save override").matches(":disabled")).toBe(true);

    await reload.resolve(json(w.s88));
    await screen.findByText(/Computed total 0\.50/);
    await user.type(field("Override total"), "0.9");
    await user.type(field("Override reason"), "Board asked");
    await user.click(button("Save override"));
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills/88/override")).toHaveLength(1));
    expect(bodyOf(calls(mock, "POST", "/api/v2/skills/88/override")[0])).toMatchObject({ run: 13, total: 0.9 });
  });

  test("an untouched override of the old run is not carried to a new run that has none", async () => {
    const user = setup();
    const { w, mock } = world({ "POST /api/v2/skills/88/override": () => json(SCORE_13) });
    w.s88 = skill({ score: score({ override_total: 0.75, override_reason: "Old", version: 2 }) });
    renderPage();
    expect(((await screen.findByLabelText("Override total")) as HTMLInputElement).value).toBe("0.75");

    await finishRun(w);
    await screen.findByText(/Computed total 0\.50, no override/);
    expect(field("Override total").value).toBe("");
    await user.type(field("Override reason"), "Only a reason");
    await user.click(button("Save override"));
    expect(await screen.findByText("Enter a total between 0 and 1.")).toBeTruthy();
    expect(calls(mock, "POST", "/api/v2/skills/88/override")).toHaveLength(0);
  });

  test("a draft started on the old run keeps its run until the reviewer moves it to the new one", async () => {
    const user = setup();
    const { w, mock } = world({ "POST /api/v2/skills/88/override": () => json(SCORE_13) });
    renderPage();
    await typeOverride(user);
    await finishRun(w);
    await screen.findByText(/Computed total 0\.50/);
    expect(field("Override total").value).toBe("0.9");
    expect(field("Override reason").value).toBe("Board asked");
    expect(button("Save override").matches(":disabled")).toBe(true);

    await user.click(button("Use this draft for run 13"));
    expect(field("Override total").value).toBe("0.9");
    await user.click(button("Save override"));
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills/88/override")).toHaveLength(1));
    expect(bodyOf(calls(mock, "POST", "/api/v2/skills/88/override")[0])).toMatchObject({
      run: 13,
      total: 0.9,
      version: 1,
    });
  });

  test("a run that drops the skill keeps the override draft and blocks its save", async () => {
    const user = setup();
    const { w, mock } = world({ "POST /api/v2/skills/88/override": () => json(SCORE_13) });
    renderPage();
    await typeOverride(user);
    await finishRun(w, { score: null, status: "retired" });
    await screen.findByText(/not scored in the latest run/i);
    expect(field("Override total").value).toBe("0.9");
    expect(field("Override reason").value).toBe("Board asked");
    expect(button("Save override").matches(":disabled")).toBe(true);
    await user.click(button("Save override"));
    expect(calls(mock, "POST", "/api/v2/skills/88/override")).toHaveLength(0);
  });

  test("a second override typed before the refresh after a save lands is kept and sends the saved version", async () => {
    const user = setup();
    const refresh = deferred();
    const saved = score({ override_total: 0.9, override_reason: "Board asked", version: 2 });
    const { w, mock } = world({ "POST /api/v2/skills/88/override": () => json(saved) });
    let detailReads = 0;
    w.detail88 = () => (detailReads++ === 0 ? json(w.s88) : refresh.promise);
    renderPage();
    await typeOverride(user);
    await user.click(button("Save override"));
    await screen.findByText(/override 0\.90/);
    await user.clear(field("Override total"));
    await user.type(field("Override total"), "0.8");
    await user.type(field("Override reason"), "Again");

    await refresh.resolve(json({ ...w.s88, score: saved }));
    await flush();
    expect(field("Override total").value).toBe("0.8");
    expect(field("Override reason").value).toBe("Again");
    await user.click(button("Save override"));
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills/88/override")).toHaveLength(2));
    expect(bodyOf(calls(mock, "POST", "/api/v2/skills/88/override")[1])).toMatchObject({ total: 0.8, version: 2 });
  });

  test("a second edit typed before the refresh after a save lands is kept and sends the saved version", async () => {
    const user = setup();
    const refresh = deferred();
    const saved = skill({ description: "Deep learning. One.", version: 3 });
    const { w, mock } = world({ "PATCH /api/v2/skills/88": () => json(saved) });
    let detailReads = 0;
    w.detail88 = () => (detailReads++ === 0 ? json(w.s88) : refresh.promise);
    renderPage();
    await startEdit(user, " One.");
    await user.click(button("Save skill"));
    await screen.findByText("Deep learning. One.");
    await startEdit(user, " Two.");

    await refresh.resolve(json(saved));
    await flush();
    expect(field("Description").value).toBe("Deep learning. One. Two.");
    await user.click(button("Save skill"));
    await waitFor(() => expect(calls(mock, "PATCH", "/api/v2/skills/88")).toHaveLength(2));
    expect(bodyOf(calls(mock, "PATCH", "/api/v2/skills/88")[1])).toMatchObject({
      version: 3,
      description: "Deep learning. One. Two.",
    });
  });

  test("a failed refresh after an edit save keeps the saved values and the next edit starts from them", async () => {
    const user = setup();
    const saved = skill({ description: "Deep learning. One.", version: 3 });
    const { w, mock } = world({ "PATCH /api/v2/skills/88": () => json(saved) });
    let detailReads = 0;
    w.detail88 = () => (detailReads++ === 0 ? json(w.s88) : down("Skill is down."));
    renderPage();
    await startEdit(user, " One.");
    await user.click(button("Save skill"));
    expect((await screen.findAllByRole("alert")).map((a) => a.textContent).join(" ")).toContain("Skill is down.");
    expect(screen.getByText("Deep learning. One.")).toBeTruthy();
    await startEdit(user, " Two.");
    await user.click(button("Save skill"));
    await waitFor(() => expect(calls(mock, "PATCH", "/api/v2/skills/88")).toHaveLength(2));
    expect(bodyOf(calls(mock, "PATCH", "/api/v2/skills/88")[1])).toMatchObject({ version: 3 });
  });

  test("a failed refresh after an override save keeps the saved override and the next save sends its version", async () => {
    const user = setup();
    const saved = score({ override_total: 0.9, override_reason: "Board asked", version: 2 });
    const { w, mock } = world({ "POST /api/v2/skills/88/override": () => json(saved) });
    let detailReads = 0;
    w.detail88 = () => (detailReads++ === 0 ? json(w.s88) : down("Skill is down."));
    renderPage();
    await typeOverride(user);
    await user.click(button("Save override"));
    expect((await screen.findAllByRole("alert")).map((a) => a.textContent).join(" ")).toContain("Skill is down.");
    expect(screen.getByText(/override 0\.90/)).toBeTruthy();
    // Untouched fields show the saved values.
    expect(field("Override total").value).toBe("0.9");
    expect(field("Override reason").value).toBe("");
    await user.click(button("Clear override"));
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/skills/88/override")).toHaveLength(2));
    expect(bodyOf(calls(mock, "POST", "/api/v2/skills/88/override")[1])).toMatchObject({ total: null, version: 2 });
  });

  test("an edit conflict belongs to its session: Cancel and a new draft leave no notice and keep the draft", async () => {
    const user = setup();
    const theirs = skill({ description: "Theirs.", version: 3 });
    const { w } = world({
      "PATCH /api/v2/skills/88": () =>
        json({ error: { code: "version_conflict", message: "Skill changed." }, current: theirs }, 409),
    });
    w.s88 = skill();
    renderPage();
    await startEdit(user, " Mine.");
    await user.click(button("Save skill"));
    expect((await screen.findByRole("alert")).textContent).toContain("Skill changed.");
    // The reviewer cancels and starts a new draft before pressing Reload.
    await user.click(
      within(button("Save skill").closest("form") as HTMLElement).getByRole("button", { name: "Cancel" }),
    );
    await startEdit(user, " New.");
    expect(screen.queryByRole("button", { name: "Reload" })).toBeNull();
    expect(field("Description").value).toBe("Deep learning. New.");
    expect(button("Save skill").matches(":disabled")).toBe(false);
  });
});

// The four rules the skill detail is built on. Each test drives one reply order and checks the exact body.
const OVERRIDE = "/api/v2/skills/88/override";
const overrideBodies = (mock: ReturnType<typeof world>["mock"]) => calls(mock, "POST", OVERRIDE).map(bodyOf);
const patchBodies = (mock: ReturnType<typeof world>["mock"]) => calls(mock, "PATCH", "/api/v2/skills/88").map(bodyOf);
const saveOverride = async (user: User, total = "0.9", reason = "Board asked") => {
  await user.clear(field("Override total"));
  await user.type(field("Override total"), total);
  await user.clear(field("Override reason"));
  await user.type(field("Override reason"), reason);
  await user.click(button("Save override"));
};

describe("invariant 1: a form is locked while its write is pending", () => {
  test("edit: nothing can be typed after Save, and the reply closes the form", async () => {
    const user = setup();
    const reply = deferred();
    const { w, mock } = world({ "PATCH /api/v2/skills/88": () => reply.promise });
    renderPage();
    await startEdit(user, " One.");
    w.s88 = skill({ description: "Deep learning. One.", version: 3 });
    await user.click(button("Save skill"));
    expect(field("Description").matches(":disabled")).toBe(true);
    expect(button("Save skill").matches(":disabled")).toBe(true);
    const editForm = within(button("Save skill").closest("form") as HTMLElement);
    expect(editForm.getByRole("button", { name: "Cancel" }).matches(":disabled")).toBe(true);
    await reply.resolve(json(skill({ description: "Deep learning. One.", version: 3 })));
    await screen.findByText("Deep learning. One.");
    expect(screen.queryByRole("button", { name: "Save skill" })).toBeNull();
    expect(patchBodies(mock)).toEqual([{ version: 2, description: "Deep learning. One." }]);
  });

  test("override: the fields lock on Save, and the next draft sends the reply's version", async () => {
    const user = setup();
    const reply = deferred();
    let posts = 0;
    const { w, mock } = world({
      "POST /api/v2/skills/88/override": () => (++posts === 1 ? reply.promise : json(score({ version: 3 }))),
    });
    renderPage();
    await screen.findByLabelText("Override total");
    await saveOverride(user, "0.6", "First");
    w.s88 = { ...w.s88, score: score({ override_total: 0.6, override_reason: "First", version: 2 }) };
    expect(field("Override total").matches(":disabled")).toBe(true);
    expect(field("Override reason").matches(":disabled")).toBe(true);
    expect(button("Clear override").matches(":disabled")).toBe(true);
    await reply.resolve(json(score({ override_total: 0.6, override_reason: "First", version: 2 })));
    await screen.findByText(/override 0\.60/);
    await saveOverride(user, "0.7", "Second");
    await waitFor(() => expect(overrideBodies(mock)).toHaveLength(2));
    expect(overrideBodies(mock)).toEqual([
      { run: 12, total: 0.6, reason: "First", version: 1 },
      { run: 12, total: 0.7, reason: "Second", version: 2 },
    ]);
  });

  test("clear: the fields lock until the reply lands", async () => {
    const user = setup();
    const reply = deferred();
    const { w, mock } = world({ "POST /api/v2/skills/88/override": () => reply.promise });
    w.s88 = skill({ score: score({ override_total: 0.75, override_reason: "Old", version: 2 }) });
    renderPage();
    await screen.findByText(/override 0\.75/);
    await user.click(button("Clear override"));
    w.s88 = { ...w.s88, score: score({ version: 3 }) };
    expect(field("Override total").matches(":disabled")).toBe(true);
    expect(button("Save override").matches(":disabled")).toBe(true);
    await reply.resolve(json(score({ version: 3 })));
    await screen.findByText(/no override/);
    expect(overrideBodies(mock)).toEqual([{ run: 12, total: null, reason: "", version: 2 }]);
  });

  test("New skill: the dialog's fields lock while the create is pending", async () => {
    const user = setup();
    world({ "POST /api/v2/skills": () => new Promise<Response>(() => {}) });
    renderPage("/skills?department=3");
    await startCreate(user);
    expect((dialog().getByLabelText("Name") as HTMLInputElement).matches(":disabled")).toBe(true);
    expect((dialog().getByRole("button", { name: "Create skill" }) as HTMLButtonElement).matches(":disabled")).toBe(
      true,
    );
  });

  test("improve: the instruction locks while the start is pending", async () => {
    const user = setup();
    world({ "POST /api/v2/skills/88/improve": () => new Promise<Response>(() => {}) });
    renderPage();
    await user.type(await screen.findByLabelText("Instruction"), "Shorter");
    await user.click(button("Improve with AI"));
    expect(field("Instruction").matches(":disabled")).toBe(true);
    expect(button("Improve with AI").matches(":disabled")).toBe(true);
  });
});

describe("invariant 2: skill replies never set the score", () => {
  test("a PATCH reply after the new run's score, then a failed read: the override still goes to the new run", async () => {
    const user = setup();
    const reply = deferred();
    const { w, mock } = world({
      "PATCH /api/v2/skills/88": () => reply.promise,
      "POST /api/v2/skills/88/override": () => json(SCORE_13),
    });
    let reads = 0;
    w.detail88 = () => (++reads <= 2 ? json(w.s88) : down("Skill is down."));
    renderPage();
    await startEdit(user, " One.");
    await user.click(button("Save skill"));
    await finishRun(w);
    await screen.findByText(/Computed total 0\.50/);
    // The reply still carries run 12's score; it must not replace run 13's.
    await reply.resolve(json(skill({ description: "Deep learning. One.", version: 3, score: SCORE_12 })));
    await waitFor(() => expect(reads).toBe(3));
    await screen.findByText("Deep learning. One.");
    expect(screen.getByText(/Computed total 0\.50/)).toBeTruthy();
    await saveOverride(user);
    await waitFor(() => expect(overrideBodies(mock)).toHaveLength(1));
    expect(overrideBodies(mock)).toEqual([{ run: 13, total: 0.9, reason: "Board asked", version: 1 }]);
  });

  test("a PATCH reply before the run, then a failed read of the run: overrides stay off until the run's score loads", async () => {
    const user = setup();
    const { w, mock } = world({
      "PATCH /api/v2/skills/88": () => {
        w.s88 = { ...w.s88, description: "Deep learning. One.", version: 3 };
        return json(w.s88);
      },
      "POST /api/v2/skills/88/override": () => json(SCORE_13),
    });
    let reads = 0;
    w.detail88 = () => (++reads === 3 ? down("Skill is down.") : json(w.s88));
    renderPage();
    await startEdit(user, " One.");
    await user.click(button("Save skill"));
    await screen.findByText("Deep learning. One.");
    await finishRun(w);
    expect((await screen.findAllByRole("alert")).map((a) => a.textContent).join(" ")).toContain("Skill is down.");
    expect(field("Override total").matches(":disabled")).toBe(true);
    await user.click(button("Reload the score"));
    await screen.findByText(/Computed total 0\.50/);
    await saveOverride(user);
    await waitFor(() => expect(overrideBodies(mock)).toHaveLength(1));
    expect(overrideBodies(mock)).toEqual([{ run: 13, total: 0.9, reason: "Board asked", version: 1 }]);
  });

  test("Reload of an edit conflict from before the run keeps the new run's score", async () => {
    const user = setup();
    const { w, mock } = world({
      "PATCH /api/v2/skills/88": () =>
        json(
          {
            error: { code: "version_conflict", message: "Skill changed." },
            current: skill({ description: "Theirs.", version: 3 }),
          },
          409,
        ),
      "POST /api/v2/skills/88/override": () => json(SCORE_13),
    });
    let reads = 0;
    w.detail88 = () => (++reads <= 2 ? json(w.s88) : down("Skill is down."));
    renderPage();
    await startEdit(user, " Mine.");
    await user.click(button("Save skill"));
    expect((await screen.findByRole("alert")).textContent).toContain("Skill changed.");
    await finishRun(w);
    await screen.findByText(/Computed total 0\.50/);
    await user.click(button("Reload"));
    await screen.findAllByText("Theirs.");
    expect(screen.getByText(/Computed total 0\.50/)).toBeTruthy();
    expect(field("Description").value).toBe("Theirs.");
    await saveOverride(user);
    await waitFor(() => expect(overrideBodies(mock)).toHaveLength(1));
    expect(overrideBodies(mock)).toEqual([{ run: 13, total: 0.9, reason: "Board asked", version: 1 }]);
  });
});

describe("invariant 3: the override accepts typing only while its score is fresh", () => {
  test("while the finished run's score loads the fields are locked and say why; the first keystroke after pins run 13", async () => {
    const user = setup();
    const load = deferred();
    const { w, mock } = world({ "POST /api/v2/skills/88/override": () => json(SCORE_13) });
    let reads = 0;
    w.detail88 = () => (++reads === 2 ? load.promise : json(w.s88));
    renderPage();
    await screen.findByLabelText("Override total");
    await finishRun(w);
    await waitFor(() => expect(reads).toBe(2));
    expect(field("Override total").matches(":disabled")).toBe(true);
    expect(field("Override reason").matches(":disabled")).toBe(true);
    expect(screen.getByText(/Loading the score of the finished run/)).toBeTruthy();
    await load.resolve(json(w.s88));
    await screen.findByText(/Computed total 0\.50/);
    expect(field("Override total").matches(":disabled")).toBe(false);
    await saveOverride(user);
    await waitFor(() => expect(overrideBodies(mock)).toHaveLength(1));
    expect(overrideBodies(mock)).toEqual([{ run: 13, total: 0.9, reason: "Board asked", version: 1 }]);
  });

  test("a failed load of the finished run's score keeps the fields locked until Reload the score works", async () => {
    const user = setup();
    const { w, mock } = world({ "POST /api/v2/skills/88/override": () => json(SCORE_13) });
    let reads = 0;
    w.detail88 = () => (++reads === 2 ? down("Skill is down.") : json(w.s88));
    renderPage();
    await screen.findByLabelText("Override total");
    await finishRun(w);
    await screen.findByText(/could not be reloaded/);
    expect(field("Override total").matches(":disabled")).toBe(true);
    await user.click(button("Reload the score"));
    await screen.findByText(/Computed total 0\.50/);
    await saveOverride(user);
    await waitFor(() => expect(overrideBodies(mock)).toHaveLength(1));
    expect(overrideBodies(mock)).toEqual([{ run: 13, total: 0.9, reason: "Board asked", version: 1 }]);
  });
});

describe("invariant 4: only a click changes a draft's base", () => {
  test("a refresh with another reviewer's version locks the draft at once; Reload moves it to their version", async () => {
    const user = setup();
    let posts = 0;
    const { w, mock } = world({
      "POST /api/v2/skills/88/override": () =>
        ++posts === 1
          ? json(
              {
                error: { code: "version_conflict", message: "Score changed." },
                current: score({ override_total: 0.7, override_reason: "Other", version: 2 }),
              },
              409,
            )
          : json(score({ override_total: 0.8, version: 3 })),
    });
    renderPage();
    await typeOverride(user);
    // Another reviewer overrode run 12; the job finished without a new run.
    w.s88 = { ...w.s88, score: score({ override_total: 0.7, override_reason: "Other", version: 2 }) };
    w.job = job({ status: "succeeded", progress: 100 });
    w.run = run({ status: "succeeded" });
    await tick(POLL_MS + 100);
    await screen.findByText(/override 0\.70/);
    await user.click(button("Save override"));
    expect(overrideBodies(mock)).toEqual([]);
    await user.click(button("Reload"));
    await saveOverride(user, "0.8", "Mine");
    await waitFor(() => expect(overrideBodies(mock)).toHaveLength(1));
    expect(overrideBodies(mock)).toEqual([{ run: 12, total: 0.8, reason: "Mine", version: 2 }]);
  });

  test("a run finishing during an override save: the reply does not touch run 13, and the next draft is for run 13", async () => {
    const user = setup();
    const reply = deferred();
    let posts = 0;
    const { w, mock } = world({
      "POST /api/v2/skills/88/override": () => (++posts === 1 ? reply.promise : json(SCORE_13)),
    });
    renderPage();
    await screen.findByLabelText("Override total");
    await saveOverride(user, "0.6", "First");
    await finishRun(w);
    await screen.findByText(/Computed total 0\.50, no override/);
    await reply.resolve(json(score({ override_total: 0.6, override_reason: "First", version: 2 })));
    expect(screen.getByText(/Computed total 0\.50, no override/)).toBeTruthy();
    expect(field("Override total").value).toBe("");
    await saveOverride(user, "0.7", "Second");
    await waitFor(() => expect(overrideBodies(mock)).toHaveLength(2));
    expect(overrideBodies(mock)).toEqual([
      { run: 12, total: 0.6, reason: "First", version: 1 },
      { run: 13, total: 0.7, reason: "Second", version: 1 },
    ]);
  });

  test("a run finishing after a save leaves no draft behind, and the next draft is for run 13", async () => {
    const user = setup();
    const { w, mock } = world({
      "POST /api/v2/skills/88/override": () => {
        const saved = posts++ === 0 ? score({ override_total: 0.6, override_reason: "First", version: 2 }) : SCORE_13;
        w.s88 = { ...w.s88, score: saved };
        return json(saved);
      },
    });
    let posts = 0;
    renderPage();
    await screen.findByLabelText("Override total");
    await saveOverride(user, "0.6", "First");
    await screen.findByText(/override 0\.60/);
    await finishRun(w);
    await screen.findByText(/Computed total 0\.50, no override/);
    expect(screen.queryByRole("button", { name: /Use this draft/ })).toBeNull();
    await saveOverride(user, "0.7", "Second");
    await waitFor(() => expect(overrideBodies(mock)).toHaveLength(2));
    expect(overrideBodies(mock)[1]).toEqual({ run: 13, total: 0.7, reason: "Second", version: 1 });
  });

  test("a draft typed before a run is moved only by Use this draft, and then sends run 13's version", async () => {
    const user = setup();
    const { w, mock } = world({ "POST /api/v2/skills/88/override": () => json(SCORE_13) });
    renderPage();
    await typeOverride(user);
    await finishRun(w);
    await screen.findByText(/Computed total 0\.50/);
    await user.click(button("Save override"));
    expect(overrideBodies(mock)).toEqual([]);
    await user.click(button("Use this draft for run 13"));
    await user.click(button("Save override"));
    await waitFor(() => expect(overrideBodies(mock)).toHaveLength(1));
    expect(overrideBodies(mock)).toEqual([{ run: 13, total: 0.9, reason: "Board asked", version: 1 }]);
  });
});

describe("job Cancel buttons are off while their request is out", () => {
  test("run: a second click on Cancel sends nothing more", async () => {
    const user = setup();
    const { mock } = world({ "POST /api/v2/jobs/42/cancel": () => new Promise<Response>(() => {}) });
    renderPage("/skills?department=3");
    await flush();
    const cancelRun = await screen.findByRole("button", { name: "Cancel" });
    await user.click(cancelRun);
    expect(cancelRun.matches(":disabled")).toBe(true);
    await user.click(cancelRun);
    expect(calls(mock, "POST", "/api/v2/jobs/42/cancel")).toHaveLength(1);
  });

  test("improve: a second click on Cancel sends nothing more", async () => {
    const user = setup();
    const { mock } = world({
      "POST /api/v2/skills/88/improve": () => json({ job: 50 }, 202),
      "GET /api/v2/jobs/50": () => json(job({ id: 50, kind: "skills.improve" })),
      "POST /api/v2/jobs/50/cancel": () => new Promise<Response>(() => {}),
    });
    renderPage();
    await user.type(await screen.findByLabelText("Instruction"), "Shorter");
    await user.click(button("Improve with AI"));
    const improve = within(screen.getByRole("region", { name: "Improve with AI" }));
    const cancelJob = await improve.findByRole("button", { name: "Cancel" });
    await user.click(cancelJob);
    expect(cancelJob.matches(":disabled")).toBe(true);
    await user.click(cancelJob);
    expect(calls(mock, "POST", "/api/v2/jobs/50/cancel")).toHaveLength(1);
  });
});
