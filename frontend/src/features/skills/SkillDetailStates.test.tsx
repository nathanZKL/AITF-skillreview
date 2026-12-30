import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, test, vi } from "vitest";
import { SkillDetail } from "./SkillDetail";

// The edit form and the override form each have one state, derived during render:
// saving (its own write is out), loading (fresh data not here yet), stale (its base is not what the
// screen shows, or a 409 said so) or editable. Every control is checked in every state, and every
// event is driven in every state.

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const down = () => json({ error: { code: "unavailable", message: "Server is down." } }, 503);
type Handler = (init?: RequestInit) => Response | Promise<Response>;

const SKILL = "/api/v2/skills/88";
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
  override_total: null as number | null,
  override_reason: "",
  override_by: null,
  override_at: null,
  version: 1,
  ...overrides,
});
const RUN_13 = score({ id: 701, run: 13, total: 0.5 });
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
  score: score() as ReturnType<typeof score> | null,
  ...overrides,
});
type ServerSkill = ReturnType<typeof skill>;

const gate = () => {
  let open: (r: Response) => void = () => {};
  const promise = new Promise<Response>((r) => (open = r));
  return { promise, open: (r: Response) => act(async () => open(r)) };
};
const bodyOf = (init?: RequestInit) => JSON.parse(String(init?.body)) as Record<string, unknown>;

/** A small server: writes change its state the way the real one does, and each route can be swapped. */
function server() {
  const srv = {
    skill: skill() as ServerSkill,
    get: null as Handler | null,
    patch: ((init) => {
      const fields = bodyOf(init);
      delete fields.version;
      srv.skill = { ...srv.skill, ...fields, version: srv.skill.version + 1 };
      return json(srv.skill);
    }) as Handler,
    post: ((init) => {
      const b = bodyOf(init);
      const current = srv.skill.score ?? score();
      const next = {
        ...current,
        override_total: b.total as number | null,
        override_reason: b.total == null ? "" : String(b.reason),
        version: current.version + 1,
      };
      srv.skill = { ...srv.skill, score: next };
      return json(next);
    }) as Handler,
  };
  const mock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/v2/auth/csrf") {
      document.cookie = "csrftoken=tok123; path=/";
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    const routes: Record<string, Handler> = {
      [`GET ${SKILL}`]: () => (srv.get ? srv.get() : json(srv.skill)),
      [`PATCH ${SKILL}`]: (i) => srv.patch(i),
      [`POST ${SKILL}/override`]: (i) => srv.post(i),
      [`GET ${SKILL}/scores`]: () => json(page([])),
      [`GET ${SKILL}/evidence`]: () =>
        json({ run: 12, count: 0, next: null, previous: null, results: [], courses: [] }),
      "GET /api/v2/suggestions?item_type=skill&item_id=88&status=pending": () => json(page([])),
    };
    const route = routes[`${init?.method ?? "GET"} ${url}`];
    if (!route) throw new Error(`unexpected fetch ${init?.method ?? "GET"} ${url}`);
    return Promise.resolve(route(init));
  });
  vi.stubGlobal("fetch", mock);
  const sent = (method: string, url: string) =>
    mock.mock.calls.filter(([u, i]) => String(u) === url && (i?.method ?? "GET") === method).map(([, i]) => bodyOf(i));
  return { srv, sent };
}

afterEach(() => vi.unstubAllGlobals());

const settle = () =>
  act(async () => {
    for (let i = 0; i < 10; i++) await new Promise((r) => setTimeout(r, 0));
  });

async function open() {
  const { srv, sent } = server();
  const view = render(
    <MemoryRouter>
      <SkillDetail skillId={88} backTo="/skills" onChanged={() => {}} />
    </MemoryRouter>,
  );
  let key = 0;
  /** A read for a newly finished run (or any re-read): bumps the rescore key and lets the read land. */
  const reread = async () => {
    view.rerender(
      <MemoryRouter>
        <SkillDetail skillId={88} backTo="/skills" onChanged={() => {}} rescoreKey={++key} />
      </MemoryRouter>,
    );
    await settle();
  };
  await screen.findByRole("heading", { name: "PyTorch", level: 2 });
  await settle();
  const user = userEvent.setup();
  return { srv, sent, reread, user };
}
type Ctx = Awaited<ReturnType<typeof open>>;

