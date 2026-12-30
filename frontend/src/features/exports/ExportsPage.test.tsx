import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { POLL_MS } from "../../api/useJob";
import { AuthProvider } from "../../app/auth";
import { ExportsPage } from "./ExportsPage";

const CS = { id: 3, code: "CS", name: "Computer Science" };
const ME = { id: 4, code: "ME", name: "Mechanics" };
const USER = { username: "ada", name: "Ada Lovelace", role: "faculty", departments: [CS, ME] };

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

type Handler = (init?: RequestInit) => Response | Promise<Response>;

function stubApi(handlers: Record<string, Handler>) {
  const mock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${String(input)}`;
    const handler = handlers[key];
    if (!handler) throw new Error(`unexpected fetch ${key}`);
    return Promise.resolve(handler(init));
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

const exported = (overrides: Record<string, unknown> = {}) => ({
  id: 7,
  kind: "skills",
  format: "xlsx",
  department: 3,
  params: {},
  status: "ready",
  message: "",
  job: 41,
  filename: "skills-cs-7.xlsx",
  meta: {},
  created_at: "2026-12-16T18:04:11Z",
  finished_at: "2026-12-16T18:04:12Z",
  version: 3,
  ...overrides,
});

const page = (results: unknown[], extra: Record<string, unknown> = {}) => ({
  count: results.length,
  next: null,
  previous: null,
  results,
  ...extra,
});

const EXPORTS_3 = "/api/v2/exports?department=3";
const EXPORTS_4 = "/api/v2/exports?department=4";

const renderPage = () =>
  render(
    <AuthProvider>
      <MemoryRouter initialEntries={["/exports"]}>
        <ExportsPage />
      </MemoryRouter>
    </AuthProvider>,
  );

const api = (list: Handler): Record<string, Handler> => ({
  "GET /api/v2/auth/me": () => json(USER),
  [`GET ${EXPORTS_3}`]: list,
});

afterEach(() => vi.unstubAllGlobals());

describe("ExportsPage", () => {
  test("lists exports of the selected department with columns", async () => {
    const mock = stubApi(api(() => json(page([exported()]))));
    renderPage();

    expect(await screen.findByRole("heading", { name: "Exports", level: 1 })).toBeTruthy();
    const table = await screen.findByRole("table", { name: "Exports" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Created",
      "Kind",
      "Format",
      "Status",
      "File",
    ]);
    const cells = within(within(table).getAllByRole("row")[1]).getAllByRole("cell");
    expect(cells.slice(1, 4).map((c) => c.textContent)).toEqual(["skills", "xlsx", "ready"]);
    expect(mock.mock.calls.filter(([u]) => String(u) === EXPORTS_3)).toHaveLength(1);
  });

  test("links the download only for ready rows", async () => {
    stubApi(
      api(() =>
        json(
          page([
            exported(),
            exported({ id: 8, status: "failed", message: "Provider failed", filename: "skills-cs-8.xlsx" }),
            exported({ id: 9, status: "queued", filename: "skills-cs-9.xlsx" }),
          ]),
        ),
      ),
    );
    renderPage();

    const links = await screen.findAllByRole("link", { name: /Download/ });
    expect(links.map((l) => [l.textContent, l.getAttribute("href")])).toEqual([
      ["Download skills-cs-7.xlsx", "/api/v2/exports/7/file"],
    ]);
    expect(screen.getByText("Provider failed")).toBeTruthy();
  });

  test("shows an empty state when there are no exports", async () => {
    stubApi(api(() => json(page([]))));
    renderPage();

    expect(await screen.findByText("No exports yet.")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  test("shows the error when the list cannot load", async () => {
    stubApi(api(() => json({ error: { code: "forbidden", message: "Not allowed." } }, 403)));
    renderPage();

    expect((await screen.findByRole("alert")).textContent).toContain("Not allowed.");
    expect(screen.queryByRole("table")).toBeNull();
  });

  test("pages forward and back", async () => {
    stubApi({
      ...api(() => json(page([exported()], { next: `http://testserver${EXPORTS_3}&page=2` }))),
      [`GET ${EXPORTS_3}&page=2`]: () =>
        json(page([exported({ id: 8, filename: "skills-cs-8.xlsx" })], { previous: `http://testserver${EXPORTS_3}` })),
    });
    renderPage();

    await userEvent.click(await screen.findByRole("button", { name: "Next page" }));

    expect(await screen.findByRole("link", { name: /skills-cs-8\.xlsx/ })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Previous page" }));
    expect(await screen.findByRole("link", { name: /skills-cs-7\.xlsx/ })).toBeTruthy();
  });
});

