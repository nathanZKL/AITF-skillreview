import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, test, vi } from "vitest";
import { SkillDetail } from "./SkillDetail";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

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

afterEach(() => vi.unstubAllGlobals());

const SKILL = "/api/v2/skills/88";
const SCORES = `${SKILL}/scores`;
const EVIDENCE = `${SKILL}/evidence`;
const SUGGESTIONS = "/api/v2/suggestions?item_type=skill&item_id=88&status=pending";

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });
const score = (overrides: Record<string, unknown> = {}) => ({
  id: 700,
  run: 12,
  scored_at: "2026-12-16T18:06:00Z",
  demand: 0.03125,
  growth: 0.5,
  gap: 0.5,
  expert: 0,
  total: 0.2625,
  rank: 4,
  growth_label: "not enough data",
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
  description: "Deep learning framework.",
  core: true,
  status: "active",
  version: 2,
  expert: null,
  edited: false,
  dimension: null,
  target_level: null,
  target_depth: null,
  actions: [],
  score: score(),
  ...overrides,
});
const POSTING = {
  id: 5,
  title: "ML Engineer",
  company: "Acme",
  url: "https://example.com/jobs/5",
  source: "greenhouse:acme",
  posted_at: "2026-12-01T00:00:00Z",
};

const base = (overrides: Record<string, Handler> = {}): Record<string, Handler> => ({
  [`GET ${SKILL}`]: () => json(skill()),
  [`GET ${SCORES}`]: () => json(page([score()])),
  [`GET ${EVIDENCE}`]: () => json({ run: 12, count: 1, next: null, previous: null, results: [POSTING], courses: [] }),
  [`GET ${SUGGESTIONS}`]: () => json(page([])),
  ...overrides,
});

const renderDetail = () => {
  const onChanged = vi.fn();
  const view = render(
    <MemoryRouter>
      <SkillDetail skillId={88} backTo="/skills" onChanged={onChanged} />
    </MemoryRouter>,
  );
  const rescored = (rescoreKey: number) =>
    view.rerender(
      <MemoryRouter>
        <SkillDetail skillId={88} backTo="/skills" onChanged={onChanged} rescoreKey={rescoreKey} />
      </MemoryRouter>,
    );
  return { onChanged, rescored };
};

const bodyOf = (call: [RequestInfo | URL, RequestInit?]) => JSON.parse(String(call[1]?.body)) as Record<string, unknown>;
const callsTo = (mock: ReturnType<typeof stubApi>, method: string, url: string) =>
  mock.mock.calls.filter(([u, init]) => String(u) === url && (init?.method ?? "GET") === method);

const dd = (term: string) => {
  const dt = screen.getByText(term, { selector: "dt" });
  return dt.nextElementSibling?.textContent;
};

