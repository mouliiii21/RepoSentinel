/** Derives everything the UI shows from the event stream. */

import type {
  GoalAnalysis,
  RunEvent,
  RunStats,
  Severity,
  Step,
  ToolCall,
  ToolErrorEvent,
  ToolResult,
  Verification,
} from "../types/events";

export type RunPhase =
  | "connecting"
  | "running"
  | "completed"
  | "partial"
  | "unable"
  | "needs_clarification"
  | "failed"
  | "interrupted";

/** A tool call grows into one card: the call, then its outcome, then the verdict on it. */
export interface ToolItem {
  kind: "tool";
  seq: number;
  call: ToolCall;
  outcome: ToolResult | ToolErrorEvent | null;
  verdict: Verification | null;
}

export interface EventItem {
  kind: "event";
  seq: number;
  event: RunEvent;
}

export type FeedItem = ToolItem | EventItem;

export interface RunState {
  runId: string | null;
  phase: RunPhase;
  goal: string;
  fault: string | null;
  analysis: GoalAnalysis | null;
  planReasoning: string | null;
  steps: Step[];
  /** Why a step was added by a revision, by step id. */
  addedBecause: Record<string, string>;
  feed: FeedItem[];
  stats: RunStats;
  model: string | null;
  findings: Partial<Record<Severity, number>> | null;
  reportReady: boolean;
  question: string | null;
  error: string | null;
  startedAt: number | null;
  durationS: number | null;
  lastSeq: number;
}

export type RunAction =
  | { type: "open"; runId: string; goal?: string }
  | { type: "event"; event: RunEvent }
  | { type: "closed"; error: string | null };

const NO_STATS: RunStats = {
  tool_calls: 0,
  llm_calls: 0,
  retries: 0,
  replans: 0,
  llm_repairs: 0,
  model_fallbacks: 0,
  tokens_in: 0,
  tokens_out: 0,
  findings_dropped_ungrounded: 0,
  locations_removed: 0,
  severities_capped: 0,
};

export const initialRunState: RunState = {
  runId: null,
  phase: "connecting",
  goal: "",
  fault: null,
  analysis: null,
  planReasoning: null,
  steps: [],
  addedBecause: {},
  feed: [],
  stats: NO_STATS,
  model: null,
  findings: null,
  reportReady: false,
  question: null,
  error: null,
  startedAt: null,
  durationS: null,
  lastSeq: 0,
};

export const isLive = (phase: RunPhase) => phase === "connecting" || phase === "running";

export function runReducer(state: RunState, action: RunAction): RunState {
  switch (action.type) {
    case "open":
      return { ...initialRunState, runId: action.runId, goal: action.goal ?? "" };
    case "closed":
      if (!isLive(state.phase)) return state;
      return {
        ...state,
        phase: action.error ? "failed" : "interrupted",
        error: action.error ?? "The run stopped before it finished",
      };
    case "event":
      // A reconnect can repeat events, and a slow stream can deliver one for the previous run.
      if (action.event.seq <= state.lastSeq || action.event.run_id !== state.runId) return state;
      return { ...applyEvent(state, action.event), lastSeq: action.event.seq };
  }
}

function applyEvent(state: RunState, event: RunEvent): RunState {
  switch (event.type) {
    case "run_started":
      return {
        ...state,
        phase: "running",
        goal: event.goal,
        fault: event.inject_failure,
        model: event.models[0] ?? null,
        startedAt: Date.parse(event.ts),
      };
    case "goal_analyzed":
      return show({ ...state, analysis: event.analysis }, event);
    case "needs_clarification":
      return { ...state, question: event.question };
    case "plan_created":
      return show({ ...state, steps: event.steps, planReasoning: event.reasoning }, event);
    case "plan_revised": {
      const added = Object.fromEntries(event.added.map((id) => [id, event.reason]));
      return show(
        {
          ...state,
          steps: event.steps,
          addedBecause: { ...state.addedBecause, ...added },
          stats: bump(state.stats, "replans"),
        },
        event,
      );
    }
    case "step_started":
      return show(updateStep(state, event.step_id, { status: "running" }), event);
    case "step_finished":
      return updateStep(state, event.step_id, {
        status: event.status,
        status_reason: event.reason,
      });
    case "tool_call": {
      const item: ToolItem = {
        kind: "tool",
        seq: event.seq,
        call: event,
        outcome: null,
        verdict: null,
      };
      return updateStep({ ...state, feed: [...state.feed, item] }, event.step_id, {
        attempts: event.attempt,
      });
    }
    case "tool_result":
      return updateLastTool(countToolCall(state), event.step_id, { outcome: event });
    case "tool_error": {
      // Rejected arguments never reach the tool, so they are not a tool call.
      const reached = event.error.kind !== "invalid_input";
      return updateLastTool(reached ? countToolCall(state) : state, event.step_id, {
        outcome: event,
      });
    }
    case "verification":
      return updateLastTool(state, event.step_id, { verdict: event });
    case "retry":
      return show({ ...state, stats: bump(state.stats, "retries") }, event);
    case "llm_call": {
      const stats = {
        ...state.stats,
        llm_calls: state.stats.llm_calls + 1,
        tokens_in: state.stats.tokens_in + event.tokens_in,
        tokens_out: state.stats.tokens_out + event.tokens_out,
      };
      return { ...state, stats, model: event.model };
    }
    case "llm_repair":
      return show({ ...state, stats: bump(state.stats, "llm_repairs") }, event);
    case "model_fallback":
      return show({ ...state, stats: bump(state.stats, "model_fallbacks") }, event);
    case "finding_dropped":
      return show({ ...state, stats: bump(state.stats, "findings_dropped_ungrounded") }, event);
    case "report_ready":
      return show({ ...state, reportReady: true, findings: event.findings_by_severity }, event);
    case "run_finished":
      return { ...state, phase: event.status, durationS: event.duration_s, stats: event.stats };
    case "run_failed":
      return show({ ...state, phase: "failed", error: event.error }, event);
    case "fault_injected": {
      // A fault fires in the middle of the call it breaks. Shown first, it reads as the cause.
      const last = state.feed.at(-1);
      if (last?.kind !== "tool" || last.outcome) return show(state, event);
      const before = show({ ...state, feed: state.feed.slice(0, -1) }, event);
      return { ...before, feed: [...before.feed, last] };
    }
    case "plan_reviewed":
    case "budget_exhausted":
      return show(state, event);
  }
}

function show(state: RunState, event: RunEvent): RunState {
  return { ...state, feed: [...state.feed, { kind: "event", seq: event.seq, event }] };
}

function bump(stats: RunStats, key: keyof RunStats): RunStats {
  return { ...stats, [key]: stats[key] + 1 };
}

function countToolCall(state: RunState): RunState {
  return { ...state, stats: bump(state.stats, "tool_calls") };
}

function updateStep(state: RunState, id: string, change: Partial<Step>): RunState {
  return {
    ...state,
    steps: state.steps.map((step) => (step.id === id ? { ...step, ...change } : step)),
  };
}

/** Change the newest card of a step, leaving every other card the same object so it can be memoized. */
function updateLastTool(
  state: RunState,
  stepId: string,
  change: Partial<Pick<ToolItem, "outcome" | "verdict">>,
): RunState {
  const index = state.feed.findLastIndex(
    (item) => item.kind === "tool" && item.call.step_id === stepId,
  );
  const item = state.feed[index];
  if (item?.kind !== "tool") return state;
  return { ...state, feed: state.feed.with(index, { ...item, ...change }) };
}
