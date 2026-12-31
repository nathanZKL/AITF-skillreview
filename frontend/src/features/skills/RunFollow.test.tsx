import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { json, run } from "./coverageTestKit";
import { POLL_MS } from "./SkillsPage";
import {
  alerts,
  anyPolls,
  backToSkills,
  clickRescore,
  flush,
  hideHistory,
  latest,
  loaded,
  messages,
  next,
  notices,
  openedHistory,
  openSkill,
  pickDepartment,
  polls,
  renderPage,
  rescoreButtons,
  running100,
  showHistory,
  skillReads,
  start,
  tick,
  user,
  world,
  type S,
} from "./runFollowKit";

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const RUNS_3 = "GET /api/v2/runs?department=3";
const RESCORE_POST = "POST /api/v2/runs/1/rescore";
const accept = (s: S) => {
  s.w.rescore = () => {
    s.w.add(running100({ source_run: 1 }));
    return json(running100({ source_run: 1, posting_count: 1 }), 201);
  };
};
const conflict = (s: S) => {
  s.w.rescore = () => {
    s.w.add(running100());
    return json(
      { error: { code: "run_in_progress", message: "Another run is already active." }, current: running100({ posting_count: 999 }) },
      409,
    );
  };
};
const ready = async (arm: (s: S) => void) => {
  const s = world();
  arm(s);
  renderPage();
  await loaded();
  await openedHistory();
  return s;
};
const controlsOff = () => {
  expect(start().disabled).toBe(true);
  expect(rescoreButtons().every((b) => b.disabled)).toBe(true);
  expect(next().disabled).toBe(true);
};
const pollsOncePerInterval = async (s: S, id: number) => {
  const n = polls(s, id);
  expect(n).toBeGreaterThanOrEqual(1);
  await tick(POLL_MS);
  expect(polls(s, id) - n).toBe(1);
};
const succeeds = async (s: S, id: number) => {
  const reads = skillReads(s);
  s.w.finish(id);
  await tick(POLL_MS + 100);
  expect(await screen.findByText("0.90")).toBeTruthy();
  expect(skillReads(s) - reads).toBe(1);
};

describe("an accepted re-score survives the history panel", () => {
  test("opening a skill while the first-page read is pending, then reopening the history, shows run #100 running with every control off, polling on, and a refresh on success", async () => {
    const s = await ready(accept);
    const listRead = s.w.hold(RUNS_3);
    await clickRescore();
    await flush();
    expect(polls(s, 100)).toBe(1);
    await openSkill();
    await backToSkills();
    await listRead();
    await showHistory();
    await screen.findByText("#100", { selector: "td" });
    expect(within(screen.getByText("#100", { selector: "td" }).closest("tr") as HTMLElement).getByText("running")).toBeTruthy();
    controlsOff();
    expect(messages()).toEqual(["Started run #100, a re-score of run #1."]);
    await waitFor(() => expect(latest().textContent).toContain("Postings: 77"));
    await pollsOncePerInterval(s, 100);
    await succeeds(s, 100);
    await waitFor(() => expect(start().disabled).toBe(false));
    const done = polls(s, 100);
    await tick(3 * POLL_MS);
    expect(polls(s, 100)).toBe(done);
  });

  test("the same, when the first-page read that was pending failed and the list is opened again", async () => {
    const s = await ready(accept);
    s.w.runsFail = true;
    const listRead = s.w.hold(RUNS_3);
    await clickRescore();
    await flush();
    await openSkill();
    await backToSkills();
    await listRead();
    await showHistory();
    await screen.findByRole("button", { name: "Retry" });
    expect(alerts()).toHaveLength(1);
    expect(notices()).toEqual([]);
    expect(start().disabled).toBe(true);
    expect(polls(s, 100)).toBeGreaterThanOrEqual(1);
    await pollsOncePerInterval(s, 100);
    s.w.runsFail = false;
    await user().click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText("#100", { selector: "td" });
    controlsOff();
    expect(messages()).toEqual(["Started run #100, a re-score of run #1."]);
    await succeeds(s, 100);
  });
});

