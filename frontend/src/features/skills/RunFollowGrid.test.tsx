import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { json } from "./coverageTestKit";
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
  RESCORE,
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

// Every event that can come back from a re-score request, against everything the person can do
// while the reply is on its way or the list read that follows it is failing. Each cell checks the run
// that is followed, how often its job is polled, which controls are off, which single message is
// shown, and that the scores are read again when the job succeeds.

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const PLAIN = "That run has no postings to re-score.";
const EVENTS = {
  "(a) re-score accepted": (s: S) => {
    s.w.rescore = () => {
      s.w.add(running100({ source_run: 1 }));
      return json(running100({ source_run: 1, posting_count: 1 }), 201);
    };
  },
  "(b) 409 with an active run": (s: S) => {
    s.w.rescore = () => {
      s.w.add(running100());
      return json(
        { error: { code: "run_in_progress", message: "Another run is already active." }, current: running100({ posting_count: 999 }) },
        409,
      );
    };
  },
  "(c) POST fails": (s: S) => {
    s.w.rescore = () => json({ error: { code: "bad_request", message: PLAIN } }, 400);
  },
};
type Event = keyof typeof EVENTS;
const FAILS: Event = "(c) POST fails";

const waitRows = async () => screen.findByText("#1", { selector: "td" });
const retry = async () => {
  await user().click(screen.getByRole("button", { name: "Retry" }));
  await waitRows();
};

const SITUATIONS = {
  "(1) stays": {
    before: async () => {},
    after: async () => {},
  },
  "(2) hides the history": {
    before: async () => hideHistory(),
    after: async (_s: S, e: Event) => {
      await flush();
      // Nothing reads the list while it is hidden: only a plain failure has a message to show.
      expect(messages()).toEqual(e === FAILS ? [PLAIN] : []);
      if (e !== FAILS) await waitFor(() => expect(latest().textContent).toContain("Postings: 77"));
      await showHistory();
      await waitRows();
    },
  },
  "(3) opens a skill and comes back": {
    before: async () => openSkill(),
    after: async () => {
      await backToSkills();
      await showHistory();
      await waitRows();
    },
  },
  "(4) switches department and comes back": {
    before: async () => {
      await pickDepartment(/Mechanics/);
      await screen.findByText("No run yet.");
      await pickDepartment(/Computer Science/);
      await screen.findByRole("link", { name: "PyTorch" });
    },
    after: async () => {
      await showHistory();
      await waitRows();
    },
  },
  "(5) has the next list read fail and presses Retry": {
    before: async (s: S) => {
      s.w.runsFail = true;
    },
    after: async (s: S, e: Event) => {
      if (e === FAILS) {
        // Nothing follows a failed re-score, so the failing read is the next one: opening the list again.
        await hideHistory();
        await showHistory();
      }
      await screen.findByRole("button", { name: "Retry" });
      // One error with Retry; the notice and the conflict text wait for a list that was read.
      expect(alerts()).toHaveLength(1);
      expect(alerts()[0]).toContain("Runs are down.");
      expect(notices()).toEqual([]);
      if (e !== FAILS) {
        expect(start().disabled).toBe(true);
        expect(rescoreButtons().every((b) => b.disabled)).toBe(true);
        await waitFor(() => expect(latest().textContent).toContain("Postings: 77"));
        expect(polls(s, 100)).toBeGreaterThanOrEqual(1);
      }
      s.w.runsFail = false;
      await retry();
    },
  },
};

