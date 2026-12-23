import clsx from "clsx";
import { Check, ChevronLeft, ChevronRight, Search } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { mediaUrl } from "@/api/client";
import type { Asset } from "@/api/types";
import { dayLabel } from "@/features/library/filters";
import { seconds } from "@/lib/format";
import { useProject } from "@/state/project";
import { IconButton, Modal, Segmented } from "@/ui";
import { usePlayer } from "./clock";
import { endDrag, useBoard } from "./drag";
import type { Entry } from "./timeline";

type Kind = "all" | "photo" | "video";
type Format = "all" | "landscape" | "portrait";
const PAGE = 90;

function BinTile({ projectId, asset, used }: { projectId: string; asset: Asset; used: number }) {
  const lifted = useBoard((s) => s.dragging?.kind === "asset" && s.dragging.id === asset.id);
  return (
    <div
      className={clsx("bin-tile", used > 0 && "bin-tile--used", lifted && "bin-tile--lifted")}
      data-asset={asset.id}
      title={`${asset.label} · score ${asset.score}${asset.describe ? ` · ${asset.describe.caption}` : ""}\nDrag onto the board to add it. Double-click to look at it.`}
      draggable
      onDragStart={(e) => {
        e.dataTransfer.effectAllowed = "copy";
        e.dataTransfer.setData("text/plain", asset.label);
        useBoard.setState({ dragging: { kind: "asset", id: asset.id } });
      }}
      onDragEnd={endDrag}
      onDoubleClick={() => {
        usePlayer.getState().pause();
        useBoard.setState({ preview: asset.id });
      }}
    >
      <img src={mediaUrl(projectId, asset, "thumb.jpg")} alt="" loading="lazy" draggable={false} />
      {asset.kind === "video" && <span className="bin-tile__len mono">{seconds(Math.round(asset.duration_s ?? 0))}</span>}
      {used > 0 && (
        <span className="bin-tile__used" aria-label="In the film">
          <Check />
        </span>
      )}
      <span className="bin-tile__score" style={{ width: `${asset.score}%` }} />
    </div>
  );
}

/** A library item, large: to decide whether it is worth dragging in. Looking changes nothing. */
function Preview({ projectId, items, asset, used }: { projectId: string; items: Asset[]; asset: Asset; used: boolean }) {
  const at = items.findIndex((a) => a.id === asset.id);
  const step = (by: number) => {
    const next = at < 0 ? items[0] : items[at + by];
    if (next) useBoard.setState({ preview: next.id });
  };
  const stepRef = useRef(step);
  stepRef.current = step;
  const video = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        stepRef.current(e.key === "ArrowLeft" ? -1 : 1);
      } else if (e.key === " " && video.current && document.activeElement !== video.current) {
        e.preventDefault();
        void (video.current.paused ? video.current.play() : video.current.pause());
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const facts = [
    `Score ${asset.score}`,
    asset.kind === "video" ? seconds(Math.round(asset.duration_s ?? 0)) : "Photo",
    asset.day ? dayLabel(asset.day, true) : null,
    used ? "Already in the film" : "Not in the film: drag it onto the board to add it",
  ].filter(Boolean);
  return (
    <Modal
      width={1040}
      title={
        <span className="look__title">
          <span className="mono">{asset.label}</span>
          {at >= 0 && (
            <span className="look__at">
              {at + 1} of {items.length}
            </span>
          )}
        </span>
      }
      onClose={() => useBoard.setState({ preview: null })}
    >
      <div className="look">
        <div className="look__media">
          {asset.kind === "video" ? (
            <video
              key={asset.id}
              ref={video}
              src={mediaUrl(projectId, asset, "proxy.mp4")}
              poster={mediaUrl(projectId, asset, "preview.jpg")}
              controls
              autoPlay
              playsInline
            />
          ) : (
            <img key={asset.id} src={mediaUrl(projectId, asset, "preview.jpg")} alt={asset.describe?.caption ?? asset.name} draggable={false} />
          )}
          <IconButton label="Previous in the library" className="look__step look__step--prev" disabled={at <= 0} onClick={() => step(-1)}>
            <ChevronLeft />
          </IconButton>
          <IconButton label="Next in the library" className="look__step look__step--next" disabled={at >= items.length - 1} onClick={() => step(1)}>
            <ChevronRight />
          </IconButton>
        </div>
        {asset.describe?.caption && <p className="look__caption">{asset.describe.caption}</p>}
        <p className="look__facts">{facts.join(" · ")}</p>
      </div>
    </Modal>
  );
}

/** The library, beside the board: drag an item onto the board to put it in the film,
 * drag a shot back here to take it out. */
