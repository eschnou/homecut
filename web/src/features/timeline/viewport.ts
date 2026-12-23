import { createContext, useContext, useEffect, useRef } from "react";

/**
 * The timeline's scale: how the film's time becomes pixels. The zoom (`pps`)
 * changes through React; scrolling sideways does not (`sx()` and `onScroll`), so
 * that it never redraws the lanes' elements.
 */
export interface Viewport {
  /** Pixels a second. */
  pps: number;
  /** Visible width of the lanes, px. */
  width: number;
  /** The film's length, seconds. */
  duration: number;
  sx: () => number;
  setScroll: (x: number) => void;
  onScroll: (fn: () => void) => () => void;
  /** Film time → x in the visible area (px, scroll applied). */
  toView: (t: number) => number;
  /** Pointer x on the page → film time (not held inside the film). */
  timeAt: (clientX: number) => number;
}

export const ViewportContext = createContext<Viewport | null>(null);

export function useViewport(): Viewport {
  const v = useContext(ViewportContext);
  if (!v) throw new Error("useViewport outside the timeline");
  return v;
}

/** Run `fn` on every scroll and whenever `deps` change: how the canvases redraw. */
export function useOnScroll(vp: Viewport, fn: () => void, deps: unknown[]) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    ref.current();
    return vp.onScroll(() => ref.current());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [vp, ...deps]);
}
