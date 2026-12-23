import {
  ArrowLeft,
  ArrowRight,
  CopyPlus,
  Film,
  Images,
  Minus,
  Plus,
  Replace,
  SlidersHorizontal,
  Trash2,
} from "lucide-react";
import { type MouseEvent, useEffect, useMemo, useRef, useState } from "react";
import { isTyping } from "@/app/Studio";
import { clock, seconds } from "@/lib/format";
import { useProject } from "@/state/project";
import { navigate } from "@/state/route";
import { Button, EmptyState, IconButton, Kbd, Modal, Spinner } from "@/ui";
import { useTimelinePrefs } from "../timeline/prefs";
import { Bin } from "./Bin";
import { Board } from "./Board";
import { addTitle, useBoard } from "./drag";
import { TitleLook, TitleWords } from "./TitlePanel";
import { BriefCard } from "./BriefCard";
import { Player } from "./Player";
import { usePlayer } from "./clock";
import { LiveSound, liveArgs, nextLive } from "./LiveSound";
import { buildTimeline, type Entry, spoken, totalOf } from "./timeline";
import { ShotMenu } from "./ShotMenu";
import { Trim } from "./Trim";
import "./story.css";

const MATERIAL = {
  mix_photos: "photos lead",
  mix_videos: "clips lead",
  photos: "photos only",
  videos: "clips only",
};
const FRAMING = {
  any: "",
  landscape: ", landscape only",
  portrait: ", portrait only",
};
const SOUND = {
  music_live: "music and live moments",
  music: "music only",
  live: "live sound only",
  song: "your song",
};
const STEP = 0.5;

/** Everything about the shot on screen, and the few things to do to it. */
function ShotPanel({
  projectId,
  entry,
  entries,
}: {
  projectId: string;
  entry: Entry;
  entries: Entry[];
}) {
  const op = useProject((s) => s.op);
  const { shot, asset } = entry;
  const title = shot.title != null;
  const clip = asset?.kind === "video";
  const length = asset?.duration_s ?? 0;
  const prev = entries[entry.index - 1];
  const next = entries[entry.index + 1];
  const after = entries[entry.index + 2];
  const openPicker = (e: MouseEvent<HTMLElement>, mode: "replace" | "more") => {
    const box = e.currentTarget.getBoundingClientRect();
    useBoard.setState({
      menu: { shot: shot.id, x: box.right - 440, y: box.bottom + 6, mode },
    });
  };
  const update = (patch: {
    start?: number;
    duration?: number;
    sound?: boolean;
  }) => void op("update_shot", { id: shot.id, ...patch });

  return (
    <aside className="shotp scroll-y" aria-label="The shot on screen">
      <div className="shotp__head">
        <span className="mono shotp__label">{title ? "Title" : (asset?.label ?? "?")}</span>
        <span className="shotp__n">
          Shot {entry.index + 1} of {entries.length}
        </span>
        <span className="grow" />
        <IconButton
          label="Take it out of the film (Delete)"
          size="sm"
          onClick={() => void op("remove_shots", { ids: [shot.id] })}
        >
          <Trash2 />
        </IconButton>
      </div>
      {asset?.describe && (
        <p className="shotp__caption selectable">{asset.describe.caption}</p>
      )}
      {title && <TitleWords key={shot.id} entry={entry} />}

      <div className="shotp__row">
        <span className="shotp__name">On screen</span>
        <IconButton
          label="Shorter ([)"
          size="sm"
          disabled={shot.duration <= STEP}
          onClick={() => update({ duration: shot.duration - STEP })}
        >
          <Minus />
        </IconButton>
        <span className="mono shotp__value">{seconds(shot.duration)}</span>
        <IconButton
          label="Longer (])"
          size="sm"
          disabled={clip && shot.start + shot.duration >= length - 0.01}
          onClick={() => update({ duration: shot.duration + STEP })}
        >
          <Plus />
        </IconButton>
      </div>
      {clip && (
        <>
          <Trim key={shot.id} entry={entry} />
          <div className="shotp__row">
            <span className="shotp__name">Its sound</span>
            <LiveSound shot={shot} />
          </div>
        </>
      )}
      {!title && <div className="shotp__row">
        <span className="shotp__name">This shot</span>
        <Button
          size="sm"
          icon={<Replace />}
          title="Something similar in its place"
          onClick={(e) => openPicker(e, "replace")}
        >
          Replace
        </Button>
        <Button
          size="sm"
          icon={<CopyPlus />}
          title="More from the same moment"
          onClick={(e) => openPicker(e, "more")}
        >
          Add more
        </Button>
      </div>}
      <div className="shotp__row">
        <span className="shotp__name">Order</span>
        <Button
          size="sm"
          icon={<ArrowLeft />}
          disabled={!prev}
          onClick={() =>
            prev && void op("move_shot", { id: shot.id, before: prev.shot.id })
          }
        >
          Earlier
        </Button>
        <Button
          size="sm"
          icon={<ArrowRight />}
          disabled={!next}
          onClick={() =>
            next &&
            // After the next shot: in front of the one after it when that is in the same chapter, else at that chapter's end.
            void op(
              "move_shot",
              after && after.section.id === next.section.id
                ? { id: shot.id, before: after.shot.id }
                : { id: shot.id, section: next.section.id },
            )
          }
        >
          Later
        </Button>
      </div>
      {title && <TitleLook />}
      {asset && (
        <p className="shotp__why">
          Score {asset.score}
          {asset.score_parts[0] ? `: ${asset.score_parts[0][0]}` : ""}
        </p>
      )}
      <p className="shotp__keys">
        <Kbd>Space</Kbd> play <Kbd>←</Kbd> <Kbd>→</Kbd> shots <Kbd>[</Kbd>{" "}
        <Kbd>]</Kbd> length <Kbd>M</Kbd> sound <Kbd>T</Kbd> title <Kbd>⌫</Kbd> remove
      </p>
      <span data-project={projectId} hidden />
    </aside>
  );
}

