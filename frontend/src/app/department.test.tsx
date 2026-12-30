import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { describe, expect, test, vi } from "vitest";
import { AuthProvider } from "./auth";
import { useDepartment } from "./department";

const CS = { id: 3, code: "CS", name: "Computer Science" };
const ME = { id: 4, code: "ME", name: "Mechanics" };

const stubMe = (departments: (typeof CS)[]) =>
  vi.stubGlobal(
    "fetch",
    vi.fn(() =>
      Promise.resolve(
        new Response(JSON.stringify({ username: "ada", name: "Ada Lovelace", role: "faculty", departments }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    ),
  );

function Probe({ target }: { target: string }) {
  const { departments, department, departmentId, setDepartment, withDepartment } = useDepartment();
  const location = useLocation();
  return (
    <div>
      <p data-testid="count">{departments.length}</p>
      <p data-testid="id">{String(departmentId)}</p>
      <p data-testid="code">{department?.code ?? "none"}</p>
      <p data-testid="url">{location.pathname + location.search}</p>
      <p data-testid="with">{withDepartment(target)}</p>
      <button type="button" onClick={() => setDepartment(4)}>pick ME</button>
    </div>
  );
}

async function renderProbe(entry: string, departments = [CS, ME], target = "/skills") {
  stubMe(departments);
  render(
    <AuthProvider>
      <MemoryRouter initialEntries={[entry]}>
        <Probe target={target} />
      </MemoryRouter>
    </AuthProvider>,
  );
  await waitFor(() => expect(screen.getByTestId("count").textContent).toBe(String(departments.length)));
}

const text = (id: string) => screen.getByTestId(id).textContent;

describe("useDepartment", () => {
  test("no param selects the first department", async () => {
    await renderProbe("/skills");
    expect(text("id")).toBe("3");
    expect(text("code")).toBe("CS");
  });

  test("a department param selects that department", async () => {
    await renderProbe("/skills?department=4");
    expect(text("id")).toBe("4");
    expect(text("code")).toBe("ME");
  });

  test.each(["99", "abc"])("param %s falls back to the first department", async (value) => {
    await renderProbe(`/skills?department=${value}`);
    expect(text("id")).toBe("3");
  });

  test("setDepartment puts department in the URL and keeps other params", async () => {
    await renderProbe("/skills?a=1");

    await userEvent.setup().click(screen.getByRole("button", { name: "pick ME" }));

    await waitFor(() => expect(text("id")).toBe("4"));
    const url = new URL(text("url") ?? "", "http://x");
    expect(url.pathname).toBe("/skills");
    expect(url.searchParams.get("department")).toBe("4");
    expect(url.searchParams.get("a")).toBe("1");
  });

  test("withDepartment leaves the path alone when the URL has no department", async () => {
    await renderProbe("/skills");
    expect(text("with")).toBe("/skills");
  });

  test("withDepartment appends the department when the URL has one", async () => {
    await renderProbe("/skills?department=4");
    expect(text("with")).toBe("/skills?department=4");
  });

  test("withDepartment uses & for a path that already has a query", async () => {
    await renderProbe("/skills?department=4", [CS, ME], "/x?a=1");
    expect(text("with")).toBe("/x?a=1&department=4");
  });

  test("a user with no departments gets an undefined departmentId", async () => {
    await renderProbe("/skills", []);
    expect(text("id")).toBe("undefined");
    expect(text("code")).toBe("none");
  });
});
