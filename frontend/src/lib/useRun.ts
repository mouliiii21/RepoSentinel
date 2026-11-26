import { useEffect, useReducer } from "react";
import { subscribe } from "../api/client";
import { initialRunState, runReducer, type RunState } from "../state/runReducer";

/** Follow a run. Opening another one, or none, starts from a clean state. */
export function useRun(runId: string | null, goal?: string): RunState {
  const [state, dispatch] = useReducer(runReducer, initialRunState);

  useEffect(() => {
    if (!runId) return;
    dispatch({ type: "open", runId, goal });
    return subscribe(runId, {
      onEvent: (event) => dispatch({ type: "event", event }),
      onClosed: (error) => dispatch({ type: "closed", error }),
    });
    // The goal only fills the header until the first event arrives.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId]);

  return state;
}
