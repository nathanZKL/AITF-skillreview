import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, test, vi } from "vitest";
import { SuggestionPanel } from "./SuggestionPanel";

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

const LIST_URL = "/api/v2/suggestions?item_type=skill&item_id=88&status=pending";
const LIST = `GET ${LIST_URL}`;
const BASE = "/skills/88/suggestions";
const LABELS = { name: "Name", aliases: "Aliases", description: "Description" };
const CURRENT = { name: "PyTorch", aliases: ["torch"], description: "" };

const suggestion = (overrides: Record<string, unknown> = {}) => ({
  id: 5,
  department: 3,
  item_type: "skill",
  item_id: "88",
  item_version: 2,
  version: 4,
  instruction: "Make it clearer",
  proposed: { name: "PyTorch library", aliases: ["torch", "pytorch"], description: "Deep learning." },
  status: "pending",
  created_by: "ada",
  created_at: "2026-12-16T18:06:00Z",
  resolved_by: null,
  resolved_at: null,
  ...overrides,
});

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });

const renderPanel = (props: Partial<Parameters<typeof SuggestionPanel>[0]> = {}) => {
  const onApplied = vi.fn();
  const onConflict = vi.fn();
  const view = render(
    <SuggestionPanel
      itemType="skill"
      itemId={88}
      version={2}
      current={CURRENT}
      labels={LABELS}
      actionBase={BASE}
      onApplied={onApplied}
      onConflict={onConflict}
      {...props}
    />,
  );
  return { onApplied, onConflict, ...view };
};

const bodyOf = (call: [RequestInfo | URL, RequestInit?]) => JSON.parse(String(call[1]?.body)) as unknown;

