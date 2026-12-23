import clsx from "clsx";
import {
  Pause,
  Play,
  SkipBack,
  SkipForward,
  Volume2,
  VolumeX,
} from "lucide-react";
import { useEffect, useRef } from "react";
import { mediaUrl, trackUrl } from "@/api/client";
import { timecode } from "@/lib/format";
import { useProject } from "@/state/project";
import { IconButton } from "@/ui";
import { usePlayer } from "./clock";
import { useBoard } from "./drag";
import type { Entry } from "./timeline";

const TITLE_FADE_S = 0.4;
const LIVE_EDGE_S = 0.15; // a clip's own sound comes and goes over this long at a cut

/** A title's words: over the shot on screen while it plays, or on a black card of
 * their own. `chosen`: it is the shot being worked on. */
function TitleLayer({ entry, chosen }: { entry: Entry; chosen: boolean }) {
  const saved = useProject((s) => s.view!.film.titles);
  const draft = useBoard((s) => s.titleDraft);
  const look = draft ? { ...saved, ...draft } : saved;
  const words = useRef<HTMLDivElement>(null);
  const shade = useRef<HTMLDivElement>(null);
  const dim = entry.over ? look.dim : 0;
  useEffect(() => {
    // The words come and go while the film plays, and the shot darkens a little under them.
    // Stopped on a title, they are simply there, to be worked on.
    const apply = (time: number, playing: boolean) => {
      const up = time >= entry.t0 && time < entry.until;
      const o = playing ? Math.max(0, Math.min(1, (time - entry.t0) / TITLE_FADE_S, (entry.until - time) / TITLE_FADE_S)) : chosen || up ? 1 : 0;
      if (words.current) words.current.style.opacity = o.toFixed(3);
      if (shade.current) shade.current.style.opacity = (o * dim).toFixed(3);
    };
    apply(usePlayer.getState().time, usePlayer.getState().playing);
    return usePlayer.subscribe((s) => apply(s.time, s.playing));
  }, [chosen, entry.t0, entry.until, dim]);
  const text = entry.shot.title ?? "";
  return (
    <>
      {entry.over && <div ref={shade} className="title__shade" />}
      <div
        ref={words}
        className={clsx("title", `title--${look.place}`, entry.over && "title--over")}
        style={{ fontFamily: `"${look.font}", var(--font-display)`, fontWeight: look.bold ? 700 : 400, color: look.color, fontSize: `${look.size}cqh`, textTransform: look.upper ? "uppercase" : undefined }}
      >
        {text.split("\n").map((line, i) => (
          <span key={i} className={i ? "title__more" : "title__first"}>
            {line || "\u00a0"}
          </span>
        ))}
      </div>
    </>
  );
}

/** A photo: held still, with a slow move so the film never freezes. */
function PhotoLayer({
  projectId,
  entry,
  active,
}: {
  projectId: string;
  entry: Entry;
  active: boolean;
}) {
  const img = useRef<HTMLImageElement>(null);
  const src = mediaUrl(projectId, entry.asset!, "preview.jpg");
  useEffect(() => {
    // Written straight to the element on every frame: no re-render of the page at 60 a second.
    const apply = (time: number) => {
      const p = Math.max(
        0,
        Math.min(1, (time - entry.t0) / (entry.t1 - entry.t0)),
      );
      const inward = entry.index % 2 === 0;
      const scale = inward ? 1 + 0.07 * p : 1.07 - 0.07 * p;
      const shift = (entry.index % 4 < 2 ? 1 : -1) * (p - 0.5) * 1.6;
      if (img.current)
        img.current.style.transform = `scale(${scale.toFixed(4)}) translateX(${shift.toFixed(3)}%)`;
    };
    apply(usePlayer.getState().time);
    return active ? usePlayer.subscribe((s) => apply(s.time)) : undefined;
  }, [active, entry.t0, entry.t1, entry.index]);
  return (
    <>
      <img
        className="screen__back"
        src={src}
        alt=""
        aria-hidden
        draggable={false}
      />
      <img
        ref={img}
        className="screen__front"
        src={src}
        alt=""
        draggable={false}
      />
    </>
  );
}

