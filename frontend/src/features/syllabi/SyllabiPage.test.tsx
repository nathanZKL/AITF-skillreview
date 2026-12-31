import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { POLL_MS } from "../../api/useJob";
import { AuthProvider } from "../../app/auth";
import { SyllabiPage } from "./SyllabiPage";
import type { Syllabus, SyllabusDetail } from "./types";

const CS = { id: 3, code: "CS", name: "Computer Science" };
const USER = { username: "ada", name: "Ada Lovelace", role: "faculty", departments: [CS] };

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const apiError = (status: number, code: string, message: string, extra: object = {}) =>
  json({ error: { code, message, details: {} }, ...extra }, status);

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
type Mock = ReturnType<typeof stubApi>;
const calls = (mock: Mock, method: string, url: string) =>
  mock.mock.calls.filter(([u, init]) => String(u) === url && (init?.method ?? "GET") === method);
const body = (call: unknown[]) => JSON.parse(String((call[1] as RequestInit).body));

const renderPage = () =>
  render(
    <AuthProvider>
      <MemoryRouter initialEntries={["/syllabi"]}>
        <SyllabiPage />
      </MemoryRouter>
    </AuthProvider>,
  );

const LIST = "/api/v2/syllabi?department=3";
const COURSES = "/api/v2/courses?department=3";
const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });

const syllabus = (o: Partial<Syllabus> = {}): Syllabus => ({
  id: 7,
  department: 3,
  course: { id: 1, code: "CSCI 1301", title: "Intro" },
  filename: "intro.pdf",
  term: "2025-fall",
  sha256: "a".repeat(64),
  size: 1000,
  status: "indexed",
  message: "",
  is_current: true,
  uploaded_by: "Ada Lovelace",
  uploaded_at: "2026-12-01T10:00:00Z",
  job: null,
  passage_count: 4,
  version: 2,
  ...o,
});
const NEEDS = syllabus({ id: 8, filename: "mystery.docx", course: null, status: "needs_course", is_current: false, version: 5, term: "" });
const FAILED = syllabus({ id: 9, filename: "broken.odt", status: "failed", message: "Embedding service unavailable", is_current: false, version: 3 });
const detail = (s: Syllabus, text = "Week 1\nWeek 2"): SyllabusDetail => ({ ...s, text });

const COURSE_LIST = [
  { id: 1, department: 3, code: "CSCI 1301", title: "Intro", version: 1 },
  { id: 2, department: 3, code: "CSCI 2720", title: "Data Structures", version: 1 },
];

function scene(list: Syllabus[], extra: Record<string, Handler> = {}) {
  const s = { list };
  const mock = stubApi({
    "GET /api/v2/auth/me": () => json(USER),
    [`GET ${LIST}`]: () => json(page(s.list)),
    [`GET ${COURSES}`]: () => json(COURSE_LIST),
    ...extra,
  });
  return { s, mock };
}

const file = (name: string, size?: number) => {
  const f = new File(["x"], name);
  if (size !== undefined) Object.defineProperty(f, "size", { value: size });
  return f;
};
const row = (name: string) => screen.getByRole("row", { name: new RegExp(name) });