describe("SuggestionPanel", () => {
  test("shows the instruction and the old and new value of each field", async () => {
    stubApi({ [LIST]: () => json(page([suggestion()])) });
    renderPanel();
    expect(await screen.findByText(/Make it clearer/)).toBeTruthy();
    const table = screen.getByRole("table", { name: "Suggestion 1" });
    const rows = within(table).getAllByRole("row").slice(1);
    const cells = rows.map((r) => within(r).getAllByRole("cell", { hidden: false }).map((c) => c.textContent));
    const heads = rows.map((r) => within(r).getByRole("rowheader").textContent);
    expect(heads).toEqual(["Name", "Aliases", "Description"]);
    expect(cells).toEqual([
      ["PyTorch", "PyTorch library"],
      ["torch", "torchpytorch"],
      ["not set", "Deep learning."],
    ]);
    // Aliases are one list item each, so a comma inside an alias stays unambiguous.
    expect(within(rows[1]).getAllByRole("listitem").map((i) => i.textContent)).toEqual(["torch", "torch", "pytorch"]);
  });

  test("lists only pending suggestions", async () => {
    stubApi({
      [LIST]: () =>
        json(
          page([
            suggestion(),
            suggestion({ id: 6, instruction: "Old request", status: "rejected" }),
          ]),
        ),
    });
    renderPanel();
    await screen.findByText(/Make it clearer/);
    expect(screen.queryByText(/Old request/)).toBeNull();
  });

  test("says so when nothing is pending", async () => {
    stubApi({ [LIST]: () => json(page([])) });
    renderPanel();
    expect(await screen.findByText("No suggestions waiting.")).toBeTruthy();
  });

  test("accept posts the version, hands over the applied item and reloads", async () => {
    let listed = 0;
    const mock = stubApi({
      [LIST]: () => json(page(listed++ === 0 ? [suggestion()] : [])),
      [`POST /api/v2${BASE}/5/accept`]: () => json({ id: 88, name: "PyTorch library", version: 3 }),
    });
    const { onApplied } = renderPanel();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Accept" }));
    await waitFor(() => expect(onApplied).toHaveBeenCalledWith({ id: 88, name: "PyTorch library", version: 3 }));
    const posts = mock.mock.calls.filter(([, init]) => init?.method === "POST");
    expect(bodyOf(posts[0] as [string, RequestInit])).toEqual({ version: 2, suggestion_version: 4 });
    expect(await screen.findByText("No suggestions waiting.")).toBeTruthy();
  });

  test("reject posts the suggestion version and reloads without applying anything", async () => {
    let listed = 0;
    const mock = stubApi({
      [LIST]: () => json(page(listed++ === 0 ? [suggestion()] : [])),
      [`POST /api/v2${BASE}/5/reject`]: () => json(suggestion({ status: "rejected" })),
    });
    const { onApplied } = renderPanel();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Reject" }));
    const posts = mock.mock.calls.filter(([, init]) => init?.method === "POST");
    expect(bodyOf(posts[0] as [string, RequestInit])).toEqual({ version: 4 });
    expect(await screen.findByText("No suggestions waiting.")).toBeTruthy();
    expect(onApplied).not.toHaveBeenCalled();
  });

  test("a version conflict shows a notice whose reload refreshes the list and the item", async () => {
    const mock = stubApi({
      [LIST]: () => json(page([suggestion()])),
      [`POST /api/v2${BASE}/5/accept`]: () =>
        json({ error: { code: "version_conflict", message: "The item changed." }, current: { id: 88 } }, 409),
    });
    const { onConflict, onApplied } = renderPanel();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Accept" }));
    const notice = await screen.findByRole("alert");
    expect(notice.textContent).toContain("changed");
    expect(onApplied).not.toHaveBeenCalled();
    await user.click(within(notice).getByRole("button", { name: "Reload" }));
    expect(onConflict).toHaveBeenCalled();
    await waitFor(() =>
      expect(mock.mock.calls.filter(([u, i]) => String(u).includes("/suggestions?") && !i?.method)).toHaveLength(2),
    );
  });

  test("reloads when the reload key changes", async () => {
    const mock = stubApi({ [LIST]: () => json(page([])) });
    const { rerender } = renderPanel({ reloadKey: 0 });
    await screen.findByText("No suggestions waiting.");
    rerender(
      <SuggestionPanel
        itemType="skill"
        itemId={88}
        version={2}
        current={CURRENT}
        labels={LABELS}
        actionBase={BASE}
        onApplied={() => {}}
        reloadKey={1}
      />,
    );
    await waitFor(() => expect(mock.mock.calls.filter(([u]) => String(u).includes("/suggestions?"))).toHaveLength(2));
  });

  test("shows an error when the list cannot load", async () => {
    stubApi({ [LIST]: () => json({ error: { code: "server_error", message: "Suggestions are down." } }, 500) });
    renderPanel();
    expect((await screen.findByRole("alert")).textContent).toContain("Suggestions are down.");
  });

  test("an older pending suggestion on a later page can be resolved", async () => {
    const mock = stubApi({
      [LIST]: () =>
        json({ count: 2, next: `http://localhost${LIST_URL}&page=2`, previous: null, results: [suggestion({ id: 9, instruction: "Newest" })] }),
      [`GET ${LIST_URL}&page=2`]: () =>
        json({ count: 2, next: null, previous: null, results: [suggestion({ id: 3, instruction: "Oldest", version: 7 })] }),
      [`POST /api/v2${BASE}/3/reject`]: () => json(suggestion({ id: 3, status: "rejected" })),
    });
    renderPanel();
    expect(await screen.findByText(/Newest/)).toBeTruthy();
    expect(await screen.findByText(/Oldest/)).toBeTruthy();
    expect(screen.queryByText("No suggestions waiting.")).toBeNull();
    const user = userEvent.setup();
    await user.click(screen.getAllByRole("button", { name: "Reject" })[1]);
    await waitFor(() => expect(mock.mock.calls.some(([, i]) => i?.method === "POST")).toBe(true));
    const post = mock.mock.calls.find(([, i]) => i?.method === "POST") as [string, RequestInit];
    expect(bodyOf(post)).toEqual({ version: 7 });
  });

  test("a failed later page shows an error and not an empty list", async () => {
    stubApi({
      [LIST]: () => json({ count: 2, next: `http://localhost${LIST_URL}&page=2`, previous: null, results: [suggestion()] }),
      [`GET ${LIST_URL}&page=2`]: () => json({ error: { code: "unavailable", message: "Page failed." } }, 503),
    });
    renderPanel();
    expect((await screen.findByRole("alert")).textContent).toContain("Page failed.");
    expect(screen.queryByText("No suggestions waiting.")).toBeNull();
  });

  test("a stale suggestion conflict shows the notice and reload refreshes the list", async () => {
    const mock = stubApi({
      [LIST]: () => json(page([suggestion()])),
      [`POST /api/v2${BASE}/5/reject`]: () =>
        json({ error: { code: "version_conflict", message: "Already resolved." }, current: suggestion({ status: "accepted" }) }, 409),
    });
    const { onConflict } = renderPanel();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Reject" }));
    const notice = await screen.findByRole("alert");
    expect(notice.textContent).toContain("Already resolved.");
    await user.click(within(notice).getByRole("button", { name: "Reload" }));
    expect(onConflict).toHaveBeenCalled();
    await waitFor(() =>
      expect(mock.mock.calls.filter(([u, i]) => String(u).includes("/suggestions?") && !i?.method)).toHaveLength(2),
    );
  });

  test("Accept and Reject are disabled while a resolve request is in flight", async () => {
    let finish: (r: Response) => void = () => {};
    const mock = stubApi({
      [LIST]: () => json(page([suggestion()])),
      [`POST /api/v2${BASE}/5/accept`]: () => new Promise<Response>((r) => (finish = r)) as unknown as Response,
    });
    renderPanel();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Accept" }));
    await waitFor(() => expect(mock.mock.calls.filter(([, i]) => i?.method === "POST")).toHaveLength(1));
    expect((screen.getByRole("button", { name: "Accept" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Reject" }) as HTMLButtonElement).disabled).toBe(true);
    finish(json({ id: 88 }));
  });
});

describe("SuggestionPanel interactions", () => {
  const OTHER_LIST = "/api/v2/suggestions?item_type=skill&item_id=89&status=pending";
  const listReads = (mock: ReturnType<typeof stubApi>, url: string) =>
    mock.mock.calls.filter(([u, i]) => String(u) === url && !i?.method).length;

  const pendingAccept = () => {
    let finish: (r: Response) => void = () => {};
    const mock = stubApi({
      [LIST]: () => json(page([suggestion()])),
      [`GET ${OTHER_LIST}`]: () => json(page([suggestion({ id: 7, instruction: "Other item" })])),
      [`POST /api/v2${BASE}/5/accept`]: () => new Promise<Response>((r) => (finish = r)) as unknown as Response,
      [`POST /api/v2${BASE}/5/reject`]: () => new Promise<Response>((r) => (finish = r)) as unknown as Response,
    });
    return { mock, finish: (r: Response) => act(async () => finish(r)) };
  };
  const otherItem = (view: ReturnType<typeof renderPanel>) =>
    view.rerender(
      <SuggestionPanel
        itemType="skill"
        itemId={89}
        version={1}
        current={CURRENT}
        labels={LABELS}
        actionBase="/skills/89/suggestions"
        onApplied={view.onApplied}
        onConflict={view.onConflict}
      />,
    );

  test("the busy state of one item does not disable the buttons of the next item", async () => {
    const { mock } = pendingAccept();
    const view = renderPanel();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Accept" }));
    await waitFor(() => expect(mock.mock.calls.filter(([, i]) => i?.method === "POST")).toHaveLength(1));
    otherItem(view);
    await screen.findByText(/Other item/);
    expect((screen.getByRole("button", { name: "Accept" }) as HTMLButtonElement).disabled).toBe(false);
  });

  test("an accept reply that arrives after the item changed neither reloads nor changes the new item's panel", async () => {
    const { mock, finish } = pendingAccept();
    const view = renderPanel();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Accept" }));
    otherItem(view);
    await screen.findByText(/Other item/);
    const reads = listReads(mock, OTHER_LIST);
    await finish(json({ id: 88 }));
    expect(listReads(mock, OTHER_LIST)).toBe(reads);
    expect(screen.getByText(/Other item/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Accept" })).toBeTruthy();
  });

  test("a conflict reply that arrives after the item changed shows no notice on the new item", async () => {
    const { finish } = pendingAccept();
    const view = renderPanel();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Reject" }));
    otherItem(view);
    await screen.findByText(/Other item/);
    await finish(json({ error: { code: "version_conflict", message: "Already resolved." }, current: suggestion() }, 409));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("a failed reply that arrives after the panel was removed changes nothing", async () => {
    const { finish } = pendingAccept();
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    const view = renderPanel();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Accept" }));
    view.unmount();
    await finish(json({ error: { code: "x", message: "stop" } }, 400));
    expect(spy).not.toHaveBeenCalled();
    spy.mockRestore();
  });

  test("an accept that finishes after the item changed still tells the owner it was applied", async () => {
    const { finish } = pendingAccept();
    const view = renderPanel();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Accept" }));
    otherItem(view);
    await screen.findByText(/Other item/);
    await finish(json({ id: 88 }));
    expect(view.onApplied).toHaveBeenCalledWith({ id: 88 });
  });
});
