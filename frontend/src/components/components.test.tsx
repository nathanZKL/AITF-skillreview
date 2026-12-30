import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, test, vi } from "vitest";
import type { Job } from "../api/client";
import { ConflictNotice } from "./ConflictNotice";
import { Dialog } from "./Dialog";
import { EmptyState } from "./EmptyState";
import { Field } from "./Field";
import { JobProgress } from "./JobProgress";
import { Page } from "./Page";
import { StatusBadge } from "./StatusBadge";
import { Table } from "./Table";

const job = (status: Job["status"], message = ""): Job => ({
  id: 1,
  kind: "run",
  status,
  progress: 40,
  message,
  department: 3,
  created_at: "2026-12-16T18:04:11Z",
  finished_at: null,
});

describe("Field", () => {
  test("gives the control the exact label as accessible name", () => {
    render(<Field label="Demand"><input /></Field>);
    expect(screen.getByRole("textbox", { name: "Demand" })).toBeTruthy();
  });

  test("links hint and error through aria-describedby and marks the control invalid", () => {
    render(
      <Field label="Gap" hint="Between 0 and 1." error="Must be a number.">
        <input />
      </Field>,
    );
    const input = screen.getByRole("textbox", { name: "Gap" });
    const ids = (input.getAttribute("aria-describedby") ?? "").split(" ");
    const described = ids.map((id) => document.getElementById(id)?.textContent);
    expect(described).toContain("Between 0 and 1.");
    expect(described).toContain("Must be a number.");
    expect(input.getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByRole("alert").textContent).toBe("Must be a number.");
  });

  test("without hint or error the control is neither described nor invalid", () => {
    render(<Field label="Growth"><input /></Field>);
    const input = screen.getByRole("textbox", { name: "Growth" });
    expect(input.getAttribute("aria-describedby")).toBeNull();
    expect(input.getAttribute("aria-invalid")).toBeNull();
  });
});

describe("Table", () => {
  test("renders the caption and column headers, numeric ones with the num class", () => {
    render(
      <Table caption="Skills by priority" columns={[{ label: "Skill" }, { label: "Total", numeric: true }]}>
        <tr><td>Python</td><td className="num">9</td></tr>
      </Table>,
    );
    const table = screen.getByRole("table", { name: "Skills by priority" });
    expect(within(table).getByRole("columnheader", { name: "Skill" }).className).not.toContain("num");
    expect(within(table).getByRole("columnheader", { name: "Total" }).className).toContain("num");
    expect(within(table).getByText("Python")).toBeTruthy();
  });
});

describe("StatusBadge", () => {
  test.each([
    ["running", "busy"],
    ["succeeded", "ok"],
    ["failed", "bad"],
    ["needs_course", "warn"],
    ["mystery", "neutral"],
  ])("%s has the %s tone", (status, tone) => {
    render(<StatusBadge status={status} />);
    expect(screen.getByText(status.replace("_", " ")).className).toContain(`badge-${tone}`);
  });

  test("shows an underscore as a space", () => {
    render(<StatusBadge status="in_review" />);
    expect(screen.getByText("in review")).toBeTruthy();
  });
});

describe("JobProgress", () => {
  test("an active job shows plain status text, a labelled progress bar and Cancel", async () => {
    const onCancel = vi.fn();
    render(<JobProgress job={job("running", "Collected 2 of 5 sources")} label="Run progress" onCancel={onCancel} />);

    expect(screen.getByText("Job: running - Collected 2 of 5 sources")).toBeTruthy();
    expect(screen.getByRole("progressbar", { name: "Run progress" })).toBeTruthy();
    await userEvent.setup().click(screen.getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  test("a final job shows no progress bar and no Cancel", () => {
    render(<JobProgress job={job("succeeded")} label="Run progress" onCancel={vi.fn()} />);

    expect(screen.getByText("Job: succeeded")).toBeTruthy();
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
  });
});

describe("ConflictNotice", () => {
  test("is an alert whose Reload button calls onReload", async () => {
    const onReload = vi.fn();
    render(<ConflictNotice message="Another person changed these settings." onReload={onReload} />);

    expect(screen.getByRole("alert").textContent).toContain("Another person changed these settings.");
    await userEvent.setup().click(screen.getByRole("button", { name: "Reload" }));
    expect(onReload).toHaveBeenCalledTimes(1);
  });
});

describe("Dialog", () => {
  test("renders nothing when closed", () => {
    render(<Dialog open={false} title="Confirm" onClose={vi.fn()}>Body</Dialog>);
    expect(screen.queryByText("Confirm")).toBeNull();
    expect(screen.queryByText("Body")).toBeNull();
  });

  test("renders a dialog named by its title when open", () => {
    render(<Dialog open title="Confirm" onClose={vi.fn()}>Body</Dialog>);
    const dialog = screen.getByRole("dialog", { name: "Confirm" });
    expect(within(dialog).getByText("Body")).toBeTruthy();
  });

  test("the Close button calls onClose", async () => {
    const onClose = vi.fn();
    render(<Dialog open title="Confirm" onClose={onClose}>Body</Dialog>);
    await userEvent.setup().click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  test("the cancel event (Escape) calls onClose", () => {
    const onClose = vi.fn();
    render(<Dialog open title="Confirm" onClose={onClose}>Body</Dialog>);
    fireEvent(screen.getByRole("dialog", { name: "Confirm" }), new Event("cancel", { cancelable: true }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  test("focus returns to the opener after closing", async () => {
    const user = userEvent.setup();
    function Host() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>Open it</button>
          <Dialog open={open} title="Confirm" onClose={() => setOpen(false)}>Body</Dialog>
        </>
      );
    }
    render(<Host />);
    const opener = screen.getByRole("button", { name: "Open it" });

    await user.click(opener);
    await user.click(screen.getByRole("button", { name: "Close" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(opener);
  });
});

describe("EmptyState", () => {
  test("shows its title", () => {
    render(<EmptyState title="Nothing here yet." />);
    expect(screen.getByText("Nothing here yet.")).toBeTruthy();
  });
});

describe("Page", () => {
  test("renders a main with the h1, description, actions and children", () => {
    render(
      <Page title="Skills" description="Ranked skills." actions={<button type="button">Start run</button>}>
        <p>Content</p>
      </Page>,
    );
    const main = screen.getByRole("main");
    expect(within(main).getByRole("heading", { level: 1, name: "Skills" })).toBeTruthy();
    expect(within(main).getByText("Ranked skills.")).toBeTruthy();
    expect(within(main).getByRole("button", { name: "Start run" })).toBeTruthy();
    expect(within(main).getByText("Content")).toBeTruthy();
  });
});
