const BASE = "/api/v2";

export type Me = {
  username: string;
  name: string;
  role: "faculty" | "admin";
  departments: { id: number; code: string; name: string }[];
};

export class ApiError extends Error {
  status: number;
  code: string;
  details: unknown;

  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export class VersionConflictError extends ApiError {
  current: unknown;

  constructor(code: string, message: string, details: unknown, current: unknown) {
    super(409, code, message, details);
    this.name = "VersionConflictError";
    this.current = current;
  }
}

const readCookie = (name: string) =>
  document.cookie
    .split("; ")
    .find((c) => c.startsWith(`${name}=`))
    ?.slice(name.length + 1);

async function toError(res: Response): Promise<ApiError> {
  // Non-JSON bodies (e.g. a proxy's HTML error page) fall back to the status.
  const body = await res.json().catch(() => undefined);
  const err = body?.error;
  const code = typeof err?.code === "string" ? err.code : `http_${res.status}`;
  const message =
    typeof err?.message === "string" ? err.message : res.statusText || "Request failed.";
  return res.status === 409
    ? new VersionConflictError(code, message, err?.details, body?.current)
    : new ApiError(res.status, code, message, err?.details);
}

async function request<T>(path: string, init: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, { ...init, credentials: "same-origin" });
  if (!res.ok) throw await toError(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

async function write<T>(method: string, path: string, body?: unknown): Promise<T> {
  let token = readCookie("csrftoken");
  if (!token) {
    await fetch(`${BASE}/auth/csrf`, { credentials: "same-origin" });
    token = readCookie("csrftoken");
  }
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) headers["X-CSRFToken"] = token;
  return request<T>(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export const apiGet = <T>(path: string) => request<T>(path, {});
export const apiPost = <T>(path: string, body?: unknown) => write<T>("POST", path, body);
export const apiPatch = <T>(path: string, body: unknown) => write<T>("PATCH", path, body);
