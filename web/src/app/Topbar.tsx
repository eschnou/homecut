import { Redo2, Undo2 } from "lucide-react";
import { QueueButton } from "@/features/queue/QueueButton";
import { seconds } from "@/lib/format";
import { useProject } from "@/state/project";
import { navigate, type Stage, STAGES } from "@/state/route";
import { DraftInput, IconButton } from "@/ui";
import { SystemStatus } from "./SystemStatus";

/** The mark: a house in two shots, joined at a cut (the same drawing as `public/favicon.svg`). */
export function BrandMark() {
  return (
    <svg viewBox="72 74 368 368" aria-hidden>
      <path
        d="M92 232 256 100l31.8 25.6L194.4 416H122a30 30 0 0 1-30-30Z"
        fill="currentColor"
        stroke="currentColor"
        strokeWidth="10"
        strokeLinejoin="round"
      />
      <path d="M314.5 147.1 420 232v154a30 30 0 0 1-30 30H227.9Z" fill="#f6e7cf" stroke="#f6e7cf" strokeWidth="10" strokeLinejoin="round" />
    </svg>
  );
}

export function Topbar({ stage }: { stage: Stage }) {
  const view = useProject((s) => s.view);
  const op = useProject((s) => s.op);
  const undo = useProject((s) => s.undo);
  const redo = useProject((s) => s.redo);
  const stats = view?.stats;

  return (
    <header className="topbar">
      <div className="topbar__left">
        <button type="button" className="brand" title="All films" aria-label="All films" onClick={navigate.home}>
          <BrandMark />
        </button>
        {view && (
          <>
            <DraftInput
              quiet
              className="topbar__title"
              value={view.film.title}
              aria-label="Film title"
              onCommit={(title) => title.trim() && void op("rename_film", { title: title.trim() })}
              style={{ width: `${Math.max(8, view.film.title.length + 2)}ch` }}
            />
            {stats && stats.total > 0 && (
              <span className="topbar__meta mono">
                {stats.photos} photos · {stats.videos} videos{stats.video_s ? ` · ${seconds(Math.round(stats.video_s))}` : ""}
              </span>
            )}
          </>
        )}
      </div>

      <nav className="stages" aria-label="Stages">
        {STAGES.map((s, i) => (
          <button
            key={s.id}
            type="button"
            className="stage-tab"
            aria-current={s.id === stage ? "page" : undefined}
            title={s.hint}
            onClick={() => navigate.stage(s.id)}
          >
            <span className="stage-tab__n">{i + 1}</span>
            {s.label}
          </button>
        ))}
      </nav>

      <div className="topbar__right">
        <QueueButton />
        <SystemStatus />
        <span className="topbar__sep" />
        <IconButton label="Undo (⌘Z)" disabled={!view?.can_undo} onClick={() => void undo()}>
          <Undo2 />
        </IconButton>
        <IconButton label="Redo (⇧⌘Z)" disabled={!view?.can_redo} onClick={() => void redo()}>
          <Redo2 />
        </IconButton>
      </div>
    </header>
  );
}
