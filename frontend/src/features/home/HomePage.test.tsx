import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, test, vi } from "vitest";
import { App } from "../../app/App";

const me = {
  username: "ada",
  name: "Ada Lovelace",
  role: "faculty",
  departments: [
    { id: 3, code: "CS", name: "Computer Science" },
    { id: 4, code: "ME", name: "Mechanics" },
  ],
};

async function renderHome() {
  vi.stubGlobal(
    "fetch",
    vi.fn(() =>
      Promise.resolve(
        new Response(JSON.stringify(me), { status: 200, headers: { "Content-Type": "application/json" } }),
      ),
    ),
  );
  render(
    <MemoryRouter initialEntries={["/"]}>
      <App />
    </MemoryRouter>,
  );
  return within(await screen.findByRole("main"));
}

const section = (main: ReturnType<typeof within>, name: string) =>
  within(main.getByRole("heading", { level: 2, name }).parentElement as HTMLElement);

describe("HomePage", () => {
  test("lists the user's departments under Departments", async () => {
    const main = await renderHome();
    const departments = section(main, "Departments");
    expect(departments.getByText("Computer Science")).toBeTruthy();
    expect(departments.getByText("Mechanics")).toBeTruthy();
    expect(departments.getByText("CS")).toBeTruthy();
  });

  test.each(["Evidence", "Specializations", "Content", "Delivery"])(
    "the %s stage shows its name and a non-empty one-line purpose",
    async (name) => {
      const main = await renderHome();
      const stages = section(main, "Stages");
      const stage = stages.getByText(name, { selector: "h3, h4, p, strong, span" }).closest("li, article") as HTMLElement;
      expect(stage).toBeTruthy();
      const links = within(stage).queryAllByRole("link").map((l) => l.textContent ?? "");
      const purpose = [name, ...links].reduce((t, w) => t.replace(w, ""), stage.textContent ?? "").replace(/^\s*\d\s*/, "");
      expect(purpose.trim().length).toBeGreaterThan(10);
    },
  );

  test.each([
    ["Syllabi", "/syllabi"],
    ["Skills", "/skills"],
    ["Specializations", "/specializations"],
    ["Content", "/content"],
    ["Delivery", "/delivery"],
  ])("Stages has a %s link to %s", async (name, href) => {
    const main = await renderHome();
    expect(section(main, "Stages").getByRole("link", { name }).getAttribute("href")).toBe(href);
  });

  test("Records and Settings are not listed under Stages", async () => {
    const main = await renderHome();
    const stages = section(main, "Stages");
    expect(stages.queryByRole("link", { name: "Exports" })).toBeNull();
    expect(stages.queryByRole("link", { name: "Settings" })).toBeNull();
  });
});
