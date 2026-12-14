import { useEffect, useState, type ReactNode } from "react";
import type { RunDetail, RunEvent, RunSummary } from "../../shared/types.ts";
import { api, Capsule, duration, emitLive, Failure, Link, navigate, setLive, Skeleton, StatusTag, useApi, useNow, when } from "./lib.tsx";
import { Readiness, Steer } from "./Steer.tsx";
import { Lobes } from "./Lobes.tsx";
import { PageTurn } from "./Mark.tsx";
import { Results } from "./Results.tsx";
import { Home } from "./Home.tsx";
import { PaperScene } from "./three/PaperScene.tsx";

export function Papers({ id }: { id?: string }) {
  const list = useApi<RunSummary[]>("/api/runs", 5_000);
  if (!list.data)
    return list.error ? <Failure message={list.error} retry={list.reload} /> : id ? <PaperSkeleton /> : <HomeSkeleton />;
  if (!id) return list.data.length ? <Home runs={list.data} /> : <Welcome />;
  return <Paper key={id} id={id} listChanged={list.reload} />;
}

function Welcome() {
  return (
    <section className="welcome">
      <h1>Your research, laid out as a paper.</h1>
      <p>
        Hand over your method notes and results, pick a venue, and leave. Prove outlines, finds real
        references, writes, reviews itself and builds the PDF in the venue's template.
      </p>
      <Capsule onClick={() => navigate("/new")}>Start your first paper</Capsule>
      <Lobes step={0} status="queued" />
    </section>
  );
}

/** One run: kept live by server events, with a slow poll in case the stream drops. */
function useRun(id: string, listChanged: () => void) {
  const [polishing, setPolishing] = useState(false);
  // while the draft is being polished the PDF changes without a run event, so ask more often
  const run = useApi<RunDetail>(`/api/runs/${id}`, polishing ? 5_000 : 15_000);
  useEffect(() => setPolishing(Boolean(run.data?.polishing)), [run.data?.polishing]);
  const [feed, setFeed] = useState<{ start: number; lines: string[] }>({ start: 0, lines: [] });
  const { reload } = run;
  useEffect(() => setFeed({ start: run.data?.logStart ?? 0, lines: run.data?.log ?? [] }), [run.data]);
  useEffect(() => {
    const source = new EventSource(`/api/runs/${id}/events`);
    let open = false;
    const mark = (now: boolean) => { if (now !== open) { open = now; setLive(now); } };
    source.onopen = () => mark(true);
    source.onmessage = (message) => {
      const event = JSON.parse(message.data) as RunEvent;
      if (event.type === "job") emitLive({ id, kind: event.kind, step: event.step, done: event.done }); // the tabs listen
      else if (event.type === "line")
        setFeed(({ start, lines }) => ({
          start: start + Math.max(lines.length - 199, 0),
          lines: [...lines.slice(-199), event.line],
        }));
      else {
        void reload();
        listChanged();
      }
    };
    source.onerror = () => { mark(false); void reload(); }; // tells apart a dropped stream from a lost server
    return () => { mark(false); source.close(); };
  }, [id, reload, listChanged]);
  return { ...run, feed };
}

/** The paper as an object: its real pages in a stack that tilts toward the pointer, or the sheet assembling itself
 * while it is being written. */
function PaperVisual({ run }: { run: RunDetail }) {
  const live = run.status === "running" || run.status === "queued" || run.status === "paused";
  const pages = useApi<{ count: number }>(run.hasPdf && !live ? `/api/runs/${run.id}/pages?v=${run.paperAt ?? 0}` : null);
  const urls = Array.from({ length: Math.min(pages.data?.count ?? 0, 6) }, (_, i) => `/api/runs/${run.id}/pages/${i + 1}?v=${run.paperAt ?? 0}`);
  if (live) return <PaperScene mode="assembly" pages={[]} step={run.step} label={`The paper being written: stage ${run.step} of 5`} />;
  if (!urls.length) return null;
  return <PaperScene mode="stack" pages={urls} label={`The first ${urls.length} pages of the paper. Click to turn the page.`} />;
}

