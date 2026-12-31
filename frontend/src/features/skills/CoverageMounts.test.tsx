import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, test, vi } from "vitest";
import { AuthProvider } from "../../app/auth";
import { SyllabiPage } from "../syllabi/SyllabiPage";
import { coverage, json, list, page, run, stubApi } from "./coverageTestKit";
import { SkillDetail } from "./SkillDetail";
import { SkillsPage } from "./SkillsPage";

afterEach(() => vi.unstubAllGlobals());

const USER = { username: "ada", name: "Ada", role: "faculty", departments: [{ id: 3, code: "CS", name: "Computer Science" }] };
const SKILL = {
  id: 88, key: "pytorch", name: "PyTorch", aliases: [], description: "", core: true, status: "active", version: 1, score: null,
};
const SYLLABUS = {
  id: 7, department: 3, course: { id: 5, code: "CSCI 4350", title: "ML" }, filename: "ml.pdf", term: "", sha256: "a", size: 1,
  status: "indexed", message: "", is_current: true, uploaded_by: null, uploaded_at: "2026-12-01T10:00:00Z", job: null,
  passage_count: 1, version: 1,
};

describe("coverage screens are mounted", () => {
  test("the skills page has the export menu, Refresh coverage and the run history", async () => {
    stubApi({
      "GET /api/v2/auth/me": () => json(USER),
      "GET /api/v2/skills?department=3": () => json(page([SKILL])),
      "GET /api/v2/runs?department=3": () => json(page([run()])),
    });
    render(
      <AuthProvider>
        <MemoryRouter initialEntries={["/skills"]}>
          <SkillsPage />
        </MemoryRouter>
      </AuthProvider>,
    );
    const exportGroup = await screen.findByRole("group", { name: "Export" });
    expect(within(exportGroup).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "Excel (.xlsx)",
      "CSV (.csv)",
      "PDF (.pdf)",
    ]);
    expect(screen.getByRole("button", { name: "Refresh coverage" })).toBeTruthy();
    await userEvent.setup().click(screen.getByRole("button", { name: "Show run history" }));
    expect(await screen.findByRole("button", { name: "Re-score with current settings" })).toBeTruthy();
  });

  test("the skill detail shows the Courses panel for its department", async () => {
    stubApi({
      "GET /api/v2/skills/88": () => json(SKILL),
      "GET /api/v2/skills/88/scores": () => json(page([])),
      "GET /api/v2/skills/88/evidence": () => json(page([])),
      "GET /api/v2/suggestions?item_type=skill&item_id=88&status=pending": () => json(page([])),
      "GET /api/v2/coverage?department=3&skill=88": () => json(list([coverage()])),
    });
    render(
      <MemoryRouter>
        <SkillDetail skillId={88} backTo="/skills" onChanged={() => {}} departmentId={3} />
      </MemoryRouter>,
    );
    expect(await screen.findByRole("heading", { name: "Courses" })).toBeTruthy();
    expect(await screen.findByText(/CSCI 4350/)).toBeTruthy();
  });

  test("the syllabus view shows the skills of its course", async () => {
    stubApi({
      "GET /api/v2/auth/me": () => json(USER),
      "GET /api/v2/syllabi?department=3": () => json(page([SYLLABUS])),
      "GET /api/v2/syllabi/7": () => json({ ...SYLLABUS, text: "Week 1" }),
      "GET /api/v2/coverage?department=3&course=5": () => json(list([coverage()])),
    });
    render(
      <AuthProvider>
        <MemoryRouter initialEntries={["/syllabi"]}>
          <SyllabiPage />
        </MemoryRouter>
      </AuthProvider>,
    );
    await userEvent.setup().click(await screen.findByRole("button", { name: /View/ }));
    expect(await screen.findByText("PyTorch")).toBeTruthy();
  });
});
