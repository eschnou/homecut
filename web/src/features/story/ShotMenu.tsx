import clsx from "clsx";
import { Check, CopyPlus, Replace, SplitSquareVertical, Trash2, Type } from "lucide-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { mediaUrl } from "@/api/client";
import type { Asset } from "@/api/types";
import { seconds } from "@/lib/format";
import { useProject } from "@/state/project";
import { addTitle, addToFilm, useBoard } from "./drag";
import { sameMoment, similarTo, type Suggestion } from "./suggest";
import type { Entry } from "./timeline";

const close = () => useBoard.setState({ menu: null });

function Picker({ projectId, entry, mode, used }: { projectId: string; entry: Entry; mode: "replace" | "more"; used: Set<string> }) {
  const assets = useProject((s) => s.assets);
  const op = useProject((s) => s.op);
  const framing = useProject((s) => s.view?.film.brief.framing) ?? "any";
  const of = entry.asset;
  // A film of one shape is only offered what fits it.
  const pool = () => Object.values(assets).filter((a) => framing === "any" || a.orientation === framing || a.orientation === "square");
  // Worked out once, when it opens: the tiles must not move under the pointer as items go into the film.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const items: Suggestion[] = useMemo(() => (of ? (mode === "replace" ? similarTo : sameMoment)(of, pool(), used) : []), [entry.shot.id, mode]);
  const [added, setAdded] = useState<string[]>([]);
  const last = useRef(entry.shot.id); // each one added goes after the one before it

  const pick = async (a: Asset) => {
    if (mode === "replace") {
      close();
      await op("update_shot", { id: entry.shot.id, asset: a.id });
      return;
    }
    if (added.includes(a.id)) return;
    setAdded((ids) => [...ids, a.id]);
    const shot = await addToFilm({ asset: a.id, after: last.current });
    if (shot) last.current = shot;
    else setAdded((ids) => ids.filter((id) => id !== a.id));
  };

  return (
    <>
      <div className="picker__head">
        <span className="picker__title">{mode === "replace" ? `In place of ${of?.label ?? "this shot"}` : `More from the moment of ${of?.label ?? "this shot"}`}</span>
        <span className="picker__hint">{mode === "replace" ? "Click one: it takes the shot's place and length." : "Click to add it after the shot. Esc when done."}</span>
      </div>
      {items.length === 0 ? (
        <p className="picker__none">{mode === "replace" ? "Nothing similar is left in the library." : "Nothing else was shot around then."}</p>
      ) : (
        <div className="picker__grid scroll-y">
          {items.map(({ asset: a, why }) => (
            <button
              key={a.id}
              type="button"
              className={clsx("picker__item", added.includes(a.id) && "picker__item--added")}
              data-asset={a.id}
              title={`${a.label} · score ${a.score}${a.describe ? ` · ${a.describe.caption}` : ""}`}
              onClick={() => void pick(a)}
            >
              <img src={mediaUrl(projectId, a, "thumb.jpg")} alt={a.describe?.caption ?? a.label} loading="lazy" draggable={false} />
              {a.kind === "video" && <span className="bin-tile__len mono">{seconds(Math.round(a.duration_s ?? 0))}</span>}
              {added.includes(a.id) && (
                <span className="bin-tile__used">
                  <Check />
                </span>
              )}
              <span className="picker__why">{why}</span>
              <span className="bin-tile__score" style={{ width: `${a.score}%` }} />
            </button>
          ))}
        </div>
      )}
    </>
  );
}

/** What a right-click on a shot offers: something else in its place, more from the
 * same moment, or out of the film. */
export function ShotMenu({ projectId, entries }: { projectId: string; entries: Entry[] }) {
  const menu = useBoard((s) => s.menu);
  const op = useProject((s) => s.op);
  const ref = useRef<HTMLDivElement>(null);
  const entry = menu ? entries.find((e) => e.shot.id === menu.shot) : undefined;
  const used = useMemo(() => new Set(entries.map((e) => e.shot.asset)), [entries]);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!menu || !el) return;
    const box = el.getBoundingClientRect();
    el.style.left = `${Math.max(8, Math.min(menu.x, window.innerWidth - box.width - 8))}px`;
    el.style.top = `${Math.max(8, Math.min(menu.y, window.innerHeight - box.height - 8))}px`;
    el.style.visibility = "visible";
  }, [menu]);

  useEffect(() => {
    if (!menu) return;
    const onDown = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && close();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    window.addEventListener("mousedown", onDown, true);
    window.addEventListener("keydown", onKey);
    window.addEventListener("blur", close);
    window.addEventListener("resize", close);
    return () => {
      window.removeEventListener("mousedown", onDown, true);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("blur", close);
      window.removeEventListener("resize", close);
    };
  }, [menu]);

  useEffect(() => {
    if (menu && !entry) close(); // the shot went away under the menu
  }, [menu, entry]);

  if (!menu || !entry) return null;
  const open = (mode: "replace" | "more") => useBoard.setState({ menu: { ...menu, mode } });
  return createPortal(
    <div ref={ref} className={clsx("menu", menu.mode !== "menu" && "picker")} role="menu" style={{ visibility: "hidden" }} onContextMenu={(e) => e.preventDefault()}>
      {menu.mode === "menu" ? (
        <>
          <button type="button" role="menuitem" className="menu__item" disabled={!entry.asset} onClick={() => open("replace")}>
            <Replace />
            Replace…<span className="menu__hint">something similar</span>
          </button>
          <button type="button" role="menuitem" className="menu__item" disabled={!entry.asset} onClick={() => open("more")}>
            <CopyPlus />
            Add more…<span className="menu__hint">from the same moment</span>
          </button>
          <div className="menu__sep" />
          <button
            type="button"
            role="menuitem"
            className="menu__item"
            onClick={() => {
              close();
              void addTitle({ text: "Title", before: entry.shot.id });
            }}
          >
            <Type />
            Title before this<span className="menu__hint">T</span>
          </button>
          <button
            type="button"
            role="menuitem"
            className="menu__item"
            disabled={entry.first}
            onClick={() => {
              close();
              void op("split_section", { shot: entry.shot.id });
            }}
          >
            <SplitSquareVertical />
            Start a chapter here
          </button>
          <div className="menu__sep" />
          <button
            type="button"
            role="menuitem"
            className="menu__item menu__item--danger"
            onClick={() => {
              close();
              void op("remove_shots", { ids: [entry.shot.id] });
            }}
          >
            <Trash2 />
            Delete<span className="menu__hint">⌫</span>
          </button>
        </>
      ) : (
        <Picker key={`${entry.shot.id}-${menu.mode}`} projectId={projectId} entry={entry} mode={menu.mode} used={used} />
      )}
    </div>,
    document.body,
  );
}