// Events, each as the server would deliver it on the next read.
const newVersion = (c: Ctx) => {
  c.srv.skill = { ...c.srv.skill, description: "Theirs.", version: c.srv.skill.version + 1 };
  return c.reread();
};
const newScoreVersion = (c: Ctx) => {
  c.srv.skill = { ...c.srv.skill, score: score({ override_total: 0.7, override_reason: "Other", version: 2 }) };
  return c.reread();
};
const runFinishes = (c: Ctx) => {
  c.srv.skill = { ...c.srv.skill, score: RUN_13 };
  return c.reread();
};
const scoreBecomesNull = (c: Ctx) => {
  c.srv.skill = { ...c.srv.skill, score: null };
  return c.reread();
};
const readFails = async (c: Ctx) => {
  c.srv.get = down;
  await c.reread();
  c.srv.get = null;
};

const on = (el: HTMLElement | null) => (el ? !el.matches(":disabled") : "absent");
const editRegion = () => within(screen.getByRole("region", { name: "PyTorch" }));
const overrideRegion = () => within(screen.getByRole("region", { name: "Override the total" }));

function expectEdit(state: "editable" | "saving" | "stale") {
  const r = editRegion();
  const seen = {
    field: on(r.getByLabelText("Description")),
    save: on(r.getByRole("button", { name: "Save skill" })),
    cancel: on(r.getByRole("button", { name: "Cancel" })),
    reload: on(r.queryByRole("button", { name: "Reload" })),
  };
  const want = {
    editable: { field: true, save: true, cancel: true, reload: "absent" },
    saving: { field: false, save: false, cancel: false, reload: "absent" },
    stale: { field: false, save: false, cancel: true, reload: true },
  }[state];
  expect(seen).toEqual(want);
}

type OverrideState = "editable" | "saving" | "loading" | "stale";
function expectOverride(state: OverrideState, opts: { clear?: boolean; use?: boolean; reloadScore?: boolean } = {}) {
  const r = overrideRegion();
  const seen = {
    total: on(r.getByLabelText("Override total")),
    reason: on(r.getByLabelText("Override reason")),
    save: on(r.getByRole("button", { name: "Save override" })),
    clear: on(r.getByRole("button", { name: "Clear override" })),
    use: on(r.queryByRole("button", { name: /Use this draft/ })),
    reload: on(r.queryByRole("button", { name: "Reload" })),
    reloadScore: on(r.queryByRole("button", { name: "Reload the score" })),
  };
  const use = opts.use ? state === "stale" : "absent";
  const want = {
    editable: {
      total: true,
      reason: true,
      save: true,
      clear: !!opts.clear,
      use,
      reload: "absent",
      reloadScore: "absent",
    },
    saving: { total: false, reason: false, save: false, clear: false, use, reload: "absent", reloadScore: "absent" },
    loading: {
      total: false,
      reason: false,
      save: false,
      clear: false,
      use: "absent",
      reload: "absent",
      reloadScore: opts.reloadScore ? true : "absent",
    },
    stale: { total: false, reason: false, save: false, clear: false, use, reload: true, reloadScore: "absent" },
  }[state];
  expect(seen).toEqual(want);
}

const field = (r: ReturnType<typeof within>, label: string) => r.getByLabelText(label) as HTMLInputElement;

// ---------------------------------------------------------------- edit form

async function editing(c: Ctx) {
  await c.user.click(editRegion().getByRole("button", { name: "Edit" }));
  await c.user.type(field(editRegion(), "Description"), " Mine.");
}
async function editSaving(c: Ctx) {
  const reply = gate();
  c.srv.patch = () => reply.promise;
  await editing(c);
  await c.user.click(editRegion().getByRole("button", { name: "Save skill" }));
  return reply;
}
const conflict409 = (current: unknown, message: string) =>
  json({ error: { code: "version_conflict", message }, current }, 409);

