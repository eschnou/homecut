import { useEffect } from "react";
import { ExportStage } from "@/features/export/ExportStage";
import { LibraryStage } from "@/features/library/LibraryStage";
import { SoundStage } from "@/features/sound/SoundStage";
import { StoryStage } from "@/features/story/StoryStage";
import { TimelineDock } from "@/features/timeline/Timeline";
import { useProject } from "@/state/project";
import { navigate, type Stage } from "@/state/route";
import { Button, EmptyState, Spinner } from "@/ui";
import { Topbar } from "./Topbar";
import "./shell.css";

export const isTyping = (e: KeyboardEvent) => {
  const el = e.target as HTMLElement | null;
  return !!el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable);
};

/** App-wide shortcuts. Stages add their own (the library's arrows, K and X). */
function useShortcuts() {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z") {
        if (isTyping(e)) return; // text fields keep their own undo
        e.preventDefault();
        void (e.shiftKey ? useProject.getState().redo() : useProject.getState().undo());
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}

export function Studio({ projectId, stage }: { projectId: string; stage: Stage }) {
  const open = useProject((s) => s.open);
  const close = useProject((s) => s.close);
  const view = useProject((s) => s.view);
  const error = useProject((s) => s.error);
  useShortcuts();

  useEffect(() => {
    void open(projectId);
  }, [projectId, open]);
  useEffect(() => () => close(), [close]);
  useEffect(() => {
    if (view) document.title = `${view.film.title} — Homecut`;
    return () => {
      document.title = "Homecut";
    };
  }, [view]);

  const ready = view && view.film.id === projectId;

  return (
    <div className="studio">
      <Topbar stage={stage} />
      {!ready ? (
        <div className="studio__center">
          {error ? (
            <EmptyState title="This film could not be opened" action={<Button onClick={navigate.home}>All films</Button>}>
              {error}
            </EmptyState>
          ) : (
            <Spinner />
          )}
        </div>
      ) : (
        <div className="studio__body">
          <div className="studio__main">
            <main className="studio__stage">
              {stage === "library" && <LibraryStage />}
              {stage === "story" && <StoryStage />}
              {stage === "sound" && <SoundStage />}
              {stage === "export" && <ExportStage />}
            </main>
            {/* The film over time, in the same place and on the same scale wherever it is cut or scored. */}
            {(stage === "story" || stage === "sound") && <TimelineDock stage={stage} />}
          </div>
        </div>
      )}
    </div>
  );
}
