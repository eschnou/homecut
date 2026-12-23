import clsx from "clsx";
import { Clapperboard, Sparkles, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import type { Brief, BriefAdvice, Framing, Job, Material, Shape, SoundPlan } from "@/api/types";
import { isActive, useJobs } from "@/state/jobs";
import { useProject } from "@/state/project";
import { navigate } from "@/state/route";
import { toast } from "@/state/toasts";
import { Button, IconButton, Progress, Spinner } from "@/ui";
import { spoken } from "./timeline";

type Answers = Pick<Brief, "duration_s" | "material" | "sound" | "shape" | "framing" | "about">;

const MATERIAL: { value: Material; label: string; hint: string }[] = [
  { value: "mix_photos", label: "Photos lead", hint: "Photos carry the story; the best clips go between them." },
  { value: "mix_videos", label: "Clips lead", hint: "Clips carry the story; photos go between them." },
  { value: "photos", label: "Photos only", hint: "A moving slideshow." },
  { value: "videos", label: "Clips only", hint: "No photos at all." },
];
const SOUND: { value: SoundPlan; label: string; hint: string }[] = [
  { value: "music_live", label: "Music and live moments", hint: "A music track, with the sound of the best clips over it." },
  { value: "music", label: "Music only", hint: "One track; every clip is silent." },
  { value: "live", label: "Live sound only", hint: "Each clip keeps its own sound; no music added." },
  { value: "song", label: "A song of mine", hint: "You give the song; the film is cut to it." },
];
const FRAMING: { value: Framing; label: string; hint: string }[] = [
  { value: "any", label: "Mixed is fine", hint: "Both, in a landscape film; upright ones get blurred sides." },
  { value: "landscape", label: "Landscape only", hint: "Only what was shot sideways. Every shot fills a TV or laptop." },
  { value: "portrait", label: "Portrait only", hint: "Only what was shot upright, in an upright film for phones." },
];
const SHAPE: { value: Shape; label: string; hint: string }[] = [
  { value: "days", label: "Day by day", hint: "In order, one chapter a day." },
  { value: "best", label: "Best moments", hint: "No chapters: the best, in the order it happened." },
  {
    value: "story",
    label: "As a story",
    hint: "An editor reads what the footage shows and chooses the chapters, their names and their titles. A minute or two, with the model on this Mac.",
  },
];

/** The latest request to the editor for this film, running or finished. */
function useCutJob(projectId: string): Job | null {
  return useJobs((s) => {
    const mine = Object.values(s.jobs).filter((j) => j.project_id === projectId && j.kind === "cut");
    return mine.sort((a, b) => b.created_at - a.created_at)[0] ?? null;
  });
}

function Question<T extends string | number>({
  title,
  reason,
  note,
  options,
  value,
  suggested,
  onChange,
}: {
  title: string;
  reason?: string;
  note?: string;
  options: { value: T; label: string; hint?: string }[];
  value: T;
  suggested?: T;
  onChange: (value: T) => void;
}) {
  return (
    <fieldset className="brief-q">
      <legend>{title}</legend>
      {reason && <p className="brief-q__reason">{reason}</p>}
      <div className="brief-q__options">
        {options.map((o) => (
          <button
            key={String(o.value)}
            type="button"
            className={clsx("brief-opt", o.value === value && "brief-opt--on")}
            aria-pressed={o.value === value}
            onClick={() => onChange(o.value)}
          >
            <span className="brief-opt__label">
              {o.label}
              {o.value === suggested && <span className="brief-opt__tag">suggested</span>}
            </span>
            {o.hint && <span className="brief-opt__hint">{o.hint}</span>}
          </button>
        ))}
      </div>
      {note && <p className="brief-q__note">{note}</p>}
    </fieldset>
  );
}

/** The four things a film cannot guess, each with what the library suggests and why.
 * Everything else is decided by reacting to a cut. */
export function BriefCard({ onDone, replacing }: { onDone?: () => void; replacing?: boolean }) {
  const projectId = useProject((s) => s.id)!;
  const brief = useProject((s) => s.view!.film.brief);
  const steps = useProject((s) => s.view!.stats.steps);
  const [advice, setAdvice] = useState<BriefAdvice | null>(null);
  const [answers, setAnswers] = useState<Answers | null>(null);
  const [busy, setBusy] = useState(false);
  const job = useCutJob(projectId);
  const editing = !!job && isActive(job);
  const asked = useRef<string | null>(null); // the request made from this card
  useEffect(() => {
    if (job && job.id === asked.current && job.status === "done") {
      asked.current = null;
      onDone?.();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job?.id, job?.status]);
  // Suggestions follow the library: ask again when more of it has been described.
  const described = steps.find((s) => s.step === "describe")?.done ?? 0;

  useEffect(() => {
    let alive = true;
    api
      .briefAdvice(projectId)
      .then((a) => {
        if (!alive) return;
        setAdvice(a);
        // Until the user has answered, the suggestions are the answers.
        const from = brief.settled ? brief : a;
        setAnswers(
          (now) =>
            now ?? { duration_s: from.duration_s, material: from.material, sound: from.sound, shape: from.shape, framing: from.framing, about: brief.about },
        );
      })
      .catch(toast.error);
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, described]);

  if (!advice || !answers) {
    return (
      <div className="studio__center">
        <Spinner />
      </div>
    );
  }
  const set = (patch: Partial<Answers>) => setAnswers({ ...answers, ...patch });
  const lengths = [...new Set([...advice.lengths, answers.duration_s])].sort((a, b) => a - b);
  const strong = advice.strong_photos + advice.strong_videos;

  const make = async () => {
    setBusy(true);
    try {
      const told = await api.op(projectId, "update_brief", { ...answers, settled: true });
      useProject.getState().setView(projectId, told.view);
      if (answers.shape === "story") {
        // The editor takes a minute or two: the cut arrives with the job, and this card follows it.
        const { job: started } = await api.editStory(projectId);
        asked.current = started.id;
        // The job's own events may have arrived first: they are the newer news.
        if (!useJobs.getState().jobs[started.id]) useJobs.getState().upsert(started);
        return;
      }
      const res = await api.draftStory(projectId);
      useProject.getState().setView(projectId, res.view);
      onDone?.();
    } catch (err) {
      toast.error(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="brief">
      <header className="brief__head">
        <h1>What film should this be?</h1>
        <p>
          Five answers are enough for a first cut. Each comes with what the library suggests. Everything else you decide by watching
          and changing it.
        </p>
      </header>
      {advice.undescribed > 0 && (
        <div className="brief__warn">
          <Sparkles />
          <span>
            {advice.undescribed} {advice.undescribed === 1 ? "item is" : "items are"} not described yet, so scores are provisional and the
            cut will be rough.
          </span>
          <Button size="sm" onClick={() => navigate.stage("library")}>
            Go to the library
          </Button>
        </div>
      )}
      <Question
        title="How long?"
        reason={advice.reasons.length}
        options={lengths.map((n) => ({ value: n, label: spoken(n) }))}
        value={answers.duration_s}
        suggested={advice.duration_s}
        onChange={(duration_s) => set({ duration_s })}
      />
      <Question
        title="Made of what?"
        reason={advice.reasons.material}
        options={MATERIAL}
        value={answers.material}
        suggested={advice.material}
        onChange={(material) => set({ material })}
      />
      <Question
        title="Held which way?"
        reason={advice.reasons.framing}
        options={FRAMING}
        value={answers.framing}
        suggested={advice.framing}
        onChange={(framing) => set({ framing })}
      />
      <Question
        title="What sound?"
        reason={advice.reasons.sound}
        options={SOUND}
        value={answers.sound}
        suggested={advice.sound}
        onChange={(sound) => set({ sound })}
      />
      <Question
        title="In what shape?"
        reason={advice.reasons.shape}
        options={SHAPE}
        value={answers.shape}
        suggested={advice.shape}
        onChange={(shape) => set({ shape })}
      />
      {answers.shape === "story" && (
        <fieldset className="brief-q">
          <legend>Anything the editor should know?</legend>
          <p className="brief-q__reason">In your words, if you like: what matters, what to leave out, how it should open or end.</p>
          <textarea
            className="textarea brief__wish"
            rows={2}
            maxLength={600}
            placeholder="More of the days than the nights. Open on the toast."
            aria-label="What the editor should know"
            value={answers.about}
            onChange={(e) => set({ about: e.target.value })}
          />
        </fieldset>
      )}
      {job?.status === "failed" && !editing && <p className="brief__error">{job.error}</p>}
      <footer className="brief__foot">
        {editing ? (
          <div className="brief__job" role="status">
            <div className="brief__job-line">
              <span className="brief__job-text">{job.status === "queued" ? "Waiting for its turn" : job.message || "The editor is reading the footage"}</span>
              <IconButton label="Stop" size="sm" onClick={() => void api.cancelJob(job.id).catch(toast.error)}>
                <Square />
              </IconButton>
            </div>
            <Progress value={job.status === "running" ? job.progress : null} />
          </div>
        ) : (
          <span>
            {answers.shape === "story"
              ? `The editor reads the footage and proposes a film of about ${spoken(answers.duration_s)}. Nothing leaves this Mac.`
              : strong
                ? `The cut takes the best of ${strong} strong items, within ${spoken(answers.duration_s)}.`
                : "Nothing scores high yet: the cut takes what there is."}
            {replacing && " It replaces the cut there is now; Undo brings that one back."}
          </span>
        )}
        <Button variant="primary" size="lg" icon={<Clapperboard />} loading={busy || editing} disabled={editing} onClick={() => void make()}>
          {answers.shape === "story" ? (replacing ? "Ask the editor again" : "Ask the editor") : replacing ? "Make a new cut" : "Make a first cut"}
        </Button>
      </footer>
    </div>
  );
}
