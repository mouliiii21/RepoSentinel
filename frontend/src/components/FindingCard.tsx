import { ChevronDown, ScanEye } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { memo, useState } from "react";
import { fade, lift, softSpring, spring } from "../lib/motion";
import type { Finding } from "../types/events";
import { Markdown } from "./Markdown";
import { SeverityBadge } from "./SeverityBadge";

/** One finding. Closed it is a line, and open it shows the evidence, the reason and the fix. */
export const FindingCard = memo(function FindingCard({ finding }: { finding: Finding }) {
  const [open, setOpen] = useState(false);
  const location = finding.file && `${finding.file}${finding.line ? `:${finding.line}` : ""}`;
  return (
    <motion.article
      layout
      whileHover={open ? undefined : lift}
      transition={softSpring}
      className="glass overflow-hidden rounded-xl"
    >
      <motion.button
        layout="position"
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className="flex w-full items-center gap-3.5 px-4 py-3.5 text-left"
      >
        <SeverityBadge severity={finding.severity} />
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-medium text-ink">{finding.title}</span>
          <span className="mt-0.5 flex flex-wrap gap-x-3 text-xs text-muted">
            <span>{finding.category}</span>
            {location && <span className="truncate font-mono">{location}</span>}
            <span className="font-mono">{finding.evidence_ref}</span>
            {finding.basis && (
              <span
                className={`flex items-center gap-1 ${finding.basis === "confirmed in code" ? "text-accent" : ""}`}
              >
                {finding.basis !== "analyzer message only" && (
                  <ScanEye className="size-3" aria-hidden />
                )}
                {finding.basis}
              </span>
            )}
          </span>
        </span>
        <motion.span animate={{ rotate: open ? 180 : 0 }} transition={spring}>
          <ChevronDown className="size-4 text-muted" aria-hidden />
        </motion.span>
      </motion.button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            layout="position"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={fade}
            className="space-y-4 border-t border-line px-4 py-4"
          >
            <div>
              <h4 className="label mb-1.5">Evidence from {finding.evidence_ref}</h4>
              <pre className="overflow-x-auto rounded-lg border border-line bg-subtle px-3.5 py-3 font-mono text-[0.75rem] leading-relaxed whitespace-pre-wrap text-ink-2">
                {finding.evidence_excerpt}
              </pre>
            </div>
            <div>
              <h4 className="label mb-1.5">Why it matters</h4>
              <Markdown text={finding.why_it_matters} />
            </div>
            <div>
              <h4 className="label mb-1.5">Suggested fix</h4>
              <Markdown text={finding.suggested_fix} />
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.article>
  );
});
