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

  test("a reply for the course that was closed is ignored when another is opened", async () => {
    let release: (r: Response) => void = () => {};
    stubApi({
      [`GET ${LIST}`]: () => new Promise<Response>((r) => (release = r)),
      "GET /api/v2/coverage?department=3&course=6": () =>
        json(page([coverage({ id: 9, skill: { id: 91, key: "k", name: "Other skill" } })])),
    });
    const view = render(<CourseSkills courseId={5} departmentId={3} />);
    view.rerender(<CourseSkills courseId={6} departmentId={3} />);
    await screen.findByText("Other skill");
    release(json(page([coverage()])));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText("PyTorch")).toBeNull();
  });

  test("a reply for the department that was left is ignored", async () => {
    let release: (r: Response) => void = () => {};
    stubApi({
      [`GET ${LIST}`]: () => new Promise<Response>((r) => (release = r)),
      "GET /api/v2/coverage?department=4&course=5": () => json(page([])),
    });
    const view = render(<CourseSkills courseId={5} departmentId={3} />);
    view.rerender(<CourseSkills courseId={5} departmentId={4} />);
    await screen.findByText("No skill has been matched to this course yet.");
    release(json(page([coverage()])));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText("PyTorch")).toBeNull();
  });

  test("leaving the page while the read is out raises no error when the reply arrives", async () => {
    let release: (r: Response) => void = () => {};
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    stubApi({ [`GET ${LIST}`]: () => new Promise<Response>((r) => (release = r)) });
    render(<CourseSkills courseId={5} departmentId={3} />).unmount();
    release(json(page([coverage()])));
    await new Promise((r) => setTimeout(r, 20));
    expect(spy).not.toHaveBeenCalled();
    spy.mockRestore();
  });

  test("a new refreshKey reads the skills again, and a failed read keeps what is shown", async () => {
    let status = "waiting";
    let fail = false;
    stubApi({
      [`GET ${LIST}`]: () =>
        fail
          ? json({ error: { code: "x", message: "Coverage is down." } }, 500)
          : json(page([coverage({ status, quote: "" })])),
    });
    const view = render(<CourseSkills courseId={5} departmentId={3} />);
    expect(await screen.findByText("Waiting for the model")).toBeTruthy();
    status = "covered";
    view.rerender(<CourseSkills courseId={5} departmentId={3} refreshKey={1} />);
    expect(await screen.findByText("Covered", { selector: "span" })).toBeTruthy();
    fail = true;
    view.rerender(<CourseSkills courseId={5} departmentId={3} refreshKey={2} />);
    expect(await screen.findByText("Coverage is down.")).toBeTruthy();
    expect(screen.getByText("PyTorch")).toBeTruthy();
    expect(screen.queryByText("No skill has been matched to this course yet.")).toBeNull();
  });
});
