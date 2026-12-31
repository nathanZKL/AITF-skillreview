import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, test, vi } from "vitest";
import { bodyOf, coverage, deferred, json, list, stubApi } from "./coverageTestKit";
import { SkillCoverage } from "./SkillCoverage";

afterEach(() => vi.unstubAllGlobals());

const LIST = "/api/v2/coverage?department=3&skill=88";
const renderPanel = (key = 0) => render(<SkillCoverage skillId={88} departmentId={3} coverageKey={key} />);
const reads = (mock: ReturnType<typeof stubApi>) => mock.mock.calls.filter(([u, i]) => String(u) === LIST && !i?.method).length;
const noteBox = () => screen.getByLabelText("Note") as HTMLInputElement;
const button = (name: string | RegExp) => screen.getByRole("button", { name }) as HTMLButtonElement;
const conflict = (message = "Someone else changed it.", current: unknown = {}) =>
  json({ error: { code: "version_conflict", message }, current }, 409);

describe("SkillCoverage rows", () => {
  test("shows each course with status, quote, assessment, syllabus and source", async () => {
    stubApi({
      [`GET ${LIST}`]: () =>
        json(
          list([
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
    expect(document.body.textContent?.toLowerCase()).not.toContain("not taught");
  });

  test("an empty list says so; a truncated one says only the first rows are shown", async () => {
    stubApi({ [`GET ${LIST}`]: () => json(list([])) });
    const view = renderPanel();
    expect(await screen.findByText("No course has been matched to this skill yet.")).toBeTruthy();
    expect(screen.queryByText(/Only the first/)).toBeNull();
    view.unmount();
    stubApi({ [`GET ${LIST}`]: () => json(list([coverage()], true)) });
    renderPanel();
    expect(await screen.findByText("Only the first 1 courses are shown.")).toBeTruthy();
  });

  test("a failed first read shows one error with Retry, which loads the rows", async () => {
    let fail = true;
    stubApi({
      [`GET ${LIST}`]: () => (fail ? json({ error: { code: "x", message: "Coverage is down." } }, 500) : json(list([coverage()]))),
    });
    renderPanel();
    expect(await screen.findByText("Coverage is down.")).toBeTruthy();
    expect(screen.queryByText("No course has been matched to this skill yet.")).toBeNull();
    fail = false;
    await userEvent.setup().click(button("Retry"));
    expect(await screen.findByText(/CSCI 4350/)).toBeTruthy();
    expect(screen.queryByText("Coverage is down.")).toBeNull();
  });
});

describe("one snapshot, one refresh at a time", () => {
  test("the rows are replaced only when the whole refresh has arrived", async () => {
    const second = deferred();
    let n = 0;
    stubApi({
      [`GET ${LIST}`]: () => (++n === 1 ? json(list([coverage({ quote: "Old quote." })])) : second.promise),
    });
    const view = renderPanel();
    await screen.findByText("Old quote.");
    view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={1} />);
    await waitFor(() => expect(n).toBe(2));
    expect(screen.getByText("Old quote.")).toBeTruthy();
    second.resolve(json(list([coverage({ quote: "New quote.", version: 2 })])));
    expect(await screen.findByText("New quote.")).toBeTruthy();
    expect(screen.queryByText("Old quote.")).toBeNull();
  });

  test("a newer refresh wins when an older one answers last", async () => {
    const first = deferred();
    const second = deferred();
    const answers = [json(list([coverage({ quote: "Start." })])), first.promise, second.promise];
    stubApi({ [`GET ${LIST}`]: () => answers.shift() as Promise<Response> | Response });
    const view = renderPanel();
    await screen.findByText("Start.");
    view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={1} />);
    view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={2} />);
    await waitFor(() => expect(answers.length).toBe(0));
    second.resolve(json(list([coverage({ quote: "Newest." })])));
    await screen.findByText("Newest.");
    first.resolve(json(list([coverage({ quote: "Stale." })])));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.getByText("Newest.")).toBeTruthy();
    expect(screen.queryByText("Stale.")).toBeNull();
  });

  test("while a refresh is out, Save and Confirm are off, then on again", async () => {
    const second = deferred();
    let n = 0;
    stubApi({
      [`GET ${LIST}`]: () => (++n === 1 ? json(list([coverage({ check_again: true })])) : second.promise),
    });
    const view = renderPanel();
    await userEvent.setup().type(await screen.findByLabelText("Note"), "x");
    expect(button("Save status").matches(":disabled")).toBe(false);
    view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={1} />);
    await waitFor(() => expect(n).toBe(2));
    expect(button("Save status").matches(":disabled")).toBe(true);
    expect(button(/Confirm against/).matches(":disabled")).toBe(true);
    second.resolve(json(list([coverage({ check_again: true })])));
    await waitFor(() => expect(button("Save status").matches(":disabled")).toBe(false));
    expect(button(/Confirm against/).matches(":disabled")).toBe(false);
  });

  test("a failed refresh keeps the rows, shows one error with Retry and keeps writes off until Retry works", async () => {
    let n = 0;
    stubApi({
      [`GET ${LIST}`]: () =>
        ++n === 2 ? json({ error: { code: "x", message: "Coverage is down." } }, 500) : json(list([coverage({ quote: "Kept." })])),
    });
    const view = renderPanel();
    await userEvent.setup().type(await screen.findByLabelText("Note"), "x");
    view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={1} />);
    expect(await screen.findByText("Coverage is down.")).toBeTruthy();
    expect(screen.getAllByText("Coverage is down.").length).toBe(1);
    expect(screen.getByText("Kept.")).toBeTruthy();
    expect(button("Save status").matches(":disabled")).toBe(true);
    await userEvent.setup().click(button("Retry"));
    await waitFor(() => expect(screen.queryByText("Coverage is down.")).toBeNull());
    expect(button("Save status").matches(":disabled")).toBe(false);
    expect(noteBox().value).toBe("x");
  });

  test("a new coverageKey reads the rows again", async () => {
    const mock = stubApi({ [`GET ${LIST}`]: () => json(list([coverage()])) });
    const view = renderPanel();
    await screen.findByText(/CSCI 4350/);
    view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={1} />);
    await waitFor(() => expect(reads(mock)).toBe(2));
  });
});