describe("edit form: controls in each state", () => {
  test("editable", async () => {
    const c = await open();
    await editing(c);
    expectEdit("editable");
  });
  test("saving", async () => {
    const c = await open();
    await editSaving(c);
    expectEdit("saving");
  });
  test("stale after a new version arrives: draft kept, notice at once, before any submit", async () => {
    const c = await open();
    await editing(c);
    await newVersion(c);
    expectEdit("stale");
    expect(field(editRegion(), "Description").value).toBe("Deep learning. Mine.");
    expect(editRegion().getByRole("alert").textContent).toMatch(/changed after you started editing/);
    expect(c.sent("PATCH", SKILL)).toEqual([]);
  });
  test("stale after its own 409", async () => {
    const c = await open();
    c.srv.patch = () => conflict409(skill({ description: "Theirs.", version: 3 }), "Skill changed.");
    await editing(c);
    await c.user.click(editRegion().getByRole("button", { name: "Save skill" }));
    await settle();
    expectEdit("stale");
    expect(editRegion().getByRole("alert").textContent).toContain("Skill changed.");
    expect(field(editRegion(), "Description").value).toBe("Deep learning. Mine.");
  });
  test("loading does not apply: the edit form stays editable while a run's score loads", async () => {
    const c = await open();
    await editing(c);
    const load = gate();
    c.srv.get = () => load.promise;
    await c.reread();
    expectEdit("editable");
    c.srv.get = null;
    await load.open(json(c.srv.skill));
  });
});

describe("edit form: events while editable", () => {
  test("a new version makes it stale", async () => {
    const c = await open();
    await editing(c);
    await newVersion(c);
    expectEdit("stale");
  });
  test("a finished run, a null score and a failed read keep it editable with the draft", async () => {
    const c = await open();
    await editing(c);
    await runFinishes(c);
    expectEdit("editable");
    await scoreBecomesNull(c);
    expectEdit("editable");
    await readFails(c);
    expectEdit("editable");
    expect(field(editRegion(), "Description").value).toBe("Deep learning. Mine.");
    await c.user.click(editRegion().getByRole("button", { name: "Save skill" }));
    await settle();
    expect(c.sent("PATCH", SKILL)).toEqual([{ version: 2, description: "Deep learning. Mine." }]);
  });
});

describe("edit form: events while saving", () => {
  test("a new version, a finished run, a null score and a failed read keep it locked", async () => {
    const c = await open();
    const reply = await editSaving(c);
    await newVersion(c);
    expectEdit("saving");
    await runFinishes(c);
    expectEdit("saving");
    await scoreBecomesNull(c);
    expectEdit("saving");
    await readFails(c);
    expectEdit("saving");
    await reply.open(conflict409(c.srv.skill, "Skill changed."));
    await settle();
    expectEdit("stale");
  });
  test("its own success closes it, and its new version is not someone else's change", async () => {
    const c = await open();
    const reply = await editSaving(c);
    // The server committed version 3 and a read shows it before the reply arrives.
    c.srv.skill = { ...c.srv.skill, description: "Deep learning. Mine.", version: 3 };
    await c.reread();
    expectEdit("saving");
    await reply.open(json(c.srv.skill));
    await settle();
    expect(editRegion().queryByRole("button", { name: "Save skill" })).toBeNull();
    expect(screen.queryAllByRole("alert")).toEqual([]);
    await c.user.click(editRegion().getByRole("button", { name: "Edit" }));
    expectEdit("editable");
    await c.user.type(field(editRegion(), "Description"), " Two.");
    c.srv.patch = (init) => json({ ...c.srv.skill, ...bodyOf(init), version: 4 });
    await c.user.click(editRegion().getByRole("button", { name: "Save skill" }));
    await settle();
    expect(c.sent("PATCH", SKILL)).toEqual([
      { version: 2, description: "Deep learning. Mine." },
      { version: 3, description: "Deep learning. Mine. Two." },
    ]);
  });
  test("its own 409 makes it stale with the notice", async () => {
    const c = await open();
    const reply = await editSaving(c);
    await reply.open(conflict409(skill({ description: "Theirs.", version: 3 }), "Skill changed."));
    await settle();
    expectEdit("stale");
    expect(editRegion().getByRole("alert").textContent).toContain("Skill changed.");
  });
  test("its own other error leaves it editable with the draft and an alert", async () => {
    const c = await open();
    const reply = await editSaving(c);
    await reply.open(down());
    await settle();
    expectEdit("editable");
    expect(field(editRegion(), "Description").value).toBe("Deep learning. Mine.");
    expect(
      screen
        .getAllByRole("alert")
        .map((a) => a.textContent)
        .join(" "),
    ).toContain("Server is down.");
  });
});

