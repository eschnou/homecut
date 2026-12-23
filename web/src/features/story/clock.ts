import { create } from "zustand";

/** The film's clock. Time runs on the wall clock while playing; pictures and clips
 * follow it (a clip that drifts is put back), so a slow video never stalls the film. */
interface PlayerState {
  time: number;
  playing: boolean;
  muted: boolean;
  /** End time of each shot, in order. */
  bounds: number[];
  /** Which shot the time falls in. Or, while stopped, a title that was picked and
   * lies over a shot: it has no time of its own, so no time falls in it. */
  index: number;
  /** Goes up on every jump, so clips know to seek rather than drift-correct. */
  jumps: number;
  setBounds: (bounds: number[]) => void;
  seek: (time: number) => void;
  seekShot: (index: number) => void;
  play: () => void;
  pause: () => void;
  toggle: () => void;
  setMuted: (muted: boolean) => void;
}

const indexAt = (bounds: number[], time: number) => {
  const i = bounds.findIndex((end) => time < end);
  return i < 0 ? Math.max(0, bounds.length - 1) : i;
};

/** Whether shot i is still the one for this time. A shot with no time of its own
 * holds only the instant it sits at. */
const holds = (bounds: number[], i: number, time: number) => {
  const lo = i > 0 ? bounds[i - 1] : 0;
  const hi = bounds[i];
  if (hi === undefined) return false;
  return hi - lo < 1e-6 ? Math.abs(time - lo) < 0.005 : time >= lo && time < hi;
};

let frame = 0;
let last = 0;

export const usePlayer = create<PlayerState>((set, get) => {
  const tick = (now: number) => {
    const s = get();
    if (!s.playing) return;
    const total = s.bounds[s.bounds.length - 1] ?? 0;
    const time = s.time + Math.min(0.1, (now - last) / 1000); // a tab left in the background does not leap ahead
    last = now;
    if (time >= total) {
      set({ time: total, playing: false, index: indexAt(s.bounds, total) });
      return;
    }
    const index = time < (s.bounds[s.index] ?? 0) && time >= (s.bounds[s.index - 1] ?? 0) ? s.index : indexAt(s.bounds, time);
    set(index === s.index ? { time } : { time, index });
    frame = requestAnimationFrame(tick);
  };
  return {
    time: 0,
    playing: false,
    muted: false,
    bounds: [],
    index: 0,
    jumps: 0,
    setBounds: (bounds) => {
      const total = bounds[bounds.length - 1] ?? 0;
      const time = Math.min(get().time, total);
      // A picked title stays picked while it is worked on, even though no time falls in it.
      const index = holds(bounds, get().index, time) ? get().index : indexAt(bounds, time);
      set({ bounds, time, index, jumps: get().jumps + 1 });
    },
    seek: (time) => {
      const { bounds, jumps } = get();
      const t = Math.max(0, Math.min(time, bounds[bounds.length - 1] ?? 0));
      set({ time: t, index: indexAt(bounds, t), jumps: jumps + 1 });
    },
    seekShot: (index) => {
      const { bounds, jumps } = get();
      if (!bounds.length) return;
      const i = Math.max(0, Math.min(index, bounds.length - 1));
      const lo = i === 0 ? 0 : bounds[i - 1];
      // The shot itself, not the one the time would give: a title over a shot can be picked this way.
      const time = i === 0 || bounds[i] - lo < 1e-6 ? lo : lo + 0.001;
      set({ time, index: i, jumps: jumps + 1 });
    },
    play: () => {
      const s = get();
      if (s.playing || !s.bounds.length) return;
      const total = s.bounds[s.bounds.length - 1];
      if (s.time >= total - 0.05) get().seek(0); // at the end: from the top
      last = performance.now();
      set({ playing: true });
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(tick);
    },
    pause: () => {
      cancelAnimationFrame(frame);
      set({ playing: false, jumps: get().jumps + 1 });
    },
    toggle: () => (get().playing ? get().pause() : get().play()),
    setMuted: (muted) => set({ muted }),
  };
});
