import {
  ArrowLeftRight,
  CircleSlash,
  FileCheck2,
  Hammer,
  ListChecks,
  OctagonX,
  RotateCw,
  Route,
  ScanEye,
  Target,
  TimerOff,
  Zap,
  type LucideIcon,
} from "lucide-react";
import { memo, type ReactNode } from "react";
import { repoSlug, shortModel } from "../lib/format";
import type { RunEvent } from "../types/events";

type Tone = "plain" | "recovery" | "fault" | "replan" | "good" | "bad";

const TONES: Record<Tone, { card: string; icon: string }> = {
  plain: { card: "border-line bg-surface/90 shadow-card", icon: "text-muted" },
  recovery: { card: "border-medium/30 bg-medium-soft", icon: "text-medium" },
  fault: { card: "border-medium/60 bg-medium-tint", icon: "text-medium" },
  replan: { card: "border-replan/30 bg-replan-soft", icon: "text-replan" },
  good: { card: "border-accent/30 bg-accent-soft", icon: "text-accent" },
  bad: { card: "border-critical/40 bg-critical-soft", icon: "text-critical" },
};

interface Content {
  icon: LucideIcon;
  tone: Tone;
  title: ReactNode;
  text?: ReactNode;
}

/** One event that is not a tool call. Anything about recovery stands out by color and icon. */
export const EventCard = memo(function EventCard({ event }: { event: RunEvent }) {
  if (event.type === "step_started") {
    return (
      <div className="flex items-center gap-3 pt-4">
        <span className="font-mono text-xs text-accent">{event.step_id}</span>
        <h3 className="text-sm font-medium text-ink">{event.title}</h3>
        <span className="h-px flex-1 bg-gradient-to-r from-line-strong to-transparent" />
      </div>
    );
  }
  const content = describe(event);
  if (!content) return null;
  const { icon: Icon, tone, title, text } = content;
  return (
    <article className={`flex gap-3 rounded-xl border px-4 py-3 ${TONES[tone].card}`}>
      <Icon className={`mt-0.5 size-4 shrink-0 ${TONES[tone].icon}`} aria-hidden />
      <div className="min-w-0">
        <p className="text-sm font-medium text-ink">{title}</p>
        {text && (
          <p className="mt-0.5 text-[0.8125rem] leading-relaxed break-words text-ink-2">{text}</p>
        )}
      </div>
    </article>
  );
});

function describe(event: RunEvent): Content | null {
  switch (event.type) {
    case "goal_analyzed":
      return {
        icon: Target,
        tone: "plain",
        title: repoSlug(event.analysis.repo_url) ?? "Goal analyzed",
        text: event.analysis.intent,
      };
    case "plan_created":
      return {
        icon: ListChecks,
        tone: "good",
        title: `Plan ready, ${event.steps.length} steps`,
        text: event.reasoning,
      };
    case "plan_revised":
      return {
        icon: Route,
        tone: "replan",
        title: `Plan revised: ${event.removed.length} removed, ${event.added.length} added`,
        text: event.reason,
      };
    case "plan_reviewed":
      return {
        icon: ScanEye,
        tone: event.sufficient ? "good" : "replan",
        title: event.sufficient ? "Review: the evidence is enough" : "Review: more evidence needed",
        text: event.reasoning,
      };
    case "retry":
      return {
        icon: RotateCw,
        tone: "recovery",
        title: `Retrying with ${event.args_changed ? "new" : "the same"} arguments`,
        text: event.delay_s > 0 ? `After a ${event.delay_s}s backoff` : undefined,
      };
    case "llm_repair":
      return {
        icon: Hammer,
        tone: "recovery",
        title: `Repairing the ${event.purpose} output, attempt ${event.attempt}`,
        text: event.error,
      };
    case "model_fallback":
      return {
        icon: ArrowLeftRight,
        tone: "recovery",
        title: `Model fallback: ${shortModel(event.from_model)} to ${shortModel(event.to_model)}`,
        text: `${event.purpose}: ${event.reason}`,
      };
    case "fault_injected":
      return {
        icon: Zap,
        tone: "fault",
        title: (
          <>
            Fault injected: <span className="font-mono">{event.fault}</span>
          </>
        ),
        text: event.description,
      };
    case "budget_exhausted":
      return {
        icon: TimerOff,
        tone: "bad",
        title: "Stopped early",
        text: event.message,
      };
    case "finding_dropped":
      return {
        icon: CircleSlash,
        tone: "recovery",
        title: `Dropped an ungrounded finding: ${event.title}`,
        text: event.reason,
      };
    case "report_ready":
      return { icon: FileCheck2, tone: "good", title: "Report ready", text: event.summary };
    case "run_failed":
      return { icon: OctagonX, tone: "bad", title: "Run failed", text: event.error };
    default:
      return null;
  }
}
