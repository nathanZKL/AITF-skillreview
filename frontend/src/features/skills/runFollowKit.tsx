import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import { AuthProvider } from "../../app/auth";
import { json, page, run, stubApi } from "./coverageTestKit";
import { SkillsPage } from "./SkillsPage";

// A small server for the skills page: department 3 has run #1 (done), run history in two pages, jobs
// and run details by id. Every route can be held, so a test releases the replies in any order.

export const RESCORE = "Re-score with current settings";
export const NEXT = "http://x/api/v2/runs?department=3&page=2";
const CS = { id: 3, code: "CS", name: "Computer Science" };
const ME = { id: 4, code: "ME", name: "Mechanics" };
const USER = { username: "ada", name: "Ada", role: "faculty", departments: [CS, ME] };
export const down = (message = "Runs are down.") => json({ error: { code: "x", message } }, 503);

export const skill = (total: number) => ({
  id: 88,
  key: "pytorch",
  name: "PyTorch",
  aliases: [],
  description: "",
  core: true,
  status: "active",
  version: 1,
  expert: null,
  edited: false,
  dimension: null,
  target_level: null,
  target_depth: null,
  actions: [],
  score: {
    id: 700,
    run: 1,
    scored_at: "2026-12-16T18:06:00Z",
    demand: 0.5,
    growth: 0.5,
    gap: 0.5,
    expert: 0,
    total,
    rank: 1,
    growth_label: "flat",
    override_total: null,
    override_reason: "",
    override_by: null,
    override_at: null,
    version: 1,
  },
});

type Raw = Record<string, unknown>;
type Held = { promise: Promise<void>; release: () => void };

export function world() {
  const byId = new Map<number, Raw>();
  const queues = new Map<string, Held[]>();
  const w = {
    total: 0.26,
    runs: [] as Raw[],
    jobs: {} as Record<number, string>,
    runsFail: false,
    detailFail: false,
    other: [] as Raw[],
    rescore: (): Response => json({ error: { code: "bad_request", message: "x" } }, 400),
    start: (): Response => json({ error: { code: "bad_request", message: "x" } }, 400),
    /** A run the server now has: newest first, with its job. */
    add(r: Raw) {
      byId.set(r.id as number, r);
      w.runs = [r, ...w.runs];
      w.jobs[r.job as number] = r.status as string;
    },
    set(id: number, status: string) {
      const next: Raw = { ...(byId.get(id) as Raw), status };
      byId.set(id, next);
      w.runs = w.runs.map((r) => (r.id === id ? next : r));
      w.jobs[next.job as number] = status;
    },
    finish(id: number) {
      w.set(id, "succeeded");
      w.total = 0.9;
    },
    /** The next request for this route waits until the returned function is called; its answer is the one the server gave when it came in. */
    hold(key: string) {
      let release = () => {};
      const promise = new Promise<void>((r) => (release = r));
      queues.set(key, [...(queues.get(key) ?? []), { promise, release }]);
      return () => act(async () => release());
    },
  };
  w.add(run({ id: 1, job: 41 }));
  const gate = (key: string, h: (init?: RequestInit) => Response) => (init?: RequestInit) => {
    const res = h(init);
    const held = queues.get(key)?.shift();
    return held ? held.promise.then(() => res) : res;
  };
  const jobOf = (id: number) =>
    json({
      id,
      kind: "run",
      status: w.jobs[id] ?? "succeeded",
      progress: 40,
      message: "",
      department: 3,
      created_at: "2026-12-16T18:04:11Z",
      finished_at: null,
    });
  const raw: Record<string, (init?: RequestInit) => Response> = {
    "GET /api/v2/auth/me": () => json(USER),
    "GET /api/v2/skills?department=3": () => json(page([skill(w.total)])),
    "GET /api/v2/skills?department=4": () => json(page([])),
    "GET /api/v2/runs?department=3": () =>
      w.runsFail ? down() : json({ count: 3, next: NEXT, previous: null, results: w.runs }),
    "GET /api/v2/runs?department=3&page=2": () =>
      json({ count: 3, next: null, previous: "http://x/api/v2/runs?department=3", results: [run({ id: 0, job: 40 })] }),
    "GET /api/v2/runs?department=4": () => json(page([...w.other])),
    "POST /api/v2/runs/1/rescore": () => w.rescore(),
    "POST /api/v2/runs": () => w.start(),
    "GET /api/v2/skills/88": () => json(skill(w.total)),
    "GET /api/v2/skills/88/scores": () => json(page([])),
    "GET /api/v2/skills/88/evidence": () =>
      json({ run: null, count: 0, next: null, previous: null, results: [], courses: [] }),
    "GET /api/v2/suggestions?item_type=skill&item_id=88&status=pending": () => json(page([])),
    "GET /api/v2/coverage?department=3&skill=88": () => json({ count: 0, results: [], truncated: false }),
  };
  for (const id of [0, 1, 5, 20, 100, 101]) {
    raw[`GET /api/v2/runs/${id}`] = () =>
      w.detailFail ? down("Run is down.") : byId.has(id) ? json(byId.get(id)) : json({ error: { code: "nf", message: "none" } }, 404);
  }
  for (const id of [40, 41, 55, 70, 100, 101]) raw[`GET /api/v2/jobs/${id}`] = () => jobOf(id);
  const mock = stubApi(Object.fromEntries(Object.entries(raw).map(([k, h]) => [k, gate(k, h)])));
  return { w, mock };
}