async function verify(s: S, e: Event) {
  if (e === FAILS) {
    // Nothing is followed: no job is read, the controls are back, one plain message stays.
    await waitFor(() => expect(start().disabled).toBe(false));
    expect(anyPolls(s)).toBe(0);
    expect(latest().textContent).toContain("Postings: 120");
    expect(rescoreButtons().length).toBeGreaterThan(0);
    expect(rescoreButtons().every((b) => !b.disabled)).toBe(true);
    expect(next().disabled).toBe(false);
    expect(messages()).toEqual([PLAIN]);
    return;
  }
  // The run is the one the server was asked about, read from the server, not the reply body.
  await waitFor(() => expect(latest().textContent).toContain("Postings: 77"));
  expect(latest().textContent).toContain("running");
  await screen.findByText("#100", { selector: "td" });
  expect(start().disabled).toBe(true);
  expect(rescoreButtons().every((b) => b.disabled)).toBe(true);
  expect(next().disabled).toBe(true);
  if (e === "(a) re-score accepted") expect(messages()).toEqual(["Started run #100, a re-score of run #1."]);
  else {
    expect(notices()).toEqual([]);
    expect(alerts()).toHaveLength(1);
    expect(alerts()[0]).toMatch(/Another run is already active.*#100/);
  }
  // Polling began at once and goes on once per interval, not twice.
  const n = polls(s, 100);
  expect(n).toBeGreaterThanOrEqual(1);
  await tick(POLL_MS);
  expect(polls(s, 100) - n).toBe(1);
  // The job succeeds: the scores are read again, once, and every control comes back.
  const reads = skillReads(s);
  s.w.finish(100);
  await tick(POLL_MS + 100);
  expect(await screen.findByText("0.90")).toBeTruthy();
  expect(skillReads(s) - reads).toBe(1);
  await waitFor(() => expect(start().disabled).toBe(false));
  await waitFor(() => expect(rescoreButtons()).toHaveLength(2));
  expect(rescoreButtons().every((b) => !b.disabled)).toBe(true);
  expect(next().disabled).toBe(false);
  const done = polls(s, 100);
  await tick(3 * POLL_MS);
  expect(polls(s, 100)).toBe(done);
  expect(alerts().join()).not.toMatch(/Another run/);
}

describe("a re-score against what the person does next", () => {
  const cells = Object.keys(EVENTS).flatMap((e) =>
    Object.keys(SITUATIONS).map((sit) => [e, sit] as [Event, keyof typeof SITUATIONS]),
  );
  test.each(cells)("%s, and the person: %s", async (e, sit) => {
    const s = world();
    EVENTS[e](s);
    renderPage();
    await loaded();
    await openedHistory();
    const release = s.w.hold("POST /api/v2/runs/1/rescore");
    await clickRescore();
    // While the request is out nothing else may start or change page.
    expect(start().disabled).toBe(true);
    expect(rescoreButtons().every((b) => b.disabled)).toBe(true);
    expect(next().disabled).toBe(true);
    await SITUATIONS[sit].before(s);
    await release();
    await flush();
    if (e !== FAILS) expect(polls(s, 100)).toBe(1);
    await SITUATIONS[sit].after(s, e);
    await verify(s, e);
  });
});

describe("when the followed job ends", () => {
  const accepted = async () => {
    const s = world();
    EVENTS["(a) re-score accepted"](s);
    renderPage();
    await loaded();
    await openedHistory();
    await clickRescore();
    await flush();
    expect(polls(s, 100)).toBe(1);
    return s;
  };

  test("with the history hidden, the scores, the run and the controls are read again", async () => {
    const s = await accepted();
    await hideHistory();
    const reads = skillReads(s);
    s.w.finish(100);
    await tick(POLL_MS + 100);
    expect(await screen.findByText("0.90")).toBeTruthy();
    expect(skillReads(s) - reads).toBe(1);
    await waitFor(() => expect(latest().textContent).toContain("succeeded"));
    await waitFor(() => expect(start().disabled).toBe(false));
  });

  test("with the history never reopened after a skill was opened, the scores are read again", async () => {
    const s = await accepted();
    await openSkill();
    await backToSkills();
    const reads = skillReads(s);
    s.w.finish(100);
    await tick(POLL_MS + 100);
    expect(await screen.findByText("0.90")).toBeTruthy();
    expect(skillReads(s) - reads).toBe(1);
    await waitFor(() => expect(start().disabled).toBe(false));
    expect(screen.queryByRole("button", { name: RESCORE })).toBeNull();
  });

  test("with a skill open, the list is read again once and shows the new scores on return", async () => {
    const s = await accepted();
    await openSkill();
    const reads = skillReads(s);
    s.w.finish(100);
    await tick(POLL_MS + 100);
    await waitFor(() => expect(skillReads(s) - reads).toBe(1));
    await backToSkills();
    expect(await screen.findByText("0.90")).toBeTruthy();
    await waitFor(() => expect(start().disabled).toBe(false));
    const done = polls(s, 100);
    await tick(3 * POLL_MS);
    expect(polls(s, 100)).toBe(done);
  });

  test("with the history open, the list shows the run as succeeded", async () => {
    const s = await accepted();
    s.w.finish(100);
    await tick(POLL_MS + 100);
    expect(await within(await screen.findByText("#100", { selector: "td" }).then((c) => c.closest("tr") as HTMLElement)).findByText("succeeded")).toBeTruthy();
    expect(await screen.findByText("0.90")).toBeTruthy();
  });
});
