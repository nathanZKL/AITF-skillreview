import { describe, expect, test, vi } from "vitest";
import { ApiError, VersionConflictError, apiDelete, apiGet, apiPatch, apiPost, apiUpload } from "./client";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

/** Stubs fetch; the csrf endpoint sets the cookie like the real server. */
function stubFetch(respond: (url: string) => Response) {
  const mock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    if (url === "/api/v2/auth/csrf") {
      document.cookie = "csrftoken=tok123; path=/";
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    return Promise.resolve(respond(url));
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

const callAt = (mock: ReturnType<typeof stubFetch>, i: number): [RequestInfo | URL, RequestInit | undefined] => {
  const call = mock.mock.calls[i] as unknown as [RequestInfo | URL, RequestInit | undefined] | undefined;
  if (!call) throw new Error(`no fetch call #${i}`);
  return call;
};
const urls = (mock: ReturnType<typeof stubFetch>) => mock.mock.calls.map(([u]) => String(u));
const headerOf = (init: RequestInit | undefined, name: string) =>
  new Headers(init?.headers).get(name);

describe("apiGet", () => {
  test("fetches path under /api/v2 with same-origin credentials and returns parsed JSON", async () => {
    const mock = stubFetch(() => json({ username: "ada" }));

    const result = await apiGet<{ username: string }>("/auth/me");

    expect(result).toEqual({ username: "ada" });
    expect(mock).toHaveBeenCalledTimes(1);
    const [url, init] = callAt(mock, 0);
    expect(url).toBe("/api/v2/auth/me");
    expect(init?.credentials).toBe("same-origin");
  });

  test("never calls the csrf endpoint and sends no CSRF header", async () => {
    const mock = stubFetch(() => json({}));

    await apiGet("/departments");

    expect(urls(mock)).toEqual(["/api/v2/departments"]);
    expect(headerOf(callAt(mock, 0)[1], "X-CSRFToken")).toBeNull();
  });
});

describe("writes and CSRF", () => {
  test("POST with no cookie calls csrf first, then sends token, JSON body and credentials", async () => {
    const mock = stubFetch(() => json({ ok: true }));

    await apiPost("/auth/login", { username: "ada", password: "pw" });

    expect(urls(mock)).toEqual(["/api/v2/auth/csrf", "/api/v2/auth/login"]);
    const [, csrfInit] = callAt(mock, 0);
    expect(csrfInit?.method ?? "GET").toBe("GET");
    const [, init] = callAt(mock, 1);
    expect(init?.method).toBe("POST");
    expect(init?.credentials).toBe("same-origin");
    expect(headerOf(init, "X-CSRFToken")).toBe("tok123");
    expect(headerOf(init, "Content-Type")).toBe("application/json");
    expect(JSON.parse(String(init?.body))).toEqual({ username: "ada", password: "pw" });
  });

  test("POST with existing cookie skips the csrf call and uses the cookie value", async () => {
    document.cookie = "csrftoken=existing; path=/";
    const mock = stubFetch(() => json({ ok: true }));

    await apiPost("/auth/logout");

    expect(urls(mock)).toEqual(["/api/v2/auth/logout"]);
    expect(headerOf(callAt(mock, 0)[1], "X-CSRFToken")).toBe("existing");
  });

  test("PATCH sends CSRF header, JSON content type and JSON body", async () => {
    document.cookie = "csrftoken=patchtok; path=/";
    const mock = stubFetch(() => json({ id: 1, name: "New" }));

    const result = await apiPatch("/departments/1", { name: "New", version: 2 });

    expect(result).toEqual({ id: 1, name: "New" });
    const [url, init] = callAt(mock, 0);
    expect(url).toBe("/api/v2/departments/1");
    expect(init?.method).toBe("PATCH");
    expect(init?.credentials).toBe("same-origin");
    expect(headerOf(init, "X-CSRFToken")).toBe("patchtok");
    expect(headerOf(init, "Content-Type")).toBe("application/json");
    expect(JSON.parse(String(init?.body))).toEqual({ name: "New", version: 2 });
  });
});

describe("responses", () => {
  test("204 resolves to undefined", async () => {
    document.cookie = "csrftoken=t; path=/";
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(null, { status: 204 }))));

    await expect(apiPost("/auth/logout")).resolves.toBeUndefined();
  });

  test("error body becomes ApiError with status, code, message and details", async () => {
    stubFetch(() =>
      json(
        { error: { code: "invalid_credentials", message: "Wrong username or password.", details: { field: "password" } } },
        400,
      ),
    );

    const err = await apiGet("/x").catch((e: unknown) => e);

    expect(err).toBeInstanceOf(ApiError);
    expect(err).toBeInstanceOf(Error);
    const apiErr = err as ApiError;
    expect(apiErr.status).toBe(400);
    expect(apiErr.code).toBe("invalid_credentials");
    expect(apiErr.message).toBe("Wrong username or password.");
    expect(apiErr.details).toEqual({ field: "password" });
  });

  test("non-JSON error body still throws ApiError with the status", async () => {
    stubFetch(() => new Response("<html>Bad Gateway</html>", { status: 502 }));

    const err = await apiGet("/x").catch((e: unknown) => e);

    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(502);
  });

  test("409 throws VersionConflictError carrying the top-level current", async () => {
    document.cookie = "csrftoken=t; path=/";
    const current = { id: 1, name: "Server copy", version: 3 };
    stubFetch(() =>
      json({ error: { code: "version_conflict", message: "Stale version.", details: {} }, current }, 409),
    );

    const err = await apiPatch("/departments/1", { name: "Mine", version: 2 }).catch((e: unknown) => e);

    expect(err).toBeInstanceOf(VersionConflictError);
    expect(err).toBeInstanceOf(ApiError);
    const conflict = err as VersionConflictError;
    expect(conflict.status).toBe(409);
    expect(conflict.code).toBe("version_conflict");
    expect(conflict.current).toEqual(current);
  });
});

