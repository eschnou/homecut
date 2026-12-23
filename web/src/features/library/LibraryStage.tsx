import clsx from "clsx";
import { Check, FolderPlus, RefreshCw, Search, Sparkles, TriangleAlert } from "lucide-react";
import { useEffect, useMemo, useRef } from "react";
import { api } from "@/api/client";
import type { Asset, JobKind, Step, StepStatus } from "@/api/types";
import { isTyping } from "@/app/Studio";
import { eta, seconds } from "@/lib/format";
import { useStepJob } from "@/state/jobs";
import { useProject } from "@/state/project";
import { toast } from "@/state/toasts";
import { Button, EmptyState, IconButton, Segmented, Spinner } from "@/ui";
import { applyFilters, dayLabel, type Flag, groupByDay, type KindFilter, type Sort, useLibraryUi } from "./filters";
import { Inspector } from "./Inspector";
import { Tile } from "./Tile";
import "./library.css";

const STEP_LABEL: Record<Step, string> = { previews: "Small copies", look: "Measured", speech: "Listened to", describe: "Described" };
const FLAGS: { id: Flag; label: string; hint: string }[] = [
  { id: "speech", label: "Speech", hint: "Clips in which someone speaks" },
  { id: "music", label: "Music", hint: "Clips with music playing where they were shot" },
  { id: "fixed", label: "Fixed camera", hint: "Clips shot without moving the camera" },
  { id: "people", label: "People", hint: "Described as showing people" },
  { id: "kept", label: "Kept", hint: "What you marked to keep" },
  { id: "undecided", label: "Undecided", hint: "Neither kept nor dropped" },
];

/** One step of the library's analysis: how far it is, and a way to run it. */
function StepChip({ projectId, status }: { projectId: string; status: StepStatus }) {
  const job = useStepJob(projectId, status.step);
  const analyse = useProject((s) => s.analyse);
  const left = status.total - status.done - status.failed;
  const complete = left <= 0 && status.failed === 0;
  const describe = status.step === "describe";
  return (
    <div className={clsx("step", complete && "step--done", job && "step--running")}>
      <span className="step__icon">
        {job?.status === "running" ? <Spinner /> : complete ? <Check /> : status.failed ? <TriangleAlert /> : <span className="step__dot" />}
      </span>
      <span className="step__label">{STEP_LABEL[status.step]}</span>
      <span className="step__count mono">
        {status.done}/{status.total}
      </span>
      {job?.status === "running" && job.eta_s != null && job.eta_s > 5 && <span className="step__eta mono">{eta(job.eta_s)}</span>}
      {job?.status === "queued" && <span className="step__eta">waiting</span>}
      {!job && !complete && status.total > 0 && (
        <button
          type="button"
          className="step__run"
          title={
            describe
              ? "The local language model looks at every item and writes what is in it. It takes the model's memory (about 27 GB) for as long as it runs."
              : status.failed
                ? "Try the failed ones again"
                : "Run this step"
          }
          onClick={() => void analyse([status.step])}
        >
          {describe && <Sparkles />}
          {status.failed && left === 0 ? "Retry" : describe ? "Describe" : "Run"}
        </button>
      )}
    </div>
  );
}

const LANGUAGES: [string, string][] = [
  ["", "Any language"],
  ["fr", "French"],
  ["en", "English"],
  ["nl", "Dutch"],
  ["de", "German"],
  ["es", "Spanish"],
  ["it", "Italian"],
  ["pt", "Portuguese"],
];

/** The language the family speaks. With it set, words in another language are taken for a song. */
function Language() {
  const language = useProject((s) => s.view?.film.brief.language) ?? "";
  const op = useProject((s) => s.op);
  return (
    <label className="steps__lang" title="The language spoken in the footage. With it set, words heard in another language are taken for a song playing, not for someone speaking.">
      Spoken
      <select className="select" value={language} onChange={(e) => void op("update_brief", { language: e.target.value })}>
        {LANGUAGES.map(([code, name]) => (
          <option key={code} value={code}>
            {name}
          </option>
        ))}
        {language && !LANGUAGES.some(([code]) => code === language) && <option value={language}>{language}</option>}
      </select>
    </label>
  );
}

