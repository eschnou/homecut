import { FolderOpen, MoreHorizontal, Trash2 } from "lucide-react";
import { useState } from "react";
import { api, mediaUrl } from "@/api/client";
import type { ProjectSummary } from "@/api/types";
import { ago } from "@/lib/format";
import { navigate } from "@/state/route";
import { useSystem } from "@/state/system";
import { toast } from "@/state/toasts";
import { ConfirmModal, IconButton, Menu } from "@/ui";

function Poster({ film }: { film: ProjectSummary }) {
  const [failed, setFailed] = useState(false);
  if (film.cover && !failed) {
    return (
      <div className="home-film__poster">
        <img
          src={mediaUrl(film.id, { id: film.cover, media: null }, "preview.jpg")}
          alt=""
          draggable={false}
          loading="lazy"
          style={{ objectFit: "cover" }}
          onError={() => setFailed(true)}
        />
      </div>
    );
  }
  return (
    <div className="home-film__poster home-film__poster--type">
      <span className="display">{film.title}</span>
    </div>
  );
}

function FilmCard({ film, onDelete }: { film: ProjectSummary; onDelete: (f: ProjectSummary) => void }) {
  const open = () => navigate.project(film.id);
  const meta = [film.total ? `${film.photos} photos · ${film.videos} videos` : "Nothing scanned yet", ago(film.updated_at)].join(" · ");
  return (
    <div
      className="home-film"
      role="button"
      tabIndex={0}
      onClick={open}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          open();
        }
      }}
    >
      <Poster film={film} />
      <div className="home-film__info">
        <div className="home-film__title truncate">{film.title}</div>
        <div className="home-film__meta mono truncate">{meta}</div>
      </div>
      <div className="home-film__menu" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
        <Menu
          align="end"
          items={[
            { label: "Show in Finder", icon: <FolderOpen />, onSelect: () => void api.reveal(film.id).catch(toast.error) },
            "separator",
            { label: "Delete", icon: <Trash2 />, danger: true, onSelect: () => onDelete(film) },
          ]}
        >
          {(openMenu) => (
            <IconButton label="More" size="sm" className="home-film__more" onClick={openMenu}>
              <MoreHorizontal />
            </IconButton>
          )}
        </Menu>
      </div>
    </div>
  );
}

export function FilmGrid() {
  const projects = useSystem((s) => s.projects);
  const connected = useSystem((s) => s.connected);
  const [deleting, setDeleting] = useState<ProjectSummary | null>(null);

  if (!projects) {
    if (!connected) return null;
    return (
      <section className="home-films">
        <div className="home-films__head">
          <span className="eyebrow">Films</span>
        </div>
        <div className="home-films__grid">
          {[0, 1, 2].map((i) => (
            <div key={i} className="home-film home-film--skeleton">
              <div className="home-film__poster shimmer" />
            </div>
          ))}
        </div>
      </section>
    );
  }

  return (
    <section className="home-films">
      <div className="home-films__head">
        <span className="eyebrow">Films</span>
        {projects.length > 0 && <span className="faint mono">{projects.length}</span>}
      </div>
      {projects.length === 0 ? (
        <div className="home-films__empty">Your films will appear here. Choose a folder above to start.</div>
      ) : (
        <div className="home-films__grid">
          {projects.map((f) => (
            <FilmCard key={f.id} film={f} onDelete={setDeleting} />
          ))}
        </div>
      )}
      {deleting && (
        <ConfirmModal
          title={`Delete “${deleting.title}”?`}
          confirmLabel="Delete film"
          onClose={() => setDeleting(null)}
          onConfirm={async () => {
            try {
              await api.deleteProject(deleting.id);
              await useSystem.getState().loadProjects();
            } catch (err) {
              toast.error(err);
            }
          }}
        >
          The film and what was worked out about its footage move to the trash folder inside your Homecut library. The footage
          itself is not touched.
        </ConfirmModal>
      )}
    </section>
  );
}
