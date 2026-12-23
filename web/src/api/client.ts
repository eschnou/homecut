import type {
  Asset,
  BeatState,
  BriefAdvice,
  FontInfo,
  Job,
  JobKind,
  OpArgs,
  OpName,
  OpResponse,
  Peaks,
  ProjectSummary,
  ProjectView,
  SoundAdvice,
  SystemInfo,
} from "./types";

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  return send<T>(path, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

async function send<T>(path: string, init: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, init);
  } catch {
    throw new ApiError("Homecut's backend is not reachable.", 0);
  }
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`;
    try {
      const data = await res.json();
      if (data?.error) message = String(data.error);
    } catch {
      /* not JSON */
    }
    throw new ApiError(message, res.status);
  }
  return (await res.json()) as T;
}

const p = (id: string) => `/projects/${encodeURIComponent(id)}`;

export const api = {
  system: () => request<SystemInfo>("GET", "/system"),
  fonts: () => request<{ fonts: FontInfo[] }>("GET", "/fonts"),
  pickFolder: () => request<{ path: string | null }>("POST", "/pick-folder", {}),

  projects: () => request<ProjectSummary[]>("GET", "/projects"),
  createProject: (body: { title?: string; folder?: string }) => request<ProjectView>("POST", "/projects", body),
  project: (id: string) => request<ProjectView>("GET", p(id)),
  deleteProject: (id: string) => request<{ ok: boolean }>("DELETE", p(id)),

  op: <K extends OpName>(id: string, op: K, args: OpArgs[K]) => request<OpResponse>("POST", `${p(id)}/ops`, { op, args }),
  undo: (id: string) => request<ProjectView>("POST", `${p(id)}/undo`, {}),
  redo: (id: string) => request<ProjectView>("POST", `${p(id)}/redo`, {}),

  briefAdvice: (id: string) => request<BriefAdvice>("GET", `${p(id)}/brief/advice`),
  draftStory: (id: string) => request<OpResponse>("POST", `${p(id)}/story/draft`, {}),
  editStory: (id: string) => request<{ job: Job }>("POST", `${p(id)}/story/edit`, {}),

  soundAdvice: (id: string) => request<SoundAdvice>("GET", `${p(id)}/sound/advice`),
  makeMusic: (id: string) => request<{ job: Job }>("POST", `${p(id)}/sound/music`, {}),
  beatState: (id: string) => request<BeatState>("GET", `${p(id)}/sound/beat`),
  cutOnTheBeat: (id: string) => request<OpResponse>("POST", `${p(id)}/sound/beat`, {}),
  liveSound: (id: string) => request<OpResponse>("POST", `${p(id)}/sound/live`, {}),
  /** Music of the user's own: the file goes to the app on this Mac, and nowhere else. */
  importTrack: (id: string, file: File) =>
    send<ProjectView>(`${p(id)}/sound/tracks?name=${encodeURIComponent(file.name)}`, {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: file,
    }),
  trackPeaks: (id: string, trackId: string) => request<Peaks>("GET", `${p(id)}/sound/tracks/${encodeURIComponent(trackId)}/peaks`),
  assetPeaks: (id: string, asset: Pick<Asset, "id" | "media">) =>
    request<Peaks>("GET", `${p(id)}/media/${encodeURIComponent(asset.id)}/peaks?v=${asset.media?.v ?? 0}`),
  removeTrack: (id: string, trackId: string) => request<ProjectView>("DELETE", `${p(id)}/sound/tracks/${encodeURIComponent(trackId)}`),

  library: (id: string) => request<{ assets: Asset[] }>("GET", `${p(id)}/library`),
  analyse: (id: string, body: { steps?: JobKind[]; ids?: string[]; force?: boolean } = {}) =>
    request<{ jobs: Job[] }>("POST", `${p(id)}/analyse`, body),
  makeFilm: (id: string, size: string) => request<{ job: Job }>("POST", `${p(id)}/exports`, { size }),
  removeExport: (id: string, exportId: string) => request<ProjectView>("DELETE", `${p(id)}/exports/${encodeURIComponent(exportId)}`),
  revealExport: (id: string, exportId: string) => request<{ ok: boolean }>("POST", `${p(id)}/exports/${encodeURIComponent(exportId)}/reveal`),
  reveal: (id: string, assetId?: string) => request<{ ok: boolean }>("POST", `${p(id)}/reveal`, { asset_id: assetId }),

  jobs: () => request<Job[]>("GET", "/jobs"),
  cancelJob: (jobId: string) => request<Job>("POST", `/jobs/${encodeURIComponent(jobId)}/cancel`, {}),
  cancelJobs: (projectId?: string) =>
    request<{ cancelled: number }>("POST", "/jobs/cancel", projectId ? { project_id: projectId } : {}),
};

export type MediaFile = "thumb.jpg" | "preview.jpg" | "proxy.mp4" | "sheet.jpg" | "original";

/** URL of one of an item's files. `v` busts the cache when a copy is made again. */
export function mediaUrl(projectId: string, asset: Pick<Asset, "id" | "media">, file: MediaFile): string {
  return `/api${p(projectId)}/media/${asset.id}/${file}?v=${asset.media?.v ?? 0}`;
}

/** The film as a file, for the page to play. */
export const exportUrl = (projectId: string, exportId: string) =>
  `/api/projects/${encodeURIComponent(projectId)}/exports/${encodeURIComponent(exportId)}.mp4`;

/** A take of music as the page plays it. */
export const trackUrl = (projectId: string, trackId: string) =>
  `/api/projects/${encodeURIComponent(projectId)}/sound/tracks/${encodeURIComponent(trackId)}.m4a`;
