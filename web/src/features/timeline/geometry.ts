import type { Story } from "@/api/types";
import type { Entry } from "../story/timeline";

export const PAD_L = 12; // px before the film starts
export const PAD_R = 40; // px after it ends
export const MAX_PPS = 240; // the deepest zoom, px a second
export const SNAP_PX = 9; // how near a beat a dragged cut has to come to go onto it
export const MIN_SHOT = 0.5; // the shortest and longest a shot may be (models.Shot)
export const MAX_SHOT = 120;
export const ON_BEAT_S = 0.06; // a cut this near a beat is on it (sound.cuts_on_beat)

export const r2 = (v: number) => Math.round(v * 100) / 100;
export const within = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(v, hi));

/** Ruler ticks: a major step that leaves room for a label, and how many parts it has. */
const STEPS: [number, number][] = [
  [0.25, 5],
  [0.5, 5],
  [1, 4],
  [2, 4],
  [5, 5],
  [10, 5],
  [15, 3],
  [30, 6],
  [60, 4],
  [120, 4],
  [300, 5],
  [600, 5],
];

export function rulerSteps(pps: number, minLabelPx = 58): { major: number; minor: number } {
  const [major, parts] = STEPS.find(([step]) => step * pps >= minLabelPx) ?? STEPS[STEPS.length - 1];
  return { major, minor: major / parts };
}

export function rulerLabel(t: number, major: number): string {
  const m = Math.floor(t / 60 + 1e-9);
  const s = t - m * 60;
  if (major < 1) return `${m}:${s.toFixed(2).padStart(5, "0")}`;
  return `${m}:${String(Math.round(s)).padStart(2, "0")}`;
}

/** The value nearest to `t` in a list in rising order (the beats of the music). */
export function nearest(sorted: number[], t: number): number | null {
  if (!sorted.length) return null;
  let lo = 0;
  let hi = sorted.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (sorted[mid] <= t) lo = mid;
    else hi = mid;
  }
  return Math.abs(sorted[lo] - t) <= Math.abs(sorted[hi] - t) ? sorted[lo] : sorted[hi];
}

/** What holds a shot's length: for a clip, the clip itself. */
export interface Hold {
  start: number;
  duration: number;
  /** A clip's whole length; null for a photo or a title, which last as long as wanted. */
  length: number | null;
}

export const holdOf = (e: Entry): Hold => ({
  start: e.shot.start,
  duration: e.shot.duration,
  length: e.shot.title == null && e.asset?.kind === "video" && e.asset.duration_s ? e.asset.duration_s : null,
});

const longest = (h: Hold) => (h.length != null ? Math.max(MIN_SHOT, Math.min(MAX_SHOT, h.length - h.start)) : MAX_SHOT);

/** Ripple: the shot that starts at `t0` ends at `cut`, and everything after it moves.
 * Its new length, held between the shortest shot and the end of its clip. */
export function ripple(a: Hold, t0: number, cut: number): number {
  return r2(within(cut - t0, MIN_SHOT, longest(a)));
}

/** Roll: the cut between two shots moves to `cut`, and nothing else does. The first
 * ends there; the second starts there, with what it showed after the cut unchanged
 * (a clip's in mark moves with the cut). The film keeps its length. */
export function roll(a: Hold, b: Hold, t0: number, cut: number): { a: number; b: { start: number; duration: number } } {
  const lo = Math.max(MIN_SHOT - a.duration, b.duration - MAX_SHOT, b.length != null ? -b.start : -Infinity);
  const hi = Math.min(longest(a) - a.duration, b.duration - MIN_SHOT);
  const by = hi < lo ? 0 : within(cut - (t0 + a.duration), lo, hi);
  const first = r2(a.duration + by);
  const moved = first - a.duration;
  return {
    a: first,
    b: { start: b.length != null ? r2(Math.max(0, b.start + moved)) : b.start, duration: r2(b.duration - moved) },
  };
}

