import type { Asset } from "@/api/types";

/** A library item put forward for a shot, with the reason in a few words. */
export interface Suggestion {
  asset: Asset;
  why: string;
}

const usable = (a: Asset) => !!a.media && (a.kind === "photo" || a.kind === "video") && a.pick !== "drop";
const when = (a: Asset) => (a.taken_at ? Date.parse(a.taken_at) / 1000 : null);
const words = (a: Asset) => new Set([...(a.describe?.tags ?? []), ...(a.describe?.setting ? [a.describe.setting] : [])]);

function gapText(seconds: number): string {
  const s = Math.abs(seconds);
  if (s < 45) return "the same moment";
  const text = s < 3600 ? `${Math.round(s / 60)} min` : `${Math.round(s / 360) / 10} h`;
  return `${text} ${seconds < 0 ? "before" : "after"}`;
}

/** What else was shot around the moment of `of` and is not in the film, in the
 * order it happened. The circle widens (3, 10, 30 minutes) until there is a choice. */
export function sameMoment(of: Asset, all: Asset[], used: Set<string>, limit = 18): Suggestion[] {
  const t = when(of);
  if (t === null) return [];
  const near = all
    .filter((a) => a.id !== of.id && usable(a) && !used.has(a.id) && a.day === of.day)
    // another take of the very same picture adds nothing; of other pictures, only the best take
    .filter((a) => (!of.group || a.group !== of.group) && (a.group_best || a.pick === "keep"))
    .map((a) => ({ asset: a, gap: (when(a) ?? Infinity) - t }))
    .filter((x) => Number.isFinite(x.gap));
  for (const span of [180, 600, 1800]) {
    const got = near.filter((x) => Math.abs(x.gap) <= span);
    if (got.length >= 6 || span === 1800) {
      return got
        .sort((a, b) => Math.abs(a.gap) - Math.abs(b.gap))
        .slice(0, limit)
        .sort((a, b) => a.gap - b.gap)
        .map((x) => ({ asset: x.asset, why: gapText(x.gap) }));
    }
  }
  return [];
}

/** What could take the place of `of`: other takes of the same picture, then what was
 * shot at the same moment, then what shows the same kind of thing. Best match first. */
export function similarTo(of: Asset, all: Asset[], used: Set<string>, limit = 18): Suggestion[] {
  const t = when(of);
  const mine = words(of);
  const scored: { asset: Asset; match: number; why: string }[] = [];
  for (const a of all) {
    if (a.id === of.id || !usable(a) || used.has(a.id)) continue;
    const take = !!of.group && a.group === of.group;
    if (!take && !a.group_best && a.pick !== "keep") continue;
    let match = 0;
    let why = "";
    if (take) {
      match += 4;
      why = "another take";
    }
    const gap = t !== null && a.day === of.day ? Math.abs((when(a) ?? Infinity) - t) : Infinity;
    if (gap <= 120) {
      match += 2.5;
      why ||= "the same moment";
    } else if (gap <= 900) match += 1.2;
    else if (gap <= 3600) match += 0.5;
    const theirs = words(a);
    const shared = [...mine].filter((w) => theirs.has(w));
    if (mine.size && theirs.size) match += (3 * shared.length) / (mine.size + theirs.size - shared.length);
    if (a.describe?.setting && a.describe.setting === of.describe?.setting) match += 1;
    if (match < 0.9) continue; // nothing in common but its shape
    why ||= shared.length ? shared.slice(0, 2).join(", ") : gapText(gap === Infinity ? 0 : gap);
    match += (a.kind === of.kind ? 0.8 : 0) + (a.orientation === of.orientation ? 0.4 : 0);
    scored.push({ asset: a, match, why });
  }
  return scored
    .sort((a, b) => b.match - a.match || b.asset.score - a.asset.score)
    .slice(0, limit)
    .map(({ asset, why }) => ({ asset, why }));
}
