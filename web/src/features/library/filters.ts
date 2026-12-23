import { create } from "zustand";
import type { Asset } from "@/api/types";

export type KindFilter = "all" | "photo" | "video";
export type Sort = "time" | "score";
export type Flag = "speech" | "music" | "fixed" | "people" | "kept" | "undecided";

interface LibraryUi {
  kind: KindFilter;
  day: string | null;
  flags: Flag[];
  /** Show only the best take of a picture taken several times. */
  bestTakes: boolean;
  hideDropped: boolean;
  sort: Sort;
  query: string;
  selected: string | null;
  set: (patch: Partial<Omit<LibraryUi, "set" | "toggleFlag">>) => void;
  toggleFlag: (flag: Flag) => void;
}

export const useLibraryUi = create<LibraryUi>((set, get) => ({
  kind: "all",
  day: null,
  flags: [],
  bestTakes: true,
  hideDropped: false,
  sort: "time",
  query: "",
  selected: null,
  set: (patch) => set(patch),
  toggleFlag: (flag) => {
    const flags = get().flags;
    set({ flags: flags.includes(flag) ? flags.filter((f) => f !== flag) : [...flags, flag] });
  },
}));

/** Everything a search can match, in one lowercase string. */
function haystack(a: Asset): string {
  return [a.label, a.name, a.device, a.describe?.caption, a.describe?.setting, a.describe?.tags.join(" "), a.speech?.text, a.note]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
}

export type Filters = Pick<LibraryUi, "kind" | "day" | "flags" | "bestTakes" | "hideDropped" | "sort" | "query">;

export function applyFilters(assets: Record<string, Asset>, order: string[], f: Filters): Asset[] {
  const words = f.query.toLowerCase().split(/\s+/).filter(Boolean);
  const out: Asset[] = [];
  for (const id of order) {
    const a = assets[id];
    if (!a) continue;
    // The clip of a Live Photo is reached from its photo, not listed beside it.
    if (a.kind === "live") continue;
    if (f.kind === "photo" && a.kind !== "photo") continue;
    if (f.kind === "video" && a.kind === "photo") continue;
    if (f.day && a.day !== f.day) continue;
    if (f.bestTakes && !a.group_best && a.pick !== "keep") continue;
    if (f.hideDropped && a.pick === "drop") continue;
    if (f.flags.includes("speech") && !a.speaks) continue;
    if (f.flags.includes("music") && !a.speech?.music) continue;
    if (f.flags.includes("fixed") && a.look?.steadiness !== "fixed") continue;
    if (f.flags.includes("people") && !(a.describe && a.describe.people > 0)) continue;
    if (f.flags.includes("kept") && a.pick !== "keep") continue;
    if (f.flags.includes("undecided") && a.pick != null) continue;
    if (words.length) {
      const text = haystack(a);
      if (!words.every((w) => text.includes(w))) continue;
    }
    out.push(a);
  }
  if (f.sort === "score") out.sort((a, b) => b.score - a.score || (a.taken_at ?? "9").localeCompare(b.taken_at ?? "9"));
  return out;
}

export interface DayGroup {
  day: string | null;
  items: Asset[];
}

export function groupByDay(items: Asset[]): DayGroup[] {
  const groups: DayGroup[] = [];
  for (const a of items) {
    const last = groups[groups.length - 1];
    if (last && last.day === a.day) last.items.push(a);
    else groups.push({ day: a.day, items: [a] });
  }
  return groups;
}

export function dayLabel(day: string | null, long = false): string {
  if (!day) return "No date";
  const d = new Date(`${day}T12:00:00`);
  return d.toLocaleDateString(undefined, long ? { weekday: "long", day: "numeric", month: "long" } : { weekday: "short", day: "numeric", month: "short" });
}

export function timeLabel(a: Asset): string {
  if (!a.taken_at) return "";
  return a.time_precision === "second" ? a.taken_at.slice(11, 16) : "";
}
