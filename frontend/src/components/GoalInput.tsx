import {
  ArrowRight,
  ChevronRight,
  CircleAlert,
  FileSearch,
  History,
  ListChecks,
  LoaderCircle,
  RotateCw,
  type LucideIcon,
} from "lucide-react";
import { AnimatePresence, LayoutGroup, motion } from "motion/react";
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { getFaults, getHealth } from "../api/client";
import { fade, item, list, press, softSpring, spring } from "../lib/motion";
import type { FaultInfo, Health } from "../types/events";
import { Brand } from "./Brand";
import { ExampleChips } from "./ExampleChips";
import { FaultSelector } from "./FaultSelector";

interface Props {
  busy: boolean;
  error: string | null;
  onRun: (goal: string, fault: string | null) => void;
  onHistory: () => void;
}

const FEATURES: { icon: LucideIcon; title: string; text: string }[] = [
  {
    icon: ListChecks,
    title: "Plans before acting",
    text: "Every step names its tool, its arguments, the reason for it and what it expects to find.",
  },
  {
    icon: RotateCw,
    title: "Recovers when things break",
    text: "Timeouts, rate limits and broken model output are retried, replanned or explained.",
  },
  {
    icon: FileSearch,
    title: "Cites its evidence",
    text: "Findings without tool output behind them are dropped before the report is written.",
  },
];

