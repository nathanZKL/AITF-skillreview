import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, test, vi } from "vitest";
import { AuthProvider } from "../../app/auth";
import { SettingsPage } from "./SettingsPage";

const CS = { id: 1, code: "CS", name: "Computer Science" };
const ME = { id: 2, code: "ME", name: "Mechanics" };

const me = (departments: (typeof CS)[]) => ({
  username: "ada",
  name: "Ada Lovelace",
  role: "faculty",
  departments,
});

const settingsFor = (
  department: number,
  weights: Record<string, number>,
  version: number,
) => ({ department, weights, thresholds: {}, sources: {}, version });

const CS_WEIGHTS = { demand: 0.4, growth: 0.2, gap: 0.3, expert: 0.1 };
const ME_WEIGHTS = { demand: 0.1, growth: 0.1, gap: 0.1, expert: 0.7 };

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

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

const patches = (mock: ReturnType<typeof stubApi>, url: string) =>
  mock.mock.calls.filter(([u, init]) => String(u) === url && init?.method === "PATCH");

const sentBody = (call: [RequestInfo | URL, RequestInit?]) =>
  JSON.parse(String(call[1]?.body)) as unknown;

const renderPage = () =>
  render(
    <AuthProvider>
      <MemoryRouter initialEntries={["/settings"]}>
        <SettingsPage />
      </MemoryRouter>
    </AuthProvider>,
  );

const field = (label: string) => screen.getByLabelText(label) as HTMLInputElement;

async function setNumber(user: ReturnType<typeof userEvent.setup>, label: string, value: string) {
  const input = field(label);
  await user.clear(input);
  await user.type(input, value);
}

const waitForWeights = (weights: Record<string, number>) =>
  waitFor(() => {
    expect(field("Demand").value).toBe(String(weights.demand));
    expect(field("Growth").value).toBe(String(weights.growth));
    expect(field("Gap").value).toBe(String(weights.gap));
    expect(field("Expert").value).toBe(String(weights.expert));
  });

const SETTINGS_1 = "/api/v2/departments/1/settings";
const SETTINGS_2 = "/api/v2/departments/2/settings";

