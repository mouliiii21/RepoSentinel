import { AnimatePresence, motion } from "motion/react";
import { useEffect, useState } from "react";
import { seconds, shortModel } from "../lib/format";
import { fade, softSpring } from "../lib/motion";
import { isLive, type RunState } from "../state/runReducer";
import { SEVERITIES, type Severity } from "../types/events";
import { AnimatedCounter } from "./AnimatedCounter";
import { SEVERITY_COLOR } from "./SeverityBadge";

export function StatsPanel({ run }: { run: RunState }) {
  const { stats } = run;
  const recoveries = [
    ["Retries", stats.retries],
    ["Replans", stats.replans],
    ["Output repairs", stats.llm_repairs],
    ["Model fallbacks", stats.model_fallbacks],
    ["Findings dropped", stats.findings_dropped_ungrounded],
  ] as const;
  return (
    <section aria-label="Statistics" className="flex flex-col gap-6">
      <div>
        <h2 className="label">Elapsed</h2>
        <p className="mt-1 font-mono text-2xl text-ink tabular-nums">
          <Elapsed run={run} />
        </p>
      </div>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-5">
        <Metric label="Tool calls" value={stats.tool_calls} />
        <Metric label="LLM calls" value={stats.llm_calls} />
        <Metric label="Tokens in" value={stats.tokens_in} />
        <Metric label="Tokens out" value={stats.tokens_out} />
      </dl>
      <div>
        <h2 className="label mb-2.5">Recovery</h2>
        <dl className="space-y-2">
          {recoveries.map(([label, value]) => (
            <div key={label} className="flex items-baseline justify-between text-[0.8125rem]">
              <dt className={value ? "text-ink-2" : "text-faint"}>{label}</dt>
              <dd className={`font-mono ${value ? "text-medium" : "text-faint"}`}>
                <AnimatedCounter value={value} />
              </dd>
            </div>
          ))}
        </dl>
      </div>
      <div>
        <h2 className="label mb-1.5">Model</h2>
        <div className="relative h-5 overflow-hidden">
          <AnimatePresence mode="popLayout" initial={false}>
            <motion.p
              key={run.model}
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -10 }}
              transition={fade}
              className="font-mono text-[0.8125rem] text-ink-2"
            >
              {run.model ? shortModel(run.model) : "waiting"}
            </motion.p>
          </AnimatePresence>
        </div>
      </div>
      <FindingsBar findings={run.findings} />
    </section>
  );
}

function Metric({ label, value }: { label: string; value: number }) {
  return (
    <div>
      <dt className="text-xs text-muted">{label}</dt>
      <dd className="mt-0.5 font-mono text-lg text-ink">
        <AnimatedCounter value={value} />
      </dd>
    </div>
  );
}

function Elapsed({ run }: { run: RunState }) {
  const live = isLive(run.phase);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!live) return;
    const timer = window.setInterval(() => setNow(Date.now()), 100);
    return () => window.clearInterval(timer);
  }, [live]);
  if (run.durationS !== null) return seconds(run.durationS);
  if (run.startedAt === null || !live) return "0.0s";
  return seconds(Math.max(0, now - run.startedAt) / 1000);
}

/** Segments grow from the left once findings arrive. Only transform is animated. */
function FindingsBar({ findings }: { findings: Partial<Record<Severity, number>> | null }) {
  const counts = SEVERITIES.map((severity) => [severity, findings?.[severity] ?? 0] as const);
  const total = counts.reduce((sum, [, count]) => sum + count, 0);
  return (
    <div>
      <h2 className="label mb-2.5">Findings</h2>
      <div className="flex h-2 gap-0.5 overflow-hidden rounded-full bg-subtle">
        {total > 0 &&
          counts
            .filter(([, count]) => count > 0)
            .map(([severity, count], index) => (
              <motion.span
                key={severity}
                initial={{ scaleX: 0 }}
                animate={{ scaleX: 1 }}
                transition={{ ...softSpring, delay: index * 0.06 }}
                className="origin-left"
                style={{ flexGrow: count, background: SEVERITY_COLOR[severity] }}
              />
            ))}
      </div>
      <ul className="mt-3 space-y-1.5">
        {counts.map(([severity, count]) => (
          <li
            key={severity}
            className={`flex items-center gap-2 text-xs ${count ? "text-ink-2" : "text-faint"}`}
          >
            <span
              className="size-1.5 rounded-full"
              style={{ background: SEVERITY_COLOR[severity], opacity: count ? 1 : 0.35 }}
            />
            {severity}
            <span className="ml-auto font-mono tabular-nums">{findings ? count : ""}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