describe("a 409 followed by a failed first-page read", () => {
  test("shows one error with Retry, and after Retry returns the conflicting run as succeeded the panel no longer says a run is in progress", async () => {
    const s = await ready(conflict);
    s.w.runsFail = true;
    await clickRescore();
    await screen.findByRole("button", { name: "Retry" });
    expect(alerts()).toHaveLength(1);
    expect(alerts()[0]).toContain("Runs are down.");
    expect(alerts().join()).not.toMatch(/Another run/);
    expect(start().disabled).toBe(true);
    s.w.runsFail = false;
    s.w.finish(100);
    await user().click(screen.getByRole("button", { name: "Retry" }));
    const row = await screen.findByText("#100", { selector: "td" });
    expect(within(row.closest("tr") as HTMLElement).getByText("succeeded")).toBeTruthy();
    expect(messages()).toEqual([]);
    await tick(POLL_MS + 100);
    await waitFor(() => expect(start().disabled).toBe(false));
    expect(await screen.findByText("0.90")).toBeTruthy();
  });
});

describe("the page follows the highest run it knows", () => {
  const away = async (s: S) => {
    await pickDepartment(/Mechanics/);
    await screen.findByText("No run yet.");
    return s;
  };

  test.each([
    ["an older running run", () => run({ id: 5, status: "running", job: 55 }), 55],
    ["an older finished run", () => run({ id: 1, status: "succeeded", job: 41 }), 41],
  ])("a first runs read that answers late with %s never moves the page back from run #100", async (_name, stale, staleJob) => {
    const s = await ready(accept);
    const post = s.w.hold(RESCORE_POST);
    await clickRescore();
    await away(s);
    // The department's first read, taken before run #100 existed, is slow.
    s.w.runs = [stale()];
    const firstRead = s.w.hold(RUNS_3);
    await pickDepartment(/Computer Science/);
    await screen.findByRole("link", { name: "PyTorch" });
    await post();
    await flush();
    expect(polls(s, 100)).toBe(1);
    await waitFor(() => expect(latest().textContent).toContain("Postings: 77"));
    await firstRead();
    await flush();
    expect(latest().textContent).toContain("Postings: 77");
    expect(latest().textContent).toContain("running");
    expect(polls(s, staleJob)).toBe(0);
    expect(start().disabled).toBe(true);
    await pollsOncePerInterval(s, 100);
  });

  test("a reply for a department that is no longer shown changes nothing", async () => {
    const s = await ready(accept);
    const post = s.w.hold(RESCORE_POST);
    await clickRescore();
    await away(s);
    await post();
    await flush();
    expect(screen.getByText("No run yet.")).toBeTruthy();
    expect(anyPolls(s)).toBe(0);
    expect(alerts()).toEqual([]);
    await waitFor(() => expect(start().disabled).toBe(false));
    await tick(3 * POLL_MS);
    expect(anyPolls(s)).toBe(0);
  });

  test("a failed reply for a department that is no longer shown shows no message there", async () => {
    const s = await ready((x) => {
      x.w.rescore = () => json({ error: { code: "bad_request", message: "That run has no postings to re-score." } }, 400);
    });
    const post = s.w.hold(RESCORE_POST);
    await clickRescore();
    await away(s);
    await post();
    await flush();
    expect(messages()).toEqual([]);
    expect(start().disabled).toBe(false);
  });

  test("the reply of the first visit follows run #100 once the person is back, and polls it once", async () => {
    const s = await ready(accept);
    const post = s.w.hold(RESCORE_POST);
    await clickRescore();
    await away(s);
    // The server has not made the run yet when the department is read again.
    s.w.runs = s.w.runs.filter((r) => r.id === 1);
    await pickDepartment(/Computer Science/);
    await screen.findByText("Postings: 120");
    expect(start().disabled).toBe(true);
    await post();
    await flush();
    expect(polls(s, 100)).toBe(1);
    await waitFor(() => expect(latest().textContent).toContain("Postings: 77"));
    await pollsOncePerInterval(s, 100);
    await succeeds(s, 100);
  });
});

describe("Start run follows the run the server reports", () => {
  test("the Latest run panel shows the run read from the server, and its job is polled at once", async () => {
    const s = world();
    s.w.start = () => {
      s.w.add(run({ id: 20, status: "running", job: 70, posting_count: 33 }));
      return json(run({ id: 20, status: "running", job: 70, posting_count: 1 }), 201);
    };
    s.w.jobs[70] = "running";
    renderPage();
    await loaded();
    await user().click(start());
    await waitFor(() => expect(latest().textContent).toContain("Postings: 33"));
    expect(latest().textContent).not.toContain("Postings: 1 ");
    expect(polls(s, 70)).toBe(1);
    expect(start().disabled).toBe(true);
    await pollsOncePerInterval(s, 70);
  });
});