describe("apiUpload and apiDelete", () => {
  test("apiUpload posts the FormData unchanged with CSRF and no Content-Type", async () => {
    document.cookie = "csrftoken=uptok; path=/";
    const mock = stubFetch(() => json({ id: 1 }));
    const form = new FormData();
    form.append("file", new Blob(["x"]), "a.pdf");

    const result = await apiUpload("/syllabi", form);

    expect(result).toEqual({ id: 1 });
    const [url, init] = callAt(mock, 0);
    expect(url).toBe("/api/v2/syllabi");
    expect(init?.method).toBe("POST");
    expect(init?.credentials).toBe("same-origin");
    expect(init?.body).toBe(form);
    expect(headerOf(init, "X-CSRFToken")).toBe("uptok");
    expect(headerOf(init, "Content-Type")).toBeNull();
  });

  test("apiDelete with a body sends DELETE, CSRF, JSON body and Content-Type", async () => {
    document.cookie = "csrftoken=deltok; path=/";
    const mock = stubFetch(() => json({ ok: true }));

    await apiDelete("/syllabi/1", { version: 2 });

    const [url, init] = callAt(mock, 0);
    expect(url).toBe("/api/v2/syllabi/1");
    expect(init?.method).toBe("DELETE");
    expect(headerOf(init, "X-CSRFToken")).toBe("deltok");
    expect(headerOf(init, "Content-Type")).toBe("application/json");
    expect(JSON.parse(String(init?.body))).toEqual({ version: 2 });
  });

  test("apiDelete without a body sends no body and no Content-Type", async () => {
    document.cookie = "csrftoken=deltok; path=/";
    const mock = stubFetch(() => new Response(null, { status: 204 }));

    await expect(apiDelete("/syllabi/1")).resolves.toBeUndefined();

    const [, init] = callAt(mock, 0);
    expect(init?.method).toBe("DELETE");
    expect(headerOf(init, "X-CSRFToken")).toBe("deltok");
    expect(init?.body ?? null).toBeNull();
    expect(headerOf(init, "Content-Type")).toBeNull();
  });
});
