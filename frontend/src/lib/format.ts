export function duration(ms: number): string {
  if (ms < 1000) return `${ms} ms`;
  return seconds(ms / 1000);
}

export function seconds(value: number): string {
  if (value < 60) return `${value.toFixed(1)}s`;
  const minutes = Math.floor(value / 60);
  return `${minutes}m ${Math.floor(value % 60)
    .toString()
    .padStart(2, "0")}s`;
}

export function shortModel(model: string): string {
  return model.split("/").at(-1) ?? model;
}

export function repoSlug(url: string | null): string | null {
  return url?.replace(/^https?:\/\/github\.com\//, "") ?? null;
}

export function timeAgo(iso: string, now = Date.now()): string {
  const minutes = Math.round((now - Date.parse(iso)) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

/** Arguments worth showing: everything that is set, apart from the repository they all share. */
export function visibleArgs(args: Record<string, unknown>): [string, string][] {
  return Object.entries(args)
    .filter(([key, value]) => key !== "repo_url" && value !== null && value !== undefined)
    .map(([key, value]) => [key, typeof value === "string" ? value : JSON.stringify(value)]);
}
