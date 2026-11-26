import { AnimatePresence, LayoutGroup, MotionConfig } from "motion/react";
import { useCallback, useState } from "react";
import { startRun } from "./api/client";
import { GoalInput } from "./components/GoalInput";
import { LiveBackdrop } from "./components/LiveBackdrop";
import { RunHistory } from "./components/RunHistory";
import { RunView } from "./components/RunView";
import { useHashRun } from "./lib/useHashRun";
import { useRun } from "./lib/useRun";
import { isLive } from "./state/runReducer";

export function App() {
  const [runId, openRun] = useHashRun();
  const [goal, setGoal] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const run = useRun(runId, goal);

  const start = async (nextGoal: string, fault: string | null) => {
    setBusy(true);
    setError(null);
    try {
      const id = await startRun(nextGoal, fault);
      setGoal(nextGoal);
      openRun(id);
    } catch (reason) {
      setError((reason as Error).message);
      openRun(null);
    } finally {
      setBusy(false);
    }
  };

  const reset = useCallback(() => {
    setError(null);
    openRun(null);
  }, [openRun]);
  const openHistory = useCallback(() => setHistoryOpen(true), []);
  const closeHistory = useCallback(() => setHistoryOpen(false), []);

  return (
    <MotionConfig reducedMotion="user">
      <LiveBackdrop active={Boolean(runId) && isLive(run.phase)} />
      <LayoutGroup>
        <AnimatePresence mode="popLayout" initial={false}>
          {runId ? (
            <RunView
              key="run"
              run={run}
              onNew={reset}
              onHistory={openHistory}
              onAnswer={(answer) => void start(`${run.goal}\n\nClarification: ${answer}`, run.fault)}
            />
          ) : (
            <GoalInput
              key="landing"
              busy={busy}
              error={error}
              onHistory={openHistory}
              onRun={(text, fault) => void start(text, fault)}
            />
          )}
        </AnimatePresence>
      </LayoutGroup>
      <RunHistory
        open={historyOpen}
        onClose={closeHistory}
        onPick={(id) => {
          setHistoryOpen(false);
          setGoal(undefined);
          openRun(id);
        }}
      />
    </MotionConfig>
  );
}
