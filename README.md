<p align="center"><img src="docs/logo/logo.png" width="440" alt="Homecut"></p>

# Homecut

Turn a folder of family photos and videos into a film, on your own Mac.

You point it at a folder. It looks at everything in it, proposes a cut, makes music for it,
and renders one mp4 you can keep and share. You stay in charge at every step: every shot,
title and sound level can be changed by hand, and everything can be undone.

**Nothing leaves your Mac.** The models that listen, describe, edit and compose all run
locally. There is no account, no upload, no telemetry.

![The Story stage: the library on the left, the film playing with a title over a clip, and the cut as a timeline across the foot of the window](docs/screenshots/story.jpg)

*The Story stage. The chapters, their names and the notes beside them were proposed by the
local editor from what the footage shows. The family in these pictures does not exist: the
footage of this demo film was generated.*

## What it does

The app is a path of four stages, left to right:

1. **Library**: reads every photo and video in the folders you give it (the folders are only
   read, never changed). It measures sharpness and camera movement, groups repeated takes,
   listens for speech and music, and has a local language model describe and rate each
   item. You keep or drop with one key.
2. **Story**: a short brief (how long, photos or clips, which sound, which shape, upright or
   wide), each question with what your library suggests. Then a first cut that plays in the
   browser. Drag items in from the library, drag shots around, trim clips, add titles,
   on a timeline or on a board of chapters.
   Three shapes: day by day, best moments, or *as a story*, where a local model acts as
   editor: it reads the library, decides on chapters and proposes a cut.
3. **Sound**: music made for the film's length and mood, or a music file of your own
   dropped on the page. Each clip's own sound can be silent, under the music, or in front
   (the music then goes down under it). Cuts can be moved onto the beat.
4. **Export**: the film as one mp4 (720p, 1080p or 4K), drawn from the footage itself.

![The Sound stage, with the same timeline at its foot: chapters, titles, shots, each clip's own sound and the music with its beats](docs/screenshots/timeline.jpg)

*The timeline is the same in Story and in Sound, across the foot of the window: the film
over time with its sound. Drag a cut and it goes onto the beat; the marks in the music's
colour are cuts that fall on one. A button folds it away; in Story that brings back the
board, the cut a chapter at a time. The music in these pictures is a placeholder made for
the screenshots, not a take from the music model.*

![The Library stage: every photo and clip of the trip, day by day](docs/screenshots/library.jpg)

## What you need

- A Mac with Apple Silicon. The app itself is light; the local models are not (see below).
- [Homebrew](https://brew.sh), then:

      brew install uv ffmpeg node

That is enough to start: you can build a library, cut a film by hand or with the two
arithmetic shapes, use a music file of your own and export. Each local model adds one thing:

| For | Install | Memory it needs free | Without it |
|---|---|---|---|
| Hearing speech and music in clips | `brew install whisper.cpp`, and `ggml-large-v3-turbo.bin` in `~/.cache/whisper-cpp/` | little | Clips are not listened to |
| Describing and rating items; the editor ("As a story") | `brew install youssofal/mtplx/mtplx`, then `mtplx pull Youssofal/Qwen4-35B-A3B-MTPLX-Optimized-Speed` | about 27 GB (31 GB for the editor) | No descriptions, scores from measurements only, no editor |
| Making music | ACE Music V1 Flash, with the path of its `acemusic` program in the settings | about 6 GB | No music is made; your own music file still works |

`homecut doctor` (below) tells you what is there and what is missing.

## Start

Clone this repository, then from its folder:

    scripts/start.sh

Or double-click `Homecut.command` in the Finder.

The first start installs the app's own packages and builds the page, which takes a minute or
two and needs the network. After that it starts in a couple of seconds, works offline, and
opens `http://127.0.0.1:8770` in your browser. Leave the Terminal window open while you work;
Ctrl+C stops the app. Starting it twice does no harm: the second time only opens the page.

To check the installation:

    uv run homecut doctor

## Making a film

1. **New film**: give it the folder of photos and videos. The scan, small copies,
   measurements and listening start on their own. Describing is a separate button in the
   Library ("Describe"), because it loads the language model.
2. **Library**: arrows move, `K` keeps, `X` drops, `Space` plays. Kept items always go in the
   film; dropped ones never do.
3. **Story**: answer the brief and take the first cut. Click a shot to work on it, drag to
   reorder, `Delete` removes, `[` and `]` change its length, `T` adds a title, right-click
   offers a similar shot or more from the same moment. `⌘Z` undoes anything. The cut is shown
   as a **timeline** at the foot of the window (the same one as in Sound): the film over time
   with its sound. Drag a shot to move it, drag a cut to change it; near a beat of the music
   the cut goes onto it. The arrow at its right folds it away and brings the **board**: the
   same cut a chapter at a time, with the editor's notes.
4. **Sound**: pick a mood or describe the music, make a take (a couple of minutes), or drop an mp3.
   Set the mix. `M` on a clip goes round silent, under the music, in front.
5. **Export**: choose a size and make the film. A three-minute film in 1080p took 73 seconds
   on an M5 Pro with 48 GB of memory.

## About the local models

- The app starts the language model server itself when a step needs it, and refuses to
  when there is not enough free memory, instead of pushing the Mac into swap. It does not
  stop it afterwards: `mtplx stop --port 8000` gives the memory back.
- The music service is started for a take and shut down after it.
- If you already run a model server with vision that speaks the OpenAI API, point the app
  at it (`llm.base_url`, `llm.managed: false`) and it will leave starting and stopping to you.

## Where things are kept

    ~/Movies/Homecut/<film>/
      film.yaml      what you decided: the brief, the cut, titles, sound
      history/       every change, for undo
      library.json   what was found in the footage (rebuilt if deleted)
      cache/         small copies for the page
      sound/         the takes of music
      exports/       the finished films

Your footage stays where it is. Deleting a film's folder deletes the film and nothing else.

## Settings

`~/.homecut/config.yaml`, with the structure of `Settings` in `src/homecut/config.py`.
The ones most often needed:

```yaml
home: ~/Movies/Homecut
port: 8770
llm:
  start_command: [mtplx, serve, --model, Youssofal/Qwen4-35B-A3B-MTPLX-Optimized-Speed, --port, "8000", --yes]
  need_gb: 27
music:
  start_command: [/path/to/acemusic, service, start]
```

Or environment variables for one run: `HOMECUT_HOME`, `HOMECUT_PORT`,
`HOMECUT_ENGINE`, `HOMECUT_LLM_URL`, `HOMECUT_LLM_MODEL`, `HOMECUT_MUSIC_URL`.

## Limits of version 1

- macOS on Apple Silicon only.
- Clips shot in HDR are converted to SDR; the film itself is never HDR.
- Cuts are hard cuts; there are no cross-fades or other effects.
- The film is 30 frames a second, whatever the footage has.
- One look for all the titles of a film.
- There is no chat assistant yet: the editor proposes a whole cut, it does not converse.
- The numbers behind "steady", "same picture" and the scores were tuned on few trips.

## Development

    scripts/dev.sh            # backend (8770) and the page with hot reload (5174)
    scripts/dev.sh --mock     # the same without any model, on a scratch folder
    uv run pytest             # tests (they need ffmpeg, no model)
    uv run ruff check src tests
    cd web && npm run typecheck

`docs/ARCHITECTURE.md` describes how it is built: the film on disk, the library pipeline,
the story and the editor, the sound, the export. The backend is Python (FastAPI), the page
is React and TypeScript; rendering and listening are done by ffmpeg and whisper.cpp.

## License

MIT. See `LICENSE`.
