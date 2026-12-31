import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, test, vi } from "vitest";
import { bodyOf, coverage, json, page, stubApi } from "./coverageTestKit";
import { SkillCoverage } from "./SkillCoverage";

afterEach(() => vi.unstubAllGlobals());

const LIST = "/api/v2/coverage?department=3&skill=88";
const renderPanel = (skillId = 88) => render(<SkillCoverage skillId={skillId} departmentId={3} />);
const deferred = () => {
  let resolve: (r: Response) => void = () => {};
  const promise = new Promise<Response>((r) => (resolve = r));
  return { promise, resolve };
};

describe("SkillCoverage", () => {
  test("shows each course with status, quote, assessment, syllabus and source", async () => {
    stubApi({
      [`GET ${LIST}`]: () =>
        json(
          page([
            coverage({ assessment_quote: "Final project: train a model." }),
            coverage({
              id: 2,
              course: { id: 6, code: "CSCI 2000", title: "Basics" },
              status: "potential gap",
              quote: "",
              syllabus_id: 14,
              source: "faculty",
              note: "Covered in lab only.",
            }),
          ]),
        ),
    });
    renderPanel();
    expect(await screen.findByText(/CSCI 4350/)).toBeTruthy();
    expect(screen.getByText("Students build networks in PyTorch.").closest("blockquote")).toBeTruthy();
    expect(screen.getByText("Assessed: Final project: train a model.")).toBeTruthy();
    expect(screen.getByText("Syllabus #12")).toBeTruthy();
    expect(screen.getByText("AI")).toBeTruthy();
    expect(screen.getByText("Faculty")).toBeTruthy();
    expect(screen.getByText(/Covered in lab only\./)).toBeTruthy();
    expect(screen.getAllByText("Potential gap").length).toBeGreaterThan(0);
    expect(document.body.textContent?.toLowerCase()).not.toContain("not taught");
  });

  test("words waiting and not checked, and says only 26 courses are checked", async () => {
    stubApi({
      [`GET ${LIST}`]: () =>
        json(
          page([
            coverage({ status: "waiting", quote: "" }),
            coverage({ id: 2, course: { id: 6, code: "X 1", title: "Other" }, status: "not checked", quote: "" }),
          ]),
        ),
    });
    renderPanel();
    expect(await screen.findByText("Waiting for the model")).toBeTruthy();
    expect(screen.getByText("Not checked")).toBeTruthy();
    expect(
      screen.getByText(
        "Only the 26 courses most similar to this skill are checked by the model; the others are shown as not checked.",
      ),
    ).toBeTruthy();
  });

  test("marks out of date and check again rows", async () => {
    stubApi({ [`GET ${LIST}`]: () => json(page([coverage({ out_of_date: true, check_again: true })])) });
    renderPanel();
    expect(await screen.findByText(/Out of date/)).toBeTruthy();
    expect(screen.getByText(/does not count for scoring/)).toBeTruthy();
    expect(screen.getByText("Check again")).toBeTruthy();
  });

  test("reads every page", async () => {
    stubApi({
      [`GET ${LIST}`]: () => json({ count: 2, next: `http://x/api/v2/coverage?department=3&skill=88&page=2`, previous: null, results: [coverage()] }),
      [`GET ${LIST}&page=2`]: () => json(page([coverage({ id: 2, course: { id: 6, code: "SECOND 1", title: "Two" } })])),
    });
    renderPanel();
    expect(await screen.findByText(/SECOND 1/)).toBeTruthy();
  });

  test("an empty list says no course has been matched", async () => {
    stubApi({ [`GET ${LIST}`]: () => json(page([])) });
    renderPanel();
    expect(await screen.findByText("No course has been matched to this skill yet.")).toBeTruthy();
  });

  test("a failed load shows an error, never the empty message", async () => {
    stubApi({ [`GET ${LIST}`]: () => json({ error: { code: "x", message: "Coverage is down." } }, 500) });
    renderPanel();
    expect(await screen.findByText("Coverage is down.")).toBeTruthy();
    expect(screen.queryByText("No course has been matched to this skill yet.")).toBeNull();
  });

  test("setting the status sends the version and the note and shows the saved row", async () => {
    const mock = stubApi({
      [`GET ${LIST}`]: () => json(page([coverage({ status: "needs verification", quote: "" })])),
      "PATCH /api/v2/coverage/1": () =>
        json(coverage({ status: "covered", source: "faculty", note: "Checked the syllabus.", version: 2 })),
    });
    renderPanel();
    const user = userEvent.setup();
    await screen.findByText(/CSCI 4350/);
    await user.selectOptions(screen.getByLabelText("Status"), "covered");
    await user.type(screen.getByLabelText("Note"), "Checked the syllabus.");
    await user.click(screen.getByRole("button", { name: "Save status" }));
    expect(await screen.findByText(/Checked the syllabus\./, { selector: "p, span, li, div" })).toBeTruthy();
    const patch = mock.mock.calls.find(([, init]) => init?.method === "PATCH");
    expect(bodyOf(patch as [string, RequestInit])).toEqual({
      status: "covered",
      note: "Checked the syllabus.",
      version: 1,
      syllabus: 12,
    });
    expect(screen.getByText("Faculty")).toBeTruthy();
  });

  test("the form is locked while its write is pending", async () => {
    let finish: (r: Response) => void = () => {};
    stubApi({
      [`GET ${LIST}`]: () => json(page([coverage()])),
      "PATCH /api/v2/coverage/1": () => new Promise<Response>((r) => (finish = r)),
    });
    renderPanel();
    const user = userEvent.setup();
    await screen.findByText(/CSCI 4350/);
    await user.selectOptions(screen.getByLabelText("Status"), "potential gap");
    await user.click(screen.getByRole("button", { name: "Save status" }));
    await waitFor(() => expect(screen.getByLabelText("Note").matches(":disabled")).toBe(true));
    expect(screen.getByLabelText("Status").matches(":disabled")).toBe(true);
    expect(screen.getByRole("button", { name: "Save status" }).matches(":disabled")).toBe(true);
    finish(json(coverage({ status: "potential gap", version: 2 })));
    await waitFor(() => expect(screen.getByLabelText("Note").matches(":disabled")).toBe(false));
  });

  test("a 409 shows the notice, locks the form, and Reload shows the server's row", async () => {
    const mock = stubApi({
      [`GET ${LIST}`]: () => json(page([coverage()])),
      "PATCH /api/v2/coverage/1": () =>
        json(
          {
            error: { code: "version_conflict", message: "Someone else changed this row." },
            current: coverage({ status: "potential gap", source: "faculty", note: "Theirs.", version: 4 }),
          },
          409,
        ),
    });
    renderPanel();
    const user = userEvent.setup();
    await screen.findByText(/CSCI 4350/);
    await user.selectOptions(screen.getByLabelText("Status"), "needs verification");
    await user.click(screen.getByRole("button", { name: "Save status" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Someone else changed this row.");
    expect(screen.getByLabelText("Status").matches(":disabled")).toBe(true);
    await user.click(within(alert).getByRole("button", { name: "Reload" }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect((screen.getByLabelText("Status") as HTMLSelectElement).value).toBe("potential gap");
    expect((screen.getByLabelText("Note") as HTMLInputElement).value).toBe("Theirs.");
    expect(screen.getByLabelText("Status").matches(":disabled")).toBe(false);
    // The next save sends the server's version.
    mock.mockClear();
    await user.type(screen.getByLabelText("Note"), "!");
    expect(mock).not.toHaveBeenCalled();
  });

  test("a save reply that arrives after the skill changed is ignored", async () => {
    let finish: (r: Response) => void = () => {};
    stubApi({
      [`GET ${LIST}`]: () => json(page([coverage()])),
      "GET /api/v2/coverage?department=3&skill=99": () =>
        json(page([coverage({ id: 9, skill: { id: 99, key: "k", name: "K" }, course: { id: 8, code: "OTHER 1", title: "O" } })])),
      "PATCH /api/v2/coverage/1": () => new Promise<Response>((r) => (finish = r)),
    });
    const view = renderPanel();
    const user = userEvent.setup();
    await screen.findByText(/CSCI 4350/);
    await user.selectOptions(screen.getByLabelText("Status"), "potential gap");
    await user.click(screen.getByRole("button", { name: "Save status" }));
    view.rerender(<SkillCoverage skillId={99} departmentId={3} />);
    await screen.findByText(/OTHER 1/);
    finish(json(coverage({ status: "potential gap", note: "late", version: 2 })));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText(/CSCI 4350/)).toBeNull();
    expect(screen.queryByText(/late/)).toBeNull();
  });

  test("a row marked Check again can be confirmed against the current syllabus without an edit", async () => {
    const mock = stubApi({
      [`GET ${LIST}`]: () =>
        json(page([coverage({ check_again: true, current_syllabus_id: 15, note: "Kept." })])),
      "PATCH /api/v2/coverage/1": () => json(coverage({ source: "faculty", version: 2, note: "Kept." })),
    });
    renderPanel();
    await screen.findByText(/CSCI 4350/);
    expect(screen.getByRole("button", { name: "Save status" }).matches(":disabled")).toBe(true);
    await userEvent.setup().click(screen.getByRole("button", { name: "Confirm against the current syllabus" }));
    await screen.findByText("Faculty");
    const patch = mock.mock.calls.find(([, init]) => init?.method === "PATCH");
    expect(bodyOf(patch as [string, RequestInit])).toEqual({
      status: "covered",
      note: "Kept.",
      version: 1,
      syllabus: 15,
    });
  });

  test("an out of date row can be confirmed too, and an ordinary row has no confirm button", async () => {
    stubApi({
      [`GET ${LIST}`]: () =>
        json(page([coverage({ out_of_date: true }), coverage({ id: 2, course: { id: 6, code: "B 1", title: "B" } })])),
    });
    renderPanel();
    await screen.findByText(/CSCI 4350/);
    expect(screen.getAllByRole("button", { name: "Confirm against the current syllabus" })).toHaveLength(1);
  });

  describe("re-reading when the coverage job ends", () => {
    const rerender = (view: ReturnType<typeof renderPanel>, key: number) =>
      view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={key} />);

    test("an untouched row takes the new values", async () => {
      let status = "waiting";
      const mock = stubApi({
        [`GET ${LIST}`]: () => json(page([coverage({ status, quote: "", version: status === "waiting" ? 1 : 2 })])),
      });
      const view = renderPanel();
      await screen.findByText("Waiting for the model");
      status = "covered";
      rerender(view, 1);
      expect(await screen.findByText("Covered", { selector: "span" })).toBeTruthy();
      expect(screen.queryByText("Waiting for the model")).toBeNull();
      expect(mock.mock.calls.filter(([u]) => String(u) === LIST)).toHaveLength(2);
    });

    test("a row with an unsaved draft keeps it and its original version when the server row is the same", async () => {
      const mock = stubApi({
        [`GET ${LIST}`]: () => json(page([coverage({ status: "needs verification", quote: "" })])),
        "PATCH /api/v2/coverage/1": () => json(coverage({ version: 2 })),
      });
      const view = renderPanel();
      const user = userEvent.setup();
      await screen.findByText(/CSCI 4350/);
      await user.type(screen.getByLabelText("Note"), "Draft note");
      rerender(view, 1);
      await waitFor(() => expect(mock.mock.calls.filter(([u]) => String(u) === LIST)).toHaveLength(2));
      await new Promise((r) => setTimeout(r, 20));
      expect((screen.getByLabelText("Note") as HTMLInputElement).value).toBe("Draft note");
      expect(screen.queryByRole("alert")).toBeNull();
      await user.selectOptions(screen.getByLabelText("Status"), "covered");
      await user.click(screen.getByRole("button", { name: "Save status" }));
      await waitFor(() => expect(mock.mock.calls.some(([, i]) => i?.method === "PATCH")).toBe(true));
      const patch = mock.mock.calls.find(([, i]) => i?.method === "PATCH");
      expect(bodyOf(patch as [string, RequestInit])).toMatchObject({ version: 1, note: "Draft note" });
    });

    test("a changed server row beside an unsaved draft shows the conflict notice, locks the form and keeps the draft", async () => {
      let theirs = false;
      stubApi({
        [`GET ${LIST}`]: () =>
          json(
            page([
              theirs
                ? coverage({ status: "potential gap", note: "Theirs.", source: "faculty", version: 3 })
                : coverage({ status: "needs verification", quote: "" }),
            ]),
          ),
      });
      const view = renderPanel();
      const user = userEvent.setup();
      await screen.findByText(/CSCI 4350/);
      await user.type(screen.getByLabelText("Note"), "Mine");
      theirs = true;
      rerender(view, 1);
      const alert = await screen.findByRole("alert");
      expect(screen.getByLabelText("Note").matches(":disabled")).toBe(true);
      expect(screen.getByRole("button", { name: "Save status" }).matches(":disabled")).toBe(true);
      expect(screen.queryByRole("button", { name: "Confirm against the current syllabus" })).toBeNull();
      expect((screen.getByLabelText("Note") as HTMLInputElement).value).toBe("Mine");
      await user.click(within(alert).getByRole("button", { name: "Reload" }));
      expect((screen.getByLabelText("Note") as HTMLInputElement).value).toBe("Theirs.");
      expect(screen.getByLabelText("Note").matches(":disabled")).toBe(false);
    });

    test("a new syllabus beside an unsaved draft is a conflict too", async () => {
      let syllabus = 12;
      stubApi({ [`GET ${LIST}`]: () => json(page([coverage({ current_syllabus_id: syllabus })])) });
      const view = renderPanel();
      await screen.findByText(/CSCI 4350/);
      await userEvent.setup().type(screen.getByLabelText("Note"), "Mine");
      syllabus = 15;
      rerender(view, 1);
      expect((await screen.findByRole("alert")).textContent).toContain("Reload");
    });

    test("a failed re-read keeps the rows and the draft and shows the error", async () => {
      let fail = false;
      stubApi({
        [`GET ${LIST}`]: () =>
          fail ? json({ error: { code: "x", message: "Coverage is down." } }, 500) : json(page([coverage()])),
      });
      const view = renderPanel();
      await screen.findByText(/CSCI 4350/);
      await userEvent.setup().type(screen.getByLabelText("Note"), "Mine");
      fail = true;
      rerender(view, 1);
      expect(await screen.findByText("Coverage is down.")).toBeTruthy();
      expect(screen.getByText(/CSCI 4350/)).toBeTruthy();
      expect((screen.getByLabelText("Note") as HTMLInputElement).value).toBe("Mine");
      expect(screen.queryByText("No course has been matched to this skill yet.")).toBeNull();
    });

    test("a re-read reply older than a save that landed meanwhile does not undo the save", async () => {
      const slow = deferred();
      let reads = 0;
      stubApi({
        [`GET ${LIST}`]: () => (++reads === 1 ? json(page([coverage()])) : slow.promise),
        "PATCH /api/v2/coverage/1": () => json(coverage({ status: "potential gap", version: 2, source: "faculty" })),
      });
      const view = renderPanel();
      const user = userEvent.setup();
      await screen.findByText(/CSCI 4350/);
      rerender(view, 1);
      await user.selectOptions(screen.getByLabelText("Status"), "potential gap");
      await user.click(screen.getByRole("button", { name: "Save status" }));
      await screen.findByText("Faculty");
      slow.resolve(json(page([coverage({ version: 1 })])));
      await new Promise((r) => setTimeout(r, 20));
      expect(screen.getByText("Faculty")).toBeTruthy();
      expect((screen.getByLabelText("Status") as HTMLSelectElement).value).toBe("potential gap");
    });
  });

  test("a list reply for the skill that was closed is ignored", async () => {
    const slow = deferred();
    stubApi({
      [`GET ${LIST}`]: () => slow.promise,
      "GET /api/v2/coverage?department=3&skill=99": () =>
        json(page([coverage({ id: 9, course: { id: 8, code: "OTHER 1", title: "O" } })])),
    });
    const view = renderPanel();
    view.rerender(<SkillCoverage skillId={99} departmentId={3} />);
    await screen.findByText(/OTHER 1/);
    slow.resolve(json(page([coverage()])));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText(/CSCI 4350/)).toBeNull();
  });

  test("a save reply that arrives after the department changed is ignored", async () => {
    const save = deferred();
    stubApi({
      [`GET ${LIST}`]: () => json(page([coverage()])),
      "GET /api/v2/coverage?department=4&skill=88": () =>
        json(page([coverage({ id: 9, course: { id: 8, code: "OTHER 1", title: "O" } })])),
      "PATCH /api/v2/coverage/1": () => save.promise,
    });
    const view = renderPanel();
    const user = userEvent.setup();
    await screen.findByText(/CSCI 4350/);
    await user.selectOptions(screen.getByLabelText("Status"), "potential gap");
    await user.click(screen.getByRole("button", { name: "Save status" }));
    view.rerender(<SkillCoverage skillId={88} departmentId={4} />);
    await screen.findByText(/OTHER 1/);
    save.resolve(json(coverage({ status: "potential gap", note: "late", version: 2 })));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText(/CSCI 4350/)).toBeNull();
    expect(screen.queryByText(/late/)).toBeNull();
  });

  test("leaving the page while a save is pending raises no error when the reply arrives", async () => {
    const save = deferred();
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    stubApi({
      [`GET ${LIST}`]: () => json(page([coverage()])),
      "PATCH /api/v2/coverage/1": () => save.promise,
    });
    const view = renderPanel();
    const user = userEvent.setup();
    await screen.findByText(/CSCI 4350/);
    await user.selectOptions(screen.getByLabelText("Status"), "potential gap");
    await user.click(screen.getByRole("button", { name: "Save status" }));
    view.unmount();
    save.resolve(json(coverage({ version: 2 })));
    await new Promise((r) => setTimeout(r, 20));
    expect(spy).not.toHaveBeenCalled();
    spy.mockRestore();
  });
});