describe("ExportsPage refresh while exports are in progress", () => {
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
  const calls = (mock: ReturnType<typeof stubApi>, url: string) =>
    mock.mock.calls.filter(([u]) => String(u) === url).length;
  const RUNNING = exported({ status: "running", finished_at: null });

  /** Answers each request with the next reply; the last one repeats. */
  const replies = (...list: Handler[]): Handler => {
    let i = 0;
    return (init) => list[Math.min(i++, list.length - 1)](init);
  };

  test("refreshes a running row until it is ready, then stops", async () => {
    const mock = stubApi(
      api(replies(
        () => json(page([RUNNING])),
        () => json(page([RUNNING])),
        () => json(page([exported()])),
      )),
    );
    renderPage();
    await screen.findByRole("table", { name: "Exports" });
    expect(screen.queryByRole("link")).toBeNull();

    await tick(POLL_MS);
    await tick(POLL_MS);

    expect(await screen.findByRole("link", { name: "Download skills-cs-7.xlsx" })).toBeTruthy();
    expect(calls(mock, EXPORTS_3)).toBe(3);
    await tick(POLL_MS * 3);
    expect(calls(mock, EXPORTS_3)).toBe(3);
  });

  test("makes one request when no row is queued or running", async () => {
    const mock = stubApi(api(() => json(page([exported(), exported({ id: 8, status: "failed" })]))));
    renderPage();
    await screen.findByRole("table", { name: "Exports" });

    await tick(POLL_MS * 3);

    expect(calls(mock, EXPORTS_3)).toBe(1);
  });

  test("a refresh that fails shows the error, never an empty list, and Try again reloads", async () => {
    const user = setup();
    const mock = stubApi(
      api(replies(
        () => json(page([RUNNING])),
        () => json({ error: { code: "server_error", message: "Server unavailable." } }, 503),
        () => json(page([exported()])),
      )),
    );
    renderPage();
    await screen.findByRole("table", { name: "Exports" });

    await tick(POLL_MS);

    expect((await screen.findByRole("alert")).textContent).toContain("Server unavailable.");
    expect(screen.queryByText("No exports yet.")).toBeNull();
    // Polling stops after a failure; the person retries.
    await tick(POLL_MS * 3);
    expect(calls(mock, EXPORTS_3)).toBe(2);
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("link", { name: "Download skills-cs-7.xlsx" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("stops refreshing the old page after paging, and refreshes the new one only if it is active", async () => {
    const user = setup();
    const mock = stubApi({
      ...api(() => json(page([RUNNING], { next: `http://testserver${EXPORTS_3}&page=2` }))),
      [`GET ${EXPORTS_3}&page=2`]: () =>
        json(page([exported({ id: 8, filename: "skills-cs-8.xlsx" })], { previous: `http://testserver${EXPORTS_3}` })),
    });
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Next page" }));
    await screen.findByRole("link", { name: /skills-cs-8\.xlsx/ });

    await tick(POLL_MS * 3);

    expect(calls(mock, EXPORTS_3)).toBe(1);
    expect(calls(mock, `${EXPORTS_3}&page=2`)).toBe(1);
  });

  test("a refresh reply that arrives after the department changed is ignored", async () => {
    const user = setup();
    let late: (r: Response) => void = () => {};
    const mock = stubApi({
      ...api(replies(
        () => json(page([RUNNING])),
        () => new Promise<Response>((resolve) => (late = resolve)),
      )),
      [`GET ${EXPORTS_4}`]: () => json(page([])),
    });
    renderPage();
    await screen.findByRole("table", { name: "Exports" });
    await tick(POLL_MS);
    expect(calls(mock, EXPORTS_3)).toBe(2);

    await user.selectOptions(screen.getByRole("combobox", { name: /Department/ }), "4");
    expect(await screen.findByText("No exports yet.")).toBeTruthy();
    late(json(page([exported()])));
    await tick(POLL_MS * 3);

    expect(screen.getByText("No exports yet.")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
    expect(calls(mock, EXPORTS_3)).toBe(2);
    expect(calls(mock, EXPORTS_4)).toBe(1);
  });

  test("leaving the page stops the refresh", async () => {
    const mock = stubApi(api(() => json(page([RUNNING]))));
    const { unmount } = renderPage();
    await screen.findByRole("table", { name: "Exports" });

    unmount();
    await tick(POLL_MS * 3);

    expect(calls(mock, EXPORTS_3)).toBe(1);
  });

  test("refreshes a queued row too", async () => {
    const mock = stubApi(
      api(replies(() => json(page([exported({ status: "queued" })])), () => json(page([exported()])))),
    );
    renderPage();
    await screen.findByRole("table", { name: "Exports" });

    await tick(POLL_MS);

    await waitFor(() => expect(screen.getByRole("link", { name: "Download skills-cs-7.xlsx" })).toBeTruthy());
    expect(calls(mock, EXPORTS_3)).toBe(2);
  });
});