describe("the Latest run panel is one snapshot of the followed run", () => {
  test("a failed read shows one error with Retry, polling goes on, and Retry shows the run", async () => {
    const s = await ready(accept);
    s.w.detailFail = true;
    await clickRescore();
    await flush();
    await waitFor(() => expect(within(latest()).getByRole("button", { name: "Retry" })).toBeTruthy());
    expect(within(latest()).getAllByRole("alert")).toHaveLength(1);
    expect(latest().textContent).toContain("Run is down.");
    expect(latest().textContent).not.toContain("Postings");
    await pollsOncePerInterval(s, 100);
    s.w.detailFail = false;
    await user().click(within(latest()).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(latest().textContent).toContain("Postings: 77"));
    expect(within(latest()).queryByRole("alert")).toBeNull();
  });

  test("when two reads are out the newest one wins, whichever answers last", async () => {
    const s = await ready(accept);
    const first = s.w.hold("GET /api/v2/runs/100");
    await clickRescore();
    await flush();
    // The first read saw the run running; the job then ends and the second read sees it finished.
    s.w.finish(100);
    await tick(POLL_MS + 100);
    await waitFor(() => expect(latest().textContent).toContain("succeeded"));
    await first();
    await flush();
    expect(latest().textContent).toContain("succeeded");
    expect(latest().textContent).not.toContain("running");
  });
});

describe("a re-score that is not accepted and names no active run", () => {
  test.each([
    ["a 500", () => json({ error: { code: "x", message: "The server broke." } }, 500), "The server broke."],
    [
      "a lost connection",
      () => {
        throw new TypeError("Failed to fetch");
      },
      "Could not re-score the run.",
    ],
    [
      "a 409 that names a run of another department",
      () =>
        json(
          { error: { code: "run_in_progress", message: "Another run is already active." }, current: running100({ department: 4 }) },
          409,
        ),
      "Another run is already active.",
    ],
  ])("%s is one plain message, nothing is followed and the controls come back", async (_name, reply, text) => {
    const s = await ready((x) => (x.w.rescore = reply));
    await clickRescore();
    await waitFor(() => expect(messages()).toEqual([text]));
    expect(anyPolls(s)).toBe(0);
    expect(latest().textContent).toContain("Postings: 120");
    await waitFor(() => expect(start().disabled).toBe(false));
    expect(rescoreButtons().every((b) => !b.disabled)).toBe(true);
  });

  test("the message is cleared by the next re-score", async () => {
    const s = await ready((x) => (x.w.rescore = () => json({ error: { code: "x", message: "The server broke." } }, 500)));
    await clickRescore();
    await waitFor(() => expect(messages()).toEqual(["The server broke."]));
    accept(s);
    await waitFor(() => expect(rescoreButtons()[0].disabled).toBe(false));
    await clickRescore();
    await screen.findByText("Started run #100, a re-score of run #1.");
    expect(messages()).toEqual(["Started run #100, a re-score of run #1."]);
  });

  test("the message is cleared by a page change", async () => {
    await ready((x) => (x.w.rescore = () => json({ error: { code: "x", message: "The server broke." } }, 500)));
    await clickRescore();
    await waitFor(() => expect(messages()).toEqual(["The server broke."]));
    await waitFor(() => expect(next().disabled).toBe(false));
    await user().click(next());
    await screen.findByText("#0", { selector: "td" });
    expect(messages()).toEqual([]);
  });

  test("with the history hidden the message still shows beside the panel, and a failed read shows only its own error", async () => {
    const s = await ready((x) => (x.w.rescore = () => json({ error: { code: "x", message: "The server broke." } }, 500)));
    await clickRescore();
    await waitFor(() => expect(messages()).toEqual(["The server broke."]));
    await hideHistory();
    expect(messages()).toEqual(["The server broke."]);
    s.w.runsFail = true;
    await showHistory();
    await screen.findByRole("button", { name: "Retry" });
    expect(alerts()).toHaveLength(1);
    expect(alerts()[0]).toContain("Runs are down.");
  });
});
