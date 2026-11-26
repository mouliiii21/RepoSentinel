import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { fade, spring } from "../lib/motion";
import type { StepStatus } from "../types/events";

const COLOR: Record<StepStatus, string> = {
  pending: "var(--color-faint)",
  running: "var(--color-accent)",
  done: "var(--color-accent)",
  retried: "var(--color-medium)",
  failed: "var(--color-critical)",
  skipped: "var(--color-muted)",
};

const draw = {
  initial: { pathLength: 0, opacity: 0 },
  animate: { pathLength: 1, opacity: 1 },
  transition: { duration: 0.32, ease: "easeOut" },
} as const;

/** Status of a step. Each change animates into the next, and finished marks draw themselves. */
export function StepStatusIcon({ status }: { status: StepStatus }) {
  const reduced = useReducedMotion();
  const color = COLOR[status];
  return (
    <span className="relative grid size-5 shrink-0 place-items-center" title={status}>
      <span className="sr-only">{status}</span>
      {status === "running" && !reduced && (
        <motion.span
          className="absolute inset-0 rounded-full border border-accent"
          animate={{ scale: [1, 1.55], opacity: [0.7, 0] }}
          transition={{ duration: 1.4, repeat: Infinity, ease: "easeOut" }}
        />
      )}
      <AnimatePresence mode="wait" initial={false}>
        <motion.svg
          key={status}
          viewBox="0 0 20 20"
          className="size-5"
          fill="none"
          stroke={color}
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
          initial={{ scale: 0.6, opacity: 0 }}
          animate={{ scale: 1, opacity: 1, transition: spring }}
          exit={{ opacity: 0, transition: { ...fade, duration: 0.1 } }}
          aria-hidden
        >
          {status === "pending" && <circle cx="10" cy="10" r="3" fill={color} stroke="none" />}
          {status === "running" && (
            <>
              <circle cx="10" cy="10" r="8" opacity="0.35" />
              <circle cx="10" cy="10" r="3.2" fill={color} stroke="none" />
            </>
          )}
          {status !== "pending" && status !== "running" && (
            <circle cx="10" cy="10" r="8.2" fill={color} fillOpacity="0.12" strokeOpacity="0.5" />
          )}
          {status === "done" && <motion.path d="M6.2 10.4l2.6 2.6 5-5.6" {...draw} />}
          {status === "retried" && (
            <>
              <motion.path d="M13.6 8.2a4.2 4.2 0 1 0 .5 3.2" {...draw} />
              <motion.path d="M14 5.8v2.6h-2.6" {...draw} />
            </>
          )}
          {status === "failed" && (
            <>
              <motion.path d="M7.2 7.2l5.6 5.6" {...draw} />
              <motion.path d="M12.8 7.2l-5.6 5.6" {...draw} />
            </>
          )}
          {status === "skipped" && <motion.path d="M6.4 10h7.2" {...draw} />}
        </motion.svg>
      </AnimatePresence>
    </span>
  );
}
