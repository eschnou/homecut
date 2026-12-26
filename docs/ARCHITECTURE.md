# Architecture

## The idea

A family film is made in stages: **Library** (know what you shot) → Story (choose and order) →
Sound → Export (the film as a file). An assistant on the right can do anything the UI can.
The Library and a first version of the Story exist today; the rest is to come.

Three rules:

1. **Nothing leaves the Mac.** The only network connection is to the local model server.
2. **Footage is only read.** Never renamed, moved, rewritten or copied into the film's folder.
3. **Intent and facts are separate documents.** What the user wants can be undone; what was
   measured can be thrown away and measured again.

## A film on disk

    ~/Movies/Homecut/<film id>/
      film.yaml        intent: title, brief, source folders, marks (keep/drop/note per item)
      history/         one revision per change, for undo and redo
      library.json     facts: one Asset per file (derived; delete it and it is rebuilt)
      cache/media/<asset id>/   thumb.jpg, preview.jpg, proxy.mp4, sheet.jpg, peaks.json
      sound/           the takes of music: <id>.flac, <id>.m4a, <id>.json, <id>.peaks.json
      exports/         the film as files: <Title>.mp4, and <id>.json beside each

`film.yaml` changes only through **ops** (`ops.py`): small named changes with validated
arguments (`mark`, `update_brief`, `add_source`, …). The UI posts them to `/api/projects/{id}/ops`;
the assistant will call the same ones as tools. Each op is one undo step.

An **Asset** has an id made from its content (size plus the first and last 256 KB), so a file
that is renamed or moved keeps its analysis, and a label people can say ("P043", "V012") that
never changes once given.

## The library pipeline

Five jobs, always in this order, one at a time (`jobs.py`, `pipeline.py`):

| step | what |
|---|---|
| `scan` | list the folders, read sizes, dates, devices, pair Live Photos, say which day each item belongs to |
| `previews` | small copies: 400 px thumb, 1600 px preview, 960 px proxy video, a sheet of frames |
| `look` | sharpness, brightness, a picture hash, camera movement of clips; groups repeated takes |
| `speech` | whisper on each clip with sound; whether music is playing (beat detection) |
| `describe` | the local language model looks at each item: caption, tags, people, issues, interest 1 to 5 |

Measured on one trip's folder (675 items, 47 min of video, M5 Pro): `scan` 5.5 s; one `describe`
request 4.0 s. The other steps took minutes each but were not timed.

The first four run by themselves when a folder is added. `describe` is started by the user,
because it needs the language model (27 GB). It skips what will not be shown: weaker takes of
the same picture and the clips of Live Photos. Every step is resumable and only does what is
missing; a version number per step (`MEDIA_V`, `LOOK_V`, `SPEECH_V`, `DESCRIBE_V`) redoes it
after its method changes.

### Time

Phones disagree about time. Order of trust: EXIF local time of photos; file names (`PXL_…` is
UTC, `20260613_183000` is local, WhatsApp names give the day only); the video container (UTC).
The film's distance from UTC is taken from the photos' EXIF and applied to everything in UTC.
A "day" starts at 5 in the morning, so a night out stays in one day.

### Speech is not the same as words