describe("edit form: events while stale", () => {
  test("a newer version, a finished run, a null score and a failed read keep it stale; Reload takes the newest", async () => {
    const c = await open();
    await editing(c);
    await newVersion(c);
    await newVersion(c);
    expectEdit("stale");
    await runFinishes(c);
    await scoreBecomesNull(c);
    await readFails(c);
    expectEdit("stale");
    await c.user.click(editRegion().getByRole("button", { name: "Reload" }));
    expectEdit("editable");
    expect(field(editRegion(), "Description").value).toBe("Theirs.");
    await c.user.type(field(editRegion(), "Description"), " Mine.");
    await c.user.click(editRegion().getByRole("button", { name: "Save skill" }));
    await settle();
    expect(c.sent("PATCH", SKILL)).toEqual([{ version: 4, description: "Theirs. Mine." }]);
  });
  test("Reload after its own 409 takes the 409's values and version", async () => {
    const c = await open();
    c.srv.patch = () => conflict409(skill({ description: "Theirs.", version: 3 }), "Skill changed.");
    await editing(c);
    await c.user.click(editRegion().getByRole("button", { name: "Save skill" }));
    await settle();
    c.srv.patch = (init) => json({ ...skill({ description: "Theirs." }), ...bodyOf(init), version: 4 });
    await c.user.click(editRegion().getByRole("button", { name: "Reload" }));
    expectEdit("editable");
    expect(screen.getByText("Theirs.", { selector: "dd" })).toBeTruthy();
    await c.user.type(field(editRegion(), "Description"), " Again.");
    await c.user.click(editRegion().getByRole("button", { name: "Save skill" }));
    await settle();
    expect(c.sent("PATCH", SKILL)[1]).toEqual({ version: 3, description: "Theirs. Again." });
  });
  test("Cancel closes it", async () => {
    const c = await open();
    await editing(c);
    await newVersion(c);
    await c.user.click(editRegion().getByRole("button", { name: "Cancel" }));
    expect(editRegion().getByRole("button", { name: "Edit" })).toBeTruthy();
    expect(c.sent("PATCH", SKILL)).toEqual([]);
  });
});

// ------------------------------------------------------------ override form

async function drafting(c: Ctx, total = "0.9", reason = "Board asked") {
  const r = overrideRegion();
  await c.user.clear(field(r, "Override total"));
  await c.user.type(field(r, "Override total"), total);
  await c.user.type(field(r, "Override reason"), reason);
}
async function overrideSaving(c: Ctx) {
  const reply = gate();
  c.srv.post = () => reply.promise;
  await drafting(c);
  await c.user.click(overrideRegion().getByRole("button", { name: "Save override" }));
  return reply;
}
const values = () => [
  field(overrideRegion(), "Override total").value,
  field(overrideRegion(), "Override reason").value,
];
const saveOverride = async (c: Ctx) => {
  await c.user.click(overrideRegion().getByRole("button", { name: "Save override" }));
  await settle();
};
const posted = (c: Ctx) => c.sent("POST", `${SKILL}/override`);

