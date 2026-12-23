import { Check, Clapperboard, FolderOpen, RotateCw, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, mediaUrl } from "@/api/client";
import type { Asset, Step } from "@/api/types";
import { seconds } from "@/lib/format";
import { useProject } from "@/state/project";
import { toast } from "@/state/toasts";
import { Badge, Button, DraftTextArea, IconButton, Kbd } from "@/ui";
import { dayLabel, timeLabel, useLibraryUi } from "./filters";

const STEP_NAMES: Record<Step, string> = {
  previews: "Small copies",
  look: "Measuring",
  speech: "Listening",
  describe: "Describing",
};

function megabytes(bytes: number): string {
  return bytes > 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1e6))} MB`;
}

function when(a: Asset): string {
  if (!a.taken_at) return "No date in the file";
  const time = timeLabel(a);
  const approx = a.time_precision === "day" ? " (the day only, from the file name)" : a.time_precision === "guess" ? " (the file's date)" : "";
  return `${dayLabel(a.day ?? a.taken_at.slice(0, 10), true)}${time ? `, ${time}` : ""}${approx}`;
}

function Viewer({ projectId, asset }: { projectId: string; asset: Asset }) {
  const video = useRef<HTMLVideoElement>(null);
  const assets = useProject((s) => s.assets);
  const [showLive, setShowLive] = useState(false);
  const live = asset.pair ? assets[asset.pair] : null;

  useEffect(() => setShowLive(false), [asset.id]);

  // Space plays the clip that is open.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (e.key !== " " || (el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA"))) return;
      const v = video.current;
      if (!v) return;
      e.preventDefault();
      void (v.paused ? v.play() : v.pause());
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  if (!asset.media) {
    return <div className="insp-viewer insp-viewer--empty">{asset.errors.previews ?? "The small copy is not made yet."}</div>;
  }
  const playing = asset.kind === "photo" ? (showLive && live?.media?.proxy ? live : null) : asset;
  return (
    <div className="insp-viewer" data-seek-host>
      {playing?.media?.proxy ? (
        <video
          key={playing.id}
          ref={video}
          src={mediaUrl(projectId, playing, "proxy.mp4")}
          poster={mediaUrl(projectId, playing, "preview.jpg")}
          controls
          playsInline
          autoPlay={playing !== asset}
          loop={playing.kind !== "video"}
        />
      ) : (
        <img key={asset.id} src={mediaUrl(projectId, asset, "preview.jpg")} alt={asset.describe?.caption ?? asset.name} draggable={false} />
      )}
      {asset.kind === "photo" && live?.media?.proxy && (
        <button type="button" className="insp-live" onClick={() => setShowLive(!showLive)}>
          {showLive ? "Show the photo" : `Live Photo: play ${seconds(live.duration_s ?? 0)}`}
        </button>
      )}
    </div>
  );
}

function Takes({ projectId, asset }: { projectId: string; asset: Asset }) {
  const assets = useProject((s) => s.assets);
  const order = useProject((s) => s.order);
  if (!asset.group) return null;
  const takes = order.map((id) => assets[id]).filter((a) => a && a.group === asset.group);
  return (
    <section className="insp-section">
      <h3 className="eyebrow">{takes.length} takes of this picture</h3>
      <div className="insp-takes">
        {takes.map((t) => (
          <button
            key={t.id}
            type="button"
            className="insp-take"
            aria-current={t.id === asset.id}
            title={`${t.label}${t.group_best ? ": the sharpest" : ""}`}
            onClick={() => useLibraryUi.getState().set({ selected: t.id })}
          >
            {t.media && <img src={mediaUrl(projectId, t, "thumb.jpg")} alt={t.label} loading="lazy" />}
            {t.group_best && <span className="insp-take__best">best</span>}
          </button>
        ))}
      </div>
    </section>
  );
}

export function Inspector({ projectId, asset }: { projectId: string; asset: Asset }) {
  const op = useProject((s) => s.op);
  const analyse = useProject((s) => s.analyse);
  const story = useProject((s) => s.view?.film.story);
  const inFilm = story ? story.sections.reduce((n, sec) => n + sec.shots.filter((s) => s.asset === asset.id).length, 0) : 0;
  const d = asset.describe;
  const look = asset.look;
  const mark = (pick: "keep" | "drop") => void op("mark", { ids: [asset.id], pick: asset.pick === pick ? "none" : pick });

  const seek = (t: number) => {
    const v = document.querySelector<HTMLVideoElement>("[data-seek-host] video");
    if (!v) return;
    v.currentTime = t;
    void v.play();
  };

  const facts = [
    asset.kind === "photo" ? "Photo" : asset.kind === "animation" ? "Animation" : asset.kind === "live" ? "Live Photo clip" : "Video",
    asset.duration_s ? seconds(asset.duration_s) : null,
    `${asset.width}×${asset.height}`,
    asset.device || null,
    megabytes(asset.size_bytes),
  ].filter(Boolean);
  const measured = [
    look?.steadiness === "fixed" ? "camera does not move" : look?.steadiness === "steady" ? "camera held steady" : look?.steadiness === "moving" ? "camera moves" : null,
    look?.night ? "dark" : null,
    asset.speech?.music ? `music playing${asset.speech.tempo ? ` (${Math.round(asset.speech.tempo)} bpm)` : ""}` : null,
    asset.motion_photo ? "has a short clip inside the file" : null,
    asset.edited ? "an edited copy" : null,
    asset.hdr ? "HDR" : null,
  ].filter(Boolean);

  return (
    <aside className="insp scroll-y" aria-label={`Item ${asset.label}`}>
      <Viewer projectId={projectId} asset={asset} />

      <div className="insp-head">
        <span className="insp-head__label mono">{asset.label}</span>
        <span className="insp-head__when">{when(asset)}</span>
        <span className="grow" />
        <IconButton label="Show in Finder" size="sm" onClick={() => void api.reveal(projectId, asset.id).catch(toast.error)}>
          <FolderOpen />
        </IconButton>
      </div>

      <div className="insp-picks">
        <Button variant={asset.pick === "keep" ? "primary" : "secondary"} icon={<Check />} onClick={() => mark("keep")}>
          Keep <Kbd>K</Kbd>
        </Button>
        <Button variant={asset.pick === "drop" ? "danger" : "secondary"} icon={<X />} onClick={() => mark("drop")}>
          Drop <Kbd>X</Kbd>
        </Button>
        {story && (asset.kind === "photo" || asset.kind === "video") && asset.media && (
          <Button
            variant={inFilm ? "ghost" : "secondary"}
            icon={<Clapperboard />}
            title={inFilm ? "It is in the film. Add it once more, where it belongs in time." : "Put it in the film, where it belongs in time"}
            onClick={() =>
              void op("add_shot", { asset: asset.id }).then((ok) => ok && toast.ok(`${asset.label} is in the film`))
            }
          >
            {inFilm ? "In the film" : "Add to the film"}
          </Button>
        )}
        <span className="grow" />
        <span className="insp-score mono" title="How likely this belongs in the film, 0 to 100">
          {asset.score}
        </span>
      </div>

      {d ? (
        <section className="insp-section">
          <p className="insp-caption selectable">{d.caption}</p>
          <div className="insp-tags">
            {d.shot && d.shot !== "other" && <Badge>{d.shot}</Badge>}
            {d.setting && <Badge>{d.setting}</Badge>}
            {d.people > 0 && <Badge>{d.people === 1 ? "1 person" : `${d.people} people`}</Badge>}
            {d.issues.map((i) => (
              <Badge key={i} tone="stale">
                {i}
              </Badge>
            ))}
            {d.tags.map((t) => (
              <button key={t} type="button" className="insp-tag" onClick={() => useLibraryUi.getState().set({ query: t })}>
                {t}
              </button>
            ))}
          </div>
        </section>
      ) : (
        <section className="insp-section">
          <p className="insp-caption insp-caption--none">
            {asset.errors.describe ? `Describing failed: ${asset.errors.describe}` : "Not described yet."}
          </p>
          {asset.media && (
            <Button size="sm" icon={<RotateCw />} onClick={() => void analyse(["describe"], [asset.id])}>
              Describe this one
            </Button>
          )}
        </section>
      )}

      <section className="insp-section">
        <h3 className="eyebrow">Why {asset.score}</h3>
        <ul className="insp-parts">
          {asset.score_parts.map(([label, points], i) => (
            <li key={i}>
              <span>{label}</span>
              <span className="mono">{i === 0 ? points : points > 0 ? `+${points}` : points}</span>
            </li>
          ))}
        </ul>
      </section>

      {asset.speech && asset.speech.segments.length > 0 && (
        <section className="insp-section">
          <h3 className="eyebrow">
            {asset.speaks ? "Said" : "Heard, probably a song"}
            {asset.speech.language ? ` (${asset.speech.language})` : ""}
          </h3>
          <ul className="insp-speech selectable">
            {asset.speech.segments.map((s, i) => (
              <li key={i}>
                <button type="button" className="mono" onClick={() => seek(s.start)} title="Play from here">
                  {s.start.toFixed(1)}
                </button>
                <span>{s.text}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <Takes projectId={projectId} asset={asset} />

      <section className="insp-section">
        <h3 className="eyebrow">Note</h3>
        <DraftTextArea
          value={asset.note}
          placeholder="Anything to remember about this one"
          minRows={1}
          onCommit={(note) => void op("mark", { ids: [asset.id], note })}
        />
      </section>

      <section className="insp-section insp-facts">
        <div>{facts.join(" · ")}</div>
        {measured.length > 0 && <div>{measured.join(" · ")}</div>}
        <div className="selectable insp-facts__name">{asset.name}</div>
        {Object.entries(asset.errors).map(([step, message]) => (
          <div key={step} className="insp-error selectable">
            {STEP_NAMES[step as Step]} failed: {message}
          </div>
        ))}
      </section>
    </aside>
  );
}
