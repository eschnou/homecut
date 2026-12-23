import { useEffect, useState } from "react";
import { api } from "@/api/client";
import type { Asset, Peaks } from "@/api/types";

/** Size a canvas for the screen's pixel density; the context draws in CSS px. */
export function fitCanvas(canvas: HTMLCanvasElement, width: number, height: number): CanvasRenderingContext2D | null {
  const dpr = window.devicePixelRatio || 1;
  const w = Math.max(1, Math.round(width * dpr));
  const h = Math.max(1, Math.round(height * dpr));
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  return ctx;
}

/** A design token as a colour a canvas can use. */
export function cssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";
}

/**
 * Draw a sound as a mirrored waveform, one bar a pixel from `from` to `to`. The
 * pixel at `x0` shows the sound at `t0` seconds, at `pps` pixels a second.
 * `gain(x)` scales each bar (how loud that moment is in the film).
 */
export function drawWave(
  ctx: CanvasRenderingContext2D,
  peaks: Peaks,
  o: {
    x0: number;
    t0: number;
    pps: number;
    from: number;
    to: number;
    mid: number;
    amp: number;
    color: string;
    scale?: number;
    gain?: (x: number) => number;
    /** Draw the square root of the loudness: a quiet sound still shows its shape. */
    soft?: boolean;
  },
) {
  const n = peaks.peaks.length;
  if (!n || o.to <= o.from) return;
  const per = peaks.rate / o.pps; // readings a pixel
  ctx.fillStyle = o.color;
  ctx.beginPath();
  for (let x = Math.floor(o.from); x < o.to; x++) {
    const a = (o.t0 + (x - o.x0) / o.pps) * peaks.rate;
    if (a + per <= 0 || a >= n) continue;
    const ia = Math.max(0, Math.floor(a));
    const ib = Math.min(n, Math.max(ia + 1, Math.ceil(a + per)));
    let v = 0;
    for (let i = ia; i < ib; i++) if (peaks.peaks[i] > v) v = peaks.peaks[i];
    const loud = Math.min(1, v * (o.scale ?? 1) * (o.gain ? o.gain(x) : 1));
    const h = Math.max(0.5, (o.soft ? Math.sqrt(loud) : loud) * o.amp);
    ctx.rect(x, o.mid - h, 1, h * 2);
  }
  ctx.fill();
}

// A take of music never changes and a clip's copy has its version in the address:
// what was fetched once stays good for as long as the page is open.
const fetched = new Map<string, Promise<Peaks | null>>();

function load(key: string, get: () => Promise<Peaks>): Promise<Peaks | null> {
  let p = fetched.get(key);
  if (!p) {
    p = get().catch(() => {
      fetched.delete(key); // asked again next time
      return null;
    });
    fetched.set(key, p);
  }
  return p;
}

/** How loud the film's music is over time; null until it is known. */
export function useTrackPeaks(projectId: string, trackId: string | null): Peaks | null {
  const key = trackId ? `${projectId}/track/${trackId}` : "";
  const [state, setState] = useState<{ key: string; peaks: Peaks | null } | null>(null);
  useEffect(() => {
    if (!trackId) return;
    let alive = true;
    void load(key, () => api.trackPeaks(projectId, trackId)).then((peaks) => alive && setState({ key, peaks }));
    return () => {
      alive = false;
    };
  }, [projectId, trackId, key]);
  return state && state.key === key ? state.peaks : null;
}

/** The same for the clips' own sound, by item id. It fills in as the answers come. */
export function useClipPeaks(projectId: string, clips: Asset[]): Map<string, Peaks> {
  const [known, setKnown] = useState<Map<string, Peaks>>(() => new Map());
  const wanted = clips.map((a) => `${a.id}@${a.media?.v ?? 0}`).join(" ");
  useEffect(() => {
    let alive = true;
    for (const asset of clips) {
      const key = `${projectId}/clip/${asset.id}@${asset.media?.v ?? 0}`;
      void load(key, () => api.assetPeaks(projectId, asset)).then((peaks) => {
        if (alive && peaks) setKnown((was) => (was.get(asset.id) === peaks ? was : new Map(was).set(asset.id, peaks)));
      });
    }
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, wanted]);
  return known;
}