describe("override form: controls in each state", () => {
  test("editable, untouched and typed", async () => {
    const c = await open();
    expectOverride("editable");
    await drafting(c);
    expectOverride("editable");
  });
  test("editable with an override to clear", async () => {
    const c = await open();
    c.srv.skill = skill({ score: score({ override_total: 0.75, override_reason: "Old", version: 2 }) });
    await c.reread();
    expectOverride("editable", { clear: true });
  });
  test("saving", async () => {
    const c = await open();
    await overrideSaving(c);
    expectOverride("saving");
  });
  test("loading while the finished run's score is read, and after the read failed", async () => {
    const c = await open();
    await drafting(c);
    const load = gate();
    c.srv.get = () => load.promise;
    await c.reread();
    expectOverride("loading");
    expect(overrideRegion().getByText(/locked until it arrives/)).toBeTruthy();
    c.srv.get = null;
    await load.open(down());
    await settle();
    expectOverride("loading", { reloadScore: true });
    expect(values()).toEqual(["0.9", "Board asked"]);
  });
  test("stale on an older run: Use this draft and Reload, notice at once", async () => {
    const c = await open();
    await drafting(c);
    await runFinishes(c);
    expectOverride("stale", { use: true });
    expect(overrideRegion().getByRole("alert").textContent).toMatch(/started for run 12, and run 13 has finished/);
    expect(values()).toEqual(["0.9", "Board asked"]);
  });
  test("stale after another reviewer's version of the same score", async () => {
    const c = await open();
    await drafting(c);
    await newScoreVersion(c);
    expectOverride("stale");
    expect(overrideRegion().getByRole("alert").textContent).toMatch(/score changed after you started this draft/);
    expect(posted(c)).toEqual([]);
  });
  test("stale after its own 409", async () => {
    const c = await open();
    c.srv.post = () => conflict409(score({ override_total: 0.7, version: 2 }), "Score changed.");
    await drafting(c);
    await saveOverride(c);
    expectOverride("stale");
    expect(overrideRegion().getByRole("alert").textContent).toContain("Score changed.");
  });
  test("stale when the latest run dropped the skill", async () => {
    const c = await open();
    await drafting(c);
    await scoreBecomesNull(c);
    expectOverride("stale");
    expect(overrideRegion().getByRole("alert").textContent).toMatch(/not scored in the latest run/);
  });
  test("an untouched form with no score is not shown", async () => {
    const c = await open();
    await scoreBecomesNull(c);
    expect(overrideRegion().queryByLabelText("Override total")).toBeNull();
    expect(overrideRegion().getByText("Not scored yet.")).toBeTruthy();
  });
});

describe("override form: events while editable", () => {
  test("untouched: a new version, a new run and a null score show the current values", async () => {
    const c = await open();
    await newScoreVersion(c);
    expectOverride("editable", { clear: true });
    expect(values()).toEqual(["0.7", ""]);
    await runFinishes(c);
    expectOverride("editable");
    expect(values()).toEqual(["", ""]);
    await drafting(c);
    await saveOverride(c);
    expect(posted(c)).toEqual([{ run: 13, total: 0.9, reason: "Board asked", version: 1 }]);
  });
  test("untouched: a failed read locks it until Reload the score works", async () => {
    const c = await open();
    await readFails(c);
    expectOverride("loading", { reloadScore: true });
    await c.user.click(overrideRegion().getByRole("button", { name: "Reload the score" }));
    await settle();
    expectOverride("editable");
  });
  test("typed: a new version makes it stale, a new run makes it stale on an older run, a null score too", async () => {
    const c = await open();
    await drafting(c);
    await newScoreVersion(c);
    expectOverride("stale");
    await runFinishes(c);
    expectOverride("stale", { use: true });
    await scoreBecomesNull(c);
    expectOverride("stale");
    expect(values()).toEqual(["0.9", "Board asked"]);
    expect(posted(c)).toEqual([]);
  });
  test("typed: a failed read locks it and keeps the draft", async () => {
    const c = await open();
    await drafting(c);
    await readFails(c);
    expectOverride("loading", { reloadScore: true });
    expect(values()).toEqual(["0.9", "Board asked"]);
    await c.user.click(overrideRegion().getByRole("button", { name: "Reload the score" }));
    await settle();
    expectOverride("editable");
    await saveOverride(c);
    expect(posted(c)).toEqual([{ run: 12, total: 0.9, reason: "Board asked", version: 1 }]);
  });
});

