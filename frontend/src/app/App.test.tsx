import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, test, vi } from "vitest";
import { App } from "./App";

const me = {
  username: "ada",
  name: "Ada Lovelace",
  role: "faculty",
  departments: [{ id: 1, code: "CS", name: "Computer Science" }],
};

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

const settings = () =>
  json({
    department: 1,
    weights: { demand: 0.4, growth: 0.2, gap: 0.3, expert: 0.1 },
    thresholds: {},
    sources: {},
    version: 1,
  });

const signedOut = () => json({ error: { code: "not_authenticated", message: "Sign in." } }, 401);

type Handler = (url: string, init?: RequestInit) => Response;

/** Routes fetch by URL; csrf sets the cookie like the real server. */
function stubApi(handlers: Record<string, Handler>) {
  const mock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/v2/auth/csrf") {
      document.cookie = "csrftoken=tok123; path=/";
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    const handler = handlers[url];
    if (!handler) throw new Error(`unexpected fetch ${url}`);
    return Promise.resolve(handler(url, init));
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

const renderAt = (path: string) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );

describe("App routing and sign-in", () => {
  test("signed-out user on /settings is redirected to the sign-in screen", async () => {
    stubApi({ "/api/v2/auth/me": signedOut });

    renderAt("/settings");

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.getByLabelText("Username")).toBeTruthy();
    expect(screen.getByLabelText("Password")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Settings" })).toBeNull();
  });

  test("wrong password shows the server message in an alert and stays on sign-in", async () => {
    const user = userEvent.setup();
    stubApi({
      "/api/v2/auth/me": signedOut,
      "/api/v2/auth/login": () =>
        json({ error: { code: "invalid_credentials", message: "Wrong username or password." } }, 400),
    });
    renderAt("/settings");

    await user.type(await screen.findByLabelText("Username"), "ada");
    await user.type(screen.getByLabelText("Password"), "nope");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect((await screen.findByRole("alert")).textContent).toContain("Wrong username or password.");
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Departments" })).toBeNull();
  });

  test("successful sign-in posts credentials and lands on home with the user's departments", async () => {
    const user = userEvent.setup();
    const mock = stubApi({
      "/api/v2/auth/me": signedOut,
      "/api/v2/auth/login": () => json(me),
    });
    renderAt("/settings");

    await user.type(await screen.findByLabelText("Username"), "ada");
    await user.type(screen.getByLabelText("Password"), "correct horse");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("heading", { name: "Departments" })).toBeTruthy();
    expect(screen.getByText("Computer Science")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();

    const calls = mock.mock.calls.map(([u]) => String(u));
    expect(calls.indexOf("/api/v2/auth/csrf")).toBeGreaterThan(-1);
    expect(calls.indexOf("/api/v2/auth/csrf")).toBeLessThan(calls.indexOf("/api/v2/auth/login"));
    const login = mock.mock.calls.find(([u]) => String(u) === "/api/v2/auth/login");
    if (!login) throw new Error("login not fetched");
    expect(login[1]?.method).toBe("POST");
    expect(new Headers(login[1]?.headers).get("X-CSRFToken")).toBe("tok123");
    expect(JSON.parse(String(login[1]?.body))).toEqual({ username: "ada", password: "correct horse" });
  });

  test("signed-in user on /settings sees the Settings heading", async () => {
    stubApi({
      "/api/v2/auth/me": () => json(me),
      "/api/v2/departments/1/settings": settings,
    });

    renderAt("/settings");

    expect(await screen.findByRole("heading", { name: "Settings" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
  });

  test("a 503 from /auth/me shows an alert, not the sign-in screen, and retry recovers", async () => {
    const user = userEvent.setup();
    let calls = 0;
    stubApi({
      "/api/v2/auth/me": () =>
        ++calls === 1 ? new Response("<html>down</html>", { status: 503 }) : json(me),
      "/api/v2/departments/1/settings": settings,
    });
    renderAt("/settings");

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();

    await user.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByRole("heading", { name: "Settings" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("a network error on /auth/me shows an alert, not the sign-in screen", async () => {
    stubApi({
      "/api/v2/auth/me": () => {
        throw new TypeError("Failed to fetch");
      },
    });
    renderAt("/settings");

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
  });

  test("signed-in user on / sees Departments with their department names", async () => {
    stubApi({ "/api/v2/auth/me": () => json(me) });

    renderAt("/");

    expect(await screen.findByRole("heading", { name: "Departments" })).toBeTruthy();
    expect(screen.getByText("Computer Science")).toBeTruthy();
  });

  test("signed-out user on /skills is redirected to the sign-in screen", async () => {
    stubApi({ "/api/v2/auth/me": signedOut });

    renderAt("/skills");

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Skills" })).toBeNull();
  });

  test("the home page links to /skills", async () => {
    stubApi({ "/api/v2/auth/me": () => json(me) });

    renderAt("/");

    const link = within(await screen.findByRole("main")).getByRole("link", { name: "Skills" });
    expect(link.getAttribute("href")).toBe("/skills");
  });

  test("signed-in user on /skills sees the Skills heading", async () => {
    const empty = () => json({ count: 0, next: null, previous: null, results: [] });
    stubApi({
      "/api/v2/auth/me": () => json(me),
      "/api/v2/skills?department=1": empty,
      "/api/v2/runs?department=1": empty,
    });

    renderAt("/skills");

    expect(await screen.findByRole("heading", { name: "Skills" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
  });
});
