import clsx from "clsx";
import { AudioLines, Check, Clapperboard, Music2, Pause, Play, Trash2, Upload, Volume2, VolumeX, Wand2, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, trackUrl } from "@/api/client";
import type { BeatState, Job, SoundAdvice, Track } from "@/api/types";
import { isTyping } from "@/app/Studio";
import { clock, eta } from "@/lib/format";
import { isActive, useJobs } from "@/state/jobs";
import { useProject } from "@/state/project";
import { navigate } from "@/state/route";
import { toast } from "@/state/toasts";
import { Button, ConfirmModal, DraftInput, DraftTextArea, EmptyState, IconButton, Kbd, Progress, Slider, Spinner } from "@/ui";
import { usePlayer } from "../story/clock";
import { useBoard } from "../story/drag";
import { Player } from "../story/Player";
import { LIVE_NAME, LiveSound, liveArgs, liveOf, nextLive } from "../story/LiveSound";
import { buildTimeline, type Entry, filmLength, totalOf } from "../story/timeline";
import "../story/story.css";
import "./sound.css";

const percent = (v: number) => `${Math.round(v * 100)}%`;

/** The latest music job of this film, running or finished. */
function useMusicJob(projectId: string): Job | null {
  return useJobs((s) => {
    const mine = Object.values(s.jobs).filter((j) => j.project_id === projectId && j.kind === "music");
    return mine.sort((a, b) => b.created_at - a.created_at)[0] ?? null;
  });
}

const OWN_MUSIC = "audio/*,.mp3,.m4a,.aac,.wav,.flac,.aif,.aiff,.ogg,.opus";

/** Music of the user's own, brought in as a take. `bringing`: the file on its way. */
function useOwnMusic(projectId: string) {
  const setView = useProject((s) => s.setView);
  const [bringing, setBringing] = useState<string | null>(null);
  const bring = async (file: File | undefined) => {
    if (!file || bringing) return;
    setBringing(file.name);
    try {
      setView(projectId, await api.importTrack(projectId, file));
      toast.ok(`"${file.name}" is the film's music now.`);
    } catch (err) {
      toast.error(err);
    } finally {
      setBringing(null);
    }
  };
  return { bringing, bring };
}