describe("override form: events while saving", () => {
  test("a new run during the save leaves Use this draft off, and the reply clears only the submitted draft", async () => {
    const c = await open();
    const reply = await overrideSaving(c);
    await runFinishes(c);
    expectOverride("saving", { use: true });
    await reply.open(json(score({ override_total: 0.9, override_reason: "Board asked", version: 2 })));
    await settle();
    // The draft that was saved is gone; run 13's score is untouched by the run 12 reply.
    expectOverride("editable");
    expect(values()).toEqual(["", ""]);
    expect(overrideRegion().getByText(/Computed total 0\.50, no override/)).toBeTruthy();
    await drafting(c, "0.7", "Second");
    await saveOverride(c);
    expect(posted(c)).toEqual([
      { run: 12, total: 0.9, reason: "Board asked", version: 1 },
      { run: 13, total: 0.7, reason: "Second", version: 1 },
    ]);
  });
  test("a new version, a failed read and a null score keep it locked", async () => {
    const c = await open();
    const reply = await overrideSaving(c);
    await newScoreVersion(c);
    expectOverride("saving");
    await readFails(c);
    expectOverride("saving");
    await scoreBecomesNull(c);
    expectOverride("saving");
    await reply.open(down());
    await settle();
    expectOverride("stale");
  });
  test("its own success clears the draft, and its new version is not someone else's change", async () => {
    const c = await open();
    const reply = await overrideSaving(c);
    const saved = score({ override_total: 0.9, override_reason: "Board asked", version: 2 });
    c.srv.skill = { ...c.srv.skill, score: saved };
    await c.reread();
    expectOverride("saving");
    await reply.open(json(saved));
    await settle();
    expectOverride("editable", { clear: true });
    expect(overrideRegion().queryByRole("alert")).toBeNull();
    await drafting(c, "0.8", "Again");
    await saveOverride(c);
    expect(posted(c)).toEqual([
      { run: 12, total: 0.9, reason: "Board asked", version: 1 },
      { run: 12, total: 0.8, reason: "Again", version: 2 },
    ]);
  });
  test("its own 409 makes it stale with the notice", async () => {
    const c = await open();
    const reply = await overrideSaving(c);
    await reply.open(conflict409(score({ override_total: 0.7, version: 2 }), "Score changed."));
    await settle();
    expectOverride("stale");
    expect(values()).toEqual(["0.9", "Board asked"]);
  });
  test("its own other error leaves it editable with the draft and an alert", async () => {
    const c = await open();
    const reply = await overrideSaving(c);
    await reply.open(down());
    await settle();
    expectOverride("editable");
    expect(values()).toEqual(["0.9", "Board asked"]);
    expect(
      screen
        .getAllByRole("alert")
        .map((a) => a.textContent)
        .join(" "),
    ).toContain("Server is down.");
  });
  test("Clear: its own success clears and sends the version on screen", async () => {
    const c = await open();
    c.srv.skill = skill({ score: score({ override_total: 0.75, override_reason: "Old", version: 2 }) });
    await c.reread();
    const reply = gate();
    c.srv.post = () => reply.promise;
    await c.user.click(overrideRegion().getByRole("button", { name: "Clear override" }));
    expectOverride("saving");
    c.srv.skill = { ...c.srv.skill, score: score({ version: 3 }) };
    await reply.open(json(score({ version: 3 })));
    await settle();
    expectOverride("editable");
    expect(posted(c)).toEqual([{ run: 12, total: null, reason: "", version: 2 }]);
  });
});