/** The landing screen. */
export function GoalInput({ busy, error, onRun, onHistory }: Props) {
  const [goal, setGoal] = useState("");
  const [fault, setFault] = useState<string | null>(null);
  const [advanced, setAdvanced] = useState(false);
  const [faults, setFaults] = useState<FaultInfo[]>([]);
  const [health, setHealth] = useState<Health | null>(null);
  const [offline, setOffline] = useState<string | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    getFaults().then(setFaults, (reason: Error) => setOffline(reason.message));
    getHealth().then(setHealth, () => undefined);
  }, []);

  const ready = goal.trim().length >= 3 && !busy;
  const run = () => ready && onRun(goal.trim(), fault);
  const pick = (example: string) => {
    setGoal(example);
    input.current?.focus();
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) run();
  };
  const problem = error ?? offline ?? describeHealth(health);
  const status: Status = offline ? "offline" : health ? (health.status === "ok" ? "online" : "degraded") : "checking";

  return (
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0, transition: fade }}
      className="flex min-h-dvh flex-col"
    >
      <header className="sticky top-0 z-10 border-b border-line/70 bg-surface/70 backdrop-blur-md">
        <nav className="mx-auto flex h-16 w-full max-w-6xl items-center gap-3 px-5" aria-label="Main">
          <Brand />
          <span className="ml-auto" />
          <BackendStatus status={status} />
          <motion.button
            type="button"
            whileTap={press}
            onClick={onHistory}
            className="flex items-center gap-2 rounded-lg border border-line bg-surface px-3 py-2 text-[0.8125rem] font-medium text-ink-2 shadow-card transition-colors hover:border-line-strong hover:text-ink"
          >
            <History className="size-4" aria-hidden />
            History
          </motion.button>
        </nav>
      </header>

      <motion.main
        variants={list}
        initial="hidden"
        animate="show"
        className="mx-auto flex w-full max-w-3xl flex-1 flex-col items-center px-5 pt-16 pb-20 sm:pt-24"
      >
        <motion.p
          variants={item}
          className="flex items-center gap-2 rounded-full border border-accent-line bg-accent-soft/90 px-3 py-1 text-xs font-medium text-accent"
        >
          <span className="size-1.5 rounded-full bg-accent-bright" />
          Autonomous audits for code repositories on GitHub
        </motion.p>
        <motion.h1
          variants={item}
          className="mt-6 text-center text-4xl font-semibold tracking-tight text-balance text-ink sm:text-[3.25rem] sm:leading-[1.08]"
        >
          Audit a repository. <span className="text-accent">Trust every finding.</span>
        </motion.h1>
        <motion.p variants={item} className="mt-5 max-w-xl text-center text-[1.0625rem] leading-relaxed text-balance text-ink-2">
          An agent that plans an audit of a repository in Python, JavaScript, Go, Rust and two dozen
          other languages, runs it with real tools, recovers when something breaks, and cites evidence
          for every finding.
        </motion.p>

        <LayoutGroup>
          <motion.form
            variants={item}
            layout
            transition={softSpring}
            onSubmit={(event) => {
              event.preventDefault();
              run();
            }}
            className="relative z-[1] mt-10 w-full rounded-2xl border border-line bg-surface/95 p-2 shadow-float backdrop-blur transition-[border-color,box-shadow] focus-within:border-accent/50 focus-within:ring-4 focus-within:ring-accent-bright/15"
          >
            <motion.div layout="position" layoutId="goal" transition={softSpring}>
              <label htmlFor="goal" className="sr-only">
                What should be audited
              </label>
              <textarea
                id="goal"
                ref={input}
                value={goal}
                rows={3}
                maxLength={2000}
                autoFocus
                onChange={(event) => setGoal(event.target.value)}
                onKeyDown={onKeyDown}
                placeholder="Audit https://github.com/owner/repo for security issues and suggest the top fixes."
                className="w-full resize-none bg-transparent px-3.5 pt-3 text-base leading-relaxed text-ink placeholder:text-faint focus:outline-none"
              />
            </motion.div>
            <motion.div
              layout="position"
              className="flex items-center justify-between gap-3 border-t border-line/70 px-1.5 pt-2 pb-0.5"
            >
              <button
                type="button"
                aria-expanded={advanced}
                aria-controls="advanced"
                onClick={() => setAdvanced(!advanced)}
                className="flex items-center gap-1.5 rounded-md px-2 py-1.5 text-[0.8125rem] font-medium text-muted transition-colors hover:bg-subtle hover:text-ink"
              >
                <motion.span animate={{ rotate: advanced ? 90 : 0 }} transition={spring}>
                  <ChevronRight className="size-3.5" aria-hidden />
                </motion.span>
                Advanced
                {fault && <span className="size-1.5 rounded-full bg-medium" aria-label="fault set" />}
              </button>
              <span className="ml-auto hidden text-xs text-muted sm:inline">
                <kbd className="rounded border border-line bg-subtle px-1.5 py-0.5 font-mono text-[0.6875rem]">
                  Ctrl
                </kbd>{" "}
                +{" "}
                <kbd className="rounded border border-line bg-subtle px-1.5 py-0.5 font-mono text-[0.6875rem]">
                  Enter
                </kbd>
              </span>
              <motion.button
                type="submit"
                disabled={!ready}
                whileTap={press}
                layout
                transition={spring}
                className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2.5 text-sm font-semibold text-white shadow-[0_1px_0_rgb(255_255_255/0.25)_inset,0_6px_16px_-6px_rgb(4_120_87/0.6)] transition-[background-color,opacity] hover:bg-accent-strong disabled:opacity-40 disabled:shadow-none"
              >
                {busy ? "Starting" : "Run audit"}
                {busy ? (
                  <LoaderCircle className="size-4 animate-spin" aria-hidden />
                ) : (
                  <ArrowRight className="size-4" aria-hidden />
                )}
              </motion.button>
            </motion.div>
            <AnimatePresence initial={false}>
              {advanced && (
                <motion.div
                  id="advanced"
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  exit={{ opacity: 0 }}
                  transition={fade}
                  className="px-3 pt-3 pb-3"
                >
                  <FaultSelector faults={faults} value={fault} onChange={setFault} />
                </motion.div>
              )}
            </AnimatePresence>
          </motion.form>

          <motion.div layout="position" transition={softSpring} className="mt-6">
            <ExampleChips onPick={pick} />
          </motion.div>
        </LayoutGroup>

        <AnimatePresence>
          {problem && (
            <motion.p
              role="alert"
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0 }}
              className="mt-6 flex items-center gap-2 rounded-lg border border-medium/25 bg-medium-soft px-3.5 py-2 text-sm text-medium"
            >
              <CircleAlert className="size-4 shrink-0" aria-hidden />
              {problem}
            </motion.p>
          )}
        </AnimatePresence>

        <motion.ul variants={item} className="mt-16 grid w-full gap-3 sm:grid-cols-3">
          {FEATURES.map(({ icon: Icon, title, text }) => (
            <li key={title} className="panel p-4">
              <span className="grid size-8 place-items-center rounded-lg bg-accent-soft text-accent">
                <Icon className="size-4" aria-hidden />
              </span>
              <h2 className="mt-3 text-sm font-semibold text-ink">{title}</h2>
              <p className="mt-1 text-[0.8125rem] leading-relaxed text-muted">{text}</p>
            </li>
          ))}
        </motion.ul>
      </motion.main>
    </motion.div>
  );
}

type Status = "checking" | "online" | "degraded" | "offline";

const STATUS: Record<Status, { label: string; dot: string }> = {
  checking: { label: "Connecting", dot: "bg-faint" },
  online: { label: "Agent online", dot: "bg-accent-bright" },
  degraded: { label: "Limited", dot: "bg-medium" },
  offline: { label: "Backend offline", dot: "bg-critical" },
};

function BackendStatus({ status }: { status: Status }) {
  const { label, dot } = STATUS[status];
  return (
    <span role="status" className="hidden items-center gap-2 text-xs font-medium text-muted sm:flex">
      <span className="relative flex size-2">
        {status === "online" && (
          <span className={`absolute inset-0 animate-ping rounded-full opacity-60 ${dot}`} />
        )}
        <span className={`relative size-2 rounded-full ${dot}`} />
      </span>
      {label}
    </span>
  );
}

function describeHealth(health: Health | null): string | null {
  if (!health || health.status === "ok") return null;
  if (health.error) return health.error;
  return `Not offered by the provider: ${health.unavailable_models.join(", ")}`;
}
