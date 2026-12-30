import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, test, vi } from "vitest";
import { App } from "./App";

const me = {
  username: "ada",
  name: "Ada Lovelace",
  role: "faculty",
  departments: [
    { id: 3, code: "CS", name: "Computer Science" },
    { id: 4, code: "ME", name: "Mechanics" },
  ],
};

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

/** Signed in; every other GET is an empty page, writes succeed with 204. */
function stubSignedIn() {
  const mock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/v2/auth/csrf") {
      document.cookie = "csrftoken=tok123; path=/";
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    if (url === "/api/v2/auth/me") return Promise.resolve(json(me));
    if ((init?.method ?? "GET") !== "GET") return Promise.resolve(new Response(null, { status: 204 }));
    return Promise.resolve(json({ count: 0, next: null, previous: null, results: [] }));
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

async function renderAt(path: string) {
  const mock = stubSignedIn();
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
  const nav = await screen.findByRole("navigation", { name: "Main" });
  return { mock, nav };
}

const LINKS: [string, string][] = [
  ["Home", "/"],
  ["Syllabi", "/syllabi"],
  ["Skills", "/skills"],
  ["Specializations", "/specializations"],
  ["Content", "/content"],
  ["Delivery", "/delivery"],
  ["Exports", "/exports"],
  ["History", "/history"],
  ["Settings", "/settings"],
];

describe("AppShell", () => {
  test.each(LINKS)("the Main navigation links %s to %s", async (name, href) => {
    const { nav } = await renderAt("/syllabi");
    expect(within(nav).getByRole("link", { name }).getAttribute("href")).toBe(href);
  });

  test("shows the group headings", async () => {
    const { nav } = await renderAt("/syllabi");
    for (const heading of ["Evidence", "Specializations", "Content", "Delivery", "Records"]) {
      expect(within(nav).getAllByText(heading).length).toBeGreaterThan(0);
    }
  });

  test("marks the current page link with aria-current=page", async () => {
    const { nav } = await renderAt("/syllabi");
    expect(within(nav).getByRole("link", { name: "Syllabi" }).getAttribute("aria-current")).toBe("page");
    expect(within(nav).getByRole("link", { name: "Skills" }).getAttribute("aria-current")).toBeNull();
  });

  test("nav links carry the department from the URL", async () => {
    const { nav } = await renderAt("/syllabi?department=4");
    expect(within(nav).getByRole("link", { name: "Skills" }).getAttribute("href")).toBe("/skills?department=4");
    expect(within(nav).getByRole("link", { name: "Settings" }).getAttribute("href")).toBe("/settings?department=4");
  });

  test("shows the user's name and Sign out posts to logout", async () => {
    const { mock, nav } = await renderAt("/syllabi");
    expect(within(nav).getByText("Ada Lovelace")).toBeTruthy();

    await userEvent.setup().click(within(nav).getByRole("button", { name: "Sign out" }));

    await waitFor(() =>
      expect(mock.mock.calls.some(([u, i]) => String(u) === "/api/v2/auth/logout" && i?.method === "POST")).toBe(true),
    );
  });

  test.each(["/syllabi", "/specializations", "/specializations/5", "/content", "/content/7", "/delivery", "/exports", "/history"])(
    "%s renders inside the shell with an h1",
    async (path) => {
      const { nav } = await renderAt(path);
      expect(nav).toBeTruthy();
      expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
      expect(screen.getAllByRole("main")).toHaveLength(1);
    },
  );

  test("an unknown path shows Page not found inside the shell", async () => {
    const { nav } = await renderAt("/no/such/page");
    expect(nav).toBeTruthy();
    expect(await screen.findByText("Page not found")).toBeTruthy();
  });
});
