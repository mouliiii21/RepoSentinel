import { describe, expect, it } from "vitest";
import type { RunEvent, Step } from "../types/events";
import { initialRunState, runReducer, type RunState, type ToolItem } from "./runReducer";

type Draft = { type: RunEvent["type"]; [key: string]: unknown };

function play(drafts: Draft[], from: RunState = open()): RunState {
  return drafts.reduce((state, draft) => {
    const event = { run_id: "r", seq: state.lastSeq + 1, ts: "2026-01-01T00:00:00Z", ...draft };
    return runReducer(state, { type: "event", event: event as unknown as RunEvent });
  }, from);
}

const open = () => runReducer(initialRunState, { type: "open", runId: "r" });

function step(id: string, status: Step["status"] = "pending"): Step {
  return {
    id,
    title: id,
    tool: "github_repo",
    args: {},
    rationale: "",
    expected_outcome: "",
    status,
    status_reason: null,
    attempts: 0,
  };
}

const started: Draft = { type: "run_started", goal: "g", inject_failure: null, models: ["big"] };
const planned: Draft = { type: "plan_created", reasoning: "why", steps: [step("s1"), step("s2")] };
const call = (id: string, attempt = 1): Draft => ({
  type: "tool_call",
  step_id: id,
  tool: "github_repo",
  args: {},
  attempt,
});
const result = (id: string): Draft => ({
  type: "tool_result",
  step_id: id,
  tool: "github_repo",
  observation_id: "obs_1",
  summary: "ok",
  duration_ms: 5,
});
const error = (id: string, kind: string): Draft => ({
  type: "tool_error",
  step_id: id,
  tool: "github_repo",
  observation_id: "obs_1",
  error: { kind, message: "m", details: {} },
  duration_ms: 5,
});

describe("runReducer", () => {
  it("follows a step from pending to finished", () => {
    const running = play([started, planned, { type: "step_started", step_id: "s1" }]);
    expect(running.steps.map((s) => s.status)).toEqual(["running", "pending"]);
    const done = play(
      [{ type: "step_finished", step_id: "s1", status: "retried", reason: "fine" }],
      running,
    );
    expect(done.steps[0]).toMatchObject({ status: "retried", status_reason: "fine" });
  });

  it("puts a call, its outcome and the verdict on one card", () => {
    const verdict: Draft = {
      type: "verification",
      step_id: "s1",
      observation_id: "obs_1",
      verdict: "continue",
      reasoning: "good",
    };
    const state = play([started, planned, call("s1"), result("s1"), verdict]);
    const cards = state.feed.filter((item): item is ToolItem => item.kind === "tool");
    expect(cards).toHaveLength(1);
    expect(cards[0]?.outcome?.type).toBe("tool_result");
    expect(cards[0]?.verdict?.verdict).toBe("continue");
  });

  it("gives a retry its own card and leaves the first one untouched", () => {
    const first = play([started, planned, call("s1"), error("s1", "timeout")]);
    const before = first.feed.find((item) => item.kind === "tool");
    const second = play(
      [{ type: "retry", step_id: "s1", attempt: 2 }, call("s1", 2), result("s1")],
      first,
    );
    const cards = second.feed.filter((item): item is ToolItem => item.kind === "tool");
    expect(cards.map((card) => card.outcome?.type)).toEqual(["tool_error", "tool_result"]);
    expect(cards[0]).toBe(before);
    expect(second.stats).toMatchObject({ retries: 1, tool_calls: 2 });
  });

  it("shows a fault above the call it breaks", () => {
    const fault: Draft = { type: "fault_injected", fault: "tool_timeout", target: "t" };
    const state = play([started, planned, call("s1"), fault, error("s1", "timeout")]);
    const kinds = state.feed.map((item) => (item.kind === "tool" ? "tool" : item.event.type));
    expect(kinds).toEqual(["plan_created", "fault_injected", "tool"]);
    expect(state.feed.at(-1)).toMatchObject({ outcome: { type: "tool_error" } });
  });

  it("does not count rejected arguments as a tool call", () => {
    const state = play([started, planned, call("s1"), error("s1", "invalid_input")]);
    expect(state.stats.tool_calls).toBe(0);
  });

  it("replaces the plan on a revision and remembers why steps were added", () => {
    const state = play([
      started,
      planned,
      {
        type: "plan_revised",
        reason: "nothing to check",
        reasoning: "",
        steps: [step("s1", "done"), step("s3")],
        removed: ["s2"],
        added: ["s3"],
      },
    ]);
    expect(state.steps.map((s) => s.id)).toEqual(["s1", "s3"]);
    expect(state.addedBecause).toEqual({ s3: "nothing to check" });
    expect(state.stats.replans).toBe(1);
  });

  it("adds up tokens and tracks the model that answered", () => {
    const llm = (model: string): Draft => ({
      type: "llm_call",
      purpose: "verifier",
      model,
      tokens_in: 100,
      tokens_out: 20,
    });
    const state = play([started, llm("big"), llm("small")]);
    expect(state.stats).toMatchObject({ llm_calls: 2, tokens_in: 200, tokens_out: 40 });
    expect(state.model).toBe("small");
  });

  it("ignores repeated events and events of another run", () => {
    const state = play([started, planned]);
    const repeated = { ...planned, run_id: "r", seq: 1, ts: "" } as unknown as RunEvent;
    const foreign = { ...planned, run_id: "other", seq: 99, ts: "" } as unknown as RunEvent;
    expect(runReducer(state, { type: "event", event: repeated })).toBe(state);
    expect(runReducer(state, { type: "event", event: foreign })).toBe(state);
  });

  it("uses the final statistics the server sends", () => {
    const stats = { ...initialRunState.stats, tool_calls: 7 };
    const state = play([
      started,
      { type: "report_ready", summary: "s", findings_by_severity: { high: 2 } },
      { type: "run_finished", status: "completed", duration_s: 12, stats },
    ]);
    expect(state).toMatchObject({ phase: "completed", durationS: 12, reportReady: true });
    expect(state.stats.tool_calls).toBe(7);
  });

  it("asks for clarification", () => {
    const state = play([
      started,
      { type: "needs_clarification", question: "Which one?" },
      { type: "run_finished", status: "needs_clarification", duration_s: 1, stats: {} },
    ]);
    expect(state).toMatchObject({ phase: "needs_clarification", question: "Which one?" });
  });

  it("tells a stream that ended early from one that ended properly", () => {
    const cut = runReducer(play([started]), { type: "closed", error: null });
    expect(cut.phase).toBe("interrupted");
    const refused = runReducer(open(), { type: "closed", error: "gone" });
    expect(refused).toMatchObject({ phase: "failed", error: "gone" });
    const finished = play([started, { type: "run_finished", status: "completed", stats: {} }]);
    expect(runReducer(finished, { type: "closed", error: null })).toBe(finished);
  });
});
