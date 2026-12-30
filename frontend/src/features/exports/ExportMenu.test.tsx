import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, test, vi } from "vitest";
import { ExportMenu } from "./ExportMenu";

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

const exported = (overrides: Record<string, unknown> = {}) => ({
  id: 7,
  kind: "skills",
  format: "xlsx",
  department: 3,
  params: {},
  status: "queued",
  message: "",
  job: 41,
  filename: "skills-cs-7.xlsx",
  meta: {},
  created_at: "2026-12-16T18:04:11Z",
  finished_at: null,
  version: 1,
  ...overrides,
});

const job = (overrides: Record<string, unknown> = {}) => ({
  id: 41,
  kind: "exports.build",
  status: "succeeded",
  progress: 100,
  message: "",
  department: 3,
  created_at: "2026-12-16T18:04:11Z",
  finished_at: "2026-12-16T18:04:12Z",
  ...overrides,
});

const READY = exported({ status: "ready", finished_at: "2026-12-16T18:04:12Z" });

const renderMenu = (props: Partial<Parameters<typeof ExportMenu>[0]> = {}) =>
  render(<ExportMenu kind="skills" formats={["xlsx", "csv", "pdf"]} department={3} {...props} />);

const postInit = (mock: ReturnType<typeof stubApi>) => mock.mock.calls.find(([, i]) => i?.method === "POST")?.[1];

afterEach(() => vi.unstubAllGlobals());

