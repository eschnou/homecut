/** Mirrors src/homecut/models.py: change them together. */

export type AssetKind = "photo" | "video" | "live" | "animation";
export type Pick = "keep" | "drop";
export type Step = "previews" | "look" | "speech" | "describe";
export type JobKind = "scan" | Step | "music" | "cut" | "render";
export type JobStatus = "queued" | "running" | "done" | "failed" | "cancelled";

export type Material = "mix_videos" | "mix_photos" | "photos" | "videos";
export type SoundPlan = "music_live" | "music" | "live" | "song";
/** story: the editor (the local model) reads the footage and chooses the chapters. */
export type Shape = "days" | "best" | "story";
/** landscape / portrait: only items shot that way, in a film of that shape. any: both, in a landscape film. */
export type Framing = "any" | "landscape" | "portrait";

export interface Brief {
  about: string;
  duration_s: number;
  language: string;
  utc_offset_min: number | null;
  notes: string;
  material: Material;
  sound: SoundPlan;
  shape: Shape;
  framing: Framing;
  /** The user has answered the brief; before that these are defaults. */
  settled: boolean;
}

export type TitlePlace = "center" | "bottom" | "bottom_left";
export type TitleOn = "picture" | "black";
/** How every title of the film looks. */
export interface TitleStyle {
  font: string;
  /** Height of the first line, in % of the picture's height. */
  size: number;
  bold: boolean;
  upper: boolean;
  color: string;
  place: TitlePlace;
  on: TitleOn;
  dim: number;
}
export interface FontInfo {
  name: string;
  kind: "plain" | "classic" | "hand";
}

/** One piece of the film: a photo held for a time, a part of a clip, or a title
 * (`title` set, no item: words on screen for a time). */
export interface Shot {
  id: string;
  /** Library item id; empty for a title. */
  asset: string;
  title: string | null;
  start: number;
  duration: number;
  sound: boolean;
  /** For a clip that is heard: how loud its own sound is. 1 in front of the music, around 0.4 under it. */
  level: number;
}
export interface Section {
  id: string;
  title: string;
  /** What the chapter does in the film, when an editor said so. */
  note: string;
  shots: Shot[];
}
export interface Story {
  /** The film in a sentence or two, when an editor said so. */
  idea: string;
  sections: Section[];
}

/** What the library suggests for the brief, with a reason per question. */
export interface BriefAdvice {
  duration_s: number;
  material: Material;
  sound: SoundPlan;
  shape: Shape;
  framing: Framing;
  reasons: Record<"length" | "material" | "sound" | "shape" | "framing", string>;
  lengths: number[];
  strong_photos: number;
  strong_videos: number;
  days: number;
  undescribed: number;
}

export interface Source {
  id: string;
  path: string;
  added_at: number;
}

export interface Mark {
  pick: Pick | null;
  note: string;
}

/** How the film sounds: the music asked for, the take in use, and the levels. */
export interface Sound {
  /** How the music should sound. Empty: the suggestion is used. */
  prompt: string;
  /** Beats a minute; null: the music model decides. */
  bpm: number | null;
  /** The take of music the film uses; null: no music. */
  track: string | null;
  music_level: number;
  live_level: number;
  /** What is left of the music while a clip's own sound is heard, 0 to 1. */
  duck: number;
}

/** One take of music made for the film. */
/** The film made into a file, kept in the film's `exports` folder. */
export interface Export {
  id: string;
  created_at: number;
  file: string;
  width: number;
  height: number;
  fps: number;
  duration_s: number;
  size_bytes: number;
  /** The film's `updated_at` when it was made: later than this, the film has changed since. */
  film_at: number;
}

export interface Track {
  id: string;
  created_at: number;
  /** For music the user brought in: the file's name. Empty for a take made here. */
  name: string;
  prompt: string;
  seed: number;
  asked_s: number;
  duration_s: number;
  bpm: number | null;
  key: string | null;
  beats_per_bar: number;
  beats: number[];
  /** sound: heard in the music. plan: an even grid at the planned tempo. none: no beat. */
  beats_from: "sound" | "plan" | "none";
  engine: string;
}

export interface Mood {
  id: string;
  label: string;
  prompt: string;
  bpm: number;
}

export interface SoundAdvice {
  mood: string;
  prompt: string;
  bpm: number;
  reason: string;
  moods: Mood[];
  film_s: number;
  music_s: number;
  clips: number;
  heard: number;
  /** Of those heard, how many are in front of the music. */
  front: number;
  heard_suggested: number;
  front_suggested: number;
  /** Whether every clip's sound is as the brief's plan would have it. */
  as_suggested: boolean;
  live_reason: string;
}

/** How loud a sound is over time, for the timeline to draw: a take of music, or a clip's own sound. */
export interface Peaks {
  v: number;
  /** Readings a second. */
  rate: number;
  duration_s: number;
  /** The loudest sample of each part, 0 to 1 of full scale. */
  peaks: number[];
}

