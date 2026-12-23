import type { Shot } from "@/api/types";
import { useProject } from "@/state/project";
import { Segmented } from "@/ui";

/** A clip's own sound in the film: not all or nothing. */
export type Live = "silent" | "under" | "front";

export const LIVE_UNDER = 0.4; // the same numbers as models.py
export const LIVE_FRONT = 1.0;
const MIDWAY = (LIVE_UNDER + LIVE_FRONT) / 2;

export const liveOf = (shot: Shot): Live => (!shot.sound ? "silent" : shot.level > MIDWAY ? "front" : "under");

export const liveArgs = (live: Live): { sound: boolean; level?: number } =>
  live === "silent" ? { sound: false } : { sound: true, level: live === "front" ? LIVE_FRONT : LIVE_UNDER };

/** What the M key gives next: silent, under the music, in front, silent again. */
export const nextLive = (shot: Shot): Live => ({ silent: "under", under: "front", front: "silent" }) [liveOf(shot)] as Live;

export const LIVE_NAME: Record<Live, string> = { silent: "silent", under: "under the music", front: "in front" };

/** Silent, under the music, or in front of it. */
export function LiveSound({ shot }: { shot: Shot }) {
  const op = useProject((s) => s.op);
  return (
    <Segmented
      value={liveOf(shot)}
      options={[
        { value: "silent", label: "Silent" },
        { value: "under", label: "Under", title: "Under the music: the sound of the place is there, the music leads" },
        { value: "front", label: "In front", title: "In front: the music goes down under it. For somebody speaking" },
      ]}
      onChange={(live: Live) => void op("update_shot", { id: shot.id, ...liveArgs(live) })}
    />
  );
}
