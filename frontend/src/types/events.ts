/** Mirrors the Pydantic models in backend/reposentinel/agent. */

export type StepStatus = "pending" | "running" | "done" | "retried" | "skipped" | "failed";
export type Severity = "critical" | "high" | "medium" | "low" | "info";
export type Category =
  | "security"
  | "correctness"
  | "complexity"
  | "style"
  | "dependencies"
  | "maintainability";

export const SEVERITIES: Severity[] = ["critical", "high", "medium", "low", "info"];

export interface Step {
  id: string;
  title: string;
  tool: string;
  args: Record<string, unknown>;
  rationale: string;
  expected_outcome: string;
  status: StepStatus;
  status_reason: string | null;
  attempts: number;
}

export interface RunStats {
  tool_calls: number;
  llm_calls: number;
  retries: number;
  replans: number;
  llm_repairs: number;
  model_fallbacks: number;
  tokens_in: number;
  tokens_out: number;
  findings_dropped_ungrounded: number;
  locations_removed: number;
  severities_capped: number;
}

export interface GoalAnalysis {
  needs_clarification: boolean;
  question: string | null;
  repo_url: string | null;
  intent: string;
  focus_areas: string[];
}

export interface ToolError {
  kind: string;
  message: string;
  details: Record<string, unknown>;
}

interface Base<T extends string> {
  type: T;
  run_id: string;
  seq: number;
  ts: string;
}

export interface RunStarted extends Base<"run_started"> {
  goal: string;
  inject_failure: string | null;
  models: string[];
  prompt_version: string;
}
export interface GoalAnalyzed extends Base<"goal_analyzed"> {
  analysis: GoalAnalysis;
}
export interface NeedsClarification extends Base<"needs_clarification"> {
  question: string;
}
export interface PlanCreated extends Base<"plan_created"> {
  reasoning: string;
  steps: Step[];
}
export interface PlanRevised extends Base<"plan_revised"> {
  reason: string;
  reasoning: string;
  steps: Step[];
  removed: string[];
  added: string[];
}
export interface PlanReviewed extends Base<"plan_reviewed"> {
  sufficient: boolean;
  reasoning: string;
}
export interface StepStarted extends Base<"step_started"> {
  step_id: string;
  title: string;
  tool: string;
}
export interface StepFinished extends Base<"step_finished"> {
  step_id: string;
  status: StepStatus;
  reason: string | null;
}
export interface ToolCall extends Base<"tool_call"> {
  step_id: string;
  tool: string;
  args: Record<string, unknown>;
  attempt: number;
}
export interface ToolResult extends Base<"tool_result"> {
  step_id: string;
  tool: string;
  observation_id: string;
  summary: string;
  duration_ms: number;
}
export interface ToolErrorEvent extends Base<"tool_error"> {
  step_id: string;
  tool: string;
  observation_id: string;
  error: ToolError;
  duration_ms: number;
}
export interface Verification extends Base<"verification"> {
  step_id: string;
  observation_id: string;
  verdict: "continue" | "retry_with_changes" | "replan" | "skip";
  reasoning: string;
}
export interface Retry extends Base<"retry"> {
  step_id: string;
  attempt: number;
  reason: string;
  args_changed: boolean;
  delay_s: number;
}
export interface LLMCall extends Base<"llm_call"> {
  purpose: string;
  model: string;
  tokens_in: number;
  tokens_out: number;
  latency_ms: number;
}
export interface LLMRepair extends Base<"llm_repair"> {
  purpose: string;
  attempt: number;
  error: string;
}
export interface ModelFallback extends Base<"model_fallback"> {
  purpose: string;
  from_model: string;
  to_model: string;
  reason: string;
}
export interface FaultInjected extends Base<"fault_injected"> {
  fault: string;
  target: string;
  description: string;
}
export interface BudgetExhausted extends Base<"budget_exhausted"> {
  budget: string;
  limit: number;
  message: string;
}
export interface FindingDropped extends Base<"finding_dropped"> {
  title: string;
  evidence_ref: string;
  reason: string;
}
export interface ReportReady extends Base<"report_ready"> {
  summary: string;
  findings_by_severity: Record<Severity, number>;
}
export interface RunFinished extends Base<"run_finished"> {
  status: "completed" | "partial" | "unable" | "needs_clarification";
  duration_s: number;
  stats: RunStats;
}
export interface RunFailed extends Base<"run_failed"> {
  error: string;
}

export type RunEvent =
  | RunStarted
  | GoalAnalyzed
  | NeedsClarification
  | PlanCreated
  | PlanRevised
  | PlanReviewed
  | StepStarted
  | StepFinished
  | ToolCall
  | ToolResult
  | ToolErrorEvent
  | Verification
  | Retry
  | LLMCall
  | LLMRepair
  | ModelFallback
  | FaultInjected
  | BudgetExhausted
  | FindingDropped
  | ReportReady
  | RunFinished
  | RunFailed;

export interface Finding {
  id: string;
  title: string;
  category: Category;
  severity: Severity;
  file: string | null;
  line: number | null;
  evidence_ref: string;
  evidence_excerpt: string;
  /** What the finding rests on, worked out by the backend. Null without a location. */
  basis: "confirmed in code" | "code read, not confirmed" | "analyzer message only" | null;
  why_it_matters: string;
  suggested_fix: string;
}

export interface RecoveryEntry {
  stage: string;
  step_id: string | null;
  failure: string;
  action: string;
  outcome: string;
  count: number;
}

export interface Report {
  goal: string;
  repo: string | null;
  run_id: string;
  status: string;
  started_at: string;
  duration_s: number;
  model_used: string;
  prompt_version: string;
  summary: string;
  findings: Finding[];
  dismissed_warnings: { warning: string; evidence_ref: string; reason: string }[];
  top_recommendations: { action: string; finding_ids: string[] }[];
  recovery_log: RecoveryEntry[];
  limitations: string[];
  stats: RunStats;
}

export interface RunSummary {
  run_id: string;
  goal: string;
  status: string;
  started_at: string;
  repo: string | null;
  inject_failure: string | null;
  duration_s: number | null;
  findings_by_severity: Partial<Record<Severity, number>>;
}

export interface FaultInfo {
  mode: string;
  description: string;
}

export interface Health {
  status: "ok" | "degraded";
  api_key_configured: boolean;
  models: string[];
  unavailable_models: string[];
  error: string | null;
}