describe("override form: events while loading", () => {
  test("the read landing with a new version: untouched shows it, typed goes stale", async () => {
    const c = await open();
    const first = gate();
    c.srv.get = () => first.promise;
    await c.reread();
    expectOverride("loading");
    c.srv.get = null;
    await first.open(json({ ...c.srv.skill, score: score({ override_total: 0.7, version: 2 }) }));
    await settle();
    expectOverride("editable", { clear: true });

    await drafting(c);
    const second = gate();
    c.srv.get = () => second.promise;
    await c.reread();
    expectOverride("loading");
    c.srv.get = null;
    await second.open(json({ ...c.srv.skill, score: score({ override_total: 0.6, version: 3 }) }));
    await settle();
    expectOverride("stale");
  });
  test("another run, a null score and a failed read while loading", async () => {
    const c = await open();
    await drafting(c);
    const load = gate();
    c.srv.get = () => load.promise;
    await c.reread();
    c.srv.get = null;
    await runFinishes(c);
    expectOverride("stale", { use: true });
    await readFails(c);
    expectOverride("loading", { reloadScore: true });
    await scoreBecomesNull(c);
    expectOverride("stale");
    // The first, superseded read changes nothing when it lands late.
    await load.open(json(skill()));
    await settle();
    expectOverride("stale");
  });
});

describe("override form: events while stale", () => {
  test("older run: Use this draft keeps the inputs and sends run 13's version", async () => {
    const c = await open();
    await drafting(c);
    await runFinishes(c);
    await c.user.click(overrideRegion().getByRole("button", { name: "Use this draft for run 13" }));
    expectOverride("editable");
    expect(values()).toEqual(["0.9", "Board asked"]);
    await saveOverride(c);
    expect(posted(c)).toEqual([{ run: 13, total: 0.9, reason: "Board asked", version: 1 }]);
  });
  test("older run: Reload takes run 13's values", async () => {
    const c = await open();
    await drafting(c);
    await runFinishes(c);
    await c.user.click(overrideRegion().getByRole("button", { name: "Reload" }));
    expectOverride("editable");
    expect(values()).toEqual(["", ""]);
  });
  test("same-run version: a failed read locks it, then it is stale again; Reload takes the current values", async () => {
    const c = await open();
    await drafting(c);
    await newScoreVersion(c);
    await readFails(c);
    expectOverride("loading", { reloadScore: true });
    await c.user.click(overrideRegion().getByRole("button", { name: "Reload the score" }));
    await settle();
    expectOverride("stale");
    await c.user.click(overrideRegion().getByRole("button", { name: "Reload" }));
    expectOverride("editable", { clear: true });
    expect(values()).toEqual(["0.7", ""]);
    await drafting(c, "0.8", "Mine");
    await saveOverride(c);
    expect(posted(c)).toEqual([{ run: 12, total: 0.8, reason: "Mine", version: 2 }]);
  });
  test("own 409: Reload takes the 409's values and version", async () => {
    const c = await open();
    c.srv.post = () =>
      conflict409(score({ override_total: 0.7, override_reason: "Other", version: 2 }), "Score changed.");
    await drafting(c);
    await saveOverride(c);
    c.srv.post = () => json(score({ override_total: 0.8, version: 3 }));
    await c.user.click(overrideRegion().getByRole("button", { name: "Reload" }));
    expectOverride("editable", { clear: true });
    expect(values()).toEqual(["0.7", ""]);
    await drafting(c, "0.8", "Mine");
    await saveOverride(c);
    expect(posted(c)[1]).toEqual({ run: 12, total: 0.8, reason: "Mine", version: 2 });
  });
  test("null score: a new run brings it back stale on an older run; Reload with no score shows nothing to edit", async () => {
    const c = await open();
    await drafting(c);
    await scoreBecomesNull(c);
    await runFinishes(c);
    expectOverride("stale", { use: true });
    await scoreBecomesNull(c);
    await c.user.click(overrideRegion().getByRole("button", { name: "Reload" }));
    expect(overrideRegion().getByText("Not scored yet.")).toBeTruthy();
    expect(overrideRegion().queryByLabelText("Override total")).toBeNull();
    await waitFor(() => expect(posted(c)).toEqual([]));
  });
});