function MusicCard({ projectId, advice, own }: { projectId: string; advice: SoundAdvice; own: ReturnType<typeof useOwnMusic> }) {
  const picker = useRef<HTMLInputElement>(null);
  const sound = useProject((s) => s.view!.film.sound);
  const tracks = useProject((s) => s.view!.tracks);
  const op = useProject((s) => s.op);
  const job = useMusicJob(projectId);
  const busy = !!job && isActive(job);
  const [asking, setAsking] = useState(false);
  const prompt = sound.prompt || advice.prompt;
  const mood = advice.moods.find((m) => m.prompt === prompt)?.id ?? null;
  const failed = job?.status === "failed" && !tracks.some((t) => t.created_at > job.created_at) ? job.error : null;

  const make = async () => {
    setAsking(true);
    try {
      if (!sound.prompt) await op("update_sound", { prompt: advice.prompt, bpm: advice.bpm }); // what is made is what is written down
      await api.makeMusic(projectId);
    } catch (err) {
      toast.error(err);
    } finally {
      setAsking(false);
    }
  };

  return (
    <section className="snd-card">
      <h2>
        <Music2 /> The music
      </h2>
      <p className="snd-card__why">{advice.reason}</p>
      <div className="snd-moods">
        {advice.moods.map((m) => (
          <button key={m.id} type="button" className="chip" aria-pressed={m.id === mood} title={m.prompt} onClick={() => void op("update_sound", { prompt: m.prompt, bpm: m.bpm })}>
            {m.label}
            {m.id === advice.mood && <span className="snd-moods__tag">suggested</span>}
          </button>
        ))}
      </div>
      <DraftTextArea
        value={prompt}
        minRows={4}
        maxRows={9}
        aria-label="How the music should sound"
        placeholder="Genre, instruments, mood, how it builds…"
        onCommit={(next) => next.trim() !== prompt && void op("update_sound", { prompt: next.trim() })}
      />
      <div className="snd-row">
        <span className="snd-row__name">Tempo</span>
        <DraftInput
          className="snd-bpm mono"
          value={sound.prompt ? (sound.bpm?.toString() ?? "") : String(advice.bpm)}
          placeholder="auto"
          inputMode="numeric"
          aria-label="Beats a minute"
          onCommit={(text) => {
            const n = Math.round(Number(text));
            const bpm = text.trim() && Number.isFinite(n) ? Math.max(50, Math.min(200, n)) : null;
            void op("update_sound", sound.prompt ? { bpm } : { prompt: advice.prompt, bpm });
          }}
        />
        <span className="snd-row__hint">beats a minute; empty lets the model decide</span>
      </div>
      {busy ? (
        <div className="snd-job" role="status">
          <div className="snd-job__line">
            <Spinner />
            <span>{job.status === "queued" ? "Waiting for its turn" : job.message || "Making the music"}</span>
            <span className="grow" />
            {job.eta_s != null && job.eta_s > 3 && <span className="mono snd-job__eta">{eta(job.eta_s)}</span>}
            <IconButton label="Stop" size="sm" onClick={() => void api.cancelJob(job.id).catch(toast.error)}>
              <X />
            </IconButton>
          </div>
          <Progress value={job.status === "running" ? job.progress : null} />
        </div>
      ) : (
        <div className="snd-make">
          <Button variant="primary" icon={<Wand2 />} loading={asking} onClick={() => void make()}>
            {tracks.length ? "Make another take" : "Make the music"}
          </Button>
          <span className="snd-row__hint">
            {clock(advice.music_s)} of music for a film of {clock(advice.film_s)}, made on this Mac. Instrumental.
          </span>
        </div>
      )}
      {failed && <p className="snd-error selectable">{failed}</p>}
      <div className="snd-make snd-own">
        <Button icon={<Upload />} loading={!!own.bringing} onClick={() => picker.current?.click()}>
          Use music of my own
        </Button>
        <span className="snd-row__hint">{own.bringing ? `Bringing in ${own.bringing}: finding its beats` : "An mp3 or any other music file. Or drop it anywhere on this page. It stays on this Mac."}</span>
        <input
          ref={picker}
          type="file"
          accept={OWN_MUSIC}
          hidden
          onChange={(e) => {
            void own.bring(e.target.files?.[0]);
            e.target.value = ""; // the same file can be chosen again
          }}
        />
      </div>
    </section>
  );
}