/** A part of a clip. The film's clock leads; the clip is put back when it drifts. */
function ClipLayer({
  projectId,
  entry,
  active,
}: {
  projectId: string;
  entry: Entry;
  active: boolean;
}) {
  const video = useRef<HTMLVideoElement>(null);
  const playing = usePlayer((s) => s.playing);
  const muted = usePlayer((s) => s.muted);
  const jumps = usePlayer((s) => s.jumps);
  const scrub = useBoard((s) => (active ? s.scrub : null));
  const level = useProject((s) => s.view?.film.sound.live_level) ?? 1;
  const { start } = entry.shot;

  // Its own sound: as loud as the film and the shot say, and eased in and out at the
  // cuts while the film plays, so that a clip's sound never starts or stops with a click.
  const own = level * (entry.shot.level ?? 1);
  useEffect(() => {
    const apply = (time: number, playing: boolean) => {
      const edge = playing ? Math.max(0, Math.min(1, (time - entry.t0) / LIVE_EDGE_S, (entry.t1 - time) / LIVE_EDGE_S)) : 1;
      if (video.current) video.current.volume = Math.max(0, Math.min(1, own * edge));
    };
    apply(usePlayer.getState().time, usePlayer.getState().playing);
    return active && entry.shot.sound ? usePlayer.subscribe((s) => apply(s.time, s.playing)) : undefined;
  }, [own, active, entry.shot.sound, entry.t0, entry.t1]);

  useEffect(() => {
    const v = video.current;
    if (!v) return;
    const wanted = () =>
      start + Math.max(0, usePlayer.getState().time - entry.t0);
    if (!active) {
      v.pause();
      if (Math.abs(v.currentTime - start) > 0.05) v.currentTime = start; // ready on its first frame
      return;
    }
    if (scrub !== null) {
      // An in or out mark is being moved: show the frame under it.
      v.pause();
      if (Math.abs(v.currentTime - scrub) > 0.02) v.currentTime = scrub;
      return;
    }
    if (Math.abs(v.currentTime - wanted()) > 0.12) v.currentTime = wanted();
    if (!playing) {
      v.pause();
      return;
    }
    void v.play().catch(() => undefined);
    const watch = window.setInterval(() => {
      if (Math.abs(v.currentTime - wanted()) > 0.4) v.currentTime = wanted();
    }, 250);
    return () => window.clearInterval(watch);
  }, [active, playing, jumps, start, entry.t0, scrub]);

  return (
    <>
      <img
        className="screen__back"
        src={mediaUrl(projectId, entry.asset!, "preview.jpg")}
        alt=""
        aria-hidden
        draggable={false}
      />
      <video
        ref={video}
        className="screen__front"
        src={mediaUrl(projectId, entry.asset!, "proxy.mp4")}
        poster={mediaUrl(projectId, entry.asset!, "preview.jpg")}
        muted={muted || !entry.shot.sound || !active}
        playsInline
        preload="auto"
      />
    </>
  );
}

const FADE_S = 2.0; // the music goes out over the last seconds of the film

/** The film's music: it follows the film's clock, goes down while a clip's own
 * sound is heard (as far as that sound is in front), and fades at the end. What the export will do, heard live. */
function Music({ projectId, entries }: { projectId: string; entries: Entry[] }) {
  const audio = useRef<HTMLAudioElement>(null);
  const sound = useProject((s) => s.view?.film.sound);
  const known = useProject((s) => !!s.view?.tracks.some((t) => t.id === s.view?.film.sound.track));
  const playing = usePlayer((s) => s.playing);
  const muted = usePlayer((s) => s.muted);
  const jumps = usePlayer((s) => s.jumps);
  const solo = useBoard((s) => s.listening);
  const track = known ? sound!.track : null;

  useEffect(() => {
    const a = audio.current;
    if (!a) return;
    const sync = () => {
      const t = usePlayer.getState().time;
      if (Number.isFinite(a.duration) && t >= a.duration - 0.05) {
        a.pause(); // the film runs longer than its music
        return false;
      }
      if (Math.abs(a.currentTime - t) > (usePlayer.getState().playing ? 0.25 : 0.03)) a.currentTime = t;
      return true;
    };
    const ok = sync();
    if (!playing || !ok || solo) {
      a.pause();
      return;
    }
    void a.play().catch(() => undefined);
    const watch = window.setInterval(() => {
      if (sync() && a.paused) void a.play().catch(() => undefined);
    }, 500);
    return () => window.clearInterval(watch);
  }, [playing, jumps, track, solo]);

  const level = sound?.music_level ?? 0.8;
  const duck = sound?.duck ?? 0.3;
  useEffect(() => {
    const total = entries.length ? entries[entries.length - 1].t1 : 0;
    const wanted = () => {
      const { time, index } = usePlayer.getState();
      const at = entries[Math.min(index, entries.length - 1)];
      const e = at?.over ? entries[at.index + 1] : at;
      const live = !!e && e.asset?.kind === "video" && e.asset.has_audio && e.shot.sound;
      // In front, the music goes down to `duck`; under a clip that is lower, less, in proportion.
      const under = 1 - (1 - duck) * (live ? (e.shot.level ?? 1) : 0);
      return level * under * Math.max(0, Math.min(1, (total - time) / FADE_S));
    };
    if (audio.current) audio.current.volume = wanted();
    // Moved a little at a time, so that going under a clip's sound is a dip and not a step.
    const glide = window.setInterval(() => {
      const a = audio.current;
      if (a) a.volume = Math.max(0, Math.min(1, a.volume + (wanted() - a.volume) * 0.3));
    }, 40);
    return () => window.clearInterval(glide);
  }, [entries, level, duck, track]);

  if (!track) return null;
  return <audio ref={audio} data-music={track} src={trackUrl(projectId, track)} muted={muted} preload="auto" />;
}

