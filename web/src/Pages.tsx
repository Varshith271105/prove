import type { Venue } from "../../shared/types.ts";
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