export function Bin({ projectId, entries }: { projectId: string; entries: Entry[] }) {
  const assets = useProject((s) => s.assets);
  const order = useProject((s) => s.order);
  const days = useProject((s) => s.view?.stats.days) ?? [];
  const op = useProject((s) => s.op);
  const framing = useProject((s) => s.view?.film.brief.framing) ?? "any";
  const [format, setFormat] = useState<Format>(framing === "any" ? "all" : framing);
  // A film of one shape shows what fits it; the filter is there to look at the rest.
  useEffect(() => setFormat(framing === "any" ? "all" : framing), [framing]);
  const overBin = useBoard((s) => s.overBin);
  const preview = useBoard((s) => s.preview);
  const [kind, setKind] = useState<Kind>("all");
  const [day, setDay] = useState("");
  const [unused, setUnused] = useState(true);
  const [byScore, setByScore] = useState(true);
  const [query, setQuery] = useState("");
  const [shown, setShown] = useState(PAGE);

  const used = useMemo(() => {
    const count: Record<string, number> = {};
    for (const e of entries) count[e.shot.asset] = (count[e.shot.asset] ?? 0) + 1;
    return count;
  }, [entries]);

  const items = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = order
      .map((id) => assets[id])
      .filter((a): a is Asset => !!a && !!a.media && (a.kind === "photo" || a.kind === "video") && a.pick !== "drop")
      .filter((a) => a.group_best || a.pick === "keep" || used[a.id] > 0)
      .filter((a) => (kind === "all" || a.kind === kind) && (!day || a.day === day) && (!unused || !used[a.id]))
      .filter((a) => format === "all" || a.orientation === format || a.orientation === "square")
      .filter((a) => !q || `${a.label} ${a.name} ${a.describe?.caption ?? ""} ${a.describe?.tags.join(" ") ?? ""}`.toLowerCase().includes(q));
    return byScore ? [...list].sort((a, b) => b.score - a.score) : list;
  }, [assets, order, used, kind, day, unused, byScore, query, format]);

  return (
    <aside
      className={clsx("bin", overBin && "bin--over")}
      aria-label="Library"
      onDragOver={(e) => {
        if (useBoard.getState().dragging?.kind !== "shot") return;
        e.preventDefault();
        e.dataTransfer.dropEffect = "move";
        if (!useBoard.getState().overBin) useBoard.setState({ overBin: true, drop: null });
      }}
      onDragLeave={(e) => !e.currentTarget.contains(e.relatedTarget as Node | null) && useBoard.setState({ overBin: false })}
      onDrop={(e) => {
        const { dragging } = useBoard.getState();
        endDrag();
        if (dragging?.kind !== "shot") return;
        e.preventDefault();
        void op("remove_shots", { ids: [dragging.id] });
      }}
    >
      <div className="bin__head">
        <span className="bin__title">Library</span>
        <span className="mono bin__count">{items.length}</span>
        <span className="grow" />
        <button type="button" className="chip" aria-pressed={unused} title="Hide what is already in the film" onClick={() => setUnused(!unused)}>
          Not in the film
        </button>
      </div>
      <div className="bin__filters">
        <Segmented<Kind>
          value={kind}
          onChange={setKind}
          options={[
            { value: "all", label: "All" },
            { value: "photo", label: "Photos" },
            { value: "video", label: "Clips" },
          ]}
        />
        <span className="grow" />
        <button type="button" className="chip" aria-pressed={byScore} title="Best first; otherwise in the order it was shot" onClick={() => setByScore(!byScore)}>
          Best first
        </button>
      </div>
      <div className="bin__filters">
        <Segmented<Format>
          value={format}
          onChange={setFormat}
          options={[
            { value: "all", label: "Any format" },
            { value: "landscape", label: "Landscape", title: "Shot sideways (square ones too)" },
            { value: "portrait", label: "Portrait", title: "Shot upright (square ones too)" },
          ]}
        />
      </div>
      <div className="bin__filters">
        <select className="select" value={day} aria-label="Day" onChange={(e) => setDay(e.target.value)}>
          <option value="">All days</option>
          {days.map((d) => (
            <option key={d} value={d}>
              {dayLabel(d, true)}
            </option>
          ))}
        </select>
      </div>
      <label className="bin__search">
        <Search />
        <input
          className="input"
          value={query}
          placeholder="Search: pool, selfie, P043…"
          aria-label="Search the library"
          spellCheck={false}
          onChange={(e) => (setQuery(e.target.value), setShown(PAGE))}
        />
      </label>
      <p className="bin__hint">Drag onto the board to add. Double-click to look.</p>
      <div className="bin__grid scroll-y">
        {items.slice(0, shown).map((a) => (
          <BinTile key={a.id} projectId={projectId} asset={a} used={used[a.id] ?? 0} />
        ))}
        {items.length > shown && (
          <button type="button" className="bin__more" onClick={() => setShown(shown + PAGE)}>
            {items.length - shown} more
          </button>
        )}
        {items.length === 0 && <p className="bin__none">Nothing matches.</p>}
      </div>
      <div className="bin__drop">Let go to take it out of the film</div>
      {preview && assets[preview] && <Preview projectId={projectId} items={items} asset={assets[preview]} used={!!used[preview]} />}
    </aside>
  );
}
