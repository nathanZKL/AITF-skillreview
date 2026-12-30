import { render, screen, waitFor, within } from "@testing-library/react";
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

const LIST = "GET /api/v2/suggestions?item_type=skill&item_id=88";
const BASE = "/skills/88/suggestions";
const LABELS = { name: "Name", aliases: "Aliases", description: "Description" };
const CURRENT = { name: "PyTorch", aliases: ["torch"], description: "" };

const suggestion = (overrides: Record<string, unknown> = {}) => ({
  id: 5,
  department: 3,
  item_type: "skill",
  item_id: "88",
  item_version: 2,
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
      ["torch", "torch, pytorch"],
      ["not set", "Deep learning."],
    ]);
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
    expect(bodyOf(posts[0] as [string, RequestInit])).toEqual({ version: 2 });
    expect(await screen.findByText("No suggestions waiting.")).toBeTruthy();
  });

  test("reject posts and reloads without applying anything", async () => {
    let listed = 0;
    stubApi({
      [LIST]: () => json(page(listed++ === 0 ? [suggestion()] : [])),
      [`POST /api/v2${BASE}/5/reject`]: () => json(suggestion({ status: "rejected" })),
    });
    const { onApplied } = renderPanel();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Reject" }));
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
});
