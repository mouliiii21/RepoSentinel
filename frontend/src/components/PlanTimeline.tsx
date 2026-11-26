import { AnimatePresence, LayoutGroup, motion } from "motion/react";
import { memo, useState } from "react";
import { fade, softSpring, spring, staggerDelay } from "../lib/motion";
import type { Step } from "../types/events";
import { StepStatusIcon } from "./StepStatusIcon";

interface Props {
  steps: Step[];
  reasoning: string | null;
  addedBecause: Record<string, string>;
  /** Whether the run is still going, so that a missing plan may still arrive. */
  live: boolean;
}

/** The plan. Steps a revision removes collapse away, and the ones it adds slide in. */
export function PlanTimeline({ steps, reasoning, addedBecause, live }: Props) {
  const finished = steps.filter((s) => s.status !== "pending" && s.status !== "running").length;
  return (
    <section aria-label="Plan" className="flex flex-col gap-3">
      <header className="flex items-baseline justify-between">
        <h2 className="label">Plan</h2>
        {steps.length > 0 && (
          <span className="font-mono text-xs text-muted tabular-nums">
            {finished}/{steps.length}
          </span>
        )}
      </header>
      {reasoning && (
        <motion.p
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          className="text-[0.8125rem] leading-relaxed text-ink-2"
        >
          {reasoning}
        </motion.p>
      )}
      {steps.length === 0 && live && <PlanSkeleton />}
      {steps.length === 0 && !live && <p className="text-sm text-muted">No plan was made.</p>}
      {steps.length > 0 && (
        <LayoutGroup>
          <ol className="relative flex flex-col gap-1.5">
            <AnimatePresence mode="popLayout">
              {steps.map((step, index) => (
                <StepRow key={step.id} step={step} index={index} why={addedBecause[step.id]} />
              ))}
            </AnimatePresence>
          </ol>
        </LayoutGroup>
      )}
    </section>
  );
}

interface RowProps {
  step: Step;
  index: number;
  why: string | undefined;
  ref?: React.Ref<HTMLLIElement>;
}

const StepRow = memo(function StepRow({ step, index, why, ref }: RowProps) {
  const [open, setOpen] = useState(false);
  const running = step.status === "running";
  return (
    <motion.li
      ref={ref}
      layout
      initial={{ opacity: 0, x: -14 }}
      animate={{
        opacity: step.status === "skipped" ? 0.55 : 1,
        x: 0,
        transition: { ...spring, delay: staggerDelay(index) },
      }}
      exit={{ opacity: 0, x: -14, transition: fade }}
      transition={softSpring}
      className={`relative overflow-hidden rounded-xl border px-3 py-2.5 transition-colors ${
        running ? "border-accent/30 bg-accent-soft" : "border-transparent hover:bg-subtle"
      }`}
    >
      {running && (
        <motion.span
          layoutId="running-glow"
          transition={softSpring}
          className="pointer-events-none absolute inset-0 rounded-xl shadow-[inset_0_0_24px_rgb(16_185_129/0.14)]"
        />
      )}
      <motion.button
        layout="position"
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className="flex w-full items-start gap-3 rounded-md text-left"
      >
        <StepStatusIcon status={step.status} />
        <span className="min-w-0 flex-1">
          <span
            className={`block text-sm leading-snug ${
              step.status === "pending" ? "text-ink-2" : "text-ink"
            } ${step.status === "skipped" ? "line-through decoration-faint" : ""}`}
          >
            {step.title}
          </span>
          <span className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="font-mono text-[0.6875rem] text-muted">{step.tool}</span>
            {step.attempts > 1 && (
              <span className="font-mono text-[0.6875rem] text-medium">
                {step.attempts} attempts
              </span>
            )}
            {why && (
              <span
                title={why}
                className="rounded-full bg-replan-soft px-1.5 py-px text-[0.625rem] font-medium text-replan"
              >
                Replanned
              </span>
            )}
          </span>
        </span>
      </motion.button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.dl
            layout="position"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={fade}
            className="mt-3 ml-8 space-y-2.5 text-xs leading-relaxed text-ink-2"
          >
            <Detail term="Why" text={step.rationale} />
            <Detail term="Expected" text={step.expected_outcome} />
            {step.status_reason && <Detail term="Outcome" text={step.status_reason} />}
            {why && <Detail term="Added because" text={why} />}
          </motion.dl>
        )}
      </AnimatePresence>
    </motion.li>
  );
});

function Detail({ term, text }: { term: string; text: string }) {
  return (
    <div>
      <dt className="text-muted">{term}</dt>
      <dd className="text-ink-2">{text}</dd>
    </div>
  );
}

function PlanSkeleton() {
  return (
    <div className="space-y-3 pt-1" aria-label="The plan is being written">
      {[80, 65, 72].map((width) => (
        <div key={width} className="flex items-center gap-3 px-3">
          <span className="size-2 animate-pulse rounded-full bg-sunken" />
          <span
            className="h-3 animate-pulse rounded bg-subtle"
            style={{ width: `${width}%` }}
          />
        </div>
      ))}
    </div>
  );
}