Whisper writes down a song as readily as a sentence, and invents sign-offs over noise ("We'll
be right back"). Three filters: known inventions and loops are dropped (`speech.is_junk`);
a steady beat marks the clip as music (`speech.beat_strength`); and `library.speaks` decides
whether someone of the family speaks: if the film says which language they speak, by the
language whisper detected; otherwise by the absence of music. On the test folder this
is only partly reliable without the language set (see "Known limits").

### Score

`scoring.py`: a sum of named parts the UI shows as is ("interest 4 of 5: …", "another take of
the same picture", "someone speaks"). A kept item is 100, a dropped one 0. No hidden weights.

## Backend and web

- `pipeline.Studio` is the one object behind the API: projects, ops, undo, jobs, files.
- `events.py`: one server-sent-events stream (`/api/events`) carries `job`, `project`,
  `assets` (changed items, sent at most once a second) and `library` (reload everything).
- Web: React 19, zustand stores (`state/`), one feature folder per stage (`features/library`).
  The grid shows thumbs, plays the proxy on hover; the inspector shows everything known about
  one item. Keys: arrows move, K keeps, X drops, Space plays.
- Starting: `scripts/start.sh` (or `Homecut.command` in the Finder) installs what is
  missing, builds the page when its sources are newer than the build, and runs
  `homecut start`, which serves on 8770 and opens the browser; when the app already
  answers there, it only opens the page. `homecut doctor` says what is installed.
- `engine: mock` (tests, UI work) replaces the speech and language models with placeholders;
  small copies and measurements are still real (they only need ffmpeg).

## Known limits

- Thresholds for "fixed camera", "steady" and "same picture" come from two trips' footage;
  they are not tuned.
- Without the spoken language set, about 7 of the 9 clips marked "someone speaks" are
  songs the beat detector missed (people singing along, music with no drums).
- Pixel motion photos are flagged but the clip inside them is not extracted yet.
- HDR video is flagged; nothing converts it yet (this ffmpeg build has no zscale).
- Descriptions and scores were read over one library (548 items); their quality on other
  kinds of footage is unknown.

## The story

`film.yaml` holds the cut as `story`: chapters (`sections`), each a list of shots
`{asset, start, duration, sound}`. A photo is held for `duration`; a clip plays from `start`.
A title is a shot too: `{title, duration}` with no item. A chapter is a row on the board and
its name is only a label there; what the film shows is the title shots.

**Which day** (`ingest.settle_days`): a night out belongs to the evening it began in. Items
that follow each other without a pause are one outing and take the day it started on (the
clock rule, a day starts at five, only decides where an outing starts). A pause is three
hours; past five in the morning one hour is enough, so that someone up early starts a new
day; nothing reaches past noon. Before this a club night that ran until half past six got
the next day's name in the middle of it.

**The brief** (`story.advice`, the card in the Story stage) asks the five things that cannot be
guessed: length, material (photos lead, clips lead, only one of them), framing (landscape only,
portrait only, or mixed), sound, and shape (day by day, best moments, or as a story: see "The editor"). Each question shows
what the library suggests and why, computed from counts ("104 strong photos and 20 strong
clips"). Nothing else is asked before a first cut. Portrait only makes an upright film.

**The first cut** (`story.first_cut`) is arithmetic, so it is instant, repeatable and
explainable: time per day by the square root of its strong items, a share of each day for
clips according to the material, the best scored items first, no two shots of the same
moment (close in time, or photos that look alike), clips trimmed to where someone speaks or
to a third of the way in. Kept items always get in; dropped ones never do.

**The editor** (`agent/editor.py`, shape "As a story", job `cut`, `POST /story/edit`): the
language model proposes the cut the way a person would, and decides what only a reader of
the footage can decide: what the film is, which moments carry it, what its chapters are
(parts of the story, not the calendar), their names and which of them open with a title.

- It reads a map, not six hundred items. `moments.find` groups the usable items into
  moments with no model (same day, no pause of 20 minutes, or 5 minutes and another place):
  52 for the 343 landscape items of the test film. The first message is the brief, what the
  user wrote for the editor (`brief.about`) and the map: each moment with its time, counts,
  best score, what it shows, and its best photo and best clip.
- Its tools only read: `open_moments` (the items of up to 8 moments), `search` (words in
  captions, tags, places, speech), `look` (it sees up to 4 pictures; only with a model that
  sees), and `propose_cut {title, idea, chapters: [{name, title, why, items}]}`.
- `story.compose` turns a plan into a cut with the first cut's arithmetic (how long a shot
  is, which part of a clip, what is heard) and answers what is wrong. **Problems** refuse the
  plan: an item that does not exist, is used twice or cannot be used, a kept item left out,
  a length more than 12 % off, the wrong material. **Weaknesses** hold it back, each kind at
  most twice, and said again they are taken as meant: items out of the order of time (the
  first picture is free), a chapter spanning more than ten hours, clips under 45 % of a
  clips-lead film, look-alike photos, and good items in moments the plan uses but the editor
  never opened. At most 7 proposals and 30 rounds.
- Only an accepted plan changes the film: one `set_story` (one undo step) that also stores
  the film's `idea` and each chapter's `note` (why it is there), shown on the board. A plan
  that never holds fails the job and leaves the film as it was.
- Measured on the test film (3 minutes asked): Qwen4 35B 93 to 108 s after loading, 8 or 9
  tool calls, 7 chapters named from what the footage shows; Inkling 2 Mini 61 to 135 s,
  plainer names ("Sunday night"). Every tool call of both was well
  formed. Neither used `look`. The mock engine has no editor: the first cut stands in.
- Memory: the conversation needs room on top of the loaded model, so the job asks for
  `llm.need_gb + llm.editor_room_gb` (27 + 4 GB) before it starts the server; with less the
  server loads and then refuses every request.

**Changing it**: `set_story`, `remove_shots`, `update_shot`, `move_shot`, `add_shot`,
`add_title`, `rename_section`, `join_section`, `split_section`. The studio checks every op against the library (unknown items are refused,
trims are held inside the clip). A new cut is one undo step. On the board every shot has a ×,
shots are dragged to reorder, and a library panel sits beside it: drag an item onto the board
to add it where it is dropped (double-click only looks at it, large; it adds nothing), drag a shot
onto the panel to take it out (`web/src/features/story/{Board,Bin}.tsx`, `drag.ts`). The
same film can be worked on over time instead: see "The timeline". For a
clip, the panel on the right shows the whole clip with its in and out marks (`Trim.tsx`): drag
a mark and the screen shows the frame under it; letting go is one `update_shot`.

**Titles**: the first cut opens each day with its name as a title shot. A title is moved, removed and timed like any shot (the same ×,
drag, Delete, `[` `]`), its words are changed with `update_shot {title}`; the first line is
the large one, the others go under it, smaller. `add_title` puts one anywhere (T on the
board, the shot's menu, or the button in a chapter's header). How titles look belongs to
the film, one look for all (`Film.titles`, op `update_titles`): font, size in % of the
picture's height, bold, capitals, colour, place (centre, bottom, corner), and where the
words are (`titles.on`). `picture`, the usual: over the shot that follows *while it plays*,
darkened a little for as long as they are up. Such a title takes no time of its own: the
film's time is `Story.run(on)` / `Story.duration(on)` on one side and `buildTimeline(…, on)`
on the other, the same rule in both (its length is how long the words stay, across a cut if
need be, until the next title at the latest; it makes no cut, so cutting on the beat leaves
it alone). `black`, or a title with no shot after it: a card of its own, which takes its
length. On the page a title over a shot has no time for the clock to fall in: it is picked
by index (`seekShot`), shown on the shot it opens, and left as soon as the film plays. The fonts are those
macOS ships (`titles.py`, `GET /api/fonts`): the page shows them by name, the export
draw them from the file, nothing is downloaded. A film written before titles were shots
(`version: 1`) showed each chapter's name over its first shot; on reading it, each named
chapter gets that name as a title shot (`store._titles_become_shots`).

**Playing it** (`web/src/features/story`): the film's clock runs on the wall clock
(`clock.ts`); photos move slowly, clips follow the clock and are put back if they drift, the
next shot loads while the current one plays. The film's music plays under it (see below).

**A shot's menu** (right-click, or the two buttons in the panel): Replace proposes other
takes of the same picture, then what was shot at the same moment, then what shows the same
things (shared tags and setting); Add more proposes what else was shot around that moment.
Both are counted in the page from the library (`suggest.ts`), and both only offer what fits
a landscape-only or portrait-only film.

## The sound

`film.yaml` holds the intent (`Film.sound`): how the music should sound, its tempo, which
take the film uses, and three levels. The takes themselves are facts on disk, like the
library: `sound/<id>.flac` (what the export uses), `<id>.m4a` (what the page plays) and
`<id>.json` (`Track`: length, tempo, key, where each beat falls). The view carries them.

- **What music** (`sound.advice`): six moods, each a description written the way the music
  model's guide asks (genre, instruments, mood, mix) with a tempo. The suggestion is the mood
  whose words appear in the most shots' tags and settings, and says so ("30 of 42 shots show
  a party, a concert or a club"). The user edits the text freely. Always instrumental.
- **Making it** (`music.py`, job `music`): ACE Music V1 Flash through its own local service
  (127.0.0.1:23765). The app starts the service when needed and
  shuts down only a service it started. It refuses to start when less than
  `music.need_gb` is free. Length: the cut plus two seconds, 15 s to 10 min. Measured on an
  M5 Pro: a 30 s piece in 42 s from a cold start (25 s of that is the service loading).
  `HOMECUT_ENGINE=mock` writes a click track with ffmpeg instead.
- **Beats** (`sound.find_beats`): onsets 100 times a second, the tempo from their
  autocorrelation near the tempo the model planned, then each beat placed by dynamic
  programming so the grid follows the music. When no beat is clear the planned tempo gives
  an even grid, and the track says so (`beats_from`).
- **Cuts on the beat** (`sound.on_the_beat`): every cut goes to the beat nearest its own
  place, so none moves more than half a beat and the film keeps its length. One
  `update_shots` op, one undo step.
- **Which clips are heard, and how loud** (`story.live_level`): a clip's own sound is not
  all or nothing. A shot has `sound` (heard at all) and `level` (1 in front of the music,
  around 0.4 under it; `LIVE_FRONT`, `LIVE_UNDER`). Under "music and live moments",
  somebody speaking comes in front, the sound of a place (sea, street, crowd) stays under
  the music, and a clip with music playing where it was shot is silent: two musics at once
  are never pleasant. The first cut and every added shot follow it; the Sound stage offers
  to apply it to an existing cut (`live_changes`, one `update_shots`). Each shot is set by
  hand with three choices, Silent / Under / In front (`LiveSound.tsx`, the M key goes round).
- **Music of one's own** (`Studio.import_track`, `POST /api/projects/{id}/sound/tracks?name=`,
  the body is the file): an mp3 or any other music file, dropped anywhere on the Sound
  stage or picked with the button there. It goes from the page to the app on this Mac and
  nowhere else; it is kept as the takes are (FLAC without tags or cover, plus the small
  copy), its beats are found, and it becomes the film's music (one `choose_track`, one
  undo step). It is a take like the others, shown under its file name (`Track.name`), so
  cutting on the beat works on it. Its length is its own: shorter than the film, the end
  is silent and the page says so; longer, it fades out with the last shot.
