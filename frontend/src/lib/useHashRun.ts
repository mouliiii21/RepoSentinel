import { useCallback, useEffect, useState } from "react";

const read = () => /^#\/run\/([\w-]+)$/.exec(window.location.hash)?.[1] ?? null;

/** The open run lives in the URL, so a refresh in the middle of a run comes back to it. */
export function useHashRun(): [string | null, (runId: string | null) => void] {
  const [runId, setRunId] = useState(read);

  useEffect(() => {
    const onChange = () => setRunId(read());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);

  const open = useCallback((next: string | null) => {
    window.location.hash = next ? `/run/${next}` : "";
  }, []);

  return [runId, open];
}
