import clsx from "clsx";
import { type CSSProperties, useLayoutEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import type { Peaks, Track } from "@/api/types";
import { useProject } from "@/state/project";
import { navigate } from "@/state/route";
import { usePlayer } from "../story/clock";
import { liveOf } from "../story/LiveSound";
import type { Entry } from "../story/timeline";
import { cssVar, drawWave, fitCanvas, useClipPeaks, useTrackPeaks } from "./canvas";
import { chapters, musicGain, nearest, ON_BEAT_S, PAD_L, rulerLabel, rulerSteps } from "./geometry";
import { useOnScroll, useViewport, type Viewport } from "./viewport";

/** Press and drag to move through the film; it goes on playing afterwards if it was. */
export function scrub(e: ReactPointerEvent<HTMLElement>, vp: Viewport) {
  if (e.button !== 0) return;
  e.preventDefault();
  const el = e.currentTarget;
  el.setPointerCapture(e.pointerId);
  const player = usePlayer.getState();
  const resume = player.playing;
  if (resume) player.pause();
  player.seek(vp.timeAt(e.clientX));
  const move = (ev: PointerEvent) => usePlayer.getState().seek(vp.timeAt(ev.clientX));
  const up = () => {
    el.removeEventListener("pointermove", move);
    el.removeEventListener("pointerup", up);
    el.removeEventListener("pointercancel", up);
    const now = usePlayer.getState();
    if (resume && now.time < (now.bounds[now.bounds.length - 1] ?? 0) - 0.1) now.play();
  };
  el.addEventListener("pointermove", move);
  el.addEventListener("pointerup", up);
  el.addEventListener("pointercancel", up);
}

/** A canvas as large as its lane, redrawn when the lane is scrolled or resized. */
function useLaneCanvas(vp: Viewport, draw: (ctx: CanvasRenderingContext2D, height: number) => void, deps: unknown[]) {
  const box = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [height, setHeight] = useState(0);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setHeight(el.clientHeight));
    ro.observe(el);
    setHeight(el.clientHeight);
    return () => ro.disconnect();
  }, []);
  useOnScroll(
    vp,
    () => {
      if (!canvas.current || vp.width <= 0 || height <= 0) return;
      const ctx = fitCanvas(canvas.current, vp.width, height);
      if (ctx) draw(ctx, height);
    },
    [vp.pps, vp.width, height, ...deps],
  );
  return { box, canvas };
}

const RULER_H = 18;

/** The film's time. Press and drag to move through the film. */
export function Ruler({ total }: { total: number }) {
  const vp = useViewport();
  const { box, canvas } = useLaneCanvas(
    vp,
    (ctx) => {
      const { major, minor } = rulerSteps(vp.pps);
      const first = Math.max(0, (vp.sx() - PAD_L) / vp.pps - major);
      const last = Math.min(total, (vp.sx() + vp.width) / vp.pps + major);
      ctx.font = `10px ${cssVar("--font-mono")}`;
      ctx.textBaseline = "alphabetic";
      if (minor * vp.pps >= 5) {
        ctx.fillStyle = cssVar("--line-2");
        for (let i = Math.ceil(first / minor); i * minor <= last + 1e-6; i++) {
          const t = i * minor;
          if (Math.abs(t / major - Math.round(t / major)) < 1e-6) continue;
          ctx.fillRect(Math.round(vp.toView(t)), RULER_H - 4, 1, 4);
        }
      }
      for (let i = Math.ceil(first / major - 1e-9); i * major <= last + 1e-6; i++) {
        const x = Math.round(vp.toView(i * major));
        ctx.fillStyle = cssVar("--text-4");
        ctx.fillRect(x, RULER_H - 8, 1, 8);
        ctx.fillStyle = cssVar("--text-3");
        ctx.fillText(rulerLabel(i * major, major), x + 4, 11);
      }
      // Where the film ends.
      const end = Math.round(vp.toView(total));
      if (end < vp.width) {
        ctx.fillStyle = cssVar("--text-3");
        ctx.fillRect(end, 0, 1, RULER_H);
      }
    },
    [total],
  );
  return (
    <div ref={box} className="tl-ruler" onPointerDown={(e) => scrub(e, vp)}>
      <canvas ref={canvas} className="tl-canvas" />
    </div>
  );
}

