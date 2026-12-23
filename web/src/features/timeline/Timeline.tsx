import { ArrowRightToLine, Bookmark, ChevronDown, ChevronUp, Film, FoldHorizontal, Magnet, Maximize, Mic, Music2, Type, ZoomIn, ZoomOut } from "lucide-react";
import { type CSSProperties, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { clock, seconds } from "@/lib/format";
import { useProject } from "@/state/project";
import { IconButton } from "@/ui";
import { usePlayer } from "../story/clock";
import { buildTimeline, type Entry, totalOf } from "../story/timeline";
import { type Draft, MAX_PPS, PAD_L, PAD_R, within, withDraft } from "./geometry";
import { ChaptersLane, LiveLane, MusicLane, Ruler, TitlesLane } from "./lanes";
import { useTimelinePrefs } from "./prefs";
import { ShotsLane } from "./ShotsLane";
import { type Viewport, ViewportContext } from "./viewport";
import "./timeline.css";

/**
 * The film over time, on one scale: chapters, titles, shots, the clips' own sound
 * and the music with its beats. It sits at the foot of the Story and Sound stages,
 * the whole width of the window, and stays as it is (zoom, place) from one to the
 * other; a button folds it down to its bar. In Story it takes the board's place
 * while it is unfolded, so the cut is on the page once. Shots are moved and cuts are dragged
 * here; every drag is one change to the film (one step to undo), made with the
 * same operations as everywhere else.
 */
export function TimelineDock({ stage }: { stage: "story" | "sound" }) {
  const projectId = useProject((s) => s.id);
  const story = useProject((s) => s.view?.film.story ?? null);
  const titlesOn = useProject((s) => s.view?.film.titles.on ?? "picture");
  const assets = useProject((s) => s.assets);
  const loaded = useProject((s) => s.libraryLoaded);
  const track = useProject((s) => s.view?.tracks.find((t) => t.id === s.view?.film.sound.track) ?? null);
  const open = useTimelinePrefs((s) => s[stage]);
  const unfold = () => useTimelinePrefs.setState({ [stage]: true });
  // In Story the cut is shown once: the board, or this.
  const back = stage === "story" ? "The timeline, in place of the board" : "Unfold the timeline";
  const entries = useMemo(() => buildTimeline(story, assets, titlesOn), [story, assets, titlesOn]);
  // No cut yet: nothing to lay out in time.
  if (!projectId || !loaded || !entries.length) return null;
  if (open) return <Timeline projectId={projectId} entries={entries} stage={stage} />;
  return (
    <div className="tl tl--folded" data-timeline>
      <div className="tl-bar" role="button" tabIndex={0} title={back} onClick={unfold} onKeyDown={(e) => e.key === "Enter" && unfold()}>
        <span className="tl-bar__name">Timeline</span>
        <span className="tl-bar__hint">
          {stage === "story" ? "The film over time, with its sound, in place of the board." : "The film over time, with its sound."}
        </span>
        <span className="grow" />
        <span className="tl-bar__meta mono">
          {clock(totalOf(entries))}
          {track?.bpm ? ` · ${Math.round(track.bpm)} bpm` : ""}
        </span>
        <IconButton label={back} size="sm">
          <ChevronUp />
        </IconButton>
      </div>
    </div>
  );
}

function Timeline({ projectId, entries, stage }: { projectId: string; entries: Entry[]; stage: "story" | "sound" }) {
  const story = useProject((s) => s.view!.film.story);
  const titlesOn = useProject((s) => s.view!.film.titles.on);
  const assets = useProject((s) => s.assets);
  const track = useProject((s) => s.view!.tracks.find((t) => t.id === s.view!.film.sound.track) ?? null);
  const snap = useTimelinePrefs((s) => s.snap);
  const index = usePlayer((s) => s.index);
  const areaRef = useRef<HTMLDivElement>(null);
  const needleRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [zoom, setZoom] = useState<number | null>(null); // px a second; null: the whole film fits
  const [draft, setDraft] = useState<Draft | null>(null);
  const sx = useRef(0);
  const listeners = useRef(new Set<() => void>());

  // What is drawn: the film with the drag in progress applied.
  const live = useMemo(() => (draft && story ? buildTimeline(withDraft(story, draft), assets, titlesOn) : entries), [draft, story, assets, titlesOn, entries]);
  // The scale follows the film as it is, so that it holds still while a cut is dragged.
  const total = Math.max(0.1, totalOf(entries));
  const fit = width > 0 ? Math.max(0.5, (width - PAD_L - PAD_R) / total) : 20;
  const pps = Math.min(MAX_PPS, Math.max(fit, zoom ?? fit));
  const contentW = PAD_L + Math.max(total, totalOf(live)) * pps + PAD_R;
  const maxScroll = Math.max(0, contentW - width);

  const picked = entries[Math.min(index, entries.length - 1)];
  const onScreen = picked?.over ? entries[picked.index + 1] : picked;

  // ── scrolling sideways: straight to the elements, no render ──────────
  const maxScrollRef = useRef(maxScroll);
  maxScrollRef.current = maxScroll;
  const setScroll = useCallback((x: number) => {
    const next = within(Math.round(x), 0, maxScrollRef.current);
    if (next === sx.current) return;
    sx.current = next;
    areaRef.current?.style.setProperty("--tl-sx", String(next));
    listeners.current.forEach((fn) => fn());
  }, []);

  const ppsRef = useRef(pps);
  ppsRef.current = pps;
  const vp: Viewport = useMemo(
    () => ({
      pps,
      width,
      duration: total,
      sx: () => sx.current,
      setScroll,
      onScroll: (fn) => {
        listeners.current.add(fn);
        return () => listeners.current.delete(fn);
      },
      toView: (t) => PAD_L + t * pps - sx.current,
      timeAt: (clientX) => (clientX - (areaRef.current?.getBoundingClientRect().left ?? 0) + sx.current - PAD_L) / pps,
    }),
    [pps, width, total, setScroll],
  );

  // The scroll stays inside the film when the zoom or the film's length change.
  useLayoutEffect(() => {
    const next = within(sx.current, 0, maxScroll);
    sx.current = -1; // tell everyone, whatever it was
    setScroll(next);
  }, [maxScroll, pps, setScroll]);

  useLayoutEffect(() => {
    const el = areaRef.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    ro.observe(el);
    setWidth(Math.floor(el.getBoundingClientRect().width));
    return () => ro.disconnect();
  }, []);

  // The browser may scroll a lane by itself to show something that took the focus
  // (Tab onto a chapter or a title out of view). That scroll is taken over, so that
  // there is only ever one: ours.
  useEffect(() => {
    const el = areaRef.current;
    if (!el) return;
    const own = (e: Event) => {
      const box = e.target as HTMLElement;
      if (!box.scrollLeft && !box.scrollTop) return;
      const by = box.scrollLeft;
      box.scrollLeft = 0;
      box.scrollTop = 0;
      if (by) setScroll(sx.current + by);
    };
    el.addEventListener("scroll", own, true);
    return () => el.removeEventListener("scroll", own, true);
  }, [setScroll]);

  // ── zoom ──────────────────────────────────────────────────────────
  const zoomTo = useCallback(
    (next: number, anchorX?: number) => {
      const from = ppsRef.current;
      const to = within(next, fit, Math.max(fit, MAX_PPS));
      // The buttons zoom around the playhead when it is in view, the wheel around the pointer.
      const head = PAD_L + usePlayer.getState().time * from - sx.current;
      const ax = anchorX ?? (head >= 0 && head <= width ? head : width / 2);
      const t = (ax + sx.current - PAD_L) / from;
      setZoom(to <= fit * 1.001 ? null : to);
      maxScrollRef.current = Math.max(0, PAD_L + total * to + PAD_R - width);
      setScroll(PAD_L + t * to - ax); // the moment under the anchor stays under it
    },
    [fit, width, total, setScroll],
  );

  useEffect(() => {
    const el = areaRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (e.ctrlKey || e.metaKey) {
        // ⌘ and the wheel, or a pinch on the trackpad.
        e.preventDefault();
        zoomTo(ppsRef.current * Math.exp(-e.deltaY * 0.0075), e.clientX - el.getBoundingClientRect().left);
        return;
      }
      if (maxScrollRef.current <= 0) return;
      const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
      if (!d) return;
      e.preventDefault();
      setScroll(sx.current + d);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [zoomTo, setScroll]);

  // ── the playhead: moved on every frame, without a render ───────────
  const draftRef = useRef(draft);
  draftRef.current = draft;
  const placeNeedle = useCallback(
    (t: number) => {
      const n = needleRef.current;
      if (!n) return;
      const x = PAD_L + t * ppsRef.current - sx.current;
      n.style.transform = `translateX(${x}px)`;
      n.style.visibility = x < -1 || x > width + 1 ? "hidden" : "visible";
    },
    [width],
  );
  useEffect(() => {
    const follow = (t: number) => {
      placeNeedle(t);
      // The view turns its page to keep the playhead in sight.
      if (draftRef.current || maxScrollRef.current <= 0 || width <= 0) return;
      const x = PAD_L + t * ppsRef.current - sx.current;
      if (x > width - 24 || x < 0) {
        setScroll(PAD_L + t * ppsRef.current - (usePlayer.getState().playing ? 40 : width / 2));
        placeNeedle(t);
      }
    };
    follow(usePlayer.getState().time);
    return usePlayer.subscribe((s, was) => s.time !== was.time && follow(s.time));
  }, [placeNeedle, setScroll, width, pps]);
  useEffect(() => vp.onScroll(() => placeNeedle(usePlayer.getState().time)), [vp, placeNeedle]);

  return (
    <ViewportContext.Provider value={vp}>
      <div className="tl" data-dragging={draft?.kind} data-timeline>
        <Bar
          track={track}
          total={total}
          zoomed={zoom != null}
          pps={pps}
          fit={fit}
          onZoom={zoomTo}
          foldLabel={stage === "story" ? "Back to the board" : "Fold the timeline away"}
          onFold={() => useTimelinePrefs.setState({ [stage]: false })}
        />
        <div className="tl-body">
          <div className="tl-gutter" aria-hidden>
            <div className="tl-gutter__cell" />
            <div className="tl-gutter__cell" title="Chapters">
              <Bookmark />
            </div>
            <div className="tl-gutter__cell" title="Titles">
              <Type />
            </div>
            <div className="tl-gutter__cell" title="Shots">
              <Film />
            </div>
            <div className="tl-gutter__cell" title="The clips' own sound">
              <Mic />
            </div>
            <div className="tl-gutter__cell" title="Music">
              <Music2 />
            </div>
          </div>
          <div className="tl-area" ref={areaRef} style={{ "--tl-sx": 0 } as CSSProperties}>
            <Ruler total={totalOf(live)} />
            <ChaptersLane entries={live} />
            <TitlesLane entries={live} picked={picked?.shot.id} />
            <ShotsLane projectId={projectId} entries={entries} live={live} draft={draft} setDraft={setDraft} beats={track?.beats ?? []} current={onScreen?.shot.id} menu={stage === "story"} />
            <LiveLane projectId={projectId} entries={live} />
            <MusicLane projectId={projectId} entries={live} track={track} snap={snap} stage={stage} />
            {draft?.kind === "cut" && <CutGuide draft={draft} entries={entries} pps={pps} />}
            <div className="tl-needle" ref={needleRef} />
            <Scrollbar contentW={contentW} vp={vp} />
          </div>
        </div>
      </div>
    </ViewportContext.Provider>
  );
}

const signed = (by: number) => `${by > 0 ? "+" : "−"}${seconds(Math.abs(by))}`;

/** While a cut is dragged: a line through every lane where the cut is now, and how
 * long the shots on either side of it become. */
function CutGuide({ draft, entries, pps }: { draft: Extract<Draft, { kind: "cut" }>; entries: Entry[]; pps: number }) {
  const read = (id: string | null, side: "before" | "after") => {
    const now = id ? draft.changes[id] : undefined;
    const was = entries.find((e) => e.shot.id === id)?.shot.duration;
    if (!now || was == null) return null;
    return (
      <span className={`tl-guide__read tl-guide__read--${side} mono`}>
        {seconds(now.duration)}
        {Math.abs(now.duration - was) > 0.004 && <i> {signed(now.duration - was)}</i>}
      </span>
    );
  };
  return (
    <div className="tl-over">
      <div className="tl-guide" data-snapped={draft.snapped ?? undefined} style={{ left: PAD_L + draft.cut * pps }}>
        {draft.snapped === "beat" && <span className="tl-guide__beat">on the beat</span>}
        {read(draft.a, "before")}
        {read(draft.b, "after")}
      </div>
    </div>
  );
}

function Bar({
  track,
  total,
  zoomed,
  pps,
  fit,
  onZoom,
  foldLabel,
  onFold,
}: {
  track: { bpm: number | null; beats: number[]; beats_from: string } | null;
  total: number;
  zoomed: boolean;
  pps: number;
  fit: number;
  onZoom: (pps: number) => void;
  foldLabel: string;
  onFold: () => void;
}) {
  const snap = useTimelinePrefs((s) => s.snap);
  const trim = useTimelinePrefs((s) => s.trim);
  const beats = !!track?.beats.length;
  // The zoom slider runs from "the whole film" to the deepest zoom, evenly to the eye.
  const span = Math.log(Math.max(fit * 1.01, MAX_PPS) / fit);
  const at = within(Math.log(pps / fit) / span, 0, 1);

  return (
    <div className="tl-bar">
      <span className="tl-bar__name">Timeline</span>
      <span className="tl-bar__hint">
        Drag a shot to move it, a cut to change it. <b>Shift</b> {trim === "roll" ? "ripples" : "rolls"} once{beats ? ", " : "."}
        {beats && (
          <>
            <b>Alt</b> leaves the beat.
          </>
        )}
      </span>
      <span className="grow" />
      <span className="tl-bar__meta mono">
        {clock(total)}
        {track?.bpm ? ` · ${Math.round(track.bpm)} bpm` : ""}
      </span>
      <button
        type="button"
        className="tl-bar__toggle"
        data-on={snap && beats}
        aria-pressed={snap && beats}
        disabled={!beats}
        title={
          !beats
            ? "Once the film has music with a beat, a dragged cut can go onto the beats"
            : snap
              ? "A dragged cut goes onto a beat when it comes near one. Hold Alt to leave it where it is."
              : "Cuts go where they are let go. Press to make them go onto the beats."
        }
        onClick={() => useTimelinePrefs.setState({ snap: !snap })}
      >
        <Magnet />
        On the beat
      </button>
      <button
        type="button"
        className="tl-bar__toggle"
        data-on={trim === "ripple"}
        title={
          trim === "roll"
            ? "Roll: a dragged cut moves between its two shots, and the film keeps its length, so everything after stays with the music. Press for ripple."
            : "Ripple: a dragged cut changes the length of the shot in front of it, and everything after moves. Press for roll."
        }
        onClick={() => useTimelinePrefs.setState({ trim: trim === "roll" ? "ripple" : "roll" })}
      >
        {trim === "roll" ? <FoldHorizontal /> : <ArrowRightToLine />}
        {trim === "roll" ? "Roll" : "Ripple"}
      </button>
      <span className="tl-bar__sep" />
      <IconButton label="Zoom out" size="sm" disabled={!zoomed} onClick={() => onZoom(pps / 1.6)}>
        <ZoomOut />
      </IconButton>
      <input
        className="tl-bar__zoom"
        type="range"
        min={0}
        max={1000}
        value={Math.round(at * 1000)}
        aria-label="Zoom"
        style={{ "--fill": `${at * 100}%` } as CSSProperties}
        onChange={(e) => onZoom(fit * Math.exp((Number(e.target.value) / 1000) * span))}
      />
      <IconButton label="Zoom in" size="sm" disabled={pps >= MAX_PPS - 0.5} onClick={() => onZoom(pps * 1.6)}>
        <ZoomIn />
      </IconButton>
      <IconButton label="The whole film" size="sm" active={!zoomed} onClick={() => onZoom(0)}>
        <Maximize />
      </IconButton>
      <span className="tl-bar__sep" />
      <IconButton label={foldLabel} size="sm" onClick={onFold}>
        <ChevronDown />
      </IconButton>
    </div>
  );
}

/** A thin bar to scroll sideways with, there when the film is wider than the view. */
function Scrollbar({ contentW, vp }: { contentW: number; vp: Viewport }) {
  const thumb = useRef<HTMLDivElement>(null);
  const shown = contentW > vp.width + 1;
  const size = Math.max(24, (vp.width / contentW) * vp.width);
  useEffect(() => {
    const place = () => {
      if (!thumb.current || !vp.width) return;
      thumb.current.style.transform = `translateX(${(vp.sx() / Math.max(1, contentW - vp.width)) * (vp.width - size)}px)`;
    };
    place();
    return vp.onScroll(place);
  }, [vp, contentW, size, shown]);
  if (!shown) return null;
  return (
    <div className="tl-scrollbar">
      <div
        className="tl-scrollbar__thumb"
        ref={thumb}
        style={{ width: size }}
        onPointerDown={(e) => {
          e.preventDefault();
          e.stopPropagation();
          const el = e.currentTarget;
          el.setPointerCapture(e.pointerId);
          const x0 = e.clientX;
          const s0 = vp.sx();
          const ratio = (contentW - vp.width) / Math.max(1, vp.width - size);
          const move = (ev: PointerEvent) => vp.setScroll(s0 + (ev.clientX - x0) * ratio);
          const up = () => {
            el.removeEventListener("pointermove", move);
            el.removeEventListener("pointerup", up);
            el.removeEventListener("pointercancel", up);
          };
          el.addEventListener("pointermove", move);
          el.addEventListener("pointerup", up);
          el.addEventListener("pointercancel", up);
        }}
      />
    </div>
  );
}