- **The mix, heard live** (`Player.tsx`, `Music`): the track follows the film's clock and
  fades over the last two seconds. Under a clip in front it goes down to `duck`; under a
  lower one less, in proportion (`1 - (1 - duck) × level`), so a clip under the music hardly
  moves it. A clip's own sound is eased in and out over 0.15 s at its cuts.

Known limits: bars (the first beat of four) are not found, only beats.

## The timeline

The film over time on one scale (`web/src/features/timeline`). The studio docks it
(`TimelineDock`) at the foot of the Story and Sound stages, the whole width of the window,
so it is the same thing in the same place wherever the film is cut or scored, and keeps its
zoom and place from one to the other; a button folds it down to its bar (remembered in the
browser for each stage, not in the film). In Story the cut is on the page once: unfolded,
the timeline takes the board's place and the player the room; folded, the board is back (the
board is for choosing and ordering, a chapter at a time, with the editor's notes; the
timeline for timing). It adds no state to the film and no op: it
draws `buildTimeline`'s entries, follows the film's clock (`usePlayer`), and every drag is
one of the ops that already exist, so one step to undo.

- **Lanes**, top to bottom: the ruler (press and drag to move through the film), the
  chapters, the titles (each for as long as its words stay, so a title over a shot has a
  place here that it has not in time), the shots (everything that takes time: photos, clips,
  title cards), the clips' own sound (bright in front of the music, dim under it, hollow when
  silent) and the music: as it is, faint, and as the film hears it (`geometry.musicGain`: the
  player's and the export's numbers, down under a clip in front, out over the last two
  seconds), its beats, hatching where the film runs on after it, and every cut, marked in the
  music's colour when it falls on a beat (`ON_BEAT_S`, as `sound.cuts_on_beat`).
