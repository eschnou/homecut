import clsx from "clsx";
import { Clapperboard, Film, FolderOpen, Trash2, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, exportUrl } from "@/api/client";
import type { Export, Job } from "@/api/types";
import { ago, clock, eta } from "@/lib/format";
import { isActive, useJobs } from "@/state/jobs";
import { useProject } from "@/state/project";
import { navigate } from "@/state/route";
import { toast } from "@/state/toasts";
import { Button, ConfirmModal, EmptyState, IconButton, Progress, Segmented, Spinner } from "@/ui";
import { filmLength } from "../story/timeline";
import "./export.css";

type Size = "720" | "1080" | "2160";
const SIZES: { value: Size; label: string; title: string }[] = [
  { value: "720", label: "Small", title: "720p: a small file, quick to send" },
  { value: "1080", label: "Full HD", title: "1080p: for a television, a computer, a phone" },
  { value: "2160", label: "4K", title: "2160p: the largest, when the footage is that sharp. Takes several times longer" },
];

const megabytes = (bytes: number) => (bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1e6))} MB`);

/** The latest making of this film, running or finished. */
function useRenderJob(projectId: string): Job | null {
  return useJobs((s) => {
    const mine = Object.values(s.jobs).filter((j) => j.project_id === projectId && j.kind === "render");
    return mine.sort((a, b) => b.created_at - a.created_at)[0] ?? null;
  });
}

function MakeCard({ projectId }: { projectId: string }) {
  const film = useProject((s) => s.view!.film);
  const tracks = useProject((s) => s.view!.tracks);
  const exports = useProject((s) => s.view!.exports);
  const job = useRenderJob(projectId);
  const busy = !!job && isActive(job);
  const [size, setSize] = useState<Size>("1080");
  const [asking, setAsking] = useState(false);
  const length = useMemo(() => filmLength(film.story, film.titles.on), [film.story, film.titles.on]);
  const shots = film.story?.sections.reduce((n, sec) => n + sec.shots.filter((s) => s.title == null).length, 0) ?? 0;
  const track = tracks.find((t) => t.id === film.sound.track);
  const failed = job?.status === "failed" && !exports.some((e) => e.created_at > job.created_at) ? job.error : null;

  const make = async () => {
    setAsking(true);
    try {
      await api.makeFilm(projectId, size);
    } catch (err) {
      toast.error(err);
    } finally {
      setAsking(false);
    }
  };

  return (
    <section className="exp-card">
      <h2>
        <Clapperboard /> The film
      </h2>
      <dl className="exp-facts">
        <dt>Length</dt>
        <dd className="mono">{clock(length)}</dd>
        <dt>Pictures</dt>
        <dd>
          {shots} {shots === 1 ? "shot" : "shots"}, {film.brief.framing === "portrait" ? "upright" : "wide"}
        </dd>
        <dt>Music</dt>
        <dd>
          {track ? (
            <>
              {track.name || `Take ${tracks.indexOf(track) + 1}`}
              {track.duration_s < length - 1 && <span className="exp-warn"> · {Math.round(length - track.duration_s)} s shorter than the film: the end is silent</span>}
            </>
          ) : (
            <span className="exp-warn">none: only the clips' own sound</span>
          )}
        </dd>
      </dl>
      <div className="exp-row">
        <span className="exp-row__name">Size</span>
        <Segmented value={size} options={SIZES} onChange={setSize} />
      </div>
      {busy ? (
        <div className="exp-job" role="status">
          <div className="exp-job__line">
            <Spinner />
            <span>{job.status === "queued" ? "Waiting for its turn" : job.message || "Making the film"}</span>
            <span className="grow" />
            {job.eta_s != null && job.eta_s > 3 && <span className="mono exp-job__eta">{eta(job.eta_s)}</span>}
            <IconButton label="Stop" size="sm" onClick={() => void api.cancelJob(job.id).catch(toast.error)}>
              <X />
            </IconButton>
          </div>
          <Progress value={job.status === "running" ? job.progress : null} />
        </div>
      ) : (
        <div className="exp-make">
          <Button variant="primary" icon={<Film />} loading={asking} onClick={() => void make()}>
            {exports.length ? "Make it again" : "Make the film"}
          </Button>
          <span className="exp-hint">An mp4 that plays everywhere, made on this Mac from the footage itself. The cut, the titles and the sound as they are now.</span>
        </div>
      )}
      {failed && <p className="exp-error selectable">{failed}</p>}
    </section>
  );
}

function Made({ projectId, exports, chosen, choose }: { projectId: string; exports: Export[]; chosen: Export | undefined; choose: (id: string) => void }) {
  const filmAt = useProject((s) => s.view!.film.updated_at);
  const setView = useProject((s) => s.setView);
  const [removing, setRemoving] = useState<Export | null>(null);
  if (!exports.length) return null;
  return (
    <section className="exp-card">
      <h2>
        <Film /> Made so far
      </h2>
      <ul className="exp-list">
        {[...exports].reverse().map((e) => (
          <li key={e.id} className={clsx("exp-item", e.id === chosen?.id && "exp-item--on")} data-export={e.id}>
            <button type="button" className="exp-item__main" onClick={() => choose(e.id)}>
              <span className="exp-item__name">{e.file}</span>
              <span className="exp-item__facts mono">
                {e.width}×{e.height} · {clock(e.duration_s)} · {megabytes(e.size_bytes)} · {ago(e.created_at)}
              </span>
              {filmAt > e.film_at + 0.5 && <span className="exp-item__stale">The film has been changed since this was made.</span>}
            </button>
            <IconButton label="Show it in the Finder" size="sm" onClick={() => void api.revealExport(projectId, e.id).catch(toast.error)}>
              <FolderOpen />
            </IconButton>
            <IconButton label="Delete this file" size="sm" onClick={() => setRemoving(e)}>
              <Trash2 />
            </IconButton>
          </li>
        ))}
      </ul>
      {removing && (
        <ConfirmModal
          title={`Delete ${removing.file}?`}
          confirmLabel="Delete"
          onClose={() => setRemoving(null)}
          onConfirm={async () => {
            const e = removing;
            setRemoving(null);
            try {
              setView(projectId, await api.removeExport(projectId, e.id));
            } catch (err) {
              toast.error(err);
            }
          }}
        >
          The file is removed from this Mac. The film itself, its cut and its sound, stays as it is: it can be made again.
        </ConfirmModal>
      )}
    </section>
  );
}

export function ExportStage() {
  const projectId = useProject((s) => s.id)!;
  const story = useProject((s) => s.view!.film.story);
  const exports = useProject((s) => s.view!.exports);
  const [picked, setPicked] = useState<string | null>(null);
  const latest = exports[exports.length - 1];
  // A film that was just made comes on screen.
  useEffect(() => setPicked(null), [latest?.id]);
  const chosen = exports.find((e) => e.id === picked) ?? latest;

  if (!story || !story.sections.some((sec) => sec.shots.length)) {
    return (
      <EmptyState icon={<Film />} title="The film comes after the cut" action={<Button onClick={() => navigate.stage("story")}>Go to the story</Button>}>
        Once there is a cut, this is where it becomes a file to keep and to share.
      </EmptyState>
    );
  }

  return (
    <div className="export">
      <aside className="export__side scroll-y">
        <MakeCard projectId={projectId} />
        <Made projectId={projectId} exports={exports} chosen={chosen} choose={setPicked} />
      </aside>
      <div className="export__main">
        {chosen ? (
          <video key={chosen.id} className="export__video" src={exportUrl(projectId, chosen.id)} controls playsInline preload="metadata" />
        ) : (
          <EmptyState icon={<Film />} title="No film file yet">
            What you see on the Story and Sound pages is a preview. Making the film draws every shot at full size from the footage, and gives you one file.
          </EmptyState>
        )}
      </div>
    </div>
  );
}
