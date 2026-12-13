import { Check, Minus, X } from "lucide-react";
import type { SystemStatus, Venue } from "../../shared/types.ts";
import { Failure, Skeleton, useApi } from "./lib.tsx";

export function Venues() {
  const { data, error, reload } = useApi<Venue[]>("/api/venues");
  return (
    <>
      <header className="paper-head">
        <div>
          <h1>Venues</h1>
          <p><span>Templates installed on this server. For any other journal, upload its template with your paper.</span></p>
        </div>
      </header>
      {error && <Failure message={error} retry={reload} />}
      {!data && !error && <Skeleton />}
      <div className="venue-pages">
        {data?.map((venue) => (
          <section key={venue.id} className="panel">
            <h2>{venue.name}</h2>
            <p>{venue.pageLimit ? `${venue.pageLimit} pages of main text` : "No page limit detected"}</p>
            <details>
              <summary>Author guidelines</summary>
              <pre>{venue.guidelines}</pre>
            </details>
          </section>
        ))}
      </div>
    </>
  );
}

export function System() {
  const { data, error, reload } = useApi<SystemStatus>("/api/system", 5_000);
  const rows: [string, boolean, string, optional?: boolean][] = data ? [
    ["Redis", data.redis, "Holds the queue and live progress."],
    ["Writing worker", data.workerOnline, "Started by npm start."],
    ["LaTeX engine", data.latex, "Tectonic, in tools/tectonic."],
    ["Gemini key", data.keys.gemini, "GEMINI_API_KEY in .env"],
    ["Groq key", data.keys.groq, "GROQ_API_KEY in .env"],
    ["Semantic Scholar key", data.keys.semanticScholar, "SEMANTIC_SCHOLAR_API_KEY in .env"],
    ["Email notifications", data.keys.email, "Optional: SMTP_EMAIL and SMTP_PASSWORD in .env", true],
  ] : [];
  return (
    <>
      <header className="paper-head">
        <div>
          <h1>System</h1>
          <p>
            <span>
              {data ? `${data.active || "No"} paper${data.active === 1 ? "" : "s"} being written, ${data.waiting} waiting`
                + (data.jobs ? `; ${data.jobs.running} of ${data.jobs.limit} measuring and revising slots busy, ${data.jobs.waiting} waiting.` : ".")
                : "Checking the server."}
            </span>
          </p>
        </div>
      </header>
      {error && <Failure message={error} retry={reload} />}
      {!data && !error && <Skeleton lines={7} />}
      {data && (
        <section className="panel">
          <ul className="health">
            {rows.map(([name, ok, help, optional]) => (
              <li key={name}>
                <span className={`dot ${ok ? "ok" : optional ? "unset" : "off"}`} aria-hidden>
                  {ok ? <Check size={14} /> : optional ? <Minus size={14} /> : <X size={14} />}
                </span>
                <strong>{name}</strong>
                <span>{help}</span>
                <span>{ok ? "Ready" : optional ? "Not set up" : "Missing"}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}