function Takes({ projectId }: { projectId: string }) {
  const tracks = useProject((s) => s.view!.tracks);
  const chosen = useProject((s) => s.view!.film.sound.track);
  const story = useProject((s) => s.view!.film.story);
  const titlesOn = useProject((s) => s.view!.film.titles.on);
  const filmS = useMemo(() => filmLength(story, titlesOn), [story, titlesOn]);
  const op = useProject((s) => s.op);
  const setView = useProject((s) => s.setView);
  const listening = useBoard((s) => s.listening);
  const [removing, setRemoving] = useState<Track | null>(null);
  const audio = useRef<HTMLAudioElement>(null);

  useEffect(() => () => useBoard.setState({ listening: null }), []);
  const listen = (id: string) => {
    const now = listening === id ? null : id;
    if (now) usePlayer.getState().pause();
    useBoard.setState({ listening: now });
  };
  useEffect(() => {
    const a = audio.current;
    if (!a) return;
    if (listening) void a.play().catch(() => undefined);
    else a.pause();
  }, [listening]);

  if (!tracks.length) return null;
  return (
    <section className="snd-card">
      <h2>
        <AudioLines /> Takes
      </h2>
      <ul className="snd-takes">
        {tracks.map((t, i) => {
          const on = t.id === chosen;
          const short = filmS - t.duration_s;
          return (
            <li key={t.id} className={clsx("snd-take", on && "snd-take--on")} data-track={t.id}>
              <IconButton label={listening === t.id ? "Stop listening" : "Listen to this take on its own"} size="sm" onClick={() => listen(t.id)}>
                {listening === t.id ? <Pause /> : <Play />}
              </IconButton>
              <button type="button" className="snd-take__main" title={t.name ? "Music of your own" : t.prompt} onClick={() => !on && void op("choose_track", { id: t.id })}>
                <span className="snd-take__name">
                  {t.name || `Take ${i + 1}`}
                  {on && (
                    <span className="snd-take__on">
                      <Check /> in the film
                    </span>
                  )}
                </span>
                <span className="snd-take__facts mono">
                  {clock(t.duration_s)}
                  {t.bpm ? ` · ${Math.round(t.bpm)} bpm` : ""}
                  {t.key ? ` · ${t.key}` : ""}
                </span>
                {on && short > 1 && (
                  <span className="snd-take__warn">
                    {Math.round(short)} s shorter than the film now: the end is silent.{t.name ? "" : " Make another take."}
                  </span>
                )}
                {on && short < -5 && <span className="snd-take__note">{clock(-short)} longer than the film: it fades out with the last shot.</span>}
              </button>
              <IconButton label="Delete this take" size="sm" onClick={() => setRemoving(t)}>
                <Trash2 />
              </IconButton>
            </li>
          );
        })}
      </ul>
      {chosen && (
        <Button size="sm" icon={<VolumeX />} onClick={() => void op("choose_track", { id: null })}>
          No music in the film
        </Button>
      )}
      {listening && <audio ref={audio} src={trackUrl(projectId, listening)} autoPlay onEnded={() => useBoard.setState({ listening: null })} />}
      {removing && (
        <ConfirmModal
          title="Delete this take?"
          confirmLabel="Delete"
          onClose={() => setRemoving(null)}
          onConfirm={async () => {
            const t = removing;
            setRemoving(null);
            if (listening === t.id) useBoard.setState({ listening: null });
            try {
              setView(projectId, await api.removeTrack(projectId, t.id));
            } catch (err) {
              toast.error(err);
            }
          }}
        >
          The music file is deleted from the film's folder. This cannot be undone.
        </ConfirmModal>
      )}
    </section>
  );
}

