import { create } from "zustand";
import { api } from "@/api/client";
import type { Asset, JobKind, LibraryStats, OpArgs, OpName, ProjectView } from "@/api/types";
import { toast } from "./toasts";

interface ProjectState {
  id: string | null;
  view: ProjectView | null;
  /** The library, by id. `order` is the order the backend keeps: by time shot. */
  assets: Record<string, Asset>;
  order: string[];
  libraryLoaded: boolean;
  error: string | null;

  open: (id: string) => Promise<void>;
  close: () => void;
  setView: (projectId: string, view: ProjectView) => void;
  mergeAssets: (projectId: string, assets: Asset[], stats: LibraryStats) => void;
  loadLibrary: (projectId?: string) => Promise<void>;
  refresh: () => Promise<void>;
  op: <K extends OpName>(name: K, args: OpArgs[K]) => Promise<boolean>;
  undo: () => Promise<void>;
  redo: () => Promise<void>;
  analyse: (steps?: JobKind[], ids?: string[], force?: boolean) => Promise<void>;
}

let libraryRequest = 0;

export const useProject = create<ProjectState>((set, get) => ({
  id: null,
  view: null,
  assets: {},
  order: [],
  libraryLoaded: false,
  error: null,

  open: async (id) => {
    if (get().id !== id) set({ id, view: null, assets: {}, order: [], libraryLoaded: false, error: null });
    try {
      const view = await api.project(id);
      if (get().id !== id) return;
      set({ view, error: null });
      await get().loadLibrary(id);
    } catch (err) {
      if (get().id === id) set({ error: err instanceof Error ? err.message : String(err) });
    }
  },

  close: () => set({ id: null, view: null, assets: {}, order: [], libraryLoaded: false, error: null }),

  setView: (projectId, view) => {
    if (get().id === projectId) set({ view });
  },

  mergeAssets: (projectId, assets, stats) => {
    const s = get();
    if (s.id !== projectId || !s.view) return;
    const next = { ...s.assets };
    for (const a of assets) next[a.id] = a;
    set({ assets: next, view: { ...s.view, stats } });
  },

  loadLibrary: async (projectId) => {
    const id = get().id;
    if (!id || (projectId && projectId !== id)) return;
    const mine = ++libraryRequest;
    try {
      const { assets } = await api.library(id);
      // A newer request (several events in a row) wins.
      if (get().id !== id || mine !== libraryRequest) return;
      set({ assets: Object.fromEntries(assets.map((a) => [a.id, a])), order: assets.map((a) => a.id), libraryLoaded: true });
    } catch (err) {
      toast.error(err);
    }
  },

  refresh: async () => {
    const id = get().id;
    if (id) await get().open(id);
  },

  op: async (name, args) => {
    const id = get().id;
    if (!id) return false;
    try {
      const res = await api.op(id, name, args);
      if (get().id === id) set({ view: res.view });
      return true;
    } catch (err) {
      toast.error(err);
      return false;
    }
  },

  undo: async () => {
    const id = get().id;
    if (!id) return;
    try {
      set({ view: await api.undo(id) });
    } catch (err) {
      toast.error(err);
    }
  },

  redo: async () => {
    const id = get().id;
    if (!id) return;
    try {
      set({ view: await api.redo(id) });
    } catch (err) {
      toast.error(err);
    }
  },

  analyse: async (steps, ids, force) => {
    const id = get().id;
    if (!id) return;
    try {
      await api.analyse(id, { steps, ids, force });
    } catch (err) {
      toast.error(err);
    }
  },
}));
