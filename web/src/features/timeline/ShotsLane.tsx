import clsx from "clsx";
import { type Dispatch, type DragEvent, type PointerEvent as ReactPointerEvent, type SetStateAction, useEffect, useRef, useState } from "react";
import { mediaUrl } from "@/api/client";
import type { OpArgs } from "@/api/types";
import { seconds } from "@/lib/format";
import { useProject } from "@/state/project";
import { usePlayer } from "../story/clock";
import { addToFilm, endDrag, useBoard } from "../story/drag";
import type { Entry } from "../story/timeline";
import { type Draft, holdOf, nearest, opens, PAD_L, ripple, roll, sameOrder, SNAP_PX, withDraft } from "./geometry";
import { useTimelinePrefs } from "./prefs";
import { useViewport } from "./viewport";

interface Props {
  projectId: string;
  /** The film as it is. */
  entries: Entry[];
  /** The film as it would be if the drag in progress ended now: what is drawn. */
  live: Entry[];
  draft: Draft | null;
  setDraft: Dispatch<SetStateAction<Draft | null>>;
  /** When each beat of the film's music falls. */
  beats: number[];
  /** The shot on screen. */
  current: string | undefined;
  /** Whether a right-click opens the shot's menu (the Story stage has one). */
  menu: boolean;
}

/**
 * Everything that takes time in the film, end to end: photos, clips and title
 * cards. Press a shot to put it on screen, drag it to move it, drag a cut to
 * change it. A cut rolls (its two shots trade length and the film keeps its own)
 * or ripples (the shot in front of it changes length, everything after moves), as
 * the timeline's bar says; Shift gives the other for one drag. Near a beat of the
 * music the cut goes onto it; Alt lets it go anywhere.
 */
