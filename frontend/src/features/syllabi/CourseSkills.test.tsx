import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
import { coverage, json, page, stubApi } from "../skills/coverageTestKit";
import { CourseSkills } from "./CourseSkills";

afterEach(() => vi.unstubAllGlobals());

const LIST = "/api/v2/coverage?department=3&course=5";

describe("CourseSkills", () => {
  test("lists the course's skills with status, quote, assessment, source and out of date", async () => {
    stubApi({
      [`GET ${LIST}`]: () =>
        json(
          page([
            coverage({ assessment_quote: "Midterm covers autograd." }),
            coverage({
              id: 2,
              skill: { id: 90, key: "sql", name: "SQL" },
              status: "potential gap",
              quote: "",
              out_of_date: true,
              source: "faculty",
            }),
          ]),
        ),
    });
    render(<CourseSkills courseId={5} departmentId={3} />);
    expect(await screen.findByText("PyTorch")).toBeTruthy();
    expect(screen.getByText("SQL")).toBeTruthy();
    expect(screen.getByText("Students build networks in PyTorch.")).toBeTruthy();
    expect(screen.getByText("Assessed: Midterm covers autograd.")).toBeTruthy();
    expect(screen.getByText("Potential gap")).toBeTruthy();
    expect(screen.getByText("Faculty")).toBeTruthy();
    expect(screen.getByText(/Out of date/)).toBeTruthy();
    expect(document.body.textContent?.toLowerCase()).not.toContain("not taught");
  });

  test("a failed load shows an error, and an empty list says so", async () => {
    stubApi({ [`GET ${LIST}`]: () => json({ error: { code: "x", message: "Coverage is down." } }, 500) });
    const view = render(<CourseSkills courseId={5} departmentId={3} />);
    expect(await screen.findByText("Coverage is down.")).toBeTruthy();
    expect(screen.queryByText("No skill has been matched to this course yet.")).toBeNull();
    view.unmount();
    stubApi({ [`GET ${LIST}`]: () => json(page([])) });
    render(<CourseSkills courseId={5} departmentId={3} />);
    expect(await screen.findByText("No skill has been matched to this course yet.")).toBeTruthy();
  });
});