function Readout({ total }: { total: number }) {
  const tenths = usePlayer((s) => Math.floor(s.time * 10));
  return (
    <span className="mono screen__time">
      {timecode(tenths / 10)} <span>/ {timecode(total)}</span>
    </span>
  );
}

/** The whole film as a bar: chapters marked, click or drag to go anywhere. */
function Scrubber({ entries, total }: { entries: Entry[]; total: number }) {
  const bar = useRef<HTMLDivElement>(null);
  const fill = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const apply = (time: number) => {
      if (fill.current)
        fill.current.style.width = `${total ? (time / total) * 100 : 0}%`;
    };
    apply(usePlayer.getState().time);
    return usePlayer.subscribe((s) => apply(s.time));
  }, [total]);
  const seek = (clientX: number) => {
    const box = bar.current!.getBoundingClientRect();
    usePlayer.getState().seek(((clientX - box.left) / box.width) * total);
  };
  return (
    <div
      ref={bar}
      className="scrub"
      role="slider"
      aria-label="Position in the film"
      aria-valuemin={0}
      aria-valuemax={Math.round(total)}
      aria-valuenow={0}
      tabIndex={-1}
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId);
        seek(e.clientX);
      }}
      onPointerMove={(e) => e.buttons === 1 && seek(e.clientX)}
    >
      <div ref={fill} className="scrub__fill" />
      {entries
        .filter((e) => e.first && e.index > 0)
        .map((e) => (
          <span
            key={e.shot.id}
            className="scrub__mark"
            style={{ left: `${(e.t0 / total) * 100}%` }}
            title={e.section.title}
          />
        ))}
    </div>
  );
}

export function Player({
  projectId,
  entries,
  upright,
}: {
  projectId: string;
  entries: Entry[];
  upright?: boolean;
}) {
  const index = usePlayer((s) => s.index);
  const playing = usePlayer((s) => s.playing);
  const muted = usePlayer((s) => s.muted);
  const total = entries.length ? entries[entries.length - 1].t1 : 0;
  const current = entries[Math.min(index, entries.length - 1)];
  // What fills the screen: the shot the time falls in. A title that lies over a shot
  // is never that; picked, it is shown on the shot it opens.
  const base = current?.over ? entries[current.index + 1] : current;
  // That shot and the one after it, which loads while this one plays.
  const layers = [base, base && entries.slice(base.index + 1).find((e) => !e.over)].filter(
    (e): e is Entry => !!e && (!!e.asset?.media || e.shot.title != null),
  );
  // The titles that lie over it: each shows its words when its time comes.
  const over = entries.filter((e) => e.over && (e === current || (!!base && e.t0 < base.t1 && e.until > base.t0)));

  return (
    <div className="player">
      <div className="screen" onClick={() => usePlayer.getState().toggle()}>
        {/* The film's own frame, the shape it will be exported in. */}
        <div
          className={clsx("screen__frame", upright && "screen__frame--upright")}
        >
          {layers.map((e) => (
            <div
              key={e.shot.id}
              className={clsx(
                "screen__layer",
                e === base && "screen__layer--on",
              )}
            >
              {e.shot.title != null ? (
                <TitleLayer entry={e} chosen={e === current} />
              ) : e.asset!.kind === "photo" || !e.asset!.media?.proxy ? (
                <PhotoLayer
                  projectId={projectId}
                  entry={e}
                  active={e === base}
                />
              ) : (
                <ClipLayer
                  projectId={projectId}
                  entry={e}
                  active={e === base}
                />
              )}
            </div>
          ))}
          {over.map((e) => (
            <div key={e.shot.id} className="screen__layer screen__layer--on screen__layer--words">
              <TitleLayer entry={e} chosen={e === current} />
            </div>
          ))}
          {base && !base.asset?.media && base.shot.title == null && (
            <div className="screen__missing">
              This item is no longer in the library.
            </div>
          )}
        </div>
      </div>
      <Music projectId={projectId} entries={entries} />
      <Scrubber entries={entries} total={total} />
      <div className="player__bar">
        <IconButton
          label="Previous shot"
          onClick={() => usePlayer.getState().seekShot(index - 1)}
        >
          <SkipBack />
        </IconButton>
        <IconButton
          label={playing ? "Pause (Space)" : "Play (Space)"}
          onClick={() => usePlayer.getState().toggle()}
        >
          {playing ? <Pause /> : <Play />}
        </IconButton>
        <IconButton
          label="Next shot"
          onClick={() => usePlayer.getState().seekShot(index + 1)}
        >
          <SkipForward />
        </IconButton>
        <Readout total={total} />
        <span className="grow" />
        <IconButton
          label={muted ? "Sound on" : "Sound off"}
          onClick={() => usePlayer.getState().setMuted(!muted)}
        >
          {muted ? <VolumeX /> : <Volume2 />}
        </IconButton>
      </div>
    </div>
  );
}
