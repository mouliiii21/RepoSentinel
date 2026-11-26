import { Download, ShieldCheck } from "lucide-react";
import { AnimatePresence, LayoutGroup, motion } from "motion/react";
import { useEffect, useState } from "react";
import { getReport, markdownUrl } from "../api/client";
import { item, list, press, softSpring } from "../lib/motion";
import type { Category, Finding, RecoveryEntry, Report } from "../types/events";
import { FindingCard } from "./FindingCard";
import { Markdown } from "./Markdown";

export function ReportView({ runId }: { runId: string }) {
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    getReport(runId).then(
      (loaded) => current && setReport(loaded),
      (reason: Error) => current && setError(reason.message),
    );
    return () => {
      current = false;
    };
  }, [runId]);

  if (error) return <p className="text-sm text-medium">{error}</p>;
  if (!report) return <p className="text-sm text-muted">Loading the report</p>;
  return (
    <motion.div variants={list} initial="hidden" animate="show" className="space-y-8 pb-10">
      <Summary report={report} />
      <Recommendations report={report} />
      <Findings findings={report.findings} />
      <Dismissed report={report} />
      <RecoveryLog entries={report.recovery_log} />
      <Limitations items={report.limitations} />
    </motion.div>
  );
}

function Summary({ report }: { report: Report }) {
  return (
    <motion.section variants={item} className="glass rounded-2xl p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="label">Summary</h2>
        <div className="flex gap-2">
          <DownloadButton label="JSON" href={jsonHref(report)} name={`audit-${report.run_id}.json`} />
          <DownloadButton label="Markdown" href={markdownUrl(report.run_id)} />
        </div>
      </div>
      <p className="mt-3 text-[0.9375rem] leading-relaxed text-ink">{report.summary}</p>
      <p className="mt-4 font-mono text-[0.6875rem] text-muted">
        {report.model_used} | prompts {report.prompt_version} | run {report.run_id}
      </p>
    </motion.section>
  );
}

const jsonHref = (report: Report) =>
  `data:application/json;charset=utf-8,${encodeURIComponent(JSON.stringify(report, null, 2))}`;

function DownloadButton({ label, href, name }: { label: string; href: string; name?: string }) {
  return (
    <motion.a
      href={href}
      download={name ?? true}
      whileTap={press}
      className="flex items-center gap-1.5 rounded-lg border border-line bg-subtle px-2.5 py-1.5 text-xs text-ink-2 transition-colors hover:border-line-strong hover:text-ink"
    >
      <Download className="size-3.5" aria-hidden />
      {label}
    </motion.a>
  );
}

function Recommendations({ report }: { report: Report }) {
  if (report.top_recommendations.length === 0) return null;
  return (
    <motion.section variants={item} className="panel p-5">
      <h2 className="label mb-3">Top recommendations</h2>
      <ol className="space-y-3">
        {report.top_recommendations.map((entry, index) => (
          <li key={entry.action} className="flex gap-3 text-sm leading-relaxed text-ink">
            <span className="grid size-6 shrink-0 place-items-center rounded-full bg-accent-soft font-mono text-xs font-semibold text-accent">
              {index + 1}
            </span>
            <span>
              {entry.action}
              {entry.finding_ids.length > 0 && (
                <span className="ml-2 font-mono text-xs text-muted">
                  {entry.finding_ids.join(" ")}
                </span>
              )}
            </span>
          </li>
        ))}
      </ol>
    </motion.section>
  );
}

type Filter = Category | "all";

