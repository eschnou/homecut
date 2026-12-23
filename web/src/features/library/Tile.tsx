import clsx from "clsx";
import { Check, Layers, MessageSquareText, Moon, Music, Play, Triangle, X } from "lucide-react";
import { memo, useRef, useState } from "react";
import { mediaUrl } from "@/api/client";
import type { Asset } from "@/api/types";
import { clock } from "@/lib/format";

const ROW_H = 148;

interface TileProps {
  projectId: string;
  asset: Asset;
  selected: boolean;
  onSelect: (id: string) => void;
}

/** One library item in the grid. Rows are justified: a tile is as wide as its picture. */
export const Tile = memo(function Tile({ projectId, asset, selected, onSelect }: TileProps) {
  const [hover, setHover] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  const ratio = Math.min(2.4, Math.max(0.56, asset.width && asset.height ? asset.width / asset.height : 1.5));
  const isVideo = asset.kind !== "photo";

  return (
    <button
      type="button"
      className={clsx("tile", selected && "tile--selected", asset.pick && `tile--${asset.pick}`)}
      style={{ flexGrow: ratio, flexBasis: ROW_H * ratio, aspectRatio: String(ratio) }}
      data-id={asset.id}
      aria-pressed={selected}
      title={asset.describe?.caption || asset.name}
      onClick={() => onSelect(asset.id)}
      onMouseEnter={() => {
        if (isVideo) timer.current = window.setTimeout(() => setHover(true), 180);
      }}
      onMouseLeave={() => {
        window.clearTimeout(timer.current);
        setHover(false);
      }}
    >
      {asset.media ? (
        <img src={mediaUrl(projectId, asset, "thumb.jpg")} alt="" loading="lazy" draggable={false} />
      ) : (
        <span className="tile__pending shimmer" />
      )}
      {hover && asset.media?.proxy && (
        <video src={mediaUrl(projectId, asset, "proxy.mp4")} muted autoPlay loop playsInline preload="auto" />
      )}
      <span className="tile__label mono">{asset.label}</span>
      <span className="tile__badges">
        {asset.group_size > 1 && (
          <span className="tile__badge" title={`${asset.group_size} takes of this picture`}>
            <Layers />
            {asset.group_size}
          </span>
        )}
        {isVideo && (
          <span className="tile__badge mono">
            <Play />
            {clock(asset.duration_s ?? 0)}
          </span>
        )}
      </span>
      <span className="tile__marks">
        {asset.speaks && <MessageSquareText aria-label="Someone speaks" />}
        {asset.speech?.music && <Music aria-label="Music is playing" />}
        {asset.look?.steadiness === "fixed" && <Triangle aria-label="The camera does not move" />}
        {asset.look?.night && <Moon aria-label="Dark" />}
      </span>
      {asset.pick && <span className="tile__pick">{asset.pick === "keep" ? <Check /> : <X />}</span>}
      <span className="tile__score" style={{ width: `${asset.score}%` }} data-known={asset.describe ? "yes" : "no"} />
    </button>
  );
});
