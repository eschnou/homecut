import { create } from "zustand";
import { persist } from "zustand/middleware";

export type TrimMode = "roll" | "ripple";

interface TimelinePrefs {
  /** A dragged cut goes onto a beat of the music when it comes near one. */
  snap: boolean;
  /**
   * What dragging a cut does. roll: the cut moves between its two shots, and the
   * film keeps its length. ripple: the shot in front of the cut changes length and
   * everything after it moves.
   */
  trim: TrimMode;
  /**
   * Whether the timeline is unfolded at the foot of a stage, or only its bar: each
   * stage remembers its own. In Story the cut is shown once: unfolded, the timeline
   * takes the board's place; folded, the board is back.
   */
  story: boolean;
  sound: boolean;
}

/** Kept by the browser on this Mac (localStorage), like the page's other habits. */
export const useTimelinePrefs = create<TimelinePrefs>()(
  persist((): TimelinePrefs => ({ snap: true, trim: "roll", story: true, sound: true }), { name: "homecut.timeline" }),
);
