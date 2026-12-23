import type { KeyboardEvent as ReactKeyboardEvent, PointerEvent as ReactPointerEvent } from "react";
import { useEffect, useRef, useState } from "react";
import { useProject } from "@/state/project";
import { usePlayer } from "./clock";
import { useBoard } from "./drag";
import type { Entry } from "./timeline";

type Mode = "in" | "out" | "slide";
interface Cut {
  start: number;
  duration: number;
}

const MIN = 0.5; // the shortest and longest a shot may be (models.Shot)
const MAX = 120;
const r2 = (v: number) => Math.round(v * 100) / 100;
const within = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(v, hi));
/** 0:07.2 */
const at = (t: number) => `${Math.floor(t / 60)}:${(t % 60).toFixed(1).padStart(4, "0")}`;

/** The cut after a mark (or the whole piece) is moved by `by` seconds along the clip. */
function shape(mode: Mode, by: number, from: Cut, length: number): Cut {
  const end = from.start + from.duration;
  if (mode === "in") {
    const start = r2(within(from.start + by, Math.max(0, end - MAX), end - MIN));
    return { start, duration: r2(end - start) };
  }
  if (mode === "out") {
    const out = within(end + by, from.start + MIN, Math.min(length, from.start + MAX));
    return { start: from.start, duration: r2(out - from.start) };
  }
  return { start: r2(within(from.start + by, 0, length - from.duration)), duration: from.duration };
}

/** A clip from end to end, with the piece the film uses: an in mark and an out mark.
 * Drag a mark to move it (the screen shows the frame under it), drag the piece to
 * slide it along the clip. Letting go is one change, one step to undo. */
export function Trim({ entry }: { entry: Entry }) {
  const op = useProject((s) => s.op);
  const { shot, asset } = entry;
  const length = asset?.duration_s ?? 0;
  const lane = useRef<HTMLDivElement>(null);
  const drag = useRef<{ mode: Mode; grab: number; from: Cut } | null>(null);
  const [draft, setDraft] = useState<Cut | null>(null);
  const tenths = usePlayer((s) => Math.floor(s.time * 10));
  useEffect(() => () => useBoard.setState({ scrub: null }), []);

  const cut = draft ?? { start: shot.start, duration: shot.duration };
  const out = cut.start + cut.duration;
  const pct = (t: number) => `${(within(t / length, 0, 1) * 100).toFixed(3)}%`;
  const timeAt = (x: number) => {
    const box = lane.current!.getBoundingClientRect();
    return within((x - box.left) / box.width, 0, 1) * length;
  };
  /** The frame to look at while a mark moves: the one under it. */
  const frame = (mode: Mode, c: Cut) => (mode === "out" ? Math.min(c.start + c.duration, length - 0.05) : c.start);

  const commit = async (mode: Mode, next: Cut) => {
    if (next.start !== shot.start || next.duration !== shot.duration) {
      await op("update_shot", { id: shot.id, start: next.start, duration: next.duration });
    }
    // Once the film has the new cut: stand on the mark that moved.
    requestAnimationFrame(() => {
      const { bounds, seek, seekShot } = usePlayer.getState();
      if (mode === "out") seek((bounds[entry.index] ?? 0) - 0.1);
      else seekShot(entry.index);
      useBoard.setState({ scrub: null });
      setDraft(null);
    });
  };

  const down = (mode: Mode) => (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    e.currentTarget.setPointerCapture(e.pointerId);
    usePlayer.getState().pause();
    const from = { start: shot.start, duration: shot.duration };
    drag.current = { mode, grab: timeAt(e.clientX), from };
    setDraft(from);
    useBoard.setState({ scrub: frame(mode, from) });
  };
  const move = (e: ReactPointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d) return;
    const next = shape(d.mode, timeAt(e.clientX) - d.grab, d.from, length);
    setDraft(next);
    useBoard.setState({ scrub: frame(d.mode, next) });
  };
  const up = (e: ReactPointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d) return;
    drag.current = null;
    void commit(d.mode, shape(d.mode, timeAt(e.clientX) - d.grab, d.from, length));
  };
  const cancel = () => {
    drag.current = null;
    setDraft(null);
    useBoard.setState({ scrub: null });
  };
  const key = (mode: "in" | "out") => (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    e.stopPropagation(); // the arrows move the mark here, not the film to another shot
    const by = (e.key === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 1 : 0.1);
    const from = { start: shot.start, duration: shot.duration };
    void commit(mode, shape(mode, by, from, length));
  };
  const handlers = (mode: Mode) => ({ onPointerDown: down(mode), onPointerMove: move, onPointerUp: up, onPointerCancel: cancel });

  if (!asset || length < 2 * MIN) return null;
  const playing = tenths / 10 - entry.t0;
  const head = !draft && playing >= 0 && playing <= shot.duration ? shot.start + playing : null;
  const said = asset.speaks ? (asset.speech?.segments ?? []) : [];

  return (
    <div className="trim" data-trim={shot.id}>
      <div className="trim__marks">
        <span>
          In <b className="mono">{at(cut.start)}</b>
        </span>
        <span className="mono trim__len">{cut.duration.toFixed(1)}s</span>
        <span>
          Out <b className="mono">{at(out)}</b>
        </span>
      </div>
      <div className="trim__track">
        <div className="trim__lane" ref={lane}>
          {said.map((s, i) => (
            <span key={i} className="trim__said" title={s.text} style={{ left: pct(s.start), width: pct(s.end - s.start) }} />
          ))}
          <div
            className="trim__range"
            title="Drag to slide the piece along the clip"
            style={{ left: pct(cut.start), width: pct(cut.duration) }}
            {...handlers("slide")}
          />
          <div
            className="trim__mark trim__mark--in"
            role="slider"
            tabIndex={0}
            aria-label="In: where the shot starts in the clip"
            aria-valuemin={0}
            aria-valuemax={r2(out - MIN)}
            aria-valuenow={cut.start}
            aria-valuetext={at(cut.start)}
            title="In mark: drag, or ← → (Shift for a second)"
            style={{ left: pct(cut.start) }}
            onKeyDown={key("in")}
            {...handlers("in")}
          />
          <div
            className="trim__mark trim__mark--out"
            role="slider"
            tabIndex={0}
            aria-label="Out: where the shot ends in the clip"
            aria-valuemin={r2(cut.start + MIN)}
            aria-valuemax={r2(length)}
            aria-valuenow={r2(out)}
            aria-valuetext={at(out)}
            title="Out mark: drag, or ← → (Shift for a second)"
            style={{ left: pct(out) }}
            onKeyDown={key("out")}
            {...handlers("out")}
          />
          {head !== null && <span className="trim__head" style={{ left: pct(head) }} />}
        </div>
      </div>
      <div className="trim__ends mono">
        <span>0:00</span>
        <span>the whole clip, {at(length)}</span>
      </div>
    </div>
  );
}