- **A cut is dragged** by either edge of a shot; it belongs to the shot in front of it.
  *Roll* (the default): the cut moves between its two shots, the second one's in mark moves
  with it, and the film keeps its length, so everything after stays with the music
  (`geometry.roll`). *Ripple*: the shot in front changes length and everything after moves
  (`geometry.ripple`); the last cut always ripples. Shift gives the other one for a drag.
  Both hold a shot between half a second and the end of its clip. Near a beat (9 px) the cut
  goes onto it, else onto the playhead when that is near; Alt lets it go anywhere. One
  `update_shots`.
- **A shot is dragged** to where its middle falls among the others: one `move_shot`. It
  goes in front of the titles that lie over the shot it lands before (`geometry.opens`):
  they stay with their shot. A library item dragged in from the panel lands the same way
  (`add_shot`).
- **While a drag lasts** nothing is sent: the lanes draw `withDraft(story, draft)`, the story
  as the op would leave it, and a line through every lane shows where the cut is and how
  long the shots on either side become. Escape gives the drag up.
- **Scale**: the whole film fits by default; ⌘ and the wheel (or a pinch) zoom at the
  pointer, the wheel alone scrolls. Scrolling moves the lanes with one CSS variable and
  redraws the canvases, without a React render (`viewport.ts`); the playhead is moved the
  same way on every frame.
