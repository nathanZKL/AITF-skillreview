import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, test, vi } from "vitest";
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