function StepsBar({ projectId }: { projectId: string }) {
  const stats = useProject((s) => s.view?.stats);
  const scan = useStepJob(projectId, "scan");
  const analyse = useProject((s) => s.analyse);
  if (!stats) return null;
  return (
    <div className="steps">
      {stats.steps.map((s) => (
        <StepChip key={s.step} projectId={projectId} status={s} />
      ))}
      <span className="grow" />
      {scan && <span className="steps__scan">{scan.message || "Reading the folders"}</span>}
      <Language />
      <IconButton label="Read the folders again (new or removed files)" size="sm" disabled={!!scan} onClick={() => void analyse(["scan", "previews", "look", "speech"] as JobKind[])}>
        <RefreshCw />
      </IconButton>
    </div>
  );
}

function FilterBar({ shown, total }: { shown: number; total: number }) {
  const ui = useLibraryUi();
  const days = useProject((s) => s.view?.stats.days) ?? [];
  return (
    <div className="filters">
      <Segmented<KindFilter>
        value={ui.kind}
        onChange={(kind) => ui.set({ kind })}
        options={[
          { value: "all", label: "All" },
          { value: "photo", label: "Photos" },
          { value: "video", label: "Videos" },
        ]}
      />
      <div className="filters__days">
        <button type="button" className="chip" aria-pressed={ui.day === null} onClick={() => ui.set({ day: null })}>
          All days
        </button>
        {days.map((d) => (
          <button key={d} type="button" className="chip" aria-pressed={ui.day === d} onClick={() => ui.set({ day: ui.day === d ? null : d })}>
            {dayLabel(d)}
          </button>
        ))}
      </div>
      <span className="filters__sep" />
      {FLAGS.map((f) => (
        <button key={f.id} type="button" className="chip" title={f.hint} aria-pressed={ui.flags.includes(f.id)} onClick={() => ui.toggleFlag(f.id)}>
          {f.label}
        </button>
      ))}
      <button
        type="button"
        className="chip"
        title="When a picture was taken several times, show only the sharpest take"
        aria-pressed={ui.bestTakes}
        onClick={() => ui.set({ bestTakes: !ui.bestTakes })}
      >
        Best takes only
      </button>
      <span className="grow" />
      <label className="filters__search">
        <Search />
        <input
          className="input"
          value={ui.query}
          placeholder="Search captions, speech, names"
          aria-label="Search the library"
          spellCheck={false}
          onChange={(e) => ui.set({ query: e.target.value })}
          onKeyDown={(e) => e.key === "Escape" && ui.set({ query: "" })}
        />
      </label>
      <Segmented<Sort>
        value={ui.sort}
        onChange={(sort) => ui.set({ sort })}
        options={[
          { value: "time", label: "By time" },
          { value: "score", label: "By score", title: "The ones most likely to belong in the film first" },
        ]}
      />
      <span className="filters__count mono">
        {shown === total ? total : `${shown} of ${total}`}
      </span>
    </div>
  );
}

function AddFolder() {
  const op = useProject((s) => s.op);
  const add = async () => {
    try {
      const { path } = await api.pickFolder();
      if (path) await op("add_source", { path });
    } catch (err) {
      toast.error(err);
    }
  };
  return (
    <EmptyState
      icon={<FolderPlus />}
      title="This film has no footage yet"
      action={
        <Button variant="primary" icon={<FolderPlus />} onClick={() => void add()}>
          Choose a folder
        </Button>
      }
    >
      Point it at a folder of photos and videos. The folder is only read.
    </EmptyState>
  );
}

