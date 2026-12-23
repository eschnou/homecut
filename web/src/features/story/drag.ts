import { create } from "zustand";
import { api } from "@/api/client";
import type { OpArgs, TitleStyle } from "@/api/types";
import { useProject } from "@/state/project";
import { toast } from "@/state/toasts";

/** Where a dragged thing would land: in front of a shot, or at the end of a chapter. */
export interface Drop {
  section: string;
  before: string | null;
}

/** What is being dragged over the storyboard. Browsers hide a drag's data until the
 * drop, so it is kept here too; it also lets the tiles draw where the thing would land. */
interface BoardState {
  dragging: { kind: "shot" | "asset"; id: string } | null;
  drop: Drop | null;
  /** A dragged shot is over the library: letting go takes it out of the film. */
  overBin: boolean;
  /** The library panel beside the board. */
  binOpen: boolean;
  /** A shot to show once the board has it (just added). */
  reveal: string | null;
  /** A library item being looked at, large, without touching the film. */
  preview: string | null;
  /** While an in or out mark is dragged: the moment of the clip to show on screen. */
  scrub: number | null;
  /** The menu of one shot (right-click), or the picker one of its entries opened. */
  menu: { shot: string; x: number; y: number; mode: "menu" | "replace" | "more" } | null;
  /** A take of music being listened to on its own (Sound stage): the film's music waits. */
  listening: string | null;
  /** A title whose words are to be typed right away (just added). */
  editTitle: string | null;
  /** While a slider of the titles' look is dragged: what it would give, shown on screen. */
  titleDraft: Partial<TitleStyle> | null;
}

export const useBoard = create<BoardState>(() => ({ dragging: null, drop: null, overBin: false, binOpen: true, reveal: null, preview: null, scrub: null, menu: null, listening: null, editTitle: null, titleDraft: null }));

export const endDrag = () => useBoard.setState({ dragging: null, drop: null, overBin: false });

/** Put a library item in the film and bring it on screen. Returns the new shot's id. */
export async function addToFilm(args: OpArgs["add_shot"]): Promise<string | null> {
  const id = useProject.getState().id;
  if (!id) return null;
  try {
    const res = await api.op(id, "add_shot", args);
    const shot = String(res.data.shot ?? "") || null;
    useBoard.setState({ reveal: shot });
    useProject.getState().setView(id, res.view);
    return shot;
  } catch (err) {
    toast.error(err);
    return null;
  }
}

/** Put a title in the film, bring it on screen and open its words for typing. */
export async function addTitle(args: OpArgs["add_title"]): Promise<void> {
  const id = useProject.getState().id;
  if (!id) return;
  try {
    const res = await api.op(id, "add_title", args);
    const shot = String(res.data.shot ?? "") || null;
    useBoard.setState({ reveal: shot, editTitle: shot });
    useProject.getState().setView(id, res.view);
  } catch (err) {
    toast.error(err);
  }
}

/** Where the pointer is among a chapter's tiles: in front of which shot (null = the end). */
export function dropAt(container: HTMLElement, x: number, y: number): string | null {
  const tiles = [...container.querySelectorAll<HTMLElement>("[data-shot]")];
  for (let i = 0; i < tiles.length; i++) {
    const box = tiles[i].getBoundingClientRect();
    if (y > box.bottom) continue; // a row above the pointer
    if (y < box.top) return tiles[i].dataset.shot!; // the pointer is between two rows
    if (x < box.left + box.width / 2) return tiles[i].dataset.shot!;
    const next = tiles[i + 1]?.getBoundingClientRect();
    if (!next || next.top > box.top + 4) return tiles[i + 1]?.dataset.shot ?? null; // past the last tile of its row
  }
  return null;
}
