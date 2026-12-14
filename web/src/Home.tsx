import { ArrowUpRight, ChevronLeft, ChevronRight, FilePlus2 } from "lucide-react";
import { useMemo, useState } from "react";
import type { RunSummary } from "../../shared/types.ts";
import { Lobes } from "./Lobes.tsx";
import { Link, navigate, StatusTag, when } from "./lib.tsx";
import { openPaper } from "./morph.ts";
import { PaperScene } from "./three/PaperScene.tsx";

const LIVE = new Set(["running", "queued", "paused"]);

/** Home: the papers as real pages in space, the one being written assembling itself, and every paper in a list. */
export function Home({ runs }: { runs: RunSummary[] }) {
  const finished = useMemo(() => runs.filter((r) => r.hasPdf), [runs]);
  const live = runs.filter((r) => LIVE.has(r.status));
  const [active, setActive] = useState(0);
  const pages = useMemo(() => finished.map((r) => `/api/runs/${r.id}/pages/1`), [finished]);
  const shown = finished[active];

  return (
    <div className="home">
      <header className="home-head">
        <h1>Your papers</h1>
        <p>{runs.length} paper{runs.length === 1 ? "" : "s"}{live.length ? `, ${live.length} being written now` : ""}</p>
        <button type="button" className="btn primary" onClick={() => navigate("/new")}><FilePlus2 size={18} aria-hidden />New paper</button>
      </header>

      {live.map((r) => (
        <section key={r.id} className="live-card reveal">
          <PaperScene mode="assembly" pages={[]} step={r.step} label={`${r.title}, being written: stage ${r.step} of 5`} />
          <div className="live-text">
            <h2><Link to={`/papers/${r.id}`}>{r.title}</Link></h2>
            <p><StatusTag status={r.status} /> {r.venue && <span>{r.venue}</span>}</p>
            <Lobes step={r.step} status={r.status} />
            <Link to={`/papers/${r.id}`} className="btn">Watch it being written <ArrowUpRight size={16} aria-hidden /></Link>
          </div>
        </section>
      ))}

      {finished.length > 0 && (
        <section className="gallery reveal" aria-label="Finished papers" onKeyDown={(e) => {
          if (e.key === "ArrowLeft") setActive((active + finished.length - 1) % finished.length);
          if (e.key === "ArrowRight") setActive((active + 1) % finished.length);
        }}>
          <PaperScene mode="gallery" pages={pages} active={active} onTurn={setActive} onPick={(i) => (i === active ? openPaper(finished[i]!.id, pages[i]!, finished.length) : setActive(i))}
            label={`The first pages of your ${finished.length} finished papers`} />
          {shown && (
            <div className="gallery-caption">
              <div>
                <h2>{shown.title}</h2>
                <p>{[shown.venue, when(shown.finished ?? shown.created)].filter(Boolean).join(" · ")}</p>
              </div>
              <div className="gallery-controls">
                <button type="button" className="btn icon" aria-label="Previous paper" onClick={() => setActive((active + finished.length - 1) % finished.length)}><ChevronLeft size={18} aria-hidden /></button>
                <span>{active + 1} / {finished.length}</span>
                <button type="button" className="btn icon" aria-label="Next paper" onClick={() => setActive((active + 1) % finished.length)}><ChevronRight size={18} aria-hidden /></button>
                <Link to={`/papers/${shown.id}`} className="btn primary" go={() => openPaper(shown.id, pages[active]!, finished.length)}>Open paper <ArrowUpRight size={16} aria-hidden /></Link>
              </div>
            </div>
          )}
        </section>
      )}

      <section className="paper-table reveal" aria-label="All papers">
        <h2>All papers</h2>
        <table>
          <thead><tr><th>Paper</th><th>Venue</th><th>Status</th><th>Progress</th><th>Started</th></tr></thead>
          <tbody>
            {runs.map((r, i) => (
              <tr key={r.id} style={{ ["--i" as string]: i }} onClick={() => navigate(`/papers/${r.id}`)}>
                <td><Link to={`/papers/${r.id}`}>{r.title}</Link></td>
                <td>{r.venue || "Your template"}</td>
                <td><StatusTag status={r.status} /></td>
                <td><span className={`mini-track ${r.status}`} role="img" style={{ ["--filled" as string]: r.status === "done" ? 1 : Math.max(r.step - 1, 0) / 4 }} aria-label={`Stage ${r.status === "done" ? 5 : r.step} of 5`} /></td>
                <td>{when(r.created)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  );
}