export type S = ReturnType<typeof world>;

export const user = () => userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
export const tick = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
export const flush = () => tick(100);

export const renderPage = (entry = "/skills?department=3") =>
  render(
    <AuthProvider>
      <MemoryRouter initialEntries={[entry]}>
        <SkillsPage />
      </MemoryRouter>
    </AuthProvider>,
  );

export const callsTo = (s: S, method: string, url: string) =>
  s.mock.mock.calls.filter(([u, i]) => String(u) === url && (i?.method ?? "GET") === method).length;
export const polls = (s: S, id: number) => callsTo(s, "GET", `/api/v2/jobs/${id}`);
export const anyPolls = (s: S) => s.mock.mock.calls.filter(([u]) => String(u).startsWith("/api/v2/jobs/")).length;
export const skillReads = (s: S) => callsTo(s, "GET", "/api/v2/skills?department=3");

export const start = () => screen.getByRole("button", { name: "Start run" }) as HTMLButtonElement;
export const rescoreButtons = () => screen.queryAllByRole("button", { name: RESCORE }) as HTMLButtonElement[];
export const next = () => screen.getByRole("button", { name: "Next page" }) as HTMLButtonElement;
export const latest = () => screen.getByRole("heading", { name: "Latest run" }).closest("section") as HTMLElement;
export const alerts = () => screen.queryAllByRole("alert").map((a) => a.textContent ?? "");
export const notices = () => screen.queryAllByRole("status").map((a) => a.textContent ?? "");
export const messages = () => [...alerts(), ...notices()];
export const rowOf = (id: number) => screen.getByText(`#${id}`, { selector: "td" }).closest("tr") as HTMLElement;

export const loaded = async () => {
  await screen.findByRole("link", { name: "PyTorch" });
  await screen.findByText("Postings: 120");
  await flush();
};
export const showHistory = async () => {
  const b = screen.queryByRole("button", { name: "Show run history" });
  if (b) await user().click(b);
  await screen.findByRole("button", { name: "Hide run history" });
};
export const openedHistory = async () => {
  await showHistory();
  await screen.findByText("#1", { selector: "td" });
};
export const hideHistory = async () => user().click(await screen.findByRole("button", { name: "Hide run history" }));
export const clickRescore = async () => user().click(rescoreButtons()[0]);
export const openSkill = async () => {
  await user().click(screen.getByRole("link", { name: "PyTorch" }));
  await screen.findByRole("link", { name: "Back to skills" });
};
export const backToSkills = async () => {
  await user().click(screen.getByRole("link", { name: "Back to skills" }));
  await screen.findByRole("heading", { name: "Latest run" });
};
export const pickDepartment = async (name: RegExp) =>
  user().selectOptions(screen.getByLabelText("Department"), screen.getByRole("option", { name }));

/** The run another run holds the server with: running, job 100, 77 postings. */
export const running100 = (extra: Raw = {}) =>
  run({ id: 100, status: "running", job: 100, posting_count: 77, source_run: null, ...extra });
