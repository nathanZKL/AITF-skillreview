import { vi } from "vitest";

export const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

type Handler = (init?: RequestInit) => Response | Promise<Response>;

/** Routes fetch by "METHOD url"; csrf sets the cookie like the real server. */
export function stubApi(handlers: Record<string, Handler>) {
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

export const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });

/** The coverage list: every row in one response, no pages. */
export const list = (results: unknown[], truncated = false) => ({ count: results.length, results, truncated });

export const deferred = () => {
  let resolve: (r: Response) => void = () => {};
  const promise = new Promise<Response>((r) => (resolve = r));
  return { promise, resolve };
};

export const coverage = (overrides: Record<string, unknown> = {}) => ({
  id: 1,
  skill: { id: 88, key: "pytorch", name: "PyTorch" },
  course: { id: 5, code: "CSCI 4350", title: "Machine Learning" },
  syllabus_id: 12,
  current_syllabus_id: 12,
  status: "covered",
  quote: "Students build networks in PyTorch.",
  assessment_quote: "",
  passage_text: "",
  source: "ai",
  note: "",
  check_again: false,
  out_of_date: false,
  version: 1,
  updated_at: "2026-12-16T18:06:00Z",
  ...overrides,
});

export const bodyOf = (call: [RequestInfo | URL, RequestInit?]) =>
  JSON.parse(String(call[1]?.body)) as Record<string, unknown>;

export const run = (overrides: Record<string, unknown> = {}) => ({
  id: 12,
  department: 3,
  status: "succeeded",
  message: "",
  job: 41,
  source_run: null,
  started_at: "2026-12-16T18:04:11Z",
  finished_at: "2026-12-16T18:09:11Z",
  posting_count: 120,
  source_results: {},
  settings: { weights: { demand: 1, growth: 1, gap: 1, expert: 1 }, thresholds: {}, sources: {}, version: 3 },
  ...overrides,
});
