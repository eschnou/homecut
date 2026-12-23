# Homecut

Local-only app that turns a folder of family photos and videos into a film. Read
`docs/ARCHITECTURE.md` first: it is the contract.

- For a user: `scripts/start.sh` (builds the page if needed, starts, opens the browser). Check: `uv run homecut doctor`.
- Backend: `uv run homecut serve` (port 8770). Tests: `uv run pytest`. Lint: `uv run ruff check src tests`.
- Web: `cd web && npm run dev` (port 5174, proxies /api). Typecheck: `npm run typecheck`. Build: `npm run build`
  (the backend then serves it at 8770). Screenshots: `node web/scripts/shot.mjs out.png "#/p/<id>/library"`.
- `HOMECUT_ENGINE=mock` uses no speech or language model. Use it for UI work and tests, with
  `HOMECUT_HOME=<tmp dir>` so nothing touches real films in `~/Movies/Homecut`.
- Privacy is the point of the app: nothing leaves the Mac. No network call except to the local
  model servers (`127.0.0.1:8000` for language, `127.0.0.1:23765` for music). Do not add telemetry, CDNs, web fonts or cloud APIs.
- Footage folders are only read. Everything derived goes under the film's own folder.
- `film.yaml` (what the user wants) changes only through ops (`src/homecut/ops.py`); the UI and the
  future assistant share them. `library.json` (what was found in the footage) is derived and rebuildable.
- `models.py` and `web/src/api/types.ts` mirror each other: change them together.
- The export (`render.py`) must show and play what the page's player does: change the two together.
- Music comes from ACE Music's own local service (`127.0.0.1:23765`), started by the app when
  needed; `~/.homecut/config.yaml` says where its program is. The mock engine writes a click track.
- The language model takes about 27 GB and may be in use by other apps on the Mac:
  never start, stop or batch-load it without checking who is using it. The editor (`agent/editor.py`)
  needs about 31 GB free; test it on a copy of a film (`HOMECUT_HOME=<tmp dir>`), never on a real one.
