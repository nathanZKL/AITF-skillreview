import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, test, vi } from "vitest";
import { CoverageRefresh } from "./CoverageRefresh";
import { bodyOf, json, stubApi } from "./coverageTestKit";

afterEach(() => vi.unstubAllGlobals());

const job = (overrides: Record<string, unknown> = {}) => ({
  id: 51,
  kind: "skills.coverage",
  status: "running",
  progress: 40,
  message: "Matching",
  department: 3,
  created_at: "2026-12-16T18:04:11Z",
  finished_at: null,
  ...overrides,
});

describe("CoverageRefresh", () => {
  test("posts the department and shows progress with cancel", async () => {
    const mock = stubApi({
      "POST /api/v2/coverage/refresh": () => json({ job: job() }, 202),
      "GET /api/v2/jobs/51": () => json(job()),
    });
    render(<CoverageRefresh departmentId={3} />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Refresh coverage" }));
    expect(await screen.findByLabelText("Coverage progress")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
    const post = mock.mock.calls.find(([, i]) => i?.method === "POST");
    expect(bodyOf(post as [string, RequestInit])).toEqual({ department: 3 });
  });

  test("calls onFinished once when the job ends", async () => {
    stubApi({
      "POST /api/v2/coverage/refresh": () => json({ job: 51 }, 202),
      "GET /api/v2/jobs/51": () => json(job({ status: "succeeded", progress: 100, finished_at: "2026-12-16T18:09:11Z" })),
    });
    const onFinished = vi.fn();
    render(<CoverageRefresh departmentId={3} onFinished={onFinished} />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Refresh coverage" }));
    await screen.findByText(/Job: succeeded/);
    expect(onFinished).toHaveBeenCalledTimes(1);
  });

  test("shows the error when the refresh cannot start", async () => {
    stubApi({
      "POST /api/v2/coverage/refresh": () => json({ error: { code: "x", message: "Already running." } }, 409),
    });
    render(<CoverageRefresh departmentId={3} />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Refresh coverage" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Already running.");
  });
});
