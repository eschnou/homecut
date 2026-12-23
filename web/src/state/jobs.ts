import { create } from "zustand";
import type { Job, JobKind } from "@/api/types";

interface JobsState {
  jobs: Record<string, Job>;
  setAll: (jobs: Job[]) => void;
  upsert: (job: Job) => void;
}

export const useJobs = create<JobsState>((set, get) => ({
  jobs: {},
  setAll: (jobs) => set({ jobs: Object.fromEntries(jobs.map((j) => [j.id, j])) }),
  upsert: (job) => set({ jobs: { ...get().jobs, [job.id]: job } }),
}));

export const isActive = (job: Job) => job.status === "queued" || job.status === "running";

/** Active jobs in run order: the running one first, then queued by creation. */
export function activeJobs(jobs: Record<string, Job>, projectId?: string | null): Job[] {
  return Object.values(jobs)
    .filter((j) => isActive(j) && (!projectId || j.project_id === projectId))
    .sort((a, b) => Number(b.status === "running") - Number(a.status === "running") || a.created_at - b.created_at);
}

/** Hook: the active job (if any) running a step over the open project. */
export function useStepJob(projectId: string | null | undefined, kind: JobKind): Job | null {
  return useJobs((s) => Object.values(s.jobs).find((j) => isActive(j) && j.project_id === projectId && j.kind === kind) ?? null);
}
