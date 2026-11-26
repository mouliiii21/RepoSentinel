import type { FaultInfo, Health, Report, RunEvent, RunSummary } from "../types/events";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, init);
  } catch {
    throw new Error("The backend is not reachable. Is it running?");
  }
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    const detail = (body as { detail?: unknown } | null)?.detail;
    throw new Error(
      typeof detail === "string" ? detail : `The backend answered with status ${response.status}`,
    );
  }
  return (await response.json()) as T;
}

export const getFaults = () => request<FaultInfo[]>("/faults");
export const getHealth = () => request<Health>("/health");
export const getHistory = () => request<RunSummary[]>("/runs");
export const getReport = (runId: string) => request<Report>(`/runs/${runId}/report`);

export async function startRun(goal: string, fault: string | null): Promise<string> {
  const { run_id } = await request<{ run_id: string }>("/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ goal, inject_failure: fault }),
  });
  return run_id;
}

export const markdownUrl = (runId: string) => `/api/runs/${runId}/report.md`;

export interface Subscription {
  onEvent: (event: RunEvent) => void;
  /** Called once when the stream is over or cannot be opened. */
  onClosed: (error: string | null) => void;
}

/**
 * Follow a run. EventSource reconnects by itself and tells the server which event it saw last, so a
 * dropped connection resumes where it stopped. Returns a function that stops following.
 */
export function subscribe(runId: string, { onEvent, onClosed }: Subscription): () => void {
  const source = new EventSource(`/api/runs/${runId}/events`);
  source.onmessage = (message: MessageEvent<string>) => {
    onEvent(JSON.parse(message.data) as RunEvent);
  };
  source.addEventListener("end", () => {
    source.close();
    onClosed(null);
  });
  source.onerror = () => {
    // CONNECTING means the browser is already retrying. CLOSED means the server refused.
    if (source.readyState === EventSource.CLOSED) onClosed("This run could not be opened");
  };
  return () => source.close();
}
