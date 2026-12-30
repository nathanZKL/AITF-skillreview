import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, test, vi } from "vitest";
import { AuthProvider } from "../../app/auth";
import { SkillsPage } from "./SkillsPage";

const CS = { id: 3, code: "CS", name: "Computer Science" };
const ME = { username: "ada", name: "Ada Lovelace", role: "faculty", departments: [CS] };

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

type Handler = (init?: RequestInit) => Response | Promise<Response>;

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

afterEach(() => vi.unstubAllGlobals());

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });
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
const skill = (overrides: Record<string, unknown> = {}) => ({
  id: 88,
  key: "pytorch",
  name: "PyTorch",
  aliases: ["torch"],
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
  score: score(),
  ...overrides,
});

const PYTORCH = skill({ score: score({ override_total: 0.8, override_reason: "Priority", version: 2 }) });
const KUBERNETES = skill({ id: 89, key: "kubernetes", name: "Kubernetes", aliases: ["K8s"], status: "candidate", score: score({ rank: 2, total: 0.1 }) });
const CAD = skill({ id: 90, key: "cad", name: "CAD", aliases: [], status: "watch", score: null });

const SKILLS = "/api/v2/skills?department=3";
const base = (overrides: Record<string, Handler> = {}): Record<string, Handler> => ({
  "GET /api/v2/auth/me": () => json(ME),
  [`GET ${SKILLS}`]: () => json(page([PYTORCH, KUBERNETES, CAD])),
  "GET /api/v2/runs?department=3": () => json(page([])),
  ...overrides,
});

const renderPage = (entry = "/skills?department=3") =>
  render(
    <AuthProvider>
      <MemoryRouter initialEntries={[entry]}>
        <SkillsPage />
      </MemoryRouter>
    </AuthProvider>,
  );

const names = () =>
  within(screen.getByRole("table", { name: "Skills by priority" }))
    .getAllByRole("row")
    .slice(1)
    .map((r) => within(r).getAllByRole("cell")[1].textContent);