function Findings({ findings }: { findings: Finding[] }) {
  const [filter, setFilter] = useState<Filter>("all");
  const categories = [...new Set(findings.map((finding) => finding.category))];
  const visible = findings.filter((f) => filter === "all" || f.category === filter);
  if (findings.length === 0) {
    return (
      <motion.section variants={item}>
        <h2 className="label mb-3">Findings</h2>
        <p className="flex items-center gap-2 text-sm text-ink-2">
          <ShieldCheck className="size-4 text-accent" aria-hidden />
          This run reported no findings.
        </p>
      </motion.section>
    );
  }
  return (
    <motion.section variants={item}>
      <h2 className="label mb-1">Findings</h2>
      <LayoutGroup id="findings">
        <div role="tablist" aria-label="Category" className="flex flex-wrap border-b border-line">
          {(["all", ...categories] as Filter[]).map((name) => {
            const count = findings.filter((f) => name === "all" || f.category === name).length;
            return (
              <button
                key={name}
                type="button"
                role="tab"
                aria-selected={filter === name}
                onClick={() => setFilter(name)}
                className={`relative px-3 py-2.5 text-[0.8125rem] transition-colors ${
                  filter === name ? "text-ink" : "text-muted hover:text-ink"
                }`}
              >
                {name}
                <span className="ml-1.5 font-mono text-[0.6875rem] text-faint">{count}</span>
                {filter === name && (
                  <motion.span
                    layoutId="category-underline"
                    transition={softSpring}
                    className="absolute inset-x-3 -bottom-px h-0.5 rounded-full bg-accent"
                  />
                )}
              </button>
            );
          })}
        </div>
        <ul className="mt-4 space-y-2.5">
          <AnimatePresence mode="popLayout" initial={false}>
            {visible.map((finding) => (
              <motion.li
                key={finding.id}
                layout
                variants={item}
                initial="hidden"
                animate="show"
                exit="exit"
                transition={softSpring}
              >
                <FindingCard finding={finding} />
              </motion.li>
            ))}
          </AnimatePresence>
        </ul>
      </LayoutGroup>
    </motion.section>
  );
}

function Dismissed({ report }: { report: Report }) {
  // Reports written before this field existed do not have it.
  const dismissed = report.dismissed_warnings ?? [];
  if (dismissed.length === 0) return null;
  return (
    <motion.section variants={item}>
      <h2 className="label mb-3">Dismissed after reading the code</h2>
      <ul className="space-y-2.5">
        {dismissed.map((entry) => (
          <li
            key={entry.warning}
            className="rounded-xl border border-line px-4 py-3 text-[0.8125rem] leading-relaxed"
          >
            <p className="text-ink-2">
              {entry.warning}
              <span className="ml-2 font-mono text-xs text-muted">{entry.evidence_ref}</span>
            </p>
            <p className="mt-1 text-ink-2">{entry.reason}</p>
          </li>
        ))}
      </ul>
    </motion.section>
  );
}

function RecoveryLog({ entries }: { entries: RecoveryEntry[] }) {
  return (
    <motion.section variants={item}>
      <h2 className="label mb-3">Recovery log</h2>
      {entries.length === 0 ? (
        <p className="text-sm text-muted">Nothing went wrong in this run.</p>
      ) : (
        <ol className="space-y-2.5">
          {entries.map((entry, index) => (
            <li
              key={index}
              className="rounded-xl border border-medium/20 bg-medium-soft px-4 py-3 text-[0.8125rem] leading-relaxed"
            >
              <p className="text-ink">
                <span className="mr-2 font-mono text-xs text-medium">
                  {entry.step_id ?? entry.stage}
                  {entry.count > 1 && ` x${entry.count}`}
                </span>
                {entry.failure}
              </p>
              <p className="mt-1.5 text-ink-2">
                <span className="text-muted">Decision: </span>
                {entry.action}
              </p>
              <p className="mt-0.5 text-ink-2">
                <span className="text-muted">Outcome: </span>
                {entry.outcome}
              </p>
            </li>
          ))}
        </ol>
      )}
    </motion.section>
  );
}

function Limitations({ items }: { items: string[] }) {
  if (items.length === 0) return null;
  return (
    <motion.section variants={item}>
      <h2 className="label mb-3">Limitations</h2>
      <Markdown text={items.map((text) => `- ${text}`).join("\n")} />
    </motion.section>
  );
}