export function ShotsLane({ projectId, entries, live, draft, setDraft, beats, current, menu }: Props) {
  const vp = useViewport();
  const op = useProject((s) => s.op);
  const snap = useTimelinePrefs((s) => s.snap);
  const trim = useTimelinePrefs((s) => s.trim);
  const cancelRef = useRef<(() => void) | null>(null);
  /** A library item held over the lane: the shot it would go in front of (null: the end). */
  const [landing, setLanding] = useState<{ before: string | null } | null>(null);

  useEffect(() => {
    if (!draft) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && cancelRef.current?.();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [draft]);

  const down = (e: ReactPointerEvent<HTMLDivElement>, id: string) => {
    const story = useProject.getState().view?.film.story;
    const timed = entries.filter((x) => !x.over);
    const at = timed.findIndex((x) => x.shot.id === id);
    if (e.button !== 0 || at < 0 || !story) return;
    e.preventDefault();
    e.stopPropagation();
    const el = e.currentTarget;
    el.setPointerCapture(e.pointerId);
    const x0 = e.clientX;
    const pressed = timed[at];
    // A cut belongs to the shot in front of it: a shot's left edge is the right edge of the one before.
    const handle = (e.target as HTMLElement).closest(".tl-shot__handle");
    const a = handle ? (handle.classList.contains("tl-shot__handle--left") ? timed[at - 1] : pressed) : null;
    const b = a ? (timed[timed.indexOf(a) + 1] ?? null) : null;
    const others = timed.filter((x) => x !== pressed);
    const grab = vp.timeAt(x0) - pressed.t0;
    let moving = false;
    let now: Draft | null = null;
    let cancelled = false;

    const update = (ev: PointerEvent) => {
      if (a) {
        const raw = a.t1 + (ev.clientX - x0) / vp.pps;
        let to = raw;
        let onto: "beat" | "head" | null = null;
        if (!ev.altKey) {
          const near = SNAP_PX / vp.pps;
          const beat = snap ? nearest(beats, raw) : null;
          const head = usePlayer.getState().time;
          if (beat != null && Math.abs(beat - raw) <= near) [to, onto] = [beat, "beat"];
          else if (head > 0 && Math.abs(head - raw) <= near) [to, onto] = [head, "head"];
        }
        // The last cut ends the film: there is nothing after it to trade with.
        const rolls = !!b && (trim === "roll") !== ev.shiftKey;
        const changes: Record<string, { start?: number; duration: number }> = {};
        if (rolls && b) {
          const r = roll(holdOf(a), holdOf(b), a.t0, to);
          changes[a.shot.id] = { duration: r.a };
          changes[b.shot.id] = r.b;
        } else {
          changes[a.shot.id] = { duration: ripple(holdOf(a), a.t0, to) };
        }
        const cut = a.t0 + changes[a.shot.id].duration;
        now = { kind: "cut", a: a.shot.id, b: rolls && b ? b.shot.id : null, changes, cut, snapped: Math.abs(cut - to) < 0.006 ? onto : null };
        setDraft(now);
        return;
      }
      if (!moving && Math.abs(ev.clientX - x0) > 4) moving = true;
      if (!moving) return;
      // It goes where its middle falls among the others.
      const left = vp.timeAt(ev.clientX) - grab;
      const middle = left + (pressed.t1 - pressed.t0) / 2;
      let before: Entry | null = null;
      let t = 0;
      for (const o of others) {
        if (middle < t + (o.t1 - o.t0) / 2) {
          before = o;
          break;
        }
        t += o.t1 - o.t0;
      }
      now = { kind: "move", id: pressed.shot.id, before: before ? opens(entries, before) : null, at: left };
      setDraft(now);
    };
    if (a) {
      now = { kind: "cut", a: a.shot.id, b: null, changes: {}, cut: a.t1, snapped: null };
      setDraft(now);
    }

    const finish = async () => {
      el.removeEventListener("pointermove", update);
      el.removeEventListener("pointerup", up);
      el.removeEventListener("pointercancel", cancel);
      cancelRef.current = null;
      const d = now;
      if (cancelled || !d) {
        setDraft(null);
        if (!cancelled && !a) usePlayer.getState().seekShot(pressed.index); // a press without a drag: this shot on screen
        return;
      }
      if (d.kind === "cut") {
        const shots: OpArgs["update_shots"]["shots"] = [];
        for (const x of timed) {
          const c = d.changes[x.shot.id];
          if (c && (c.duration !== x.shot.duration || (c.start != null && c.start !== x.shot.start))) shots.push({ id: x.shot.id, ...c });
        }
        if (shots.length) await op("update_shots", { shots, why: d.b ? "A cut moved" : "A shot's length changed" });
      } else if (!sameOrder(story, withDraft(story, d))) {
        // The shot that is moved is the one on screen, before and after.
        usePlayer.getState().seekShot(pressed.index);
        await op("move_shot", d.before ? { id: d.id, before: d.before } : { id: d.id, section: story.sections[story.sections.length - 1].id });
        const after = useProject.getState().view?.film.story?.sections.flatMap((sec) => sec.shots).findIndex((x) => x.id === d.id) ?? -1;
        if (after >= 0) usePlayer.getState().seekShot(after);
      }
      setDraft(null);
    };
    const up = () => void finish();
    const cancel = () => {
      cancelled = true;
      void finish();
    };
    cancelRef.current = cancel;
    el.addEventListener("pointermove", update);
    el.addEventListener("pointerup", up);
    el.addEventListener("pointercancel", cancel);
  };

  // A library item dragged in from the panel beside the board goes in where it is let go.
  const beforeAt = (clientX: number): string | null => {
    const t = vp.timeAt(clientX);
    const next = entries.find((x) => !x.over && t < (x.t0 + x.t1) / 2);
    return next ? opens(entries, next) : null;
  };
  const over = (e: DragEvent<HTMLDivElement>) => {
    if (useBoard.getState().dragging?.kind !== "asset") return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
    const before = beforeAt(e.clientX);
    if (!landing || landing.before !== before) setLanding({ before });
    if (useBoard.getState().overBin) useBoard.setState({ overBin: false });
  };
  const land = (e: DragEvent<HTMLDivElement>) => {
    const { dragging } = useBoard.getState();
    setLanding(null);
    if (dragging?.kind !== "asset") return;
    e.preventDefault();
    const before = beforeAt(e.clientX);
    const last = entries[entries.length - 1];
    endDrag();
    void addToFilm(before ? { asset: dragging.id, before } : { asset: dragging.id, section: last?.section.id });
  };

  const moving = draft?.kind === "move" ? draft : null;
  const cutting = draft?.kind === "cut" ? draft : null;
  const was = new Map(entries.map((x) => [x.shot.id, x]));
  const timed = live.filter((x) => !x.over);
  const landingAt = landing ? (landing.before ? (entries.find((x) => x.shot.id === landing.before)?.t0 ?? 0) : (entries[entries.length - 1]?.t1 ?? 0)) : null;

  return (
    <div
      className="tl-track tl-track--shots"
      data-moving={!!moving}
      onDragOver={over}
      onDrop={land}
      onDragLeave={(e) => !e.currentTarget.contains(e.relatedTarget as Node | null) && setLanding(null)}
    >
      <div className="tl-lane">
        {timed.map((e, i) => {
          const { shot, asset } = e;
          const width = (e.t1 - e.t0) * vp.pps;
          const lifted = moving?.id === shot.id;
          const words = shot.title;
          const edge = Math.max(2, Math.min(8, width / 3));
          return (
            <div
              key={shot.id}
              className={clsx(
                "tl-shot",
                words != null && "tl-shot--title",
                words == null && !asset?.media && "tl-shot--gone",
                asset?.kind === "video" && "tl-shot--clip",
                shot.id === current && "tl-shot--on",
                lifted && "tl-shot--lifted",
                cutting?.a === shot.id && "tl-shot--cut",
                cutting?.b === shot.id && "tl-shot--rolled",
              )}
              data-tl-shot={shot.id}
              style={{
                left: PAD_L + (lifted ? moving.at : e.t0) * vp.pps,
                width: Math.max(2, width),
                backgroundImage: words == null && asset?.media ? `url("${mediaUrl(projectId, asset, "thumb.jpg")}")` : undefined,
              }}
              title={`${words != null ? words.split("\n")[0] || "Title" : (asset?.describe?.caption ?? asset?.label ?? "No longer in the library")} · ${seconds(shot.duration)}`}
              onPointerDown={(ev) => down(ev, shot.id)}
              onContextMenu={(ev) => {
                if (!menu) return;
                ev.preventDefault();
                usePlayer.getState().seekShot(was.get(shot.id)?.index ?? e.index);
                useBoard.setState({ menu: { shot: shot.id, x: ev.clientX, y: ev.clientY, mode: "menu" } });
              }}
            >
              <div className="tl-shot__shade" />
              {words != null && width >= 30 && <span className="tl-shot__words truncate">{words.split("\n")[0] || "Title"}</span>}
              {words == null && width >= 30 && <span className="tl-shot__label mono">{asset?.label ?? "gone"}</span>}
              {width >= 58 && <span className="tl-shot__len mono">{seconds(shot.duration)}</span>}
              {i > 0 && <div className="tl-shot__handle tl-shot__handle--left" style={{ width: edge }} />}
              <div className="tl-shot__handle" style={{ width: edge }} />
            </div>
          );
        })}
        {moving && <div className="tl-insert" style={{ left: PAD_L + (timed.find((x) => x.shot.id === moving.id)?.t0 ?? 0) * vp.pps - 1 }} />}
        {landingAt != null && <div className="tl-insert" style={{ left: PAD_L + landingAt * vp.pps - 1 }} />}
      </div>
    </div>
  );
}