/** The chapters, each over its shots. Press one to go to where it begins. */
export function ChaptersLane({ entries }: { entries: Entry[] }) {
  const vp = useViewport();
  const parts = useMemo(() => chapters(entries), [entries]);
  return (
    <div className="tl-track tl-track--chapters">
      <div className="tl-lane">
        {parts.map((c, i) => (
          <button
            key={c.id}
            type="button"
            className={clsx("tl-chapter", i % 2 === 1 && "tl-chapter--alt")}
            style={{ left: PAD_L + c.t0 * vp.pps, width: Math.max(2, (c.t1 - c.t0) * vp.pps), "--x": PAD_L + c.t0 * vp.pps } as CSSProperties}
            title={c.title || "Chapter"}
            onClick={() => usePlayer.getState().seek(c.t0)}
          >
            <span className="truncate">{c.title}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

/** The titles: each for as long as its words are on screen, over the shots it lies on. */
export function TitlesLane({ entries, picked }: { entries: Entry[]; picked: string | undefined }) {
  const vp = useViewport();
  const titles = entries.filter((e) => e.shot.title != null);
  return (
    <div className="tl-track tl-track--titles">
      <div className="tl-lane">
        {titles.map((e) => {
          const until = e.over ? e.until : e.t1;
          const words = (e.shot.title ?? "").split("\n")[0];
          return (
            <button
              key={e.shot.id}
              type="button"
              className={clsx("tl-title", e.shot.id === picked && "tl-title--on", !e.over && "tl-title--card")}
              style={{ left: PAD_L + e.t0 * vp.pps, width: Math.max(4, (until - e.t0) * vp.pps - 1) }}
              title={`${words || "Title"} · ${e.over ? "over the picture" : "on a card of its own"}`}
              data-tl-title={e.shot.id}
              onClick={() => usePlayer.getState().seekShot(e.index)}
            >
              <span className="truncate">{words || "Title"}</span>
            </button>
          );
        })}
      </div>
      {!titles.length && <div className="tl-hint tl-hint--quiet">No titles. Press T to put one in front of the shot on screen.</div>}
    </div>
  );
}

const AMBER = "242, 163, 58"; // --accent
const TEAL = "79, 195, 200"; // --music

/** The clips' own sound, each under its shot: bright when it is in front of the
 * music, dim when it is under it, hollow when it is silent. */
export function LiveLane({ projectId, entries }: { projectId: string; entries: Entry[] }) {
  const vp = useViewport();
  const level = useProject((s) => s.view?.film.sound.live_level) ?? 1;
  const heard = useMemo(() => entries.filter((e) => !e.over && e.shot.title == null && e.asset?.kind === "video" && e.asset.has_audio), [entries]);
  const clips = useMemo(() => [...new Map(heard.map((e) => [e.asset!.id, e.asset!])).values()], [heard]);
  const peaks = useClipPeaks(projectId, clips);
  const { box, canvas } = useLaneCanvas(
    vp,
    (ctx, h) => {
      const line = cssVar("--line-3");
      const ghost = cssVar("--text-4");
      for (const e of heard) {
        const x0 = vp.toView(e.t0);
        const x1 = vp.toView(e.t1) - 1;
        if (x1 < 0 || x0 > vp.width || x1 - x0 < 1) continue;
        const state = liveOf(e.shot);
        ctx.beginPath();
        ctx.roundRect(x0 + 0.5, 3.5, Math.max(1, x1 - x0 - 1), h - 7, 3);
        if (state !== "silent") {
          ctx.fillStyle = `rgba(${AMBER}, ${state === "front" ? 0.2 : 0.07})`;
          ctx.fill();
        }
        ctx.strokeStyle = state === "front" ? `rgba(${AMBER}, 0.6)` : state === "under" ? `rgba(${AMBER}, 0.28)` : line;
        ctx.lineWidth = 1;
        ctx.stroke();
        const own = peaks.get(e.asset!.id);
        if (!own) continue;
        drawWave(ctx, own, {
          x0,
          t0: e.shot.start,
          pps: vp.pps,
          from: Math.max(0, x0 + 2),
          to: Math.min(vp.width, x1 - 1),
          mid: h / 2,
          amp: (h - 10) / 2,
          color: state === "front" ? `rgba(${AMBER}, 0.95)` : state === "under" ? `rgba(${AMBER}, 0.5)` : ghost,
          // Silent, it is drawn as it was recorded, to show what there would be to hear.
          scale: state === "silent" ? 1 : level * (e.shot.level ?? 1),
          soft: true, // phones record quietly: drawn as it is, most clips would be a flat line
        });
      }
    },
    [heard, peaks, level],
  );
  return (
    <div
      ref={box}
      className="tl-track tl-track--live"
      title="The clips' own sound: bright in front of the music, dim under it, hollow when silent. M changes it for the shot on screen."
      onPointerDown={(e) => {
        const t = vp.timeAt(e.clientX);
        const on = heard.find((x) => t >= x.t0 && t < x.t1);
        if (on && e.button === 0) usePlayer.getState().seekShot(on.index);
        else scrub(e, vp);
      }}
    >
      <canvas ref={canvas} className="tl-canvas" />
      {!heard.length && <div className="tl-hint tl-hint--quiet">No clip with sound of its own in the film.</div>}
    </div>
  );
}

/** The film's music over the film's time: as it is (faint) and as it is heard (down
 * under a clip in front, out at the end), its beats, and which cuts fall on one. */
export function MusicLane({ projectId, entries, track, snap, stage }: { projectId: string; entries: Entry[]; track: Track | null; snap: boolean; stage: "story" | "sound" }) {
  const vp = useViewport();
  const duck = useProject((s) => s.view?.film.sound.duck) ?? 0.3;
  const peaks: Peaks | null = useTrackPeaks(projectId, track?.id ?? null);
  const loudest = useMemo(() => Math.max(0.05, ...(peaks?.peaks ?? [])), [peaks]);
  const { box, canvas } = useLaneCanvas(
    vp,
    (ctx, h) => {
      if (!track) return;
      const timed = entries.filter((e) => !e.over);
      const total = timed.length ? timed[timed.length - 1].t1 : 0;
      const start = Math.max(0, vp.toView(0));
      const end = Math.min(vp.width, vp.toView(total));
      const musicEnd = Math.min(end, vp.toView(track.duration_s));
      if (peaks) {
        const wave = { x0: vp.toView(0), t0: 0, pps: vp.pps, from: start, to: musicEnd, mid: h / 2, amp: (h - 8) / 2, scale: 1 / loudest };
        drawWave(ctx, peaks, { ...wave, color: `rgba(${TEAL}, 0.2)` });
        const gain = musicGain(entries, duck);
        drawWave(ctx, peaks, { ...wave, color: `rgba(${TEAL}, 0.78)`, gain: (x) => gain((x + vp.sx() - PAD_L) / vp.pps) });
      }
      // The film runs on after the music has ended: silence, hatched.
      if (musicEnd < end - 1) {
        ctx.save();
        ctx.beginPath();
        ctx.rect(Math.max(start, musicEnd), 0, end - Math.max(start, musicEnd), h);
        ctx.clip();
        ctx.strokeStyle = "rgba(230, 192, 79, 0.22)";
        ctx.lineWidth = 1;
        for (let x = musicEnd - h; x < end; x += 6) {
          ctx.beginPath();
          ctx.moveTo(x, h);
          ctx.lineTo(x + h, 0);
          ctx.stroke();
        }
        ctx.restore();
      }
      // The beats, thinned out when they would touch.
      const from = (vp.sx() - PAD_L) / vp.pps;
      const to = Math.min(total, (vp.sx() + vp.width) / vp.pps);
      const beats = track.beats;
      if (beats.length > 1) {
        const apart = ((beats[beats.length - 1] - beats[0]) / (beats.length - 1)) * vp.pps;
        const every = apart >= 5 ? 1 : Math.ceil(5 / apart);
        ctx.fillStyle = cssVar("--text");
        for (let i = 0; i < beats.length; i += every) {
          if (beats[i] < from || beats[i] > to) continue;
          const x = Math.round(vp.toView(beats[i]));
          ctx.globalAlpha = snap ? 0.34 : 0.18;
          ctx.fillRect(x, 0, 1, 3);
          ctx.fillRect(x, h - 3, 1, 3);
          if (apart >= 18) {
            ctx.globalAlpha = 0.07;
            ctx.fillRect(x, 3, 1, h - 6);
          }
        }
        ctx.globalAlpha = 1;
      }
      // The cuts: marked in the music's colour when they fall on a beat.
      for (const e of timed.slice(0, -1)) {
        if (e.t1 < from || e.t1 > to) continue;
        const beat = nearest(beats, e.t1);
        const on = beat != null && Math.abs(beat - e.t1) <= ON_BEAT_S;
        const x = Math.round(vp.toView(e.t1));
        ctx.fillStyle = on ? `rgba(${TEAL}, 0.95)` : cssVar("--text-3");
        ctx.globalAlpha = on ? 1 : 0.55;
        ctx.fillRect(x, 0, 1, on ? h : 7);
        if (on) {
          ctx.beginPath();
          ctx.arc(x + 0.5, 4, 2.5, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.globalAlpha = 1;
      }
    },
    [entries, track, peaks, loudest, duck, snap],
  );
  return (
    <div
      ref={box}
      className="tl-track tl-track--music"
      title={track ? "The music as the film hears it: down under a clip in front, out at the end. A cut on a beat is marked in its colour." : undefined}
      onPointerDown={(e) => scrub(e, vp)}
    >
      <canvas ref={canvas} className="tl-canvas" />
      {!track && (
        <div className="tl-hint">
          No music yet.
          {stage === "story" && (
            <button type="button" className="tl-hint__link" onPointerDown={(e) => e.stopPropagation()} onClick={() => navigate.stage("sound")}>
              Make it in Sound
            </button>
          )}
        </div>
      )}
    </div>
  );
}
