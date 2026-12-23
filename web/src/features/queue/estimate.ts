import type { Job } from "@/api/types";

/** Seconds until the given jobs are all finished, when the running one knows its own. */
export function remainingSeconds(jobs: Job[]): number | null {
  const running = jobs.find((j) => j.status === "running");
  // Queued steps have no estimate until they start: they work out what is left then.
  return running?.eta_s != null && jobs.length === 1 ? running.eta_s : null;
}