function Paper({ id, listChanged }: { id: string; listChanged: () => void }) {
  const { data: run, error, reload, feed } = useRun(id, listChanged);
  const now = useNow();
  const [acting, setActing] = useState(false);
  const [problem, setProblem] = useState("");

  if (!run) return error ? <Failure message={error} retry={reload} /> : <PaperSkeleton />;
  const live = run.status === "running" || run.status === "queued" || run.status === "paused";
  const act = async (what: "cancel" | "resume") => {
    if (what === "cancel" && !window.confirm("Stop writing this paper? You can resume it later.")) return;
    setActing(true);
    setProblem("");
    try {
      await api(`/api/runs/${id}/${what}`, { method: "POST" });
      await reload();
      listChanged();
    } catch (failure) {
      setProblem((failure as Error).message);
    }
    setActing(false);
  };
  const state =
    run.status === "running" ? `Writing for ${duration(now - (run.started ?? run.created))}. You can close this tab.`
    : run.status === "queued"
      ? run.ahead > 0 ? `Waiting: ${run.ahead} paper${run.ahead > 1 ? "s" : ""} ahead. You can close this tab.`
        : "About to start. You can close this tab."
    : run.status === "paused" ? "Paused by itself and it will carry on without you. You can close this tab."
    : run.status === "done" ? `Finished ${when(run.finished ?? run.created)}${run.started && run.finished ? ` in ${duration(run.finished - run.started)}` : ""}.`
    : run.status === "cancelled" ? "You stopped this paper."
    : run.status === "interrupted" ? "The computer or the server stopped while this was being written."
    : "Writing stopped because of an error.";

  return (
    <>
      <header className="paper-head">
        <div className="paper-head-text">
          <Link to="/papers" className="back">All papers</Link>
          <h1>{run.title}</h1>
          <p>
            <StatusTag status={run.status} />
            {run.venue && <span>{run.venue}</span>}
            <span>{state}</span>
            {run.eta && <Eta eta={run.eta} />}
          </p>
          {live && <button type="button" className="quiet" disabled={acting} onClick={() => act("cancel")}>Stop writing</button>}
        </div>
        <PaperVisual run={run} />
      </header>

      <Lobes step={run.step} status={run.status} />
      {error && <Failure message={`Lost contact with the server, so this may be out of date. ${error}`} retry={reload} />}

      {run.status === "paused" && run.pause && (
        <div className="notice" role="status">
          <p>
            <strong>Paused: {run.pause.reason}.</strong> Trying again automatically in {duration(Math.max(run.pause.resumeAt - now, 0))}.
            Nothing is lost: every answer already received is reused, so no tokens are spent twice.
          </p>
          <Capsule tone="green" busy={acting} onClick={() => act("resume")}>Try now</Capsule>
        </div>
      )}
      {live && !run.workerOnline && (
        <div className="notice bad" role="alert">
          <p>The writing worker is not running, so nothing will move. Start it with <code>npm start</code>.</p>
        </div>
      )}
      {!live && run.status !== "done" && (
        <div className="notice bad" role="alert">
          <p>
            {run.error || "It did not finish."}{" "}
            {run.resumable ? "Resuming reuses the answers already received, so it picks up quickly."
              : "It was started outside the app, so start it again from New paper."}
          </p>
          {run.resumable && <Capsule tone="green" busy={acting} onClick={() => act("resume")}>Resume</Capsule>}
        </div>
      )}
      {problem && <Failure message={problem} />}
      {run.notice && <div className="notice"><p>{run.notice}</p></div>}

      <div className="columns">
        {run.status === "done" ? <Results run={run} /> : (
          <div className="stack">
            <Readiness run={run} refresh={reload} />
            <ActivityFeed {...feed} live={run.status === "running" && !error}>
              <Steer run={run} refresh={reload} />
            </ActivityFeed>
          </div>
        )}
      </div>
    </>
  );
}

function Eta({ eta }: { eta: NonNullable<RunDetail["eta"]> }) {
  return (
    <span className="eta" title={eta.basis === "history"
      ? `From your ${eta.runs} earlier paper${eta.runs > 1 ? "s" : ""}`
      : "A typical time. It gets closer to yours after your first paper."}>
      About {eta.lowMin} to {eta.highMin} min left
    </span>
  );
}

function ActivityFeed({ start, lines, live, children }: { start: number; lines: string[]; live: boolean; children?: ReactNode }) {
  const items = lines.flatMap((raw, i) => {
    if (raw.startsWith("@@")) return []; // markers for the app, not for the user
    const stage = /^\[(\d)\/5\] (.*)$/.exec(raw);
    const paper = /^\s+\+ (.*)$/.exec(raw);
    return [{
      key: start + i,
      text: stage ? stage[2]! : paper ? `Found: ${paper[1]}` : raw.trim().replace(/^! /, "").replace(/^\[PAUSED\] /, "Paused: "),
      kind: stage ? "stage" : raw.trim().startsWith("!") || raw.startsWith("[PAUSED]") ? "warn" : "line",
    }];
  }).reverse().slice(0, 40);

  return (
    <section className="panel">
      <h2>Live activity</h2>
      {children}
      {items.length === 0 ? (
        <p className="empty">Nothing yet. Steps appear here as they happen.</p>
      ) : (
        <ol className="feed" aria-live="polite" aria-relevant="additions">
          {items.map((item, i) => (
            <li key={item.key} className={item.kind}>
              <span>{item.text}</span>
              {i === 0 && live && <span className="pulse">now</span>}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

/** Loading in the shape of the papers page: the heading is already there, the gallery and rows shimmer in place. */
function HomeSkeleton() {
  return (
    <div className="skeleton-home" role="status" aria-label="Loading your papers">
      <header className="home-head"><h1>Your papers</h1></header>
      <div className="skeleton-gallery"><PageTurn label="Fetching your pages" /></div>
      <Skeleton lines={5} />
    </div>
  );
}

/** Loading in the shape of a paper: title lines beside the place the page stack will stand. */
function PaperSkeleton() {
  return (
    <div className="skeleton-paper" role="status" aria-label="Loading the paper">
      <div className="paper-head">
        <Skeleton lines={4} />
        <div className="skeleton-stack"><PageTurn label="Opening the paper" /></div>
      </div>
      <Skeleton lines={6} />
    </div>
  );
}