describe("ExportMenu", () => {
  test("labels the group and shows one button per format", () => {
    renderMenu();

    const group = screen.getByRole("group", { name: "Export" });
    expect(within(group).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "Excel (.xlsx)",
      "CSV (.csv)",
      "PDF (.pdf)",
    ]);
  });

  test("posts kind, format, department and params", async () => {
    const mock = stubApi({
      "POST /api/v2/exports": () => json(exported({ format: "csv" }), 202),
      "GET /api/v2/jobs/41": () => json(job({ status: "running", progress: 10 })),
    });
    renderMenu({ params: { limit: 5 } });

    await userEvent.click(screen.getByRole("button", { name: "CSV (.csv)" }));

    await screen.findByText(/Job: running/);
    const init = postInit(mock);
    expect(JSON.parse(String(init?.body))).toEqual({
      kind: "skills",
      format: "csv",
      department: 3,
      params: { limit: 5 },
    });
  });

  test("sends empty params when none are given", async () => {
    const mock = stubApi({
      "POST /api/v2/exports": () => json(exported(), 202),
      "GET /api/v2/jobs/41": () => json(job({ status: "running" })),
    });
    renderMenu();

    await userEvent.click(screen.getByRole("button", { name: "Excel (.xlsx)" }));

    await screen.findByText(/Job: running/);
    const init = postInit(mock);
    expect(JSON.parse(String(init?.body)).params).toEqual({});
  });

  test("disables every format while an export is in progress", async () => {
    stubApi({
      "POST /api/v2/exports": () => json(exported(), 202),
      "GET /api/v2/jobs/41": () => json(job({ status: "running" })),
    });
    renderMenu();

    await userEvent.click(screen.getByRole("button", { name: "Excel (.xlsx)" }));

    await screen.findByText(/Job: running/);
    for (const name of ["Excel (.xlsx)", "CSV (.csv)", "PDF (.pdf)"]) {
      expect((screen.getByRole("button", { name }) as HTMLButtonElement).disabled).toBe(true);
    }
  });

  test("follows the job, fetches the export and links the download", async () => {
    const mock = stubApi({
      "POST /api/v2/exports": () => json(exported(), 202),
      "GET /api/v2/jobs/41": () => json(job()),
      "GET /api/v2/exports/7": () => json(READY),
    });
    renderMenu();

    await userEvent.click(screen.getByRole("button", { name: "Excel (.xlsx)" }));

    const link = (await screen.findByRole("link", { name: /skills-cs-7\.xlsx/ })) as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe("/api/v2/exports/7/file");
    expect(link.textContent).toBe("Download skills-cs-7.xlsx");
    expect(mock.mock.calls.filter(([u]) => String(u) === "/api/v2/exports/7")).toHaveLength(1);
    // Buttons are usable again once the file is ready.
    await waitFor(() =>
      expect((screen.getByRole("button", { name: "CSV (.csv)" }) as HTMLButtonElement).disabled).toBe(false),
    );
  });

  test("shows the message of a failed job and no link", async () => {
    stubApi({
      "POST /api/v2/exports": () => json(exported(), 202),
      "GET /api/v2/jobs/41": () => json(job({ status: "failed", message: "Renderer crashed" })),
    });
    renderMenu();

    await userEvent.click(screen.getByRole("button", { name: "Excel (.xlsx)" }));

    await screen.findByText(/Renderer crashed/);
    expect(screen.queryByRole("link")).toBeNull();
    await waitFor(() =>
      expect((screen.getByRole("button", { name: "CSV (.csv)" }) as HTMLButtonElement).disabled).toBe(false),
    );
  });

  test("shows an API error such as invalid_format", async () => {
    stubApi({
      "POST /api/v2/exports": () =>
        json({ error: { code: "invalid_format", message: "Format not supported." } }, 400),
    });
    renderMenu();

    await userEvent.click(screen.getByRole("button", { name: "PDF (.pdf)" }));

    expect((await screen.findByRole("alert")).textContent).toContain("Format not supported.");
    expect((screen.getByRole("button", { name: "PDF (.pdf)" }) as HTMLButtonElement).disabled).toBe(false);
  });

  test("ignores a late reply after the department changes", async () => {
    let reply: (r: Response) => void = () => {};
    stubApi({
      "POST /api/v2/exports": () => new Promise<Response>((resolve) => (reply = resolve)),
      "GET /api/v2/jobs/41": () => json(job({ status: "running" })),
    });
    const { rerender } = renderMenu();

    await userEvent.click(screen.getByRole("button", { name: "Excel (.xlsx)" }));
    rerender(<ExportMenu kind="skills" formats={["xlsx"]} department={4} />);
    reply(json(exported(), 202));

    await waitFor(() =>
      expect((screen.getByRole("button", { name: "Excel (.xlsx)" }) as HTMLButtonElement).disabled).toBe(false),
    );
    expect(screen.queryByText(/Job:/)).toBeNull();
  });

  test("ignores a late reply after unmount", async () => {
    let reply: (r: Response) => void = () => {};
    const mock = stubApi({
      "POST /api/v2/exports": () => new Promise<Response>((resolve) => (reply = resolve)),
    });
    const { unmount } = renderMenu();

    await userEvent.click(screen.getByRole("button", { name: "Excel (.xlsx)" }));
    unmount();
    reply(json(exported(), 202));
    await new Promise((r) => setTimeout(r, 20));

    // Only the POST (and csrf) went out; no job was followed.
    expect(mock.mock.calls.filter(([u]) => String(u).includes("/jobs/"))).toHaveLength(0);
  });

  describe("a new item identified by params", () => {
    const ITEM_1 = { version_id: 1 };
    const ITEM_2 = { version_id: 2 };
    const menu = (params: Record<string, unknown>) => (
      <ExportMenu kind="skills" formats={["xlsx", "csv"]} department={3} params={params} />
    );
    const xlsx = () => screen.getByRole("button", { name: "Excel (.xlsx)" }) as HTMLButtonElement;
    const settle = () => new Promise((r) => setTimeout(r, 30));

    test("ignores the reply to a POST made for the previous item", async () => {
      let reply: (r: Response) => void = () => {};
      const mock = stubApi({
        "POST /api/v2/exports": () => new Promise<Response>((resolve) => (reply = resolve)),
        "GET /api/v2/jobs/41": () => json(job()),
        "GET /api/v2/exports/7": () => json(READY),
      });
      const { rerender } = render(menu(ITEM_1));

      await userEvent.click(xlsx());
      rerender(menu(ITEM_2));
      reply(json(exported({ params: ITEM_1 }), 202));
      await settle();

      expect(screen.queryByRole("link")).toBeNull();
      expect(screen.queryByText(/Job:/)).toBeNull();
      expect(xlsx().disabled).toBe(false);
      expect(mock.mock.calls.filter(([u]) => String(u).includes("/jobs/"))).toHaveLength(0);
    });

    test("drops the job and download of the previous item when it finishes after the switch", async () => {
      let finish: (r: Response) => void = () => {};
      const mock = stubApi({
        "POST /api/v2/exports": () => json(exported(), 202),
        "GET /api/v2/jobs/41": () => json(job({ status: "running" })),
        "GET /api/v2/exports/7": () => new Promise<Response>((resolve) => (finish = resolve)),
      });
      const { rerender } = render(menu(ITEM_1));
      await userEvent.click(xlsx());
      await screen.findByText(/Job: running/);

      rerender(menu(ITEM_2));
      finish(json(READY));
      await settle();

      expect(screen.queryByText(/Job:/)).toBeNull();
      expect(screen.queryByRole("link")).toBeNull();
      expect(xlsx().disabled).toBe(false);
      // The old job is no longer followed.
      const polls = mock.mock.calls.filter(([u]) => String(u) === "/api/v2/jobs/41").length;
      await new Promise((r) => setTimeout(r, 50));
      expect(mock.mock.calls.filter(([u]) => String(u) === "/api/v2/jobs/41")).toHaveLength(polls);
    });

    test("clears the download link of the previous item", async () => {
      stubApi({
        "POST /api/v2/exports": () => json(exported(), 202),
        "GET /api/v2/jobs/41": () => json(job()),
        "GET /api/v2/exports/7": () => json(READY),
      });
      const { rerender } = render(menu(ITEM_1));
      await userEvent.click(xlsx());
      await screen.findByRole("link", { name: /skills-cs-7\.xlsx/ });

      rerender(menu(ITEM_2));

      expect(screen.queryByRole("link")).toBeNull();
      expect(screen.queryByText(/Job:/)).toBeNull();
    });

    test("clears an error of a failed follow-up request for the previous item", async () => {
      stubApi({
        "POST /api/v2/exports": () => json(exported(), 202),
        "GET /api/v2/jobs/41": () => json(job()),
        "GET /api/v2/exports/7": () => json({ error: { code: "server_error", message: "Lookup failed." } }, 500),
      });
      const { rerender } = render(menu(ITEM_1));
      await userEvent.click(xlsx());
      expect((await screen.findByRole("alert")).textContent).toContain("Lookup failed.");

      rerender(menu(ITEM_2));

      expect(screen.queryByRole("alert")).toBeNull();
    });

    test("ignores a failed cancel that returns after the switch", async () => {
      let refuse: (r: Response) => void = () => {};
      stubApi({
        "POST /api/v2/exports": () => json(exported(), 202),
        "GET /api/v2/jobs/41": () => json(job({ status: "running" })),
        "POST /api/v2/jobs/41/cancel": () => new Promise<Response>((resolve) => (refuse = resolve)),
      });
      const { rerender } = render(menu(ITEM_1));
      await userEvent.click(xlsx());
      await userEvent.click(await screen.findByRole("button", { name: "Cancel" }));

      rerender(menu(ITEM_2));
      refuse(json({ error: { code: "conflict", message: "Cannot cancel." } }, 409));
      await settle();

      expect(screen.queryByRole("alert")).toBeNull();
    });

    test("keeps the export when params are a new object with the same values", async () => {
      stubApi({
        "POST /api/v2/exports": () => json(exported(), 202),
        "GET /api/v2/jobs/41": () => json(job()),
        "GET /api/v2/exports/7": () => json(READY),
      });
      const { rerender } = render(menu({ version_id: 1 }));
      await userEvent.click(xlsx());
      await screen.findByRole("link", { name: /skills-cs-7\.xlsx/ });

      rerender(menu({ version_id: 1 }));

      expect(screen.getByRole("link", { name: /skills-cs-7\.xlsx/ })).toBeTruthy();
    });

    test("a change of kind starts over too", async () => {
      stubApi({
        "POST /api/v2/exports": () => json(exported(), 202),
        "GET /api/v2/jobs/41": () => json(job()),
        "GET /api/v2/exports/7": () => json(READY),
      });
      const { rerender } = render(menu(ITEM_1));
      await userEvent.click(xlsx());
      await screen.findByRole("link", { name: /skills-cs-7\.xlsx/ });

      rerender(<ExportMenu kind="coverage" formats={["xlsx"]} department={3} params={ITEM_1} />);

      expect(screen.queryByRole("link")).toBeNull();
    });
  });
});