function MixCard({ projectId, advice, refresh }: { projectId: string; advice: SoundAdvice; refresh: () => void }) {
  const sound = useProject((s) => s.view!.film.sound);
  const story = useProject((s) => s.view!.film.story);
  const hasTrack = useProject((s) => !!s.view!.tracks.some((t) => t.id === s.view!.film.sound.track));
  const op = useProject((s) => s.op);
  const setView = useProject((s) => s.setView);
  const [beat, setBeat] = useState<BeatState | null>(null);

  useEffect(() => {
    let live = true;
    if (!hasTrack) return setBeat(null);
    api.beatState(projectId).then((b) => live && setBeat(b), () => live && setBeat(null));
    return () => {
      live = false;
    };
  }, [projectId, hasTrack, sound.track, story]);

  const run = async (call: () => Promise<{ view: Parameters<typeof setView>[1]; summary: string }>) => {
    try {
      const res = await call();
      setView(projectId, res.view);
      toast.ok(res.summary);
      refresh();
    } catch (err) {
      toast.error(err);
    }
  };

  return (
    <section className="snd-card">
      <h2>
        <Volume2 /> The mix
      </h2>
      <div className="snd-row">
        <span className="snd-row__name">Music</span>
        <Slider value={sound.music_level} format={percent} onCommit={(v) => void op("update_sound", { music_level: v })} />
      </div>
      <div className="snd-row">
        <span className="snd-row__name">Clips' own sound</span>
        <Slider value={sound.live_level} format={percent} onCommit={(v) => void op("update_sound", { live_level: v })} />
      </div>
      <div className="snd-row" title="How much of the music is left while a clip's own sound is in front. Under a clip that is only under the music, it barely moves">
        <span className="snd-row__name">Music under a voice</span>
        <Slider value={sound.duck} format={percent} onCommit={(v) => void op("update_sound", { duck: v })} />
      </div>

      <h3>Which clips are heard</h3>
      <p className="snd-card__why">
        {advice.heard} of {advice.clips} clips are heard now, {advice.front} of them in front of the music. {advice.live_reason}
      </p>
      {advice.clips > 0 && (
        <Button size="sm" icon={<Volume2 />} disabled={advice.as_suggested} onClick={() => void run(() => api.liveSound(projectId))}>
          {advice.as_suggested ? "As suggested" : `Set as suggested (${advice.front_suggested} in front, ${advice.heard_suggested - advice.front_suggested} under)`}
        </Button>
      )}

      <h3>Cuts on the beat</h3>
      {!hasTrack ? (
        <p className="snd-card__why">Once the film has music, its cuts can be moved onto the beats.</p>
      ) : !beat ? (
        <p className="snd-card__why">…</p>
      ) : (
        <>
          <p className="snd-card__why">
            {beat.on_beat} of {beat.cuts} cuts fall on a beat
            {beat.bpm ? ` (${Math.round(beat.bpm)} beats a minute)` : ""}.{" "}
            {beat.beats_from === "plan" && "No clear beat is heard in this take: an even grid at its planned tempo is used. "}
            {beat.beats_from === "none" && "This take has no beat to cut on. "}
            {beat.would_move > 0 && "Each cut moves by less than half a beat, and the film keeps its length."}
          </p>
          <Button size="sm" icon={<Clapperboard />} disabled={!beat.would_move} onClick={() => void run(() => api.cutOnTheBeat(projectId))}>
            {beat.would_move ? `Move ${beat.would_move} cuts onto the beat` : beat.on_beat < beat.cuts ? "No more cuts can be moved" : "Every cut is on a beat"}
          </Button>
        </>
      )}
    </section>
  );
}

/** The film as one strip: how long each shot is, and where a clip's own sound is heard. */
function Strip({ entries, current }: { entries: Entry[]; current: Entry | undefined }) {
  const total = totalOf(entries);
  const head = usePlayer((s) => (total ? Math.round((s.time / total) * 1000) / 10 : 0));
  const clip = current?.asset?.kind === "video" && current.asset.has_audio;
  return (
    <div className="strip">
      <div className="strip__bar">
        {entries.filter((e) => !e.over).map((e) => {
          const live = e.asset?.kind === "video" && e.asset.has_audio;
          return (
            <button
              key={e.shot.id}
              type="button"
              className={clsx("strip__shot", e.shot.title != null && "strip__shot--title", live && "strip__shot--clip", live && e.shot.sound && (liveOf(e.shot) === "front" ? "strip__shot--heard" : "strip__shot--under"), e === current && "strip__shot--on")}
              style={{ flexGrow: e.t1 - e.t0 }}
              data-shot={e.shot.id}
              title={`${e.shot.title ?? e.asset?.label ?? "?"}${live ? ` · ${LIVE_NAME[liveOf(e.shot)]}` : ""}`}
              onClick={() => usePlayer.getState().seekShot(e.index)}
            />
          );
        })}
        <span className="strip__head" style={{ left: `${head}%` }} />
      </div>
      <div className="strip__line">
        <span className="strip__key strip__key--heard" /> clip in front
        <span className="strip__key strip__key--under" /> under the music
        <span className="strip__key strip__key--clip" /> silent
        <span className="strip__key" /> photo
        <span className="grow" />
        {current && (
          <>
            <span className="mono strip__label">{current.shot.title != null ? "Title" : (current.asset?.label ?? "?")}</span>
            {clip ? (
              <LiveSound shot={current.shot} />
            ) : (
              <span className="strip__none">{current.shot.title != null ? "a title: no sound of its own" : current.asset?.kind === "photo" ? "a photo: no sound of its own" : "no sound of its own"}</span>
            )}
          </>
        )}
        <span className="strip__keys">
          <Kbd>Space</Kbd> play <Kbd>←</Kbd> <Kbd>→</Kbd> shots <Kbd>M</Kbd> its sound
        </span>
      </div>
    </div>
  );
}