describe("uploading", () => {
  test("shows a status per file: rejected type, oversize, duplicate, server error, uploaded", async () => {
    const user = userEvent.setup({ applyAccept: false });
    const known = syllabus();
    const { mock } = scene([known], {
      "POST /api/v2/syllabi": (init) => {
        const f = (init?.body as FormData).get("file") as File;
        // An older duplicate that is not on the loaded page.
        if (f.name === "dup.pdf") return json({ ...syllabus({ id: 99 }), duplicate: true }, 200);
        if (f.name === "bad.pdf") return apiError(400, "file_content_mismatch", "The file content does not look like a PDF.");
        return json({ ...syllabus({ id: 20, filename: f.name, status: "uploaded", job: 5 }), duplicate: false }, 201);
      },
      "GET /api/v2/jobs/5": () => json({ id: 5, kind: "syllabus.index", status: "running", progress: 10, message: "", department: 3, created_at: "x", finished_at: null }),
    });
    renderPage();
    await screen.findByText("intro.pdf");
    const input = screen.getByLabelText(/Syllabus files/);
    expect(input.getAttribute("accept")).toBe(".pdf,.docx,.odt,.doc");
    expect(input.hasAttribute("multiple")).toBe(true);

    await user.upload(input, [file("notes.txt"), file("huge.pdf", 26 * 1024 * 1024), file("dup.pdf"), file("bad.pdf"), file("new.docx"), file("old.doc")]);
    await user.click(screen.getByRole("button", { name: "Upload" }));

    const status = screen.getByRole("status", { name: "Upload status" });
    await waitFor(() => expect(within(status).getByText(/new.docx/).textContent).toMatch(/uploaded$/i));
    expect(within(status).getByText(/notes.txt/).textContent).toMatch(/\.pdf, \.docx, \.odt or \.doc/);
    expect(within(status).getByText(/huge.pdf/).textContent).toMatch(/25 MB/);
    expect(within(status).getByText(/dup.pdf/).textContent).toMatch(/already uploaded/i);
    expect(within(status).getByText(/bad.pdf/).textContent).toMatch(/does not look like a PDF/);
    // Only accepted files are posted, one per request, with the department.
    const posts = calls(mock, "POST", "/api/v2/syllabi");
    const forms = posts.map((c) => c[1]?.body as FormData);
    expect(forms.map((f) => (f.get("file") as File).name)).toEqual(["dup.pdf", "bad.pdf", "new.docx", "old.doc"]);
    expect(forms[0].get("department")).toBe("3");
    // The list is fetched again so the new rows show up.
    await waitFor(() => expect(calls(mock, "GET", LIST).length).toBeGreaterThan(1));
  });
});

describe("list", () => {
  test("shows file, course, term, status, current flag, date and message", async () => {
    scene([syllabus(), NEEDS, FAILED]);
    renderPage();
    const r = await screen.findByRole("row", { name: /intro.pdf/ });
    expect(r.textContent).toMatch(/CSCI 1301/);
    expect(r.textContent).toMatch(/2025-fall/);
    expect(r.textContent).toMatch(/indexed/);
    expect(r.textContent).toMatch(/Current/);
    expect(row("mystery.docx").textContent).toMatch(/No course/);
    expect(row("broken.odt").textContent).toMatch(/Embedding service unavailable/);
  });
});

describe("fixing the course", () => {
  test("picks an existing course and patches with the version", async () => {
    const user = userEvent.setup();
    const { mock } = scene([NEEDS], {
      "PATCH /api/v2/syllabi/8": () => json(detail({ ...NEEDS, status: "uploaded", version: 6 })),
    });
    renderPage();
    await screen.findByText("mystery.docx");
    await user.click(within(row("mystery.docx")).getByRole("button", { name: /Edit/ }));
    await user.selectOptions(await screen.findByLabelText("Course"), "2");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls(mock, "PATCH", "/api/v2/syllabi/8")).toHaveLength(1));
    expect(body(calls(mock, "PATCH", "/api/v2/syllabi/8")[0])).toEqual({ version: 5, course: 2 });
    await waitFor(() => expect(calls(mock, "GET", LIST).length).toBeGreaterThan(1));
  });

  test("creates a new course, then patches with its id and the term", async () => {
    const user = userEvent.setup();
    const { mock } = scene([NEEDS], {
      "POST /api/v2/courses": () => json({ id: 9, department: 3, code: "MATH 2010", title: "Calculus", version: 1 }, 201),
      "PATCH /api/v2/syllabi/8": () => json(detail({ ...NEEDS, version: 6 })),
    });
    renderPage();
    await screen.findByText("mystery.docx");
    await user.click(within(row("mystery.docx")).getByRole("button", { name: /Edit/ }));
    await user.selectOptions(await screen.findByLabelText("Course"), "new");
    await user.type(screen.getByLabelText("Course code"), "math 2010");
    await user.type(screen.getByLabelText("Course title"), "Calculus");
    await user.type(screen.getByLabelText(/Term/), "2026-spring");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls(mock, "PATCH", "/api/v2/syllabi/8")).toHaveLength(1));
    expect(body(calls(mock, "POST", "/api/v2/courses")[0])).toEqual({ department: 3, code: "math 2010", title: "Calculus" });
    expect(body(calls(mock, "PATCH", "/api/v2/syllabi/8")[0])).toEqual({ version: 5, course: 9, term: "2026-spring" });
  });

  test("a 409 shows the conflict notice; Reload shows the other edit and needs a new choice before saving", async () => {
    const user = userEvent.setup();
    const theirs = { id: 3, department: 3, code: "CSCI 3000", title: "Systems", version: 1 };
    let n = 0;
    let reloaded = false;
    const { mock } = scene([NEEDS], {
      [`GET ${COURSES}`]: () => json(reloaded ? [...COURSE_LIST, theirs] : COURSE_LIST),
      "PATCH /api/v2/syllabi/8": () => {
        if (++n > 1) return json(detail({ ...NEEDS, version: 7 }));
        reloaded = true;
        const current = detail({ ...NEEDS, version: 6, course: { id: 3, code: "CSCI 3000", title: "Systems" }, term: "2026-spring" });
        return apiError(409, "version_conflict", "Changed by someone else.", { current });
      },
    });
    renderPage();
    await screen.findByText("mystery.docx");
    await user.click(within(row("mystery.docx")).getByRole("button", { name: /Edit/ }));
    const select = await screen.findByLabelText("Course");
    await user.selectOptions(select, "2");
    await user.click(screen.getByRole("button", { name: "Save" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/Another person changed this syllabus/);
    expect((screen.getByLabelText("Course") as HTMLSelectElement).value).toBe("2");
    await user.click(within(alert).getByRole("button", { name: "Reload" }));
    // The other person's course and term are now on screen, and saving needs a new choice.
    await waitFor(() => expect((screen.getByLabelText("Course") as HTMLSelectElement).value).toBe("3"));
    expect((screen.getByLabelText(/Term/) as HTMLInputElement).value).toBe("2026-spring");
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    await user.selectOptions(screen.getByLabelText("Course"), "2");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls(mock, "PATCH", "/api/v2/syllabi/8")).toHaveLength(2));
    expect(body(calls(mock, "PATCH", "/api/v2/syllabi/8")[1])).toEqual({ version: 6, course: 2 });
  });

  test("shows a server validation message and keeps the dialog open", async () => {
    const user = userEvent.setup();
    scene([NEEDS], { "PATCH /api/v2/syllabi/8": () => apiError(400, "invalid_term", "Term must look like 2025-fall.") });
    renderPage();
    await screen.findByText("mystery.docx");
    await user.click(within(row("mystery.docx")).getByRole("button", { name: /Edit/ }));
    await user.selectOptions(await screen.findByLabelText("Course"), "1");
    await user.type(screen.getByLabelText(/Term/), "fall");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Term must look like/);
    expect(screen.getByRole("dialog")).toBeTruthy();
  });
});

