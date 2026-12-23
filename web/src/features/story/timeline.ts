import type { Asset, Section, Shot, Story, TitleOn } from "@/api/types";

/** A shot with its place in the film's time. */
export interface Entry {
  shot: Shot;
  section: Section;
  asset: Asset | undefined;
  index: number;
  t0: number;
  t1: number;
  /** The first shot of its chapter. */
  first: boolean;
  /** A title that lies over the shot that follows while it plays. It takes no time of
   * its own (t0 = t1): the film goes straight to the shot, with the words on it. */
  over: boolean;
  /** For a title: when its words go. */
  until: number;
}

/** The film in time. `on` is the film's `titles.on`: over the picture, a title takes
 * no time (the same rule as `Story.run` on the other side); with no shot after it,
 * or on black, it is a card of its own. */
export function buildTimeline(story: Story | null, assets: Record<string, Asset>, on: TitleOn): Entry[] {
  const entries: Entry[] = [];
  for (const section of story?.sections ?? []) {
    section.shots.forEach((shot, i) => {
      entries.push({ shot, section, asset: assets[shot.asset], index: entries.length, t0: 0, t1: 0, first: i === 0, over: false, until: 0 });
    });
  }
  let t = 0;
  for (const e of entries) {
    const next = entries[e.index + 1];
    e.over = e.shot.title != null && on === "picture" && !!next && next.shot.title == null;
    e.t0 = t;
    t += e.over ? 0 : e.shot.duration;
    e.t1 = t;
  }
  // Words over a shot stay for their length, but make way for the next title and stop with the film.
  let stop = t;
  for (let i = entries.length - 1; i >= 0; i--) {
    const e = entries[i];
    if (e.shot.title == null) continue;
    e.until = e.over ? Math.min(e.t0 + e.shot.duration, stop) : e.t1;
    stop = e.t0;
  }
  return entries;
}

/** How long the film is, titles over a shot not counted. */
export const filmLength = (story: Story | null, on: TitleOn) => totalOf(buildTimeline(story, {}, on));

export const totalOf = (entries: Entry[]) => (entries.length ? entries[entries.length - 1].t1 : 0);

/** "3 minutes", "90 seconds": a length as people say it. */
export function spoken(seconds: number): string {
  if (seconds < 120 && seconds % 60 !== 0) return `${seconds} seconds`;
  const m = seconds / 60;
  return m === 1 ? "1 minute" : `${Number.isInteger(m) ? m : m.toFixed(1)} minutes`;
}