const hasFiles = (e: { dataTransfer: DataTransfer }) => Array.from(e.dataTransfer.types).includes("Files");

export function SoundStage() {
  const projectId = useProject((s) => s.id)!;
  const film = useProject((s) => s.view!.film);
  const tracks = useProject((s) => s.view!.tracks);
  const assets = useProject((s) => s.assets);
  const op = useProject((s) => s.op);
  const entries = useMemo(() => buildTimeline(film.story, assets, film.titles.on), [film.story, assets, film.titles.on]);
  const index = usePlayer((s) => s.index);
  // Here a title over a shot is not a shot of its own: it has no time and no sound.
  const picked = entries[Math.min(index, entries.length - 1)];
  const current = picked?.over ? entries[picked.index + 1] : picked;
  const [advice, setAdvice] = useState<SoundAdvice | null>(null);
  const own = useOwnMusic(projectId);
  const [dropping, setDropping] = useState(false);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    usePlayer.getState().setBounds(entries.map((e) => e.t1));
  }, [entries]);
  useEffect(() => () => usePlayer.getState().pause(), []);
  useEffect(() => {
    let live = true;
    api.soundAdvice(projectId).then((a) => live && setAdvice(a), (err) => live && toast.error(err));
    return () => {
      live = false;
    };
  }, [projectId, film.story, film.brief.sound, tracks.length, tick]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || isTyping(e)) return;
      const p = usePlayer.getState();
      const on = entries[Math.min(p.index, entries.length - 1)];
      const at = on?.over ? entries[on.index + 1] : on;
      const step = (by: number) => {
        let i = (at?.index ?? 0) + by;
        while (entries[i]?.over) i += by;
        if (entries[i]) p.seekShot(i);
      };
      if (e.key === " ") p.toggle();
      else if (e.key === "ArrowLeft") step(-1);
      else if (e.key === "ArrowRight") step(1);
      else if (e.key.toLowerCase() === "m" && at?.asset?.kind === "video") void op("update_shot", { id: at.shot.id, ...liveArgs(nextLive(at.shot)) });
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [entries, op]);

  if (!film.story || !entries.length) {
    return (
      <EmptyState icon={<Music2 />} title="The sound comes after the cut" action={<Button onClick={() => navigate.stage("story")}>Go to the story</Button>}>
        Music is made to the length of the film, and its beats are where the cuts can fall. Make a first cut, then come back.
      </EmptyState>
    );
  }

  return (
    <div
      className="sound"
      onDragOver={(e) => {
        if (!hasFiles(e)) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = "copy";
        setDropping(true);
      }}
      onDragLeave={(e) => !e.currentTarget.contains(e.relatedTarget as Node | null) && setDropping(false)}
      onDrop={(e) => {
        if (!hasFiles(e)) return;
        e.preventDefault();
        setDropping(false);
        void own.bring(e.dataTransfer.files[0]);
      }}
    >
      {(dropping || own.bringing) && (
        <div className="sound__drop" role="status">
          {own.bringing ? <Spinner /> : <Upload />}
          <strong>{own.bringing ? `Bringing in ${own.bringing}` : "Drop your music here"}</strong>
          <span>{own.bringing ? "Finding its beats" : "It becomes the film's music. The file stays on this Mac."}</span>
        </div>
      )}
      <aside className="sound__side scroll-y">
        {advice ? (
          <>
            <MusicCard projectId={projectId} advice={advice} own={own} />
            <Takes projectId={projectId} />
            <MixCard projectId={projectId} advice={advice} refresh={() => setTick((n) => n + 1)} />
          </>
        ) : (
          <div className="sound__wait">
            <Spinner />
          </div>
        )}
      </aside>
      <div className="sound__main">
        <Player projectId={projectId} entries={entries} upright={film.brief.framing === "portrait"} />
        <Strip entries={entries} current={current} />
      </div>
    </div>
  );
}