describe("SkillDetail", () => {
  test("shows not set for empty dimension, levels, depth, actions and expert", async () => {
    stubApi(base());
    renderDetail();
    await screen.findByRole("heading", { name: "PyTorch", level: 2 });
    expect(dd("Dimension")).toBe("not set");
    expect(dd("Target level")).toBe("not set");
    expect(dd("Target depth")).toBe("not set");
    expect(dd("Actions")).toBe("not set");
    expect(dd("Expert")).toBe("not set");
    expect(dd("Aliases")).toBe("torch");
  });

  test("shows display labels instead of codes", async () => {
    stubApi(
      base({
        [`GET ${SKILL}`]: () =>
          json(
            skill({
              expert: 0.75,
              dimension: "judgment_validation",
              target_level: "integrated",
              target_depth: "compose",
              actions: ["validate", "recognize_failure_modes"],
            }),
          ),
      }),
    );
    renderDetail();
    await screen.findByRole("heading", { name: "PyTorch", level: 2 });
    expect(dd("Dimension")).toBe("Judgment and validation");
    expect(dd("Target level")).toBe("Integrated");
    expect(dd("Target depth")).toBe("Compose");
    expect(dd("Actions")).toBe("Validate, Recognize failure modes");
    expect(dd("Expert")).toBe("0.75");
  });

  test("edit sends the version and only the changed fields", async () => {
    let current = skill();
    const mock = stubApi(
      base({
        [`GET ${SKILL}`]: () => json(current),
        [`PATCH ${SKILL}`]: (init) => {
          current = skill({ ...JSON.parse(String(init?.body)), version: 3, edited: true });
          return json(current);
        },
      }),
    );
    const { onChanged } = renderDetail();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    await user.clear(screen.getByLabelText("Name"));
    await user.type(screen.getByLabelText("Name"), "PyTorch core");
    await user.clear(screen.getByLabelText("Aliases"));
    await user.type(screen.getByLabelText("Aliases"), "torch{Enter}pytorch{Enter}lightning");
    await user.type(screen.getByLabelText("Expert"), "0.5");
    await user.selectOptions(screen.getByLabelText("Dimension"), "Technical depth");
    await user.selectOptions(screen.getByLabelText("Target level"), "Applied");
    await user.selectOptions(screen.getByLabelText("Target depth"), "Replicate");
    await user.click(screen.getByLabelText("Formulate"));
    await user.click(screen.getByLabelText("Recognize failure modes"));
    await user.click(screen.getByRole("button", { name: "Save skill" }));
    await waitFor(() => expect(callsTo(mock, "PATCH", SKILL)).toHaveLength(1));
    expect(bodyOf(callsTo(mock, "PATCH", SKILL)[0] as [string, RequestInit])).toEqual({
      version: 2,
      name: "PyTorch core",
      aliases: ["torch", "pytorch", "lightning"],
      expert: 0.5,
      dimension: "technical_depth",
      target_level: "applied",
      target_depth: "replicate",
      actions: ["formulate", "recognize_failure_modes"],
    });
    expect(await screen.findByRole("heading", { name: "PyTorch core", level: 2 })).toBeTruthy();
    expect(onChanged).toHaveBeenCalled();
  });

  test("a blank expert is sent as null to clear it", async () => {
    const mock = stubApi(
      base({
        [`GET ${SKILL}`]: () => json(skill({ expert: 0.4 })),
        [`PATCH ${SKILL}`]: () => json(skill({ version: 3 })),
      }),
    );
    renderDetail();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    await user.clear(screen.getByLabelText("Expert"));
    await user.click(screen.getByRole("button", { name: "Save skill" }));
    await waitFor(() => expect(callsTo(mock, "PATCH", SKILL)).toHaveLength(1));
    expect(bodyOf(callsTo(mock, "PATCH", SKILL)[0] as [string, RequestInit])).toEqual({ version: 2, expert: null });
  });

  test("an expert outside 0 to 1 is refused before sending", async () => {
    const mock = stubApi(base());
    renderDetail();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    await user.type(screen.getByLabelText("Expert"), "2");
    await user.click(screen.getByRole("button", { name: "Save skill" }));
    expect((await screen.findByRole("alert")).textContent).toContain("between 0 and 1");
    expect(callsTo(mock, "PATCH", SKILL)).toHaveLength(0);
  });

  test("a version conflict shows the notice and reload brings the current skill", async () => {
    let current = skill();
    const mock = stubApi(
      base({
        [`GET ${SKILL}`]: () => json(current),
        [`PATCH ${SKILL}`]: () => {
          current = skill({ name: "PyTorch (changed)", version: 5 });
          return json({ error: { code: "version_conflict", message: "Skill changed." }, current }, 409);
        },
      }),
    );
    renderDetail();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    await user.type(screen.getByLabelText("Description"), " More.");
    await user.click(screen.getByRole("button", { name: "Save skill" }));
    const notice = await screen.findByRole("alert");
    expect(notice.textContent).toContain("Skill changed.");
    await user.click(within(notice).getByRole("button", { name: "Reload" }));
    // The 409 carried the current skill: the screen and the form's baseline take it, no read needed.
    expect(await screen.findByRole("heading", { name: "PyTorch (changed)", level: 2 })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("PyTorch (changed)");
    await user.type(screen.getByLabelText("Description"), " Again.");
    await user.click(screen.getByRole("button", { name: "Save skill" }));
    await waitFor(() => expect(callsTo(mock, "PATCH", SKILL)).toHaveLength(2));
    expect(bodyOf(callsTo(mock, "PATCH", SKILL)[1] as [string, RequestInit])).toMatchObject({ version: 5 });
  });

  test("score history lists the computed and the overridden totals with the reason", async () => {
    stubApi(
      base({
        [`GET ${SKILL}`]: () =>
          json(skill({ score: score({ override_total: 0.8, override_reason: "Faculty priority", version: 2 }) })),
        [`GET ${SCORES}`]: () =>
          json(
            page([
              score({ override_total: 0.8, override_reason: "Faculty priority", version: 2 }),
              score({ id: 699, run: 11, total: 0.1, rank: 9 }),
            ]),
          ),
      }),
    );
    renderDetail();
    const table = await screen.findByRole("table", { name: "Score history" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Run",
      "Date",
      "Total",
      "Override",
      "Reason",
      "Demand",
      "Growth",
      "Gap",
      "Expert",
      "Rank",
    ]);
    const rows = within(table).getAllByRole("row").slice(1);
    const first = within(rows[0]).getAllByRole("cell").map((c) => c.textContent);
    expect(first).toContain("0.26");
    expect(first).toContain("0.80");
    expect(first).toContain("Faculty priority");
    const second = within(rows[1]).getAllByRole("cell").map((c) => c.textContent);
    expect(second).toContain("0.10");
    expect(second).not.toContain("0.80");
  });

  test("override requires a reason and sends run, total, reason and score version", async () => {
    let latest = score();
    const mock = stubApi(
      base({
        [`GET ${SKILL}`]: () => json(skill({ score: latest })),
        [`POST ${SKILL}/override`]: (init) => {
          const body = JSON.parse(String(init?.body));
          latest = score({ override_total: body.total, override_reason: body.reason, version: 2 });
          return json(latest);
        },
      }),
    );
    renderDetail();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Override total"), "0.9");
    await user.click(screen.getByRole("button", { name: "Save override" }));
    expect((await screen.findByRole("alert")).textContent).toContain("reason");
    expect(callsTo(mock, "POST", `${SKILL}/override`)).toHaveLength(0);

    await user.type(screen.getByLabelText("Override reason"), "Board asked");
    await user.click(screen.getByRole("button", { name: "Save override" }));
    await waitFor(() => expect(callsTo(mock, "POST", `${SKILL}/override`)).toHaveLength(1));
    expect(bodyOf(callsTo(mock, "POST", `${SKILL}/override`)[0] as [string, RequestInit])).toEqual({
      run: 12,
      total: 0.9,
      reason: "Board asked",
      version: 1,
    });
    // Both numbers stay visible next to each other after the reload.
    const summary = await screen.findByText(/Computed total 0\.26/);
    expect(summary.textContent).toContain("override 0.90");
  });

  test("clear override sends a null total with the score version", async () => {
    const overridden = score({ override_total: 0.8, override_reason: "Faculty priority", version: 4 });
    const mock = stubApi(
      base({
        [`GET ${SKILL}`]: () => json(skill({ score: overridden })),
        [`POST ${SKILL}/override`]: () => json(score({ version: 5 })),
      }),
    );
    renderDetail();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Clear override" }));
    await waitFor(() => expect(callsTo(mock, "POST", `${SKILL}/override`)).toHaveLength(1));
    expect(bodyOf(callsTo(mock, "POST", `${SKILL}/override`)[0] as [string, RequestInit])).toEqual({
      run: 12,
      total: null,
      reason: "",
      version: 4,
    });
  });

  test("an override conflict shows the notice", async () => {
    stubApi(
      base({
        [`POST ${SKILL}/override`]: () =>
          json({ error: { code: "version_conflict", message: "Score changed." }, current: score({ version: 9 }) }, 409),
      }),
    );
    renderDetail();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Override total"), "0.9");
    await user.type(screen.getByLabelText("Override reason"), "Why");
    await user.click(screen.getByRole("button", { name: "Save override" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Score changed.");
  });

  test("evidence postings link to the posting in a new tab", async () => {
    stubApi(base());
    renderDetail();
    const link = (await screen.findByRole("link", { name: "ML Engineer" })) as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe("https://example.com/jobs/5");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(screen.getByText("Acme")).toBeTruthy();
  });

  test("evidence follows next so postings past the first page can be read", async () => {
    const second = { ...POSTING, id: 6, title: "Data Engineer" };
    const mock = stubApi(
      base({
        [`GET ${EVIDENCE}`]: () =>
          json({ run: 12, count: 2, next: `http://localhost${EVIDENCE}?run=12&page=2`, previous: null, results: [POSTING], courses: [] }),
        [`GET ${EVIDENCE}?run=12&page=2`]: () =>
          json({ run: 12, count: 2, next: null, previous: null, results: [second], courses: [] }),
      }),
    );
    renderDetail();
    expect(await screen.findByRole("link", { name: "ML Engineer" })).toBeTruthy();
    expect(await screen.findByRole("link", { name: "Data Engineer" })).toBeTruthy();
    expect(callsTo(mock, "GET", `${EVIDENCE}?run=12&page=2`)).toHaveLength(1);
  });

  test("a failed later evidence page shows an error and never the empty text", async () => {
    stubApi(
      base({
        [`GET ${EVIDENCE}`]: () =>
          json({ run: 12, count: 2, next: `http://localhost${EVIDENCE}?run=12&page=2`, previous: null, results: [POSTING], courses: [] }),
        [`GET ${EVIDENCE}?run=12&page=2`]: () => json({ error: { code: "unavailable", message: "Page two is down." } }, 503),
      }),
    );
    renderDetail();
    expect((await screen.findByRole("alert")).textContent).toContain("Page two is down.");
    expect(screen.queryByText("No postings for this skill yet.")).toBeNull();
  });

  test("says so when no posting backs the skill", async () => {
    stubApi(base({ [`GET ${EVIDENCE}`]: () => json({ run: null, count: 0, next: null, previous: null, results: [], courses: [] }) }));
    renderDetail();
    expect(await screen.findByText("No postings for this skill yet.")).toBeTruthy();
  });

  test("improve with AI starts a job, follows it and reloads the suggestions", async () => {
    let listed = 0;
    const mock = stubApi(
      base({
        [`POST ${SKILL}/improve`]: () => json({ id: 61, kind: "skills.improve", status: "queued", progress: 0, message: "", department: 3, created_at: "2026-12-16T18:06:00Z", finished_at: null }, 202),
        "GET /api/v2/jobs/61": () =>
          json({ id: 61, kind: "skills.improve", status: "succeeded", progress: 100, message: "Done", department: 3, created_at: "2026-12-16T18:06:00Z", finished_at: "2026-12-16T18:07:00Z" }),
        [`GET ${SUGGESTIONS}`]: () =>
          json(
            page(
              listed++ === 0
                ? []
                : [
                    {
                      id: 9,
                      item_version: 2,
                      instruction: "Shorter",
                      proposed: { name: "PyTorch", aliases: ["torch"], description: "Short." },
                      status: "pending",
                      created_by: "ada",
                      created_at: "2026-12-16T18:07:00Z",
                    },
                  ],
            ),
          ),
      }),
    );
    renderDetail();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Instruction"), "Shorter");
    await user.click(screen.getByRole("button", { name: "Improve with AI" }));
    await waitFor(() => expect(callsTo(mock, "POST", `${SKILL}/improve`)).toHaveLength(1));
    expect(bodyOf(callsTo(mock, "POST", `${SKILL}/improve`)[0] as [string, RequestInit])).toEqual({
      instruction: "Shorter",
      version: 2,
    });
    expect(await screen.findByText(/Job: succeeded/)).toBeTruthy();
    expect(await screen.findByText(/Request: Shorter/)).toBeTruthy();
    const table = screen.getByRole("table", { name: "Suggestion 1" });
    expect(within(table).getByText("Short.")).toBeTruthy();
  });

  test("improve asks for an instruction first", async () => {
    const mock = stubApi(base());
    renderDetail();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Improve with AI" }));
    expect((await screen.findByRole("alert")).textContent).toContain("instruction");
    expect(callsTo(mock, "POST", `${SKILL}/improve`)).toHaveLength(0);
  });

  test("accepting a suggestion applies it through the skill and reloads the detail", async () => {
    let current = skill();
    stubApi(
      base({
        [`GET ${SKILL}`]: () => json(current),
        [`GET ${SUGGESTIONS}`]: () =>
          json(
            page([
              {
                id: 9,
                item_version: 2,
                instruction: "Rename",
                proposed: { name: "PyTorch 2", aliases: ["torch"], description: "Deep learning framework." },
                status: "pending",
                created_by: "ada",
                created_at: "2026-12-16T18:07:00Z",
              },
            ]),
          ),
        [`POST ${SKILL}/suggestions/9/accept`]: () => {
          current = skill({ name: "PyTorch 2", version: 3 });
          return json(current);
        },
      }),
    );
    const { onChanged } = renderDetail();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Accept" }));
    expect(await screen.findByRole("heading", { name: "PyTorch 2", level: 2 })).toBeTruthy();
    expect(onChanged).toHaveBeenCalled();
  });

  test("shows the error when the skill cannot load", async () => {
    stubApi(
      base({
        [`GET ${SKILL}`]: () => json({ error: { code: "not_found", message: "Skill not found." } }, 404),
      }),
    );
    renderDetail();
    expect((await screen.findByRole("alert")).textContent).toContain("Skill not found.");
    expect(screen.getByRole("link", { name: "Back to skills" })).toBeTruthy();
  });

  test("after a conflict, reload resets the edit form to the reloaded values and version", async () => {
    let current = skill({ version: 1 });
    const mock = stubApi(
      base({
        [`GET ${SKILL}`]: () => json(current),
        [`PATCH ${SKILL}`]: (init) => {
          const body = JSON.parse(String(init?.body));
          if (body.version === 1) {
            current = skill({ name: "New", version: 2 });
            return json({ error: { code: "version_conflict", message: "Skill changed." }, current }, 409);
          }
          return json(skill({ name: "New", version: 3, description: body.description }));
        },
      }),
    );
    renderDetail();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    await user.type(screen.getByLabelText("Description"), " First try.");
    await user.click(screen.getByRole("button", { name: "Save skill" }));
    const notice = await screen.findByRole("alert");
    await user.click(within(notice).getByRole("button", { name: "Reload" }));
    await waitFor(() => expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("New"));
    expect((screen.getByLabelText("Description") as HTMLTextAreaElement).value).toBe("Deep learning framework.");
    await user.type(screen.getByLabelText("Description"), " Again.");
    await user.click(screen.getByRole("button", { name: "Save skill" }));
    await waitFor(() => expect(callsTo(mock, "PATCH", SKILL)).toHaveLength(2));
    expect(bodyOf(callsTo(mock, "PATCH", SKILL)[1] as [string, RequestInit])).toEqual({
      version: 2,
      description: "Deep learning framework. Again.",
    });
  });

  test("saving only a description keeps an alias that contains a comma", async () => {
    const mock = stubApi(
      base({
        [`GET ${SKILL}`]: () => json(skill({ aliases: ["one, two"] })),
        [`PATCH ${SKILL}`]: () => json(skill({ version: 3 })),
      }),
    );
    renderDetail();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    expect((screen.getByLabelText("Aliases") as HTMLTextAreaElement).value).toBe("one, two");
    await user.type(screen.getByLabelText("Description"), " More.");
    await user.click(screen.getByRole("button", { name: "Save skill" }));
    await waitFor(() => expect(callsTo(mock, "PATCH", SKILL)).toHaveLength(1));
    expect(bodyOf(callsTo(mock, "PATCH", SKILL)[0] as [string, RequestInit])).toEqual({
      version: 2,
      description: "Deep learning framework. More.",
    });
  });

  test("aliases are edited one per line and a comma stays inside its alias", async () => {
    const mock = stubApi(
      base({
        [`GET ${SKILL}`]: () => json(skill({ aliases: ["one, two"] })),
        [`PATCH ${SKILL}`]: () => json(skill({ version: 3 })),
      }),
    );
    renderDetail();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    await user.type(screen.getByLabelText("Aliases"), "{Enter}three, four");
    await user.click(screen.getByRole("button", { name: "Save skill" }));
    await waitFor(() => expect(callsTo(mock, "PATCH", SKILL)).toHaveLength(1));
    expect(bodyOf(callsTo(mock, "PATCH", SKILL)[0] as [string, RequestInit])).toEqual({
      version: 2,
      aliases: ["one, two", "three, four"],
    });
  });

  test("score history follows next so later scores can be read", async () => {
    stubApi(
      base({
        [`GET ${SCORES}`]: () =>
          json({ count: 2, next: `http://localhost${SCORES}?page=2`, previous: null, results: [score()] }),
        [`GET ${SCORES}?page=2`]: () =>
          json({ count: 2, next: null, previous: null, results: [score({ id: 699, run: 3, rank: 8 })] }),
      }),
    );
    renderDetail();
    const table = await screen.findByRole("table", { name: "Score history" });
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(3));
    const runs = within(table).getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell")[0].textContent);
    expect(runs).toEqual(["12", "3"]);
  });

  test("a failed evidence request shows an error and not the empty text", async () => {
    stubApi(base({ [`GET ${EVIDENCE}`]: () => json({ error: { code: "unavailable", message: "Evidence is down." } }, 503) }));
    renderDetail();
    expect((await screen.findByRole("alert")).textContent).toContain("Evidence is down.");
    expect(screen.queryByText("No postings for this skill yet.")).toBeNull();
  });

  test("a failed score history request shows an error and not the empty state", async () => {
    stubApi(base({ [`GET ${SCORES}`]: () => json({ error: { code: "unavailable", message: "Scores are down." } }, 503) }));
    renderDetail();
    expect((await screen.findByRole("alert")).textContent).toContain("Scores are down.");
    expect(screen.queryByText("No scores yet")).toBeNull();
  });

  test("a failed reload of the skill shows an error next to the old values", async () => {
    let fail = false;
    stubApi(
      base({
        [`GET ${SKILL}`]: () => (fail ? json({ error: { code: "unavailable", message: "Skill is down." } }, 503) : json(skill())),
        [`PATCH ${SKILL}`]: () => {
          fail = true;
          return json(skill({ version: 3 }));
        },
      }),
    );
    renderDetail();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    await user.type(screen.getByLabelText("Description"), " More.");
    await user.click(screen.getByRole("button", { name: "Save skill" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Skill is down.");
  });

  test("a finished run reloads the skill, history and evidence and the override uses the new run and version", async () => {
    let latest = score();
    let history = [score()];
    const mock = stubApi(
      base({
        [`GET ${SKILL}`]: () => json(skill({ score: latest })),
        [`GET ${SCORES}`]: () => json(page(history)),
        [`POST ${SKILL}/override`]: () => json(latest),
      }),
    );
    const { rescored } = renderDetail();
    await screen.findByLabelText("Override total");
    latest = score({ id: 701, run: 13, total: 0.5, version: 1 });
    history = [latest, ...history];
    rescored(1);
    await waitFor(() => expect(within(screen.getByRole("table", { name: "Score history" })).getAllByRole("row")).toHaveLength(3));
    expect(callsTo(mock, "GET", EVIDENCE).length).toBeGreaterThanOrEqual(2);
    expect((await screen.findByText(/Computed total 0\.50/)).textContent).toBeTruthy();
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Override total"), "0.9");
    await user.type(screen.getByLabelText("Override reason"), "Why");
    await user.click(screen.getByRole("button", { name: "Save override" }));
    await waitFor(() => expect(callsTo(mock, "POST", `${SKILL}/override`)).toHaveLength(1));
    expect(bodyOf(callsTo(mock, "POST", `${SKILL}/override`)[0] as [string, RequestInit])).toMatchObject({ run: 13, version: 1 });
  });

  test("aliases are listed one item each, so a comma stays inside its alias", async () => {
    stubApi(base({ [`GET ${SKILL}`]: () => json(skill({ aliases: ["one, two", "three"] })) }));
    renderDetail();
    await screen.findByRole("heading", { name: "PyTorch", level: 2 });
    const items = within(screen.getByText("Aliases", { selector: "dt" }).nextElementSibling as HTMLElement).getAllByRole("listitem");
    expect(items.map((i) => i.textContent)).toEqual(["one, two", "three"]);
  });

  test("a second click on Save override while the first is in flight sends one request", async () => {
    let finish: (r: Response) => void = () => {};
    const mock = stubApi(
      base({
        [`POST ${SKILL}/override`]: () => new Promise<Response>((r) => (finish = r)) as unknown as Response,
      }),
    );
    renderDetail();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Override total"), "0.9");
    await user.type(screen.getByLabelText("Override reason"), "Why");
    await user.click(screen.getByRole("button", { name: "Save override" }));
    await waitFor(() => expect(callsTo(mock, "POST", `${SKILL}/override`)).toHaveLength(1));
    expect((screen.getByRole("button", { name: "Save override" }) as HTMLButtonElement).matches(":disabled")).toBe(true);
    expect((screen.getByRole("button", { name: "Clear override" }) as HTMLButtonElement).matches(":disabled")).toBe(true);
    await user.click(screen.getByRole("button", { name: "Save override" }));
    expect(callsTo(mock, "POST", `${SKILL}/override`)).toHaveLength(1);
    finish(json(score({ version: 2 })));
  });

  test("Clear override is disabled while its request is in flight", async () => {
    let finish: (r: Response) => void = () => {};
    const mock = stubApi(
      base({
        [`GET ${SKILL}`]: () => json(skill({ score: score({ override_total: 0.8, override_reason: "x", version: 4 }) })),
        [`POST ${SKILL}/override`]: () => new Promise<Response>((r) => (finish = r)) as unknown as Response,
      }),
    );
    renderDetail();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Clear override" }));
    await waitFor(() => expect(callsTo(mock, "POST", `${SKILL}/override`)).toHaveLength(1));
    expect((screen.getByRole("button", { name: "Clear override" }) as HTMLButtonElement).matches(":disabled")).toBe(true);
    finish(json(score({ version: 5 })));
  });

  test("Improve with AI is disabled while the start request is in flight", async () => {
    let finish: (r: Response) => void = () => {};
    const mock = stubApi(
      base({
        [`POST ${SKILL}/improve`]: () => new Promise<Response>((r) => (finish = r)) as unknown as Response,
      }),
    );
    renderDetail();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Instruction"), "Shorter");
    await user.click(screen.getByRole("button", { name: "Improve with AI" }));
    await waitFor(() => expect(callsTo(mock, "POST", `${SKILL}/improve`)).toHaveLength(1));
    expect((screen.getByRole("button", { name: "Improve with AI" }) as HTMLButtonElement).matches(":disabled")).toBe(true);
    finish(json({ error: { code: "x", message: "stop" } }, 400));
  });

  test("Save skill is disabled while the save is in flight", async () => {
    let finish: (r: Response) => void = () => {};
    const mock = stubApi(
      base({ [`PATCH ${SKILL}`]: () => new Promise<Response>((r) => (finish = r)) as unknown as Response }),
    );
    renderDetail();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    await user.type(screen.getByLabelText("Description"), " More.");
    await user.click(screen.getByRole("button", { name: "Save skill" }));
    await waitFor(() => expect(callsTo(mock, "PATCH", SKILL)).toHaveLength(1));
    expect((screen.getByRole("button", { name: "Save skill" }) as HTMLButtonElement).matches(":disabled")).toBe(true);
    finish(json(skill({ version: 3 })));
  });
});

describe("SkillDetail interactions: drafts and automatic refreshes", () => {
  const conflict = (current: unknown) =>
    json({ error: { code: "version_conflict", message: "Skill changed." }, current }, 409);

  test("an automatic refresh with a new version keeps the unsaved edit, locks it and sends nothing", async () => {
    let current = skill();
    const mock = stubApi(
      base({ [`GET ${SKILL}`]: () => json(current), [`PATCH ${SKILL}`]: () => conflict(skill({ version: 3 })) }),
    );
    const { rescored } = renderDetail();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    await user.type(screen.getByLabelText("Description"), " Mine.");
    // Another reviewer changed the skill while a run was going.
    current = skill({ name: "PyTorch 2", version: 3 });
    rescored(1);
    expect(await screen.findByRole("heading", { name: "PyTorch 2", level: 2 })).toBeTruthy();
    expect((screen.getByLabelText("Description") as HTMLTextAreaElement).value).toBe("Deep learning framework. Mine.");
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("PyTorch");
    // The base is known stale: the notice shows at once and the draft cannot be sent.
    expect((await screen.findByRole("alert")).textContent).toMatch(/changed after you started editing/);
    expect(screen.getByLabelText("Description").matches(":disabled")).toBe(true);
    expect(screen.getByRole("button", { name: "Save skill" }).matches(":disabled")).toBe(true);
    await user.click(screen.getByRole("button", { name: "Save skill" }));
    expect(callsTo(mock, "PATCH", SKILL)).toHaveLength(0);
  });

  test("Cancel drops the draft and the next edit starts from the current values", async () => {
    let current = skill();
    stubApi(base({ [`GET ${SKILL}`]: () => json(current) }));
    const { rescored } = renderDetail();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    await user.type(screen.getByLabelText("Description"), " Mine.");
    current = skill({ description: "Changed elsewhere.", version: 3 });
    rescored(1);
    await waitFor(() => expect(dd("Description")).toBe("Changed elsewhere."));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Edit" }));
    expect((screen.getByLabelText("Description") as HTMLTextAreaElement).value).toBe("Changed elsewhere.");
  });

  test("an automatic refresh with a new score version keeps the override draft, locks it and sends nothing", async () => {
    let current = skill();
    const mock = stubApi(
      base({
        [`GET ${SKILL}`]: () => json(current),
        [`POST ${SKILL}/override`]: () =>
          json({ error: { code: "version_conflict", message: "Score changed." }, current: score({ version: 2 }) }, 409),
      }),
    );
    const { rescored } = renderDetail();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Override total"), "0.9");
    await user.type(screen.getByLabelText("Override reason"), "Board asked");
    current = skill({ score: score({ override_total: 0.7, override_reason: "Other", version: 2 }) });
    rescored(1);
    await screen.findByText(/override 0\.70/);
    expect((screen.getByLabelText("Override total") as HTMLInputElement).value).toBe("0.9");
    expect((screen.getByLabelText("Override reason") as HTMLInputElement).value).toBe("Board asked");
    expect((await screen.findByRole("alert")).textContent).toMatch(/score changed after you started this draft/);
    expect(screen.getByRole("button", { name: "Save override" }).matches(":disabled")).toBe(true);
    await user.click(screen.getByRole("button", { name: "Save override" }));
    expect(callsTo(mock, "POST", `${SKILL}/override`)).toHaveLength(0);
  });

  test("the override cannot be saved until the finished run's score has loaded", async () => {
    let release: (r: Response) => void = () => {};
    let reads = 0;
    const mock = stubApi(
      base({
        [`GET ${SKILL}`]: () =>
          reads++ === 0 ? json(skill()) : (new Promise<Response>((r) => (release = r)) as unknown as Response),
        [`POST ${SKILL}/override`]: () => json(score()),
      }),
    );
    const { rescored } = renderDetail();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Override total"), "0.9");
    await user.type(screen.getByLabelText("Override reason"), "Why");
    rescored(1);
    await waitFor(() => expect(reads).toBe(2));
    expect((screen.getByRole("button", { name: "Save override" }) as HTMLButtonElement).matches(":disabled")).toBe(true);
    expect((screen.getByRole("button", { name: "Clear override" }) as HTMLButtonElement).matches(":disabled")).toBe(true);
    release(json(skill({ score: score({ id: 701, run: 13, total: 0.5 }) })));
    await screen.findByText(/Computed total 0\.50/);
    // The draft was started on run 12; it waits for the reviewer to move it to run 13.
    expect((screen.getByRole("button", { name: "Save override" }) as HTMLButtonElement).matches(":disabled")).toBe(true);
    await user.click(screen.getByRole("button", { name: "Use this draft for run 13" }));
    expect((screen.getByRole("button", { name: "Save override" }) as HTMLButtonElement).matches(":disabled")).toBe(false);
    await user.click(screen.getByRole("button", { name: "Save override" }));
    await waitFor(() => expect(callsTo(mock, "POST", `${SKILL}/override`)).toHaveLength(1));
    expect(bodyOf(callsTo(mock, "POST", `${SKILL}/override`)[0] as [string, RequestInit])).toMatchObject({ run: 13 });
  });

  test("the improve instruction survives an automatic refresh", async () => {
    stubApi(base());
    const { rescored } = renderDetail();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Instruction"), "Shorter");
    rescored(1);
    await waitFor(() => expect(screen.getByLabelText("Instruction")).toBeTruthy());
    expect((screen.getByLabelText("Instruction") as HTMLTextAreaElement).value).toBe("Shorter");
  });

  test("a successful save closes the form and the override form starts clean after an override", async () => {
    let current = skill();
    stubApi(
      base({
        [`GET ${SKILL}`]: () => json(current),
        [`POST ${SKILL}/override`]: () => {
          current = skill({ score: score({ override_total: 0.9, override_reason: "Board asked", version: 2 }) });
          return json(current.score);
        },
      }),
    );
    renderDetail();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Override total"), "0.9");
    await user.type(screen.getByLabelText("Override reason"), "Board asked");
    await user.click(screen.getByRole("button", { name: "Save override" }));
    await screen.findByText(/override 0\.90/);
    await waitFor(() => expect((screen.getByLabelText("Override reason") as HTMLInputElement).value).toBe(""));
    expect((screen.getByLabelText("Override total") as HTMLInputElement).value).toBe("0.9");
  });
});