describe("SettingsPage", () => {
  test("loads the first department's weights and shows no selector for one department", async () => {
    stubApi({
      "GET /api/v2/auth/me": () => json(me([CS])),
      [`GET ${SETTINGS_1}`]: () => json(settingsFor(1, CS_WEIGHTS, 1)),
    });

    renderPage();

    await waitForWeights(CS_WEIGHTS);
    expect(screen.queryByLabelText("Department")).toBeNull();
    expect(screen.getByRole("button", { name: "Save" })).toBeTruthy();
  });

  test("a user with two departments can switch and load the other department's settings", async () => {
    const user = userEvent.setup();
    const mock = stubApi({
      "GET /api/v2/auth/me": () => json(me([CS, ME])),
      [`GET ${SETTINGS_1}`]: () => json(settingsFor(1, CS_WEIGHTS, 1)),
      [`GET ${SETTINGS_2}`]: () => json(settingsFor(2, ME_WEIGHTS, 7)),
    });

    renderPage();
    await waitForWeights(CS_WEIGHTS);

    const select = screen.getByLabelText("Department");
    expect(select.tagName).toBe("SELECT");
    await user.selectOptions(select, screen.getByRole("option", { name: /Mechanics/ }));

    await waitForWeights(ME_WEIGHTS);
    const urls = mock.mock.calls.map(([u]) => String(u));
    expect(urls).toContain(SETTINGS_2);
    expect(urls).not.toContain("/api/v2/departments");
  });

  test("Save patches the version and weights with the CSRF header, reports success, and reuses the returned version", async () => {
    const user = userEvent.setup();
    const saved = { demand: 0.25, growth: 0.25, gap: 0.25, expert: 0.25 };
    const mock = stubApi({
      "GET /api/v2/auth/me": () => json(me([CS])),
      [`GET ${SETTINGS_1}`]: () => json(settingsFor(1, CS_WEIGHTS, 1)),
      [`PATCH ${SETTINGS_1}`]: () => json(settingsFor(1, saved, 2)),
    });
    renderPage();
    await waitForWeights(CS_WEIGHTS);

    await setNumber(user, "Demand", "0.25");
    await setNumber(user, "Growth", "0.25");
    await setNumber(user, "Gap", "0.25");
    await setNumber(user, "Expert", "0.25");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect((await screen.findByRole("status")).textContent).toContain("Settings saved.");
    const [first] = patches(mock, SETTINGS_1);
    expect(new Headers(first[1]?.headers).get("X-CSRFToken")).toBe("tok123");
    expect(sentBody(first)).toEqual({ version: 1, weights: saved });

    await setNumber(user, "Expert", "0.25");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches(mock, SETTINGS_1)).toHaveLength(2));
    expect(sentBody(patches(mock, SETTINGS_1)[1])).toEqual({ version: 2, weights: saved });
  });

  test("a 400 shows the server's message in an alert and the page does not pre-check the sum", async () => {
    const user = userEvent.setup();
    const message = "weights must sum to 1.0.";
    const mock = stubApi({
      "GET /api/v2/auth/me": () => json(me([CS])),
      [`GET ${SETTINGS_1}`]: () => json(settingsFor(1, CS_WEIGHTS, 1)),
      [`PATCH ${SETTINGS_1}`]: () =>
        // The real server puts field errors in details and a generic message on top.
        json(
          { error: { code: "invalid", message: "Invalid request.", details: { weights: [message] } } },
          400,
        ),
    });
    renderPage();
    await waitForWeights(CS_WEIGHTS);

    await setNumber(user, "Demand", "0.9");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect((await screen.findByRole("alert")).textContent).toContain(message);
    expect(patches(mock, SETTINGS_1)).toHaveLength(1);
    expect(sentBody(patches(mock, SETTINGS_1)[0])).toEqual({
      version: 1,
      weights: { ...CS_WEIGHTS, demand: 0.9 },
    });
    expect(screen.queryByRole("status")).toBeNull();
    expect(field("Demand").value).toBe("0.9");
  });

  test("a 409 keeps the typed values, offers Reload, and Reload loads the current server values", async () => {
    const user = userEvent.setup();
    const theirs = { demand: 0.1, growth: 0.1, gap: 0.1, expert: 0.7 };
    let server = settingsFor(1, CS_WEIGHTS, 1);
    const mock = stubApi({
      "GET /api/v2/auth/me": () => json(me([CS])),
      [`GET ${SETTINGS_1}`]: () => json(server),
      [`PATCH ${SETTINGS_1}`]: (init) => {
        const { version } = JSON.parse(String(init?.body)) as { version: number };
        if (version === 1) {
          server = settingsFor(1, theirs, 5);
          return json(
            {
              error: { code: "version_conflict", message: "The item has changed.", details: {} },
              current: server,
            },
            409,
          );
        }
        return json(settingsFor(1, theirs, version + 1));
      },
    });
    renderPage();
    await waitForWeights(CS_WEIGHTS);

    await setNumber(user, "Demand", "0.5");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect((await screen.findByRole("alert")).textContent).toMatch(
      /another person changed these settings/i,
    );
    expect(field("Demand").value).toBe("0.5");

    await user.click(screen.getByRole("button", { name: "Reload" }));

    await waitForWeights(theirs);
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());

    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches(mock, SETTINGS_1)).toHaveLength(2));
    expect(sentBody(patches(mock, SETTINGS_1)[1])).toEqual({ version: 5, weights: theirs });
  });

  test.each([
    ["success", () => json(settingsFor(1, CS_WEIGHTS, 2))],
    [
      "conflict",
      () =>
        json(
          {
            error: { code: "version_conflict", message: "Changed.", details: {} },
            current: settingsFor(1, CS_WEIGHTS, 2),
          },
          409,
        ),
    ],
    [
      "error",
      () => json({ error: { code: "invalid", message: "Invalid request.", details: {} } }, 400),
    ],
  ])("a CS save %s arriving after switching to ME is ignored", async (_, response) => {
    const user = userEvent.setup();
    let finishCsSave: (res: Response) => void = () => {};
    const mock = stubApi({
      "GET /api/v2/auth/me": () => json(me([CS, ME])),
      [`GET ${SETTINGS_1}`]: () => json(settingsFor(1, CS_WEIGHTS, 1)),
      [`GET ${SETTINGS_2}`]: () => json(settingsFor(2, ME_WEIGHTS, 1)),
      [`PATCH ${SETTINGS_1}`]: () =>
        new Promise<Response>((resolve) => {
          finishCsSave = resolve;
        }),
      [`PATCH ${SETTINGS_2}`]: () => json(settingsFor(2, ME_WEIGHTS, 2)),
    });
    renderPage();
    await waitForWeights(CS_WEIGHTS);

    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches(mock, SETTINGS_1)).toHaveLength(1));
    await user.selectOptions(
      screen.getByLabelText("Department"),
      screen.getByRole("option", { name: /Mechanics/ }),
    );
    await waitForWeights(ME_WEIGHTS);
    await act(async () => finishCsSave(response()));

    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches(mock, SETTINGS_2)).toHaveLength(1));
    expect(sentBody(patches(mock, SETTINGS_2)[0])).toEqual({ version: 1, weights: ME_WEIGHTS });
  });
});
