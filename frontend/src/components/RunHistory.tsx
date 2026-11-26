import { X, Zap } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useRef, useState } from "react";
import { getHistory } from "../api/client";
import { repoSlug, seconds, timeAgo } from "../lib/format";
import { fade, softSpring, spring, staggerDelay } from "../lib/motion";
import { SEVERITIES, type RunSummary } from "../types/events";
import { SEVERITY_COLOR } from "./SeverityBadge";

interface Props {
  open: boolean;
  onClose: () => void;
  onPick: (runId: string) => void;
}

/** A drawer of past runs. Picking one replays it. */
export function RunHistory({ open, onClose, onPick }: Props) {
  const [runs, setRuns] = useState<RunSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const closeButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    getHistory().then(setRuns, (reason: Error) => setError(reason.message));
    const previous = document.activeElement as HTMLElement | null;
    closeButton.current?.focus();
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      previous?.focus();
    };
  }, [open, onClose]);

  return (
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-40 overflow-hidden">
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={fade}
            onClick={onClose}
            className="absolute inset-0 bg-ink/25 backdrop-blur-sm"
          />
          <motion.aside
            role="dialog"
            aria-modal
            aria-label="Run history"
            initial={{ x: "100%" }}
            animate={{ x: 0 }}
            exit={{ x: "100%" }}
            transition={softSpring}
            className="absolute inset-y-0 right-0 flex w-full max-w-sm flex-col border-l border-line bg-surface shadow-float"
          >
            <header className="flex items-center justify-between border-b border-line px-5 py-4">
              <h2 className="text-sm font-semibold text-ink">Run history</h2>
              <button
                ref={closeButton}
                type="button"
                onClick={onClose}
                aria-label="Close history"
                className="rounded-md p-1.5 text-muted transition-colors hover:text-ink"
              >
                <X className="size-4" aria-hidden />
              </button>
            </header>
            <ul className="flex-1 space-y-1 overflow-y-auto px-3 pt-3 pb-6">
              {error && <li className="px-2 text-sm text-medium">{error}</li>}
              {!error && runs === null && (
                <li className="px-2 text-sm text-muted" role="status">
                  Loading runs
                </li>
              )}
              {!error && runs?.length === 0 && (
                <li className="px-2 text-sm text-muted">No runs yet.</li>
              )}
              {runs?.map((run, index) => (
                <motion.li
                  key={run.run_id}
                  initial={{ opacity: 0, x: 16 }}
                  animate={{ opacity: 1, x: 0 }}
                  transition={{ ...spring, delay: staggerDelay(index) }}
                >
                  <RunRow run={run} onPick={() => onPick(run.run_id)} />
                </motion.li>
              ))}
            </ul>
          </motion.aside>
        </div>
      )}
    </AnimatePresence>
  );
}

function RunRow({ run, onPick }: { run: RunSummary; onPick: () => void }) {
  return (
    <button
      type="button"
      onClick={onPick}
      className="w-full rounded-xl border border-transparent px-3 py-3 text-left transition-colors hover:border-line hover:bg-subtle"
    >
      <span className="flex items-center gap-2">
        <span className="truncate text-sm font-medium text-ink">
          {repoSlug(run.repo) ?? "No repository"}
        </span>
        {run.inject_failure && (
          <span title={run.inject_failure}>
            <Zap className="size-3.5 text-medium" aria-label={`fault ${run.inject_failure}`} />
          </span>
        )}
        <span className="ml-auto shrink-0 text-xs text-muted">{timeAgo(run.started_at)}</span>
      </span>
      <span className="mt-1 line-clamp-2 text-xs leading-relaxed text-muted">{run.goal}</span>
      <span className="mt-2 flex items-center gap-3 text-[0.6875rem] text-muted">
        <span className="rounded-full bg-subtle px-2 py-px font-medium text-ink-2">{run.status.replaceAll("_", " ")}</span>
        {run.duration_s !== null && <span className="font-mono">{seconds(run.duration_s)}</span>}
        <span className="ml-auto flex gap-2 font-mono">
          {SEVERITIES.filter((severity) => run.findings_by_severity[severity]).map((severity) => (
            <span key={severity} style={{ color: SEVERITY_COLOR[severity] }} title={severity}>
              {run.findings_by_severity[severity]}
            </span>
          ))}
        </span>
      </span>
    </button>
  );
}
