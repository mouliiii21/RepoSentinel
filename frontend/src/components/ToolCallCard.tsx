import { ChevronDown, CircleCheck, CircleX, LoaderCircle, Terminal } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { memo, useState } from "react";
import { duration, visibleArgs } from "../lib/format";
import { fade, softSpring, spring } from "../lib/motion";
import type { ToolItem } from "../state/runReducer";
import type { Verification } from "../types/events";

const VERDICTS: Record<Verification["verdict"], { label: string; className: string }> = {
  continue: { label: "continue", className: "border-accent/25 bg-accent-soft text-accent" },
  retry_with_changes: { label: "retry", className: "border-medium/30 bg-medium-soft text-medium" },
  replan: { label: "replan", className: "border-replan/30 bg-replan-soft text-replan" },
  skip: { label: "skip", className: "border-line bg-subtle text-ink-2" },
};

/** One tool call from start to verdict. */
export const ToolCallCard = memo(function ToolCallCard({ item }: { item: ToolItem }) {
  const [open, setOpen] = useState(false);
  const { call, outcome, verdict } = item;
  const failed = outcome?.type === "tool_error";
  const args = visibleArgs(call.args);
  const text =
    outcome?.type === "tool_result"
      ? outcome.summary
      : outcome && `${outcome.error.kind}: ${outcome.error.message}`;

  return (
    <motion.article
      layout
      transition={softSpring}
      className={`glass overflow-hidden rounded-xl ${failed ? "border-critical/30" : ""}`}
    >
      <motion.button
        layout="position"
        type="button"
        onClick={() => setOpen(!open)}
        disabled={!outcome}
        aria-expanded={open}
        className="flex w-full items-center gap-3 px-4 py-3 text-left"
      >
        <Outcome failed={failed} pending={!outcome} />
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
            <span className="font-mono text-[0.8125rem] font-medium text-ink">{call.tool}</span>
            {call.attempt > 1 && (
              <span className="rounded bg-medium-soft px-1.5 py-px font-mono text-[0.6875rem] text-medium">
                attempt {call.attempt}
              </span>
            )}
            {args.map(([key, value]) => (
              <span
                key={key}
                title={`${key}: ${value}`}
                className="max-w-56 truncate rounded bg-subtle px-1.5 py-px font-mono text-[0.6875rem] text-ink-2"
              >
                {key}={value}
              </span>
            ))}
          </span>
          {failed && <span className="mt-1 block text-[0.8125rem] text-critical">{text}</span>}
        </span>
        {outcome && (
          <span className="flex shrink-0 items-center gap-2.5 font-mono text-[0.6875rem] text-muted">
            <span className="hidden sm:inline">{outcome.observation_id}</span>
            <span className="tabular-nums">{duration(outcome.duration_ms)}</span>
            <motion.span animate={{ rotate: open ? 180 : 0 }} transition={spring}>
              <ChevronDown className="size-3.5" aria-hidden />
            </motion.span>
          </span>
        )}
      </motion.button>
      <AnimatePresence initial={false}>
        {open && outcome && (
          <motion.div
            layout="position"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={fade}
            className="space-y-3 border-t border-line px-4 py-3"
          >
            <Block title="Arguments" text={JSON.stringify(call.args, null, 2)} />
            <Block title={failed ? "Error" : "Result summary"} text={text ?? ""} />
          </motion.div>
        )}
      </AnimatePresence>
      <AnimatePresence initial={false}>
        {verdict && (
          <motion.div
            layout="position"
            initial={{ opacity: 0, y: -4 }}
            animate={{ opacity: 1, y: 0, transition: spring }}
            className="flex items-start gap-2.5 border-t border-line px-4 py-2.5"
          >
            <span
              className={`mt-px shrink-0 rounded-full border px-2 py-px font-mono text-[0.6875rem] ${VERDICTS[verdict.verdict].className}`}
            >
              {VERDICTS[verdict.verdict].label}
            </span>
            <p className="text-[0.8125rem] leading-relaxed text-ink-2">{verdict.reasoning}</p>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.article>
  );
});

function Outcome({ failed, pending }: { failed: boolean; pending: boolean }) {
  if (pending) return <LoaderCircle className="size-4 animate-spin text-accent" aria-label="running" />;
  if (failed) return <CircleX className="size-4 text-critical" aria-label="failed" />;
  return <CircleCheck className="size-4 text-accent" aria-label="succeeded" />;
}

function Block({ title, text }: { title: string; text: string }) {
  return (
    <div>
      <p className="label mb-1.5 flex items-center gap-1.5">
        <Terminal className="size-3" aria-hidden />
        {title}
      </p>
      <pre className="max-h-72 overflow-auto rounded-lg bg-subtle p-3 font-mono text-[0.75rem] leading-relaxed whitespace-pre-wrap text-ink-2">
        {text}
      </pre>
    </div>
  );
}