describe("drafts live beside the snapshot", () => {
  test("a draft survives a refresh that did not change its row", async () => {
    stubApi({ [`GET ${LIST}`]: () => json(list([coverage()])) });
    const view = renderPanel();
    await userEvent.setup().type(await screen.findByLabelText("Note"), "Mine");
    view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={1} />);
    await waitFor(() => expect(button("Save status").matches(":disabled")).toBe(false));
    expect(noteBox().value).toBe("Mine");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("a draft survives its row leaving the snapshot and comes back with the row", async () => {
    let rows = [coverage()];
    stubApi({ [`GET ${LIST}`]: () => json(list(rows)) });
    const view = renderPanel();
    await userEvent.setup().type(await screen.findByLabelText("Note"), "Mine");
    rows = [];
    view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={1} />);
    await screen.findByText("No course has been matched to this skill yet.");
    rows = [coverage()];
    view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={2} />);
    await screen.findByText(/CSCI 4350/);
    expect(noteBox().value).toBe("Mine");
  });

  test("a draft locks when its row's version moved, and Reload continues from the snapshot", async () => {
    let row = coverage();
    const mock = stubApi({ [`GET ${LIST}`]: () => json(list([row])) });
    const view = renderPanel();
    await userEvent.setup().type(await screen.findByLabelText("Note"), "Mine");
    row = coverage({ version: 2, note: "Theirs" });
    view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={1} />);
    const notice = await screen.findByRole("alert");
    expect(notice.textContent).toContain("updated while you were editing");
    expect(noteBox().value).toBe("Mine");
    expect(noteBox().matches(":disabled")).toBe(true);
    expect(button("Save status").matches(":disabled")).toBe(true);
    const before = reads(mock);
    await userEvent.setup().click(within(notice).getByRole("button", { name: "Reload" }));
    await waitFor(() => expect(reads(mock)).toBe(before + 1));
    await waitFor(() => expect(noteBox().value).toBe("Theirs"));
    expect(noteBox().matches(":disabled")).toBe(false);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("a draft locks when the course's current syllabus changed", async () => {
    let row = coverage();
    stubApi({ [`GET ${LIST}`]: () => json(list([row])) });
    const view = renderPanel();
    await userEvent.setup().type(await screen.findByLabelText("Note"), "Mine");
    row = coverage({ current_syllabus_id: 15, out_of_date: true });
    view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={1} />);
    expect((await screen.findByRole("alert")).textContent).toContain("updated while you were editing");
    expect(noteBox().matches(":disabled")).toBe(true);
    expect(button("Save status").matches(":disabled")).toBe(true);
  });

  test("a row without a draft just follows the snapshot", async () => {
    let row = coverage();
    stubApi({ [`GET ${LIST}`]: () => json(list([row])) });
    const view = renderPanel();
    await screen.findByText(/CSCI 4350/);
    row = coverage({ version: 2, note: "Theirs" });
    view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={1} />);
    await waitFor(() => expect(noteBox().value).toBe("Theirs"));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("writes", () => {
  test("Save sends the version and syllabus the draft started from, then refreshes; the reply is not shown", async () => {
    const second = deferred();
    let n = 0;
    const mock = stubApi({
      [`GET ${LIST}`]: () => (++n === 1 ? json(list([coverage({ version: 3 })])) : second.promise),
      "PATCH /api/v2/coverage/1": () => json(coverage({ version: 4, note: "Reply body", source: "faculty" })),
    });
    renderPanel();
    await userEvent.setup().selectOptions(await screen.findByLabelText("Status"), "potential gap");
    await userEvent.setup().type(noteBox(), "Lab");
    await userEvent.setup().click(button("Save status"));
    await waitFor(() => expect(n).toBe(2));
    const patch = mock.mock.calls.find(([, i]) => i?.method === "PATCH") as [string, RequestInit];
    expect(bodyOf(patch)).toEqual({ status: "potential gap", note: "Lab", version: 3, syllabus: 12 });
    // The refresh is still out: the reply did not change what is shown.
    expect(screen.queryByText("Faculty")).toBeNull();
    expect(screen.queryByDisplayValue("Reply body")).toBeNull();
    expect(button("Save status").matches(":disabled")).toBe(true);
    second.resolve(json(list([coverage({ version: 4, note: "Lab", status: "potential gap", source: "faculty" })])));
    expect(await screen.findByText("Faculty")).toBeTruthy();
    await waitFor(() => expect(noteBox().value).toBe("Lab"));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("a 409 refreshes, shows the notice and never uses its body", async () => {
    let n = 0;
    stubApi({
      [`GET ${LIST}`]: () => json(list([n++ === 0 ? coverage() : coverage({ version: 2, note: "From refresh" })])),
      "PATCH /api/v2/coverage/1": () => conflict("Changed.", coverage({ version: 9, note: "From body" })),
    });
    renderPanel();
    await userEvent.setup().type(await screen.findByLabelText("Note"), "Mine");
    await userEvent.setup().selectOptions(screen.getByLabelText("Status"), "covered");
    await userEvent.setup().click(button("Save status"));
    expect((await screen.findByRole("alert")).textContent).toContain("updated while you were editing");
    expect(n).toBe(2);
    expect(noteBox().value).toBe("Mine");
    expect(screen.queryByText(/From body/)).toBeNull();
    expect(screen.queryByDisplayValue("From body")).toBeNull();
    await userEvent.setup().click(screen.getByRole("button", { name: "Reload" }));
    await waitFor(() => expect(noteBox().value).toBe("From refresh"));
  });

  test("while a write is pending its form is off, and so is that row's Reload", async () => {
    const patch = deferred();
    let row = coverage();
    stubApi({
      [`GET ${LIST}`]: () => json(list([row, coverage({ id: 2, course: { id: 6, code: "CSCI 2000", title: "Basics" } })])),
      "PATCH /api/v2/coverage/1": () => patch.promise,
    });
    const view = renderPanel();
    await userEvent.setup().type((await screen.findAllByLabelText("Note"))[0], "Mine");
    await userEvent.setup().click(screen.getAllByRole("button", { name: "Save status" })[0]);
    const [first, other] = screen.getAllByRole("group") as HTMLFieldSetElement[];
    expect(first.matches(":disabled")).toBe(true);
    expect(other.matches(":disabled")).toBe(false);
    // The row moves while the write is out: the notice shows, but its Reload waits for the write.
    row = coverage({ version: 2 });
    view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={1} />);
    const notice = await screen.findByRole("alert");
    expect((within(notice).getByRole("button", { name: "Reload" }) as HTMLButtonElement).matches(":disabled")).toBe(true);
    patch.resolve(conflict());
    await waitFor(() => expect((within(screen.getByRole("alert")).getByRole("button", { name: "Reload" }) as HTMLButtonElement).matches(":disabled")).toBe(false));
  });

  test("a 400 no_current_syllabus shows its message and keeps the draft", async () => {
    stubApi({
      [`GET ${LIST}`]: () => json(list([coverage({ check_again: true })])),
      "PATCH /api/v2/coverage/1": () => json({ error: { code: "no_current_syllabus", message: "The course has no current syllabus." } }, 400),
    });
    renderPanel();
    await userEvent.setup().type(await screen.findByLabelText("Note"), "Mine");
    await userEvent.setup().click(button("Save status"));
    expect((await screen.findByRole("alert")).textContent).toContain("The course has no current syllabus.");
    expect(noteBox().value).toBe("Mine");
  });

  test("Confirm is offered only when the course has a current syllabus, and sends it", async () => {
    stubApi({ [`GET ${LIST}`]: () => json(list([coverage({ check_again: true, current_syllabus_id: null })])) });
    const view = renderPanel();
    await screen.findByText(/CSCI 4350/);
    expect(screen.queryByRole("button", { name: /Confirm against/ })).toBeNull();
    view.unmount();
    const mock = stubApi({
      [`GET ${LIST}`]: () => json(list([coverage({ out_of_date: true, current_syllabus_id: 15, version: 3 })])),
      "PATCH /api/v2/coverage/1": () => json(coverage()),
    });
    renderPanel();
    await userEvent.setup().click(await screen.findByRole("button", { name: /Confirm against/ }));
    const patch = mock.mock.calls.find(([, i]) => i?.method === "PATCH") as [string, RequestInit];
    expect(bodyOf(patch)).toEqual({ status: "covered", note: "", version: 3, syllabus: 15 });
  });
});

describe("replies that no longer belong", () => {
  test("another skill opened: the old read is ignored", async () => {
    const old = deferred();
    stubApi({
      [`GET ${LIST}`]: () => old.promise,
      "GET /api/v2/coverage?department=3&skill=99": () => json(list([coverage({ id: 9, quote: "Other skill row." })])),
    });
    const view = renderPanel();
    view.rerender(<SkillCoverage skillId={99} departmentId={3} />);
    await screen.findByText("Other skill row.");
    old.resolve(json(list([coverage({ quote: "Old skill row." })])));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText("Old skill row.")).toBeNull();
  });

  test("another department opened: the old read is ignored", async () => {
    const old = deferred();
    stubApi({
      [`GET ${LIST}`]: () => old.promise,
      "GET /api/v2/coverage?department=4&skill=88": () => json(list([])),
    });
    const view = renderPanel();
    view.rerender(<SkillCoverage skillId={88} departmentId={4} />);
    await screen.findByText("No course has been matched to this skill yet.");
    old.resolve(json(list([coverage({ quote: "Old department row." })])));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText("Old department row.")).toBeNull();
  });

  test("another skill opened: a late write reply neither refreshes nor shows anything there", async () => {
    const patch = deferred();
    stubApi({
      [`GET ${LIST}`]: () => json(list([coverage()])),
      "GET /api/v2/coverage?department=3&skill=99": () => json(list([])),
      "PATCH /api/v2/coverage/1": () => patch.promise,
    });
    const view = renderPanel();
    await userEvent.setup().type(await screen.findByLabelText("Note"), "Mine");
    await userEvent.setup().click(button("Save status"));
    view.rerender(<SkillCoverage skillId={99} departmentId={3} />);
    await screen.findByText("No course has been matched to this skill yet.");
    // Any refresh of the old path would hit an unrouted URL and throw.
    patch.resolve(conflict());
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText(/CSCI 4350/)).toBeNull();
  });

  test("the page is left: late read and write replies raise no error and start nothing", async () => {
    const read = deferred();
    const patch = deferred();
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    let n = 0;
    const mock = stubApi({
      [`GET ${LIST}`]: () => (++n === 1 ? json(list([coverage()])) : read.promise),
      "PATCH /api/v2/coverage/1": () => patch.promise,
    });
    const view = renderPanel();
    await userEvent.setup().type(await screen.findByLabelText("Note"), "Mine");
    await userEvent.setup().click(button("Save status"));
    view.rerender(<SkillCoverage skillId={88} departmentId={3} coverageKey={1} />);
    await waitFor(() => expect(n).toBe(2));
    view.unmount();
    read.resolve(json(list([coverage({ version: 2 })])));
    patch.resolve(json(coverage({ version: 2 })));
    await new Promise((r) => setTimeout(r, 20));
    expect(reads(mock)).toBe(2);
    expect(spy).not.toHaveBeenCalled();
    spy.mockRestore();
  });
});