- **Waveforms** are facts, measured once and kept: `sound.peaks_of` gives the loudest
  sample of each fiftieth of a second, of full scale (`Peaks`). `GET …/sound/tracks/{id}/peaks`
  for a take (`sound/<id>.peaks.json`), `GET …/media/{asset}/peaks` for a clip's own sound,
  read from its small copy (`cache/media/<asset>/peaks.json`). Three are measured at once
  at most. The clips' lane draws the square root of the loudness, because phones record
  quietly.

Known limits: a clip shows its one picture side by side, not its frames; titles are only
picked on their lane, not dragged; how loud a clip is cannot be dragged; there are no
transitions, the cuts being hard on the page and in the export; bars are not known, so a
cut snaps to beats only.

## The film as a file

The fourth stage, Export (`render.py`, job kind `render`, `ExportStage.tsx`): the cut, the
titles and the sound as they are, made into one mp4 in the film's `exports` folder (H.264 and
AAC, 30 frames a second, 720p, 1080p or 2160p; upright when the brief says so). The page is
the reference: what `Player.tsx` shows and plays is what the file holds, and the numbers
(photos' slow move, titles' fade, how the music goes down under a clip) are the same on both
sides. It is made from the footage itself, not from the small copies the page plays.

- **The plan** (`render.plan`): the film in frames. Each shot that takes time is a `Piece`
  with its first and last frame (cuts are rounded to frames from the film's own clock, so
  nothing drifts) and the titles that lie on it; a title over a shot can run across a cut.
- **Pictures**: each piece becomes H.264 with exactly its frames. A photo or a title card is
  drawn here with Pillow, frame by frame, and piped to ffmpeg (the move is exact to a part
  of a pixel, which ffmpeg's own zoom is not); a clip is cut, fitted over itself blurred and
  given its titles by ffmpeg (a title is a PNG drawn by `title_image`, faded in the graph).
  Titles are drawn from the font's file with the page's own layout (`.title` in story.css).
  A photo is read the right way up and in standard colours (`media.upright`), for the page's
  small copies and for the film alike: a phone's photo is in wider colours (Display P3) and
  looks dull when its numbers are read as they are.
  All pieces share one encoder setting and have no B-frames, so they are joined byte for
  byte: nothing is encoded twice. Three pieces are drawn at once.
- **Sound** (`render.mix_sound`): the music with its level, down under the clips that are
  heard as far as each is in front, and out over the last two seconds; each heard clip at
  its level with soft edges; the sum eased under full scale. Mixed in numpy over files
  mapped from disk.
- **Files**: an `Export` record (`exports/<id>.json`) beside each film, listed in the
  project view; `film_at` is the film's `updated_at` when it was made, so the page can say
  that the film has changed since. A new one never replaces an older one. Stopping the job
  kills ffmpeg and clears the pieces (`cache/render/<job id>`).

Measured on the test film (2:47, 46 shots, 21 of them clips): 73 seconds for 1080p, 218 MB.

Known limits: clips shot in HDR are not tone-mapped (this ffmpeg has no `zscale`): they would
come out flat, and none was in the footage tried. Cuts are hard cuts, as on the page. The
frame rate is 30 whatever the footage has.

## Next

The assistant
panel, which calls the same ops and can reuse the editor's desk (map, tools, `compose`) to
rework a cut in conversation.
