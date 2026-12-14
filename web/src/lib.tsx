import { keyHeader } from "./keys.ts";
import { flushSync } from "react-dom";
import { ArrowRight, LoaderCircle } from "lucide-react";
import {
  useCallback, useEffect, useRef, useState, useSyncExternalStore,
  type ButtonHTMLAttributes, type MouseEvent, type ReactNode,
} from "react";
import type { Status } from "../../shared/types.ts";

export async function api<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    // the person's own API keys travel with every request (see keys.ts); the server keeps none of its own
    response = await fetch(url, { ...init, headers: { ...keyHeader(), ...(init?.headers as Record<string, string> | undefined) } });
  } catch {
    throw new Error("Cannot reach the Prove server. Check that it is running.");
  }
  const body = (await response.json().catch(() => null)) as { message?: string } | null;
  if (response.status === 401 && !url.startsWith("/api/auth/")) window.dispatchEvent(new Event("prove:signin"));
  if (!response.ok) throw new Error(body?.message || `The server answered ${response.status}.`);
  return body as T;
}

// --- live updates ------------------------------------------------------------------------------------------------
// The paper page holds one event stream (/api/runs/:id/events). Job progress on it (the lab, the reviser, venue moves,
// editor compiles) is re-sent as a window event, and every useApi call on that paper's matching route reloads at once.
// While the stream is open, polling slows to a safety net.
export interface LiveEvent { id: string; kind: string; step: string | null; done: boolean }
const LIVE_ROUTE: Record<string, RegExp> = {
  lab: /\/(lab|revise)$/, revise: /\/(revise|review|lab)$/, move: /\/move$/, editor: /\/(editor|revise|review)$/, review: /\/(revise|review)$/,
};
let liveStreams = 0;
export function setLive(open: boolean) {
  liveStreams = Math.max(0, liveStreams + (open ? 1 : -1));
  window.dispatchEvent(new Event("prove:live-state"));
}
export const liveOpen = () => liveStreams > 0;
export function emitLive(event: LiveEvent) {
  window.dispatchEvent(new CustomEvent<LiveEvent>("prove:live", { detail: event }));
}
/** Run `handler` on each job event for this paper. */
export function useLive(id: string | null, handler: (event: LiveEvent) => void) {
  const latest = useRef(handler);
  latest.current = handler;
  useEffect(() => {
    if (!id) return;
    const listen = (event: Event) => {
      const detail = (event as CustomEvent<LiveEvent>).detail;
      if (detail.id === id) latest.current(detail);
    };
    window.addEventListener("prove:live", listen);
    return () => window.removeEventListener("prove:live", listen);
  }, [id]);
}
const useLiveOpen = () => useSyncExternalStore((notify) => {
  window.addEventListener("prove:live-state", notify);
  return () => window.removeEventListener("prove:live-state", notify);
}, liveOpen);

// --- leaving with unsaved work ------------------------------------------------------------------------------------
let leaveGuard: (() => string | null) | null = null;
/** While set, navigating inside the app asks first if the guard returns a message (the editor's unsaved changes). */
export function setLeaveGuard(guard: (() => string | null) | null) {
  leaveGuard = guard;
}
export function mayLeave(): boolean {
  const message = leaveGuard?.();
  return !message || window.confirm(message);
}

/** Fetch, then keep fresh every `every` ms. Old data stays on screen while refreshing. A paper's routes also reload
 * on its live job events, and while the event stream is open their polling slows to every 20 s at most. */