export interface BeatState {
  cuts: number;
  on_beat: number;
  would_move: number;
  bpm: number | null;
  beats_from: Track["beats_from"];
}

export interface Film {
  version: number;
  id: string;
  title: string;
  created_at: number;
  updated_at: number;
  brief: Brief;
  sources: Source[];
  marks: Record<string, Mark>;
  story: Story | null;
  titles: TitleStyle;
  sound: Sound;
}

export interface Media {
  v: number;
  thumb: string;
  preview: string;
  proxy: string | null;
  sheet: string | null;
  sheet_times: number[];
}

export interface Look {
  brightness: number;
  night: boolean;
  sharpness: number | null;
  dhash: string | null;
  move: number | null;
  mean: number | null;
  drift: number | null;
  steadiness: "fixed" | "steady" | "moving" | null;
}

export interface Segment {
  start: number;
  end: number;
  text: string;
}

export interface Speech {
  language: string;
  segments: Segment[];
  text: string;
  /** A steady beat runs through the clip: music is playing. */
  music: boolean;
  beat: number;
  tempo: number | null;
}

export interface Describe {
  model: string;
  caption: string;
  tags: string[];
  people: number;
  shot: string;
  setting: string;
  issues: string[];
  interest: number;
  reason: string;
}

export interface Asset {
  id: string;
  label: string;
  kind: AssetKind;
  path: string;
  name: string;
  source: string;
  size_bytes: number;
  device: string;
  taken_at: string | null;
  time_from: "exif" | "name" | "container" | "file";
  time_precision: "second" | "day" | "guess";
  day: string | null;
  width: number;
  height: number;
  orientation: "landscape" | "portrait" | "square";
  duration_s: number | null;
  fps: number | null;
  codec: string;
  hdr: boolean;
  has_audio: boolean;
  gps: [number, number] | null;
  pair: string | null;
  motion_photo: boolean;
  edited: boolean;
  group: string | null;
  group_size: number;
  group_best: boolean;
  media: Media | null;
  look: Look | null;
  speech: Speech | null;
  describe: Describe | null;
  errors: Partial<Record<Step, string>>;
  // view
  score: number;
  score_parts: [string, number][];
  pick: Pick | null;
  note: string;
  /** Somebody speaks in it (as opposed to a song playing). */
  speaks: boolean;
  todo: Step[];
}

export interface StepStatus {
  step: Step;
  total: number;
  done: number;
  failed: number;
}

export interface LibraryStats {
  total: number;
  photos: number;
  videos: number;
  video_s: number;
  days: string[];
  steps: StepStatus[];
  scanned_at: number | null;
  utc_offset_min: number;
  offset_from: string;
  missing_sources: string[];
}

export interface ProjectView {
  film: Film;
  stats: LibraryStats;
  tracks: Track[];
  /** The film as files made so far, oldest first. */
  exports: Export[];
  can_undo: boolean;
  can_redo: boolean;
}

export interface ProjectSummary {
  id: string;
  title: string;
  updated_at: number;
  sources: string[];
  total: number;
  photos: number;
  videos: number;
  cover: string | null;
}

export interface Job {
  id: string;
  project_id: string;
  kind: JobKind;
  label: string;
  status: JobStatus;
  progress: number;
  message: string;
  eta_s: number | null;
  error: string | null;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
}

export interface Health {
  ok: boolean;
  detail: string;
  asleep?: boolean;
}

export interface SystemInfo {
  version: string;
  engine: "real" | "mock";
  home: string;
  llm: Health & { model: string | null; base_url: string; vision: boolean };
  speech: Health;
  ffmpeg: Health;
}

export interface OpArgs {
  rename_film: { title: string };
  update_brief: Partial<Brief>;
  add_source: { path: string };
  remove_source: { id: string };
  mark: { ids: string[]; pick?: Pick | "none"; note?: string };
  clear_story: Record<string, never>;
  remove_shots: { ids: string[] };
  update_shot: { id: string; start?: number; duration?: number; sound?: boolean; level?: number; asset?: string; title?: string };
  add_title: { text: string; before?: string | null; after?: string | null; section?: string | null; duration?: number };
  update_titles: Partial<TitleStyle>;
  join_section: { id: string };
  split_section: { shot: string; title?: string };
  move_shot: { id: string; before?: string | null; section?: string | null };
  add_shot: { asset: string; after?: string | null; before?: string | null; section?: string | null; duration?: number };
  rename_section: { id: string; title: string };
  update_shots: { shots: { id: string; start?: number; duration?: number; sound?: boolean; level?: number }[]; why?: string };
  update_sound: { prompt?: string; bpm?: number | null; music_level?: number; live_level?: number; duck?: number };
  choose_track: { id: string | null };
}
export type OpName = keyof OpArgs;

export interface OpResponse {
  view: ProjectView;
  summary: string;
  data: Record<string, unknown>;
}