describe("SkillsPage management", () => {
  test("filters by status", async () => {
    stubApi(base());
    renderPage();
    await screen.findByRole("link", { name: "PyTorch" });
    const status = screen.getByLabelText("Status") as HTMLSelectElement;
    expect(within(status).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "All",
      "candidate",
      "active",
      "watch",
      "retired",
    ]);
    await userEvent.setup().selectOptions(status, "watch");
    expect(names()).toEqual(["CAD"]);
  });

  test("filters by text over name, key and aliases, ignoring case", async () => {
    stubApi(base());
    renderPage();
    await screen.findByRole("link", { name: "PyTorch" });
    const search = screen.getByLabelText("Search skills");
    const user = userEvent.setup();
    await user.type(search, "K8S");
    expect(names()).toEqual(["Kubernetes"]);
    await user.clear(search);
    await user.type(search, "pytor");
    expect(names()).toEqual(["PyTorch"]);
    await user.clear(search);
    await user.type(search, "zzz");
    expect(screen.getByText("No skills match.")).toBeTruthy();
  });

  test("keeps the server order and shows both the override and the computed total", async () => {
    stubApi(base());
    renderPage();
    await screen.findByRole("link", { name: "PyTorch" });
    expect(names()).toEqual(["PyTorch", "Kubernetes", "CAD"]);
    const row = screen.getByRole("link", { name: "PyTorch" }).closest("tr") as HTMLElement;
    const total = within(row).getAllByRole("cell")[2].textContent;
    expect(total).toContain("0.80");
    expect(total).toContain("0.26");
  });

  test("ranks follow the order of the whole list, also after an override and under a filter", async () => {
    // The second skill was overridden above the first: the server lists it first, its stored rank is 2.
    const first = { ...KUBERNETES, score: score({ rank: 2, override_total: 0.9, override_reason: "Priority", version: 2 }) };
    const second = { ...PYTORCH, score: score({ rank: 1 }) };
    stubApi(base({ [`GET ${SKILLS}`]: () => json(page([first, second, CAD])) }));
    renderPage();
    await screen.findByRole("link", { name: "PyTorch" });
    const ranks = () =>
      within(screen.getByRole("table", { name: "Skills by priority" }))
        .getAllByRole("row")
        .slice(1)
        .map((r) => within(r).getAllByRole("cell")[0].textContent);
    expect(names()).toEqual(["Kubernetes", "PyTorch", "CAD"]);
    expect(ranks()).toEqual(["1", "2", "—"]);
    await userEvent.setup().selectOptions(screen.getByLabelText("Status"), "active");
    expect(names()).toEqual(["PyTorch"]);
    expect(ranks()).toEqual(["2"]);
  });

  test("a skill name opens its detail and the URL keeps the department", async () => {
    stubApi(
      base({
        "GET /api/v2/skills/88": () => json(PYTORCH),
        "GET /api/v2/skills/88/scores": () => json(page([PYTORCH.score])),
        "GET /api/v2/skills/88/evidence": () => json({ run: 12, count: 0, next: null, previous: null, results: [], courses: [] }),
        "GET /api/v2/suggestions?item_type=skill&item_id=88&status=pending": () => json(page([])),
      }),
    );
    renderPage();
    const link = await screen.findByRole("link", { name: "PyTorch" });
    expect(link.getAttribute("href")).toBe("/skills?department=3&skill=88");
    await userEvent.setup().click(link);
    expect(await screen.findByRole("heading", { name: "PyTorch", level: 2 })).toBeTruthy();
    expect(screen.queryByRole("table", { name: "Skills by priority" })).toBeNull();
    const back = screen.getByRole("link", { name: "Back to skills" });
    expect(back.getAttribute("href")).toBe("/skills?department=3");
    await userEvent.setup().click(back);
    expect(await screen.findByRole("table", { name: "Skills by priority" })).toBeTruthy();
  });

  test("switching department closes an open skill", async () => {
    const MECH = { id: 4, code: "ME", name: "Mechanical" };
    stubApi(
      base({
        "GET /api/v2/auth/me": () => json({ ...ME, departments: [CS, MECH] }),
        "GET /api/v2/skills/88": () => json(PYTORCH),
        "GET /api/v2/skills/88/scores": () => json(page([PYTORCH.score])),
        "GET /api/v2/skills/88/evidence": () => json({ run: 12, count: 0, next: null, previous: null, results: [], courses: [] }),
        "GET /api/v2/suggestions?item_type=skill&item_id=88&status=pending": () => json(page([])),
        "GET /api/v2/skills?department=4": () => json(page([CAD])),
        "GET /api/v2/runs?department=4": () => json(page([])),
      }),
    );
    renderPage("/skills?department=3&skill=88");
    expect(await screen.findByRole("heading", { name: "PyTorch", level: 2 })).toBeTruthy();
    await userEvent.setup().selectOptions(screen.getByLabelText("Department"), "4");
    expect(await screen.findByRole("link", { name: "CAD" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "PyTorch", level: 2 })).toBeNull();
  });

  test("new skill posts the department and opens the created skill", async () => {
    const created = skill({ id: 91, key: "docker", name: "Docker", status: "candidate", aliases: ["containers"], score: null, edited: true });
    const mock = stubApi(
      base({
        "POST /api/v2/skills": () => json(created, 201),
        "GET /api/v2/skills/91": () => json(created),
        "GET /api/v2/skills/91/scores": () => json(page([])),
        "GET /api/v2/skills/91/evidence": () => json({ run: null, count: 0, next: null, previous: null, results: [], courses: [] }),
        "GET /api/v2/suggestions?item_type=skill&item_id=91&status=pending": () => json(page([])),
      }),
    );
    renderPage();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "New skill" }));
    const dialog = screen.getByRole("dialog");
    await user.type(within(dialog).getByLabelText("Name"), "Docker");
    await user.type(within(dialog).getByLabelText("Aliases"), "containers");
    await user.click(within(dialog).getByRole("button", { name: "Create skill" }));
    expect(await screen.findByRole("heading", { name: "Docker", level: 2 })).toBeTruthy();
    const post = mock.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      department: 3,
      name: "Docker",
      description: "",
      aliases: ["containers"],
      status: "candidate",
    });
  });

  test("new skill shows the server's message for a duplicate key", async () => {
    stubApi(
      base({
        "POST /api/v2/skills": () =>
          json({ error: { code: "validation_error", message: "A skill with this key already exists." } }, 400),
      }),
    );
    renderPage();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "New skill" }));
    const dialog = screen.getByRole("dialog");
    await user.type(within(dialog).getByLabelText("Name"), "PyTorch");
    await user.type(within(dialog).getByLabelText("Key"), "pytorch");
    await user.click(within(dialog).getByRole("button", { name: "Create skill" }));
    await waitFor(() =>
      expect(within(dialog).getByRole("alert").textContent).toContain("already exists"),
    );
  });
});
