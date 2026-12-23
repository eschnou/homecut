import clsx from "clsx";
import { FoldVertical, Type, Video, Volume1, VolumeX, X } from "lucide-react";
import type { DragEvent } from "react";
import { mediaUrl } from "@/api/client";
import type { Section, Story } from "@/api/types";
import { seconds } from "@/lib/format";
import { useProject } from "@/state/project";
import { DraftInput, IconButton } from "@/ui";
import { addTitle, addToFilm, dropAt, endDrag, useBoard } from "./drag";
import { usePlayer } from "./clock";
import { liveOf } from "./LiveSound";
import type { Entry } from "./timeline";

function ShotTile({ projectId, entry, current, mark }: { projectId: string; entry: Entry; current: boolean; mark: "before" | "after" | null }) {
  const { asset, shot } = entry;
  const lifted = useBoard((s) => s.dragging?.kind === "shot" && s.dragging.id === shot.id);
  const op = useProject((s) => s.op);
  const font = useProject((s) => s.view!.film.titles.font);
  const words = shot.title;
  return (
    <div
      role="button"
      tabIndex={0}
      className={clsx("shot", words != null && "shot--title", current && "shot--on", lifted && "shot--lifted", mark && `shot--drop-${mark}`)}
      data-shot={shot.id}
      title={words ?? asset?.describe?.caption ?? asset?.name}
      draggable
      onDragStart={(e) => {
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", words ?? asset?.label ?? shot.id);
        useBoard.setState({ dragging: { kind: "shot", id: shot.id } });
      }}
      onDragEnd={endDrag}
      onContextMenu={(e) => {
        e.preventDefault();
        usePlayer.getState().seekShot(entry.index);
        useBoard.setState({ menu: { shot: shot.id, x: e.clientX, y: e.clientY, mode: "menu" } });
      }}
      onClick={() => usePlayer.getState().seekShot(entry.index)}
      onKeyDown={(e) => e.key === "Enter" && usePlayer.getState().seekShot(entry.index)}
    >
      {words != null ? (
        <span className="shot__words" style={{ fontFamily: `"${font}", var(--font-display)` }}>
          {words}
        </span>
      ) : asset?.media ? (
        <img src={mediaUrl(projectId, asset, "thumb.jpg")} alt="" loading="lazy" draggable={false} />
      ) : (
        <span className="shot__gone">gone</span>
      )}
      <span className="shot__len mono">
        {words != null && <Type />}
        {asset?.kind === "video" && (!shot.sound ? <VolumeX /> : liveOf(shot) === "under" ? <Volume1 /> : <Video />)}
        {seconds(shot.duration)}
      </span>
      <button
        type="button"
        className="shot__x"
        aria-label={`Take ${words != null ? "this title" : (asset?.label ?? "this shot")} out of the film`}
        title="Take it out of the film"
        onClick={(e) => {
          e.stopPropagation();
          void op("remove_shots", { ids: [shot.id] });
        }}
      >
        <X />
      </button>
    </div>
  );
}

function Chapter({ projectId, section, shots, current, first }: { projectId: string; section: Section; shots: Entry[]; current: Entry | undefined; first: boolean }) {
  const op = useProject((s) => s.op);
  const drop = useBoard((s) => (s.drop?.section === section.id ? s.drop : null));

  const over = (e: DragEvent<HTMLDivElement>) => {
    const { dragging, drop: now } = useBoard.getState();
    if (!dragging) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = dragging.kind === "shot" ? "move" : "copy";
    const before = dropAt(e.currentTarget, e.clientX, e.clientY);
    if (now?.section !== section.id || now.before !== before) useBoard.setState({ drop: { section: section.id, before }, overBin: false });
  };
  const land = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    const { dragging } = useBoard.getState();
    const before = dropAt(e.currentTarget, e.clientX, e.clientY);
    endDrag();
    if (!dragging) return;
    if (dragging.kind === "asset") {
      void addToFilm(before ? { asset: dragging.id, before } : { asset: dragging.id, section: section.id });
      return;
    }
    // Let go where it already is: nothing to do, and no step to undo.
    const at = shots.findIndex((s) => s.shot.id === dragging.id);
    const next = at >= 0 ? (shots[at + 1]?.shot.id ?? null) : undefined;
    if (before === dragging.id || before === next) return;
    void op("move_shot", before ? { id: dragging.id, before } : { id: dragging.id, section: section.id });
  };

  return (
    <section className="chapter">
      <header className="chapter__head">
        <DraftInput
          quiet
          className="chapter__title"
          value={section.title}
          placeholder="Chapter"
          aria-label="Chapter name"
          title="The chapter's name on this board. What the film shows is a title tile."
          onCommit={(title) => void op("rename_section", { id: section.id, title })}
        />
        <span className="mono chapter__len">
          {shots.length} {shots.length === 1 ? "shot" : "shots"} · {seconds(Math.round(shots.reduce((t, e) => t + e.t1 - e.t0, 0)))}
        </span>
        {section.note && (
          <span className="chapter__note" title={`The editor: ${section.note}`}>
            {section.note}
          </span>
        )}
        <span className="chapter__tools">
          <IconButton label="Put a title at the head of this chapter" size="sm" onClick={() => void addTitle({ text: section.title || "Title", section: section.id })}>
            <Type />
          </IconButton>
          {!first && (
            <IconButton label="Join with the chapter above" size="sm" onClick={() => void op("join_section", { id: section.id })}>
              <FoldVertical />
            </IconButton>
          )}
        </span>
      </header>
      <div
        className="chapter__shots"
        data-section={section.id}
        onDragOver={over}
        onDrop={land}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null) && useBoard.getState().drop?.section === section.id) useBoard.setState({ drop: null });
        }}
      >
        {shots.map((e, i) => (
          <ShotTile
            key={e.shot.id}
            projectId={projectId}
            entry={e}
            current={e === current}
            mark={drop ? (drop.before === e.shot.id ? "before" : drop.before === null && i === shots.length - 1 ? "after" : null) : null}
          />
        ))}
      </div>
    </section>
  );
}

/** The film as rows of shots, a chapter at a time. Drag a shot to move it, drag a
 * library item in to add it, press × (or Delete) to take one out. */
export function Board({ projectId, story, entries, current }: { projectId: string; story: Story; entries: Entry[]; current: Entry | undefined }) {
  return (
    <div className="story__board scroll-y">
      {story.idea && (
        <p className="story__idea" title="What the editor made of the footage">
          {story.idea}
        </p>
      )}
      {story.sections.map((section, i) => (
        <Chapter key={section.id} first={i === 0} projectId={projectId} section={section} shots={entries.filter((e) => e.section.id === section.id)} current={current} />
      ))}
    </div>
  );
}