export function useApi<T>(url: string | null, every = 0) {
  const [state, setState] = useState<{ url: string | null; data?: T; error?: string }>({ url });
  const wanted = useRef(url);
  wanted.current = url;
  const reload = useCallback(async () => {
    if (!url) return;
    try {
      const data = await api<T>(url);
      if (wanted.current === url) setState({ url, data });
    } catch (error) {
      if (wanted.current === url)
        setState((old) => ({ url, data: old.url === url ? old.data : undefined, error: (error as Error).message }));
    }
  }, [url]);
  const live = useLiveOpen();
  const paper = url ? /^\/api\/runs\/([\w-]+)(\/[\w-]+)?/.exec(url) : null;
  const interval = every && live && paper?.[2] ? Math.max(every, 20_000) : every;
  useEffect(() => {
    void reload();
    if (!interval) return;
    const timer = setInterval(reload, interval);
    return () => clearInterval(timer);
  }, [reload, interval]);
  const pending = useRef<ReturnType<typeof setTimeout> | null>(null);
  useLive(paper?.[2] ? paper[1]! : null, (event) => {
    const route = LIVE_ROUTE[event.kind];
    if (!route || !route.test(url!.split("?")[0]!)) return;
    if (event.done) { void reload(); return; }
    if (pending.current) return; // a burst of log lines reloads at most twice a second
    pending.current = setTimeout(() => { pending.current = null; void reload(); }, 500);
  });
  useEffect(() => () => { if (pending.current) clearTimeout(pending.current); }, []);
  const fresh = state.url === url;
  return { data: fresh ? state.data : undefined, error: fresh ? state.error : undefined, reload };
}

const subscribe = (notify: () => void) => {
  window.addEventListener("popstate", notify);
  return () => window.removeEventListener("popstate", notify);
};
export const usePath = () => useSyncExternalStore(subscribe, () => window.location.pathname);

/** Go to a page inside the app. Where the browser supports it, the change is a view transition: the old screen
 * dissolves into the new one in a quarter of a second, and nothing waits for it. */
export function navigate(to: string) {
  if (to !== window.location.pathname && !mayLeave()) return;
  const go = () => flushSync(() => {
    window.history.pushState(null, "", to);
    window.dispatchEvent(new PopStateEvent("popstate"));
    window.scrollTo(0, 0);
  });
  const transition = (document as Document & { startViewTransition?: (update: () => void) => unknown }).startViewTransition;
  if (transition && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) transition.call(document, go);
  else go();
}

export function Link({ to, className, children, current, go }: {
  to: string; className?: string; children: ReactNode; current?: boolean; go?: () => void;
}) {
  const click = (event: MouseEvent) => {
    if (event.button || event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    if (go) go();
    else navigate(to);
  };
  return (
    <a href={to} className={className} onClick={click} aria-current={current ? "page" : undefined}>
      {children}
    </a>
  );
}

/** The capsule control: its round chip crosses to the other end when the pointer arrives. */
export function Capsule({ children, tone = "coral", busy, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & {
  tone?: "coral" | "green" | "yellow"; busy?: boolean;
}) {
  return (
    <button type="button" {...rest} className={`capsule ${tone}`} disabled={rest.disabled || busy} aria-busy={busy}>
      <span className="capsule-label">{children}</span>
      <span className="capsule-chip" aria-hidden>
        {busy ? <LoaderCircle className="spin" size={18} /> : <ArrowRight size={18} />}
      </span>
    </button>
  );
}

export const STATUS_LABEL: Record<Status, string> = {
  queued: "Waiting", running: "Writing", paused: "Paused", done: "Ready", failed: "Stopped", interrupted: "Interrupted",
  cancelled: "Cancelled",
};

export function StatusTag({ status }: { status: Status }) {
  return <span className={`tag ${status}`}>{STATUS_LABEL[status]}</span>;
}

export function duration(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  if (minutes < 1) return "under a minute";
  if (minutes < 60) return `${minutes} min`;
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

export const when = (seconds: number) =>
  new Date(seconds * 1000).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

/** Re-renders on an interval so elapsed times move. */
export function useNow(every = 15_000) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now() / 1000), every);
    return () => clearInterval(timer);
  }, [every]);
  return now;
}

export function Failure({ message, retry }: { message: string; retry?: () => void }) {
  return (
    <div className="notice bad" role="alert">
      <p>{message}</p>
      {retry && <button type="button" className="quiet" onClick={retry}>Try again</button>}
    </div>
  );
}

export function Skeleton({ lines = 4 }: { lines?: number }) {
  return (
    <div className="skeleton" aria-label="Loading" role="status">
      {Array.from({ length: lines }, (_, i) => <span key={i} style={{ width: `${92 - ((i * 17) % 40)}%` }} />)}
    </div>
  );
}
