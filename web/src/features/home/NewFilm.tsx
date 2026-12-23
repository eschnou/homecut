import { ArrowRight, FolderOpen } from "lucide-react";
import { useState } from "react";
import { api } from "@/api/client";
import { navigate } from "@/state/route";
import { useSystem } from "@/state/system";
import { toast } from "@/state/toasts";
import { Button } from "@/ui";

/** A film starts from a folder of footage: point at it and the library builds itself. */
export function NewFilm() {
  const [folder, setFolder] = useState("");
  const [busy, setBusy] = useState<"pick" | "create" | null>(null);
  const connected = useSystem((s) => s.connected);

  const pick = async () => {
    setBusy("pick");
    try {
      const { path } = await api.pickFolder();
      if (path) setFolder(path);
    } catch (err) {
      toast.error(err);
    } finally {
      setBusy(null);
    }
  };

  const create = async () => {
    if (!folder.trim() || busy) return;
    setBusy("create");
    try {
      const view = await api.createProject({ folder: folder.trim() });
      navigate.project(view.film.id);
    } catch (err) {
      toast.error(err);
      setBusy(null);
    }
  };

  return (
    <section className="home-composer">
      <h1 className="home-composer__title display">Which trip are we making a film of?</h1>
      <div className="home-composer__card">
        <div className="home-new">
          <input
            className="input home-new__path mono"
            value={folder}
            placeholder="~/Pictures/Summer 2026"
            aria-label="Folder of photos and videos"
            spellCheck={false}
            onChange={(e) => setFolder(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && void create()}
          />
          <Button size="lg" icon={<FolderOpen />} loading={busy === "pick"} disabled={!connected} onClick={() => void pick()}>
            Choose…
          </Button>
          <Button
            variant="primary"
            size="lg"
            className="home-composer__go"
            disabled={!folder.trim() || !connected}
            loading={busy === "create"}
            onClick={() => void create()}
          >
            Open the footage
            {busy !== "create" && <ArrowRight />}
          </Button>
        </div>
      </div>
      <div className="home-composer__foot">
        <span className="home-composer__hint">
          The folder is only read: nothing in it is changed, copied elsewhere, or sent anywhere.
        </span>
      </div>
    </section>
  );
}