/** "118 photos · 27 videos · 11m 3s", leaving out what there is none of. */
function dayCount(items: Asset[]): string {
  const photos = items.filter((a) => a.kind === "photo").length;
  const videos = items.length - photos;
  const length = items.reduce((t, a) => t + (a.kind === "video" ? (a.duration_s ?? 0) : 0), 0);
  return [
    photos ? `${photos} ${photos === 1 ? "photo" : "photos"}` : "",
    videos ? `${videos} ${videos === 1 ? "video" : "videos"}` : "",
    length ? seconds(Math.round(length)) : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

export function LibraryStage() {
  const projectId = useProject((s) => s.id)!;
  const view = useProject((s) => s.view)!;
  const assets = useProject((s) => s.assets);
  const order = useProject((s) => s.order);
  const loaded = useProject((s) => s.libraryLoaded);
  const ui = useLibraryUi();
  const scanning = useStepJob(projectId, "scan");
  const grid = useRef<HTMLDivElement>(null);

  const { kind, day, flags, bestTakes, hideDropped, sort, query, selected } = ui;
  const items = useMemo(
    () => applyFilters(assets, order, { kind, day, flags, bestTakes, hideDropped, sort, query }),
    [assets, order, kind, day, flags, bestTakes, hideDropped, sort, query],
  );
  const groups = useMemo(() => (sort === "time" ? groupByDay(items) : [{ day: null, items }]), [items, sort]);
  const current = selected ? assets[selected] : undefined;
  const total = useMemo(() => order.filter((id) => assets[id] && assets[id].kind !== "live").length, [order, assets]);

  // A selection from another film means nothing here.
  useEffect(() => () => useLibraryUi.getState().set({ selected: null, day: null, query: "" }), [projectId]);

  // Arrows walk the grid, K keeps, X drops.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || isTyping(e)) return;
      const state = useLibraryUi.getState();
      const index = items.findIndex((a) => a.id === state.selected);
      const go = (next: number) => {
        const target = items[Math.min(items.length - 1, Math.max(0, next))];
        if (!target) return;
        e.preventDefault();
        state.set({ selected: target.id });
        grid.current?.querySelector(`[data-id="${target.id}"]`)?.scrollIntoView({ block: "nearest" });
      };
      if (e.key === "ArrowRight") go(index + 1);
      else if (e.key === "ArrowLeft") go(index < 0 ? 0 : index - 1);
      else if (e.key === "Escape") state.set({ selected: null });
      else if (index >= 0 && (e.key.toLowerCase() === "k" || e.key.toLowerCase() === "x")) {
        const item = items[index];
        const pick = e.key.toLowerCase() === "k" ? "keep" : "drop";
        e.preventDefault();
        void useProject.getState().op("mark", { ids: [item.id], pick: item.pick === pick ? "none" : pick });
        if (item.pick !== pick) go(index + 1); // decide and move on
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [items]);

  if (view.film.sources.length === 0) {
    return (
      <div className="studio__center">
        <AddFolder />
      </div>
    );
  }

  const select = (id: string) => useLibraryUi.getState().set({ selected: id });
  const missing = view.stats.missing_sources;

  return (
    <div className="library">
      <StepsBar projectId={projectId} />
      {missing.length > 0 && (
        <div className="library__warn">
          <TriangleAlert /> This folder is not there any more: <span className="mono selectable">{missing.join(", ")}</span>
        </div>
      )}
      <FilterBar shown={items.length} total={total} />
      <div className="library__body">
        <div className="library__grid scroll-y" ref={grid}>
          {!loaded || (order.length === 0 && scanning) ? (
            <div className="studio__center">
              <EmptyState icon={<Spinner />} title={scanning?.message || "Reading the folders"} />
            </div>
          ) : items.length === 0 ? (
            <div className="studio__center">
              <EmptyState title={order.length ? "Nothing matches these filters" : "No photos or videos were found in the folder"}>
                {order.length > 0 && (
                  <Button size="sm" onClick={() => ui.set({ kind: "all", day: null, flags: [], query: "", bestTakes: false })}>
                    Show everything
                  </Button>
                )}
              </EmptyState>
            </div>
          ) : (
            groups.map((g) => (
              <section key={g.day ?? "none"} className="day">
                {sort === "time" && (
                  <h2 className="day__head">
                    {dayLabel(g.day, true)}
                    <span className="mono day__count">{dayCount(g.items)}</span>
                  </h2>
                )}
                <div className="tiles">
                  {g.items.map((a) => (
                    <Tile key={a.id} projectId={projectId} asset={a} selected={a.id === selected} onSelect={select} />
                  ))}
                </div>
              </section>
            ))
          )}
        </div>
        {current && <Inspector projectId={projectId} asset={current} />}
      </div>
    </div>
  );
}