/** A drag in progress: the film as it would be if the pointer let go now. */
export type Draft =
  | {
      kind: "cut";
      /** The shot in front of the cut, and the one after it when the cut rolls. */
      a: string;
      b: string | null;
      changes: Record<string, { start?: number; duration: number }>;
      /** Where the cut is now, in the film's time. */
      cut: number;
      /** What the cut went onto: a beat of the music, or the playhead. */
      snapped: "beat" | "head" | null;
    }
  | {
      kind: "move";
      id: string;
      /** The shot it would go in front of; null: the end of the film. */
      before: string | null;
      /** Where the dragged shot is drawn, in the film's time. */
      at: number;
    };

/** The story with a drag applied, by the same rules as the ops that will be sent. */
export function withDraft(story: Story, draft: Draft | null): Story {
  if (!draft) return story;
  if (draft.kind === "cut") {
    return {
      ...story,
      sections: story.sections.map((sec) => ({
        ...sec,
        shots: sec.shots.map((shot) => (draft.changes[shot.id] ? { ...shot, ...draft.changes[shot.id] } : shot)),
      })),
    };
  }
  const moved = story.sections.flatMap((sec) => sec.shots).find((shot) => shot.id === draft.id);
  if (!moved) return story;
  const sections = story.sections.map((sec) => ({ ...sec, shots: sec.shots.filter((shot) => shot.id !== draft.id) }));
  const target = draft.before ? sections.find((sec) => sec.shots.some((shot) => shot.id === draft.before)) : sections[sections.length - 1];
  if (!target) return story;
  const i = draft.before ? target.shots.findIndex((shot) => shot.id === draft.before) : target.shots.length;
  target.shots.splice(i, 0, moved);
  return { ...story, sections: sections.filter((sec) => sec.shots.length) };
}

/** Whether two stories have the same shots in the same chapters, in the same order. */
export function sameOrder(a: Story, b: Story): boolean {
  const key = (s: Story) => s.sections.map((sec) => `${sec.id}:${sec.shots.map((shot) => shot.id).join(",")}`).join("|");
  return key(a) === key(b);
}

/** To put something in front of a shot is to put it in front of the titles that lie
 * over that shot: they open it, and stay with it. */
export function opens(entries: Entry[], target: Entry): string {
  let k = target.index;
  while (k > 0 && entries[k - 1].over) k--;
  return entries[k].shot.id;
}

/** Each chapter's place in the film's time. */
export function chapters(entries: Entry[]): { id: string; title: string; t0: number; t1: number }[] {
  const out: { id: string; title: string; t0: number; t1: number }[] = [];
  for (const e of entries) {
    const last = out[out.length - 1];
    if (last && last.id === e.section.id) last.t1 = e.t1;
    else out.push({ id: e.section.id, title: e.section.title, t0: e.t0, t1: e.t1 });
  }
  return out;
}

/** How much of the music is left at each moment of the film: down under a clip
 * whose own sound is heard (as far as it is in front), and out over the last two
 * seconds. The same numbers as the player's and the export's. */
export function musicGain(entries: Entry[], duck: number, fadeS = 2): (t: number) => number {
  const timed = entries.filter((e) => !e.over);
  const total = timed.length ? timed[timed.length - 1].t1 : 0;
  const under = timed.map((e) => {
    const live = e.shot.title == null && e.asset?.kind === "video" && e.asset.has_audio && e.shot.sound;
    return 1 - (1 - duck) * (live ? (e.shot.level ?? 1) : 0);
  });
  let i = 0;
  return (t) => {
    if (t >= total) return 0;
    if (i >= timed.length || t < timed[i].t0) i = 0; // asked out of order: from the top
    while (i < timed.length - 1 && t >= timed[i].t1) i++;
    return (under[i] ?? 1) * within((total - t) / fadeS, 0, 1);
  };
}
