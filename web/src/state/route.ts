import { useSyncExternalStore } from "react";

export type Stage = "library" | "story" | "sound" | "export";
/** The film's path, left to right. */
export const STAGES: { id: Stage; label: string; hint: string }[] = [
  { id: "library", label: "Library", hint: "Everything that was shot, and what is in it" },
  { id: "story", label: "Story", hint: "What goes in the film, in which order, for how long" },
  { id: "sound", label: "Sound", hint: "The music, and which clips are heard over it" },
  { id: "export", label: "Export", hint: "The film as a file, to keep and to share" },
];

export type Route = { name: "home" } | { name: "project"; id: string; stage: Stage };

function parse(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  if (parts[0] === "p" && parts[1]) {
    const stage = STAGES.find((s) => s.id === parts[2])?.id ?? "library";
    return { name: "project", id: decodeURIComponent(parts[1]), stage };
  }
  return { name: "home" };
}

let current = parse(window.location.hash);
const listeners = new Set<() => void>();
window.addEventListener("hashchange", () => {
  current = parse(window.location.hash);
  listeners.forEach((l) => l());
});

export function useRoute(): Route {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => current,
  );
}

export const navigate = {
  home: () => {
    window.location.hash = "#/";
  },
  project: (id: string, stage: Stage = "library") => {
    window.location.hash = `#/p/${encodeURIComponent(id)}/${stage}`;
  },
  stage: (stage: Stage) => {
    if (current.name === "project") navigate.project(current.id, stage);
  },
};
