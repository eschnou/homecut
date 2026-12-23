import { useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import type { FontInfo, TitleStyle } from "@/api/types";
import { useProject } from "@/state/project";
import { Button, DraftTextArea, Segmented, Slider } from "@/ui";
import { useBoard } from "./drag";
import type { Entry } from "./timeline";

const COLORS = ["#ffffff", "#f4ead5", "#ffd84d", "#ff7a66", "#8fd8ff", "#111111"];
const KINDS: { kind: FontInfo["kind"]; name: string }[] = [
  { kind: "plain", name: "Plain" },
  { kind: "classic", name: "Classic" },
  { kind: "hand", name: "Handwritten" },
];

let known: FontInfo[] | null = null; // the Mac's fonts do not change while the page is open

function useFonts(current: string): FontInfo[] {
  const [fonts, setFonts] = useState<FontInfo[]>(known ?? []);
  useEffect(() => {
    if (known) return;
    let alive = true;
    api
      .fonts()
      .then((r) => ((known = r.fonts), alive && setFonts(r.fonts)))
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);
  return fonts.some((f) => f.name === current) ? fonts : [{ name: current, kind: "plain" }, ...fonts];
}

/** A title's words. */
export function TitleWords({ entry }: { entry: Entry }) {
  const op = useProject((s) => s.op);
  const words = useRef<HTMLDivElement>(null);
  const { shot } = entry;

  // A title that was just added: its words are selected, ready to be typed over.
  const fresh = useBoard((s) => s.editTitle === shot.id);
  useEffect(() => {
    if (!fresh) return;
    const area = words.current?.querySelector("textarea");
    area?.focus();
    area?.select();
    useBoard.setState({ editTitle: null });
  }, [fresh]);

  return (
    <div className="titlep">
      <div ref={words}>
        <DraftTextArea
          className="titlep__words"
          aria-label="The title's words"
          placeholder="The title's words"
          minRows={2}
          maxRows={5}
          value={shot.title ?? ""}
          onCommit={(text) => text.trim() && text.trim() !== shot.title && void op("update_shot", { id: shot.id, title: text.trim() })}
        />
      </div>
      <p className="titlep__hint">
        The first line is the large one. A second line goes under it, smaller.
        {entry.over && " The words lie over the shot that follows while it plays: the title takes no time of its own."}
      </p>
    </div>
  );
}

/** How every title of the film looks. */
export function TitleLook() {
  const op = useProject((s) => s.op);
  const look = useProject((s) => s.view!.film.titles);
  const fonts = useFonts(look.font);
  const set = (patch: Partial<TitleStyle>) => void op("update_titles", patch).finally(() => useBoard.setState({ titleDraft: null }));
  const trying = (patch: Partial<TitleStyle>) => useBoard.setState({ titleDraft: patch });

  return (
    <div className="titlep">
      <div className="titlep__look">
        How titles look <span>all the titles of this film</span>
      </div>
      <div className="shotp__row">
        <span className="shotp__name">Font</span>
        <select className="select" aria-label="Font" value={look.font} style={{ fontFamily: `"${look.font}"` }} onChange={(e) => set({ font: e.target.value })}>
          {KINDS.map((k) => (
            <optgroup key={k.kind} label={k.name}>
              {fonts
                .filter((f) => f.kind === k.kind)
                .map((f) => (
                  <option key={f.name} value={f.name} style={{ fontFamily: `"${f.name}"` }}>
                    {f.name}
                  </option>
                ))}
            </optgroup>
          ))}
        </select>
      </div>
      <div className="shotp__row">
        <span className="shotp__name">Size</span>
        <Slider value={look.size} min={3} max={20} step={0.5} format={(v) => `${v}%`} onChange={(size) => trying({ size })} onCommit={(size) => set({ size })} />
      </div>
      <div className="shotp__row">
        <span className="shotp__name">Letters</span>
        <Button size="sm" aria-pressed={look.bold} onClick={() => set({ bold: !look.bold })}>
          Bold
        </Button>
        <Button size="sm" aria-pressed={look.upper} onClick={() => set({ upper: !look.upper })}>
          CAPITALS
        </Button>
      </div>
      <div className="shotp__row">
        <span className="shotp__name">Colour</span>
        <span className="swatches">
          {COLORS.map((c) => (
            <button key={c} type="button" className="swatch" style={{ background: c }} aria-label={`Colour ${c}`} aria-pressed={look.color.toLowerCase() === c} onClick={() => set({ color: c })} />
          ))}
          <input
            type="color"
            className="swatch swatch--own"
            aria-label="Another colour"
            title="Another colour"
            value={look.color}
            onInput={(e) => trying({ color: e.currentTarget.value })}
            onBlur={(e) => e.currentTarget.value !== look.color && set({ color: e.currentTarget.value })}
          />
        </span>
      </div>
      <div className="shotp__row">
        <span className="shotp__name">Place</span>
        <Segmented
          value={look.place}
          options={[
            { value: "center", label: "Centre" },
            { value: "bottom", label: "Bottom" },
            { value: "bottom_left", label: "Corner" },
          ]}
          onChange={(place) => set({ place })}
        />
      </div>
      <div className="shotp__row">
        <span className="shotp__name">Behind</span>
        <Segmented
          value={look.on}
          options={[
            { value: "picture", label: "Next shot", title: "Over the shot that comes next, while it plays. The title takes no time of its own" },
            { value: "black", label: "Black", title: "On a black card of its own, before the next shot" },
          ]}
          onChange={(on) => set({ on })}
        />
      </div>
      {look.on === "picture" && (
        <div className="shotp__row" title="How much the shot is darkened while the words are on it">
          <span className="shotp__name">Darken it</span>
          <Slider value={look.dim} min={0} max={0.9} step={0.05} format={(v) => `${Math.round(v * 100)}%`} onChange={(dim) => trying({ dim })} onCommit={(dim) => set({ dim })} />
        </div>
      )}
    </div>
  );
}