export function StoryStage() {
  const projectId = useProject((s) => s.id)!;
  const film = useProject((s) => s.view!.film);
  const assets = useProject((s) => s.assets);
  const loaded = useProject((s) => s.libraryLoaded);
  const total = useProject((s) => s.view!.stats.total);
  const op = useProject((s) => s.op);
  const [briefOpen, setBriefOpen] = useState(false);
  const binOpen = useBoard((s) => s.binOpen);
  // The cut is on the page once: the timeline at the foot of the window, or the board.
  const timeline = useTimelinePrefs((s) => s.story);
  const entries = useMemo(
    () => buildTimeline(film.story, assets, film.titles.on),
    [film.story, assets, film.titles.on],
  );
  const index = usePlayer((s) => s.index);
  const current = entries[Math.min(index, entries.length - 1)];
  const length = totalOf(entries);

  // The player's clock needs to know where every shot ends.
  const picked = useRef<string | null>(null);
  useEffect(() => {
    const player = usePlayer.getState();
    player.setBounds(entries.map((e) => e.t1));
    // A shot that was just added comes on screen.
    const { reveal } = useBoard.getState();
    const at = reveal ? entries.findIndex((e) => e.shot.id === reveal) : -1;
    if (at >= 0) {
      player.seekShot(at);
      useBoard.setState({ reveal: null });
      return;
    }
    // The shot being worked on stays the one on screen when the times around it change
    // (titles that become cards, an earlier shot made longer or taken out).
    const was = picked.current ? entries.findIndex((e) => e.shot.id === picked.current) : -1;
    if (was >= 0 && !player.playing && was !== usePlayer.getState().index) player.seekShot(was);
  }, [entries]);
  useEffect(() => {
    picked.current = current?.shot.id ?? null;
  });
  useEffect(() => () => usePlayer.getState().pause(), []);

  // The shot on screen stays in view in the storyboard.
  useEffect(() => {
    if (current)
      document
        .querySelector(`[data-shot="${current.shot.id}"]`)
        ?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [current?.shot.id]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || isTyping(e) || briefOpen || useBoard.getState().preview || useBoard.getState().menu)
        return;
      const player = usePlayer.getState();
      const entry = entries[Math.min(player.index, entries.length - 1)];
      if (!entry) return;
      const { shot, asset } = entry;
      const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      const done = () => e.preventDefault();
      if (key === " ") (done(), player.toggle());
      else if (key === "ArrowLeft") (done(), player.seekShot(player.index - 1));
      else if (key === "ArrowRight")
        (done(), player.seekShot(player.index + 1));
      else if (key === "Backspace" || key === "Delete")
        (done(), void op("remove_shots", { ids: [shot.id] }));
      else if (key === "[" && shot.duration > STEP)
        (done(),
          void op("update_shot", {
            id: shot.id,
            duration: shot.duration - STEP,
          }));
      else if (key === "]")
        (done(),
          void op("update_shot", {
            id: shot.id,
            duration: shot.duration + STEP,
          }));
      else if (key === "t")
        (done(), void addTitle({ text: "Title", before: shot.id }));
      else if (key === "m" && asset?.kind === "video")
        (done(), void op("update_shot", { id: shot.id, ...liveArgs(nextLive(shot)) }));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [entries, op, briefOpen]);

  if (total === 0) {
    return (
      <div className="studio__center">
        <EmptyState
          icon={<Film />}
          title="There is no footage yet"
          action={
            <Button onClick={() => navigate.stage("library")}>
              Go to the library
            </Button>
          }
        >
          A film starts from a folder of photos and videos.
        </EmptyState>
      </div>
    );
  }
  if (!loaded) {
    return (
      <div className="studio__center">
        <Spinner />
      </div>
    );
  }
  if (!film.story || entries.length === 0) {
    return (
      <div className="story-brief scroll-y">
        <BriefCard />
      </div>
    );
  }

  const clips = entries.filter((e) => e.asset?.kind === "video").length;
  const titles = entries.filter((e) => e.shot.title != null).length;
  const pictures = entries.length - titles;
  const wanted = film.brief.duration_s;
  return (
    <div className="story">
      {binOpen && <Bin projectId={projectId} entries={entries} />}
      <div className="story__main">
        <div className="story__bar">
          <span
            className="story__len mono"
            title={`You asked for ${spoken(wanted)}`}
          >
            {clock(length)}
          </span>
          <span className="story__facts">
            {pictures} shots · {clips} clips, {pictures - clips} photos
            {titles ? ` · ${titles} ${titles === 1 ? "title" : "titles"}` : ""} · asked for {spoken(wanted)}, {MATERIAL[film.brief.material]}
            , {SOUND[film.brief.sound]}
            {FRAMING[film.brief.framing]}
          </span>
          <span className="grow" />
          <Button
            size="sm"
            icon={<Images />}
            aria-pressed={binOpen}
            title="The library on the left: drag items in, drag shots out"
            onClick={() => useBoard.setState({ binOpen: !binOpen })}
          >
            Library
          </Button>
          <Button
            size="sm"
            icon={<SlidersHorizontal />}
            onClick={() => (usePlayer.getState().pause(), setBriefOpen(true))}
          >
            Change the brief
          </Button>
        </div>
        <div className="story__top">
          <Player
            projectId={projectId}
            entries={entries}
            upright={film.brief.framing === "portrait"}
          />
          {current && (
            <ShotPanel
              projectId={projectId}
              entry={current}
              entries={entries}
            />
          )}
        </div>
        {!timeline && (
          <Board
            projectId={projectId}
            story={film.story}
            entries={entries}
            current={current}
          />
        )}
      </div>
      <ShotMenu projectId={projectId} entries={entries} />
      {briefOpen && (
        <Modal
          title="The brief"
          width={760}
          onClose={() => setBriefOpen(false)}
        >
          <BriefCard
            replacing
            onDone={() => (setBriefOpen(false), usePlayer.getState().seek(0))}
          />
        </Modal>
      )}
    </div>
  );
}