describe("retry and view", () => {
  test("Try again posts the version and reloads", async () => {
    const user = userEvent.setup();
    const { mock } = scene([FAILED], {
      "POST /api/v2/syllabi/9/retry": () => json(detail({ ...FAILED, status: "uploaded", job: 6, version: 4 })),
    });
    renderPage();
    await screen.findByText("broken.odt");
    await user.click(within(row("broken.odt")).getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/syllabi/9/retry")).toHaveLength(1));
    expect(body(calls(mock, "POST", "/api/v2/syllabi/9/retry")[0])).toEqual({ version: 3 });
    await waitFor(() => expect(calls(mock, "GET", LIST).length).toBeGreaterThan(1));
  });

  test("Try again on a stale version shows the conflict notice and Reload refetches the list", async () => {
    const user = userEvent.setup();
    const { mock } = scene([FAILED], {
      "POST /api/v2/syllabi/9/retry": () =>
        apiError(409, "version_conflict", "Changed by someone else.", { current: detail({ ...FAILED, version: 4 }) }),
    });
    renderPage();
    await screen.findByText("broken.odt");
    await user.click(within(row("broken.odt")).getByRole("button", { name: "Try again" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/Another person changed this syllabus/);
    await user.click(within(alert).getByRole("button", { name: "Reload" }));
    await waitFor(() => expect(calls(mock, "GET", LIST).length).toBeGreaterThan(1));
  });

  test("View shows the parsed text and a download link", async () => {
    const user = userEvent.setup();
    scene([syllabus()], { "GET /api/v2/syllabi/7": () => json(detail(syllabus(), "Week 1\nWeek 2")) });
    renderPage();
    await screen.findByText("intro.pdf");
    await user.click(within(row("intro.pdf")).getByRole("button", { name: /View/ }));
    const text = await screen.findByLabelText("Parsed text");
    expect(text.textContent).toBe("Week 1\nWeek 2");
    const link = screen.getByRole("link", { name: /Download/ });
    expect(link.getAttribute("href")).toBe("/api/v2/syllabi/7/file");
  });
});

describe("progress", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  test("a row whose job was cancelled before it started shows failed, its reason and Try again", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const stranded = syllabus({ id: 12, filename: "stranded.pdf", status: "uploaded", job: 6, is_current: false, version: 4 });
    const { mock } = scene([stranded], {
      "GET /api/v2/jobs/6": () =>
        json({ id: 6, kind: "syllabi.index", status: "cancelled", progress: 0, message: "Cancelled", department: 3, created_at: "x", finished_at: "y" }),
      "POST /api/v2/syllabi/12/retry": () => json(detail({ ...stranded, version: 5, job: 7 })),
    });
    renderPage();
    const retry = await screen.findByRole("button", { name: "Try again" });
    const cells = within(row("stranded.pdf"));
    expect(cells.getByText("failed")).toBeTruthy();
    expect(cells.queryByText("uploaded")).toBeNull();
    expect(cells.getByText(/cancelled before it finished/i)).toBeTruthy();
    await user.click(retry);
    await waitFor(() => expect(calls(mock, "POST", "/api/v2/syllabi/12/retry")).toHaveLength(1));
    expect(body(calls(mock, "POST", "/api/v2/syllabi/12/retry")[0])).toEqual({ version: 4 });
  });

  test("a job that succeeded is never shown as failed while the list catches up", async () => {
    const parsing = syllabus({ id: 13, filename: "done.pdf", status: "parsing", job: 8, is_current: false });
    const { mock } = scene([parsing], {
      "GET /api/v2/jobs/8": () =>
        json({ id: 8, kind: "syllabi.index", status: "succeeded", progress: 100, message: "Saving", department: 3, created_at: "x", finished_at: "y" }),
    });
    renderPage();
    await screen.findByText("done.pdf");
    // The job has ended and the list was reloaded, still with the old status.
    await waitFor(() => expect(calls(mock, "GET", LIST).length).toBeGreaterThan(1));
    expect(calls(mock, "GET", "/api/v2/jobs/8").length).toBeGreaterThan(0);
    const cells = within(row("done.pdf"));
    expect(cells.queryByText("failed")).toBeNull();
    expect(cells.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  test("an active job shows progress and the list reloads when it finishes", async () => {
    const parsing = syllabus({ id: 11, filename: "live.pdf", status: "parsing", job: 5, is_current: false });
    let jobStatus = "running";
    const s = { list: [parsing] };
    const { mock } = scene(s.list, {
      [`GET ${LIST}`]: () => json(page(s.list)),
      "GET /api/v2/jobs/5": () =>
        json({ id: 5, kind: "syllabus.index", status: jobStatus, progress: jobStatus === "running" ? 40 : 100, message: "", department: 3, created_at: "x", finished_at: null }),
    });
    renderPage();
    const bar = await screen.findByRole("progressbar", { name: /live.pdf/ });
    expect(bar.getAttribute("value")).toBe("40");
    expect(calls(mock, "GET", LIST)).toHaveLength(1);

    jobStatus = "succeeded";
    s.list = [{ ...parsing, status: "indexed", job: null }];
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS + 100);
    });
    await waitFor(() => expect(calls(mock, "GET", LIST)).toHaveLength(2));
    expect(await screen.findByText("indexed")).toBeTruthy();
  });
});

function deferred() {
  let resolve!: (r: Response) => void;
  const promise = new Promise<Response>((r) => (resolve = r));
  return { promise, resolve };
}
const ME = { id: 4, code: "ME", name: "Mechanical Engineering" };
const TWO = { ...USER, departments: [CS, ME] };
const ME_LIST = "/api/v2/syllabi?department=4";
const switchTo = async (user: ReturnType<typeof userEvent.setup>, id: number) =>
  user.selectOptions(screen.getByLabelText(/Department/), String(id));
const OTHER = syllabus({ id: 14, filename: "other.pdf", course: null, status: "needs_course", term: "", version: 1 });

describe("a pending edit", () => {
  test("a late save of a closed dialog never closes the next one or drops its draft", async () => {
    const user = userEvent.setup();
    const late = deferred();
    scene([NEEDS, OTHER], { "PATCH /api/v2/syllabi/8": () => late.promise });
    renderPage();
    await screen.findByText("mystery.docx");
    await user.click(within(row("mystery.docx")).getByRole("button", { name: /Edit/ }));
    await user.selectOptions(await screen.findByLabelText("Course"), "2");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await user.click(screen.getByRole("button", { name: "Close" }));
    await user.click(within(row("other.pdf")).getByRole("button", { name: /Edit/ }));
    await user.type(screen.getByLabelText(/Term/), "2026-spring");
    await act(async () => late.resolve(json(detail({ ...NEEDS, version: 6 }))));
    const dialog = screen.getByRole("dialog", { name: /other.pdf/ });
    expect((within(dialog).getByLabelText(/Term/) as HTMLInputElement).value).toBe("2026-spring");
    expect(screen.queryByText(/Saved mystery.docx/)).toBeNull();
  });

  test("closing the dialog after the new course was created sends no patch", async () => {
    const user = userEvent.setup();
    const created = deferred();
    const { mock } = scene([NEEDS], {
      "POST /api/v2/courses": () => created.promise,
      "PATCH /api/v2/syllabi/8": () => json(detail({ ...NEEDS, version: 6 })),
    });
    renderPage();
    await screen.findByText("mystery.docx");
    await user.click(within(row("mystery.docx")).getByRole("button", { name: /Edit/ }));
    await user.selectOptions(await screen.findByLabelText("Course"), "new");
    await user.type(screen.getByLabelText("Course code"), "MATH 2010");
    await user.type(screen.getByLabelText("Course title"), "Calculus");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await user.click(screen.getByRole("button", { name: "Close" }));
    await act(async () => created.resolve(json({ id: 9, department: 3, code: "MATH 2010", title: "Calculus", version: 1 }, 201)));
    expect(calls(mock, "PATCH", "/api/v2/syllabi/8")).toHaveLength(0);
  });

  test("a late failure of a closed dialog shows nothing on the next one", async () => {
    const user = userEvent.setup();
    const late = deferred();
    scene([NEEDS, OTHER], { "PATCH /api/v2/syllabi/8": () => late.promise });
    renderPage();
    await screen.findByText("mystery.docx");
    await user.click(within(row("mystery.docx")).getByRole("button", { name: /Edit/ }));
    await user.selectOptions(await screen.findByLabelText("Course"), "2");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await user.click(screen.getByRole("button", { name: "Close" }));
    await user.click(within(row("other.pdf")).getByRole("button", { name: /Edit/ }));
    await act(async () => late.resolve(apiError(409, "version_conflict", "Changed.", { current: detail({ ...NEEDS, version: 6 }) })));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("switching department closes the dialog and its late save changes nothing", async () => {
    const user = userEvent.setup();
    const late = deferred();
    scene([NEEDS], {
      "GET /api/v2/auth/me": () => json(TWO),
      [`GET ${ME_LIST}`]: () => json(page([])),
      "PATCH /api/v2/syllabi/8": () => late.promise,
    });
    renderPage();
    await screen.findByText("mystery.docx");
    await user.click(within(row("mystery.docx")).getByRole("button", { name: /Edit/ }));
    await user.selectOptions(await screen.findByLabelText("Course"), "2");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await switchTo(user, 4);
    await screen.findByText("No syllabi yet.");
    expect(screen.queryByRole("dialog")).toBeNull();
    await act(async () => late.resolve(json(detail({ ...NEEDS, version: 6 }))));
    expect(screen.queryByText(/mystery.docx/)).toBeNull();
  });
});

describe("a pending upload or retry", () => {
  test("switching department drops the upload status and the retry notice of the old one", async () => {
    const user = userEvent.setup({ applyAccept: false });
    const uploaded = deferred();
    const retried = deferred();
    const { mock } = scene([FAILED], {
      "GET /api/v2/auth/me": () => json(TWO),
      [`GET ${ME_LIST}`]: () => json(page([])),
      "POST /api/v2/syllabi": () => uploaded.promise,
      "POST /api/v2/syllabi/9/retry": () => retried.promise,
    });
    renderPage();
    await screen.findByText("broken.odt");
    await user.upload(screen.getByLabelText(/Syllabus files/), [file("cs-one.pdf"), file("cs-two.pdf")]);
    await user.click(screen.getByRole("button", { name: "Upload" }));
    await user.click(within(row("broken.odt")).getByRole("button", { name: "Try again" }));
    await switchTo(user, 4);
    await screen.findByText("No syllabi yet.");
    await act(async () => {
      uploaded.resolve(json({ ...syllabus({ id: 30, filename: "cs-one.pdf", status: "uploaded" }), duplicate: false }, 201));
      retried.resolve(json(detail({ ...FAILED, status: "uploaded", version: 4 })));
    });
    expect(screen.queryByText(/cs-one.pdf|cs-two.pdf/)).toBeNull();
    expect(screen.queryByText(/Trying broken.odt again/)).toBeNull();
    // The rest of the old batch is not sent once its department is left.
    expect(calls(mock, "POST", "/api/v2/syllabi")).toHaveLength(1);
    expect((screen.getByRole("button", { name: "Upload" }) as HTMLButtonElement).disabled).toBe(true);
  });

  test("leaving the page stops the rest of the batch", async () => {
    const user = userEvent.setup({ applyAccept: false });
    const uploaded = deferred();
    const { mock } = scene([], { "POST /api/v2/syllabi": () => uploaded.promise });
    const view = renderPage();
    await screen.findByText("No syllabi yet.");
    await user.upload(screen.getByLabelText(/Syllabus files/), [file("one.pdf"), file("two.pdf")]);
    await user.click(screen.getByRole("button", { name: "Upload" }));
    view.unmount();
    await act(async () => uploaded.resolve(json({ ...syllabus({ id: 30, filename: "one.pdf" }), duplicate: false }, 201)));
    expect(calls(mock, "POST", "/api/v2/syllabi")).toHaveLength(1);
  });

  test("a list refresh that fails after a retry shows the error, not an empty list", async () => {
    const user = userEvent.setup();
    let fail = false;
    scene([FAILED], {
      [`GET ${LIST}`]: () => (fail ? apiError(500, "server_error", "The list could not be loaded.") : json(page([FAILED]))),
      "POST /api/v2/syllabi/9/retry": () => {
        fail = true;
        return json(detail({ ...FAILED, status: "uploaded", version: 4 }));
      },
    });
    renderPage();
    await screen.findByText("broken.odt");
    await user.click(within(row("broken.odt")).getByRole("button", { name: "Try again" }));
    expect((await screen.findByText("The list could not be loaded.")).getAttribute("role")).toBe("alert");
    expect(screen.queryByText("No syllabi yet.")).toBeNull();
  });
});

describe("an open view", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  test("refreshes its text when the job finishes and the syllabus changes", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const parsing = syllabus({ id: 11, filename: "live.pdf", status: "parsing", job: 5, passage_count: 0, version: 2 });
    const done = { ...parsing, status: "indexed" as const, job: null, passage_count: 3, version: 3 };
    let jobStatus = "running";
    const s = { list: [parsing] };
    const { mock } = scene(s.list, {
      [`GET ${LIST}`]: () => json(page(s.list)),
      "GET /api/v2/jobs/5": () =>
        json({ id: 5, kind: "syllabi.index", status: jobStatus, progress: 40, message: "", department: 3, created_at: "x", finished_at: null }),
      "GET /api/v2/syllabi/11": () => json(jobStatus === "running" ? detail(parsing, "") : detail(done, "Week 1 to 15")),
    });
    renderPage();
    await screen.findByRole("progressbar", { name: /live.pdf/ });
    await user.click(within(row("live.pdf")).getByRole("button", { name: /View/ }));
    await screen.findByText("No text was extracted from this file.");

    jobStatus = "succeeded";
    s.list = [done];
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS + 100);
    });
    const dialog = screen.getByRole("dialog");
    await waitFor(() => expect(within(dialog).getByLabelText("Parsed text").textContent).toBe("Week 1 to 15"));
    expect(within(dialog).getByText(/3 passages/)).toBeTruthy();
    expect(calls(mock, "GET", "/api/v2/syllabi/11")).toHaveLength(2);
  });

  test("an old syllabus stays open while its replacement finishes indexing: the skills of its course are read again", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const old = syllabus({ id: 7, filename: "old.pdf", is_current: true });
    const replacement = syllabus({ id: 12, filename: "new.pdf", status: "parsing", job: 5, is_current: false, passage_count: 0, version: 2 });
    let jobStatus = "running";
    const s = { list: [replacement, old] };
    const { mock } = scene(s.list, {
      [`GET ${LIST}`]: () => json(page(s.list)),
      "GET /api/v2/jobs/5": () =>
        json({ id: 5, kind: "syllabi.index", status: jobStatus, progress: 40, message: "", department: 3, created_at: "x", finished_at: null }),
      "GET /api/v2/syllabi/7": () => json(detail(old)),
      "GET /api/v2/coverage?department=3&course=1": () =>
        json({ count: 0, results: [], truncated: false }),
    });
    renderPage();
    await screen.findByRole("progressbar", { name: /new.pdf/ });
    await user.click(within(row("old.pdf")).getByRole("button", { name: /View/ }));
    await screen.findByText("No skill has been matched to this course yet.");
    await waitFor(() => expect(calls(mock, "GET", "/api/v2/coverage?department=3&course=1")).toHaveLength(1));

    // The old file keeps its version; only the course's current syllabus moves to the new one.
    jobStatus = "succeeded";
    s.list = [{ ...replacement, status: "indexed", job: null, is_current: true, passage_count: 4 }, { ...old, is_current: false }];
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS + 100);
    });
    await waitFor(() => expect(calls(mock, "GET", "/api/v2/coverage?department=3&course=1")).toHaveLength(2));
    expect(calls(mock, "GET", "/api/v2/syllabi/7")).toHaveLength(1);
  });

  test("a refresh that fails says so and keeps what was shown", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const parsing = syllabus({ id: 11, filename: "live.pdf", status: "parsing", job: 5, passage_count: 0, version: 2 });
    let jobStatus = "running";
    const s = { list: [parsing] };
    scene(s.list, {
      [`GET ${LIST}`]: () => json(page(s.list)),
      "GET /api/v2/jobs/5": () =>
        json({ id: 5, kind: "syllabi.index", status: jobStatus, progress: 40, message: "", department: 3, created_at: "x", finished_at: null }),
      "GET /api/v2/coverage?department=3&course=1": () => json({ count: 0, results: [], truncated: false }),
      "GET /api/v2/syllabi/11": () =>
        jobStatus === "running" ? json(detail(parsing, "Week 1")) : apiError(500, "server_error", "Try later."),
    });
    renderPage();
    await screen.findByRole("progressbar", { name: /live.pdf/ });
    await user.click(within(row("live.pdf")).getByRole("button", { name: /View/ }));
    await screen.findByLabelText("Parsed text");
    jobStatus = "succeeded";
    s.list = [{ ...parsing, status: "indexed", job: null, version: 3 }];
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS + 100);
    });
    const dialog = screen.getByRole("dialog");
    expect((await within(dialog).findByRole("alert")).textContent).toMatch(/Try later/);
    expect(within(dialog).getByLabelText("Parsed text").textContent).toBe("Week 1");
  });

  test("switching department closes it", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    scene([syllabus()], {
      "GET /api/v2/auth/me": () => json(TWO),
      [`GET ${ME_LIST}`]: () => json(page([])),
      "GET /api/v2/syllabi/7": () => json(detail(syllabus())),
    });
    renderPage();
    await screen.findByText("intro.pdf");
    await user.click(within(row("intro.pdf")).getByRole("button", { name: /View/ }));
    await screen.findByLabelText("Parsed text");
    await switchTo(user, 4);
    await screen.findByText("No syllabi yet.");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  test("a job that finishes while editing keeps the draft and its original version", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const parsing = syllabus({ id: 11, filename: "live.pdf", status: "parsing", job: 5, term: "", version: 2 });
    let jobStatus = "running";
    const s = { list: [parsing] };
    const { mock } = scene(s.list, {
      [`GET ${LIST}`]: () => json(page(s.list)),
      "GET /api/v2/jobs/5": () =>
        json({ id: 5, kind: "syllabi.index", status: jobStatus, progress: 40, message: "", department: 3, created_at: "x", finished_at: null }),
      "PATCH /api/v2/syllabi/11": () => json(detail({ ...parsing, version: 4 })),
    });
    renderPage();
    await screen.findByRole("progressbar", { name: /live.pdf/ });
    await user.click(within(row("live.pdf")).getByRole("button", { name: /Edit/ }));
    await user.type(screen.getByLabelText(/Term/), "2026-fall");
    jobStatus = "succeeded";
    s.list = [{ ...parsing, status: "indexed", job: null, term: "2025-fall", version: 3 }];
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS + 100);
    });
    await waitFor(() => expect(calls(mock, "GET", LIST)).toHaveLength(2));
    expect((screen.getByLabelText(/Term/) as HTMLInputElement).value).toBe("2026-fall");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls(mock, "PATCH", "/api/v2/syllabi/11")).toHaveLength(1));
    expect(body(calls(mock, "PATCH", "/api/v2/syllabi/11")[0])).toEqual({ version: 2, term: "2026-fall" });
  });
});
