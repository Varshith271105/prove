import { FilePlus2, Files, FileText, KeyRound, LayoutTemplate, LogOut, Monitor, Moon, Search, Sun } from "lucide-react";
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import type { RunSummary } from "../../shared/types.ts";
import { Link, navigate, STATUS_LABEL, useApi, when } from "./lib.tsx";
import { Mark } from "./Mark.tsx";
import type { Me } from "./SignIn.tsx";
import { setThemeChoice, useThemeChoice, type ThemeChoice } from "./theme.ts";

export const NAV = [
  { to: "/papers", label: "Papers", icon: Files },
  { to: "/new", label: "New paper", icon: FilePlus2 },
  { to: "/venues", label: "Venues", icon: LayoutTemplate },
  { to: "/settings", label: "Settings", icon: KeyRound },
];

const THEMES: { value: ThemeChoice; label: string; icon: typeof Sun }[] = [
  { value: "system", label: "Theme: follow the system", icon: Monitor },
  { value: "light", label: "Theme: light", icon: Sun },
  { value: "dark", label: "Theme: dark", icon: Moon },
];

/** The floating bar: mark, the five places, and search, theme and account. A paper being written is always in view. */
export function Dock({ me, active, onSignOut }: { me: Me; active: string; onSignOut: () => void }) {
  const { data: runs } = useApi<RunSummary[]>("/api/runs", 15_000);
  const writing = runs?.find((r) => r.status === "running");
  const [finding, setFinding] = useState(false);

  useEffect(() => {
    const open = (event: globalThis.KeyboardEvent) => {
      if (event.defaultPrevented || !(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "k") return;
      event.preventDefault();
      setFinding(true);
    };
    window.addEventListener("keydown", open);
    return () => window.removeEventListener("keydown", open);
  }, []);

  return (
    <header className="dock">
      <Link to="/" className="brand"><Mark /><span>Prove</span></Link>
      <nav className="dock-nav" aria-label="Main">
        {NAV.map(({ to, label, icon: Icon }) => (
          <Link key={to} to={to} className="dock-item" current={active === to}>
            <Icon size={17} aria-hidden />
            <span>{label}</span>
          </Link>
        ))}
      </nav>
      <div className="dock-tools">
        {writing && (
          <Link to={`/papers/${writing.id}`} className="dock-live">
            <span className="orbit" aria-hidden />
            <span>Writing: {writing.title}</span>
          </Link>
        )}
        <button type="button" className="dock-find" onClick={() => setFinding(true)} aria-keyshortcuts="Control+K Meta+K">
          <Search size={15} aria-hidden /><span>Find</span><kbd>{/Mac/.test(navigator.platform) ? "⌘K" : "Ctrl K"}</kbd>
        </button>
        <ThemeSwitch />
        {me.accounts && me.user && (
          <button type="button" className="icon" onClick={onSignOut}
            aria-label={`Sign out ${me.user.name}`} title={`Sign out ${me.user.email}${me.user.admin ? " (admin)" : ""}`}>
            <LogOut size={17} aria-hidden />
          </button>
        )}
      </div>
      {finding && <Finder runs={runs ?? []} onClose={() => setFinding(false)} />}
    </header>
  );
}

/** Ctrl or ⌘ K: jump to any paper or place by typing part of its name. */
function Finder({ runs, onClose }: { runs: RunSummary[]; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const [at, setAt] = useState(0);
  useEffect(() => dialog.current?.showModal(), []);

  const wanted = query.trim().toLowerCase();
  const found = [
    ...runs.map((r) => ({
      to: `/papers/${r.id}`, label: r.title, icon: FileText,
      note: [STATUS_LABEL[r.status], r.venue, when(r.created)].filter(Boolean).join(" · "),
    })),
    ...NAV.map((n) => ({ ...n, note: "Go to" })),
  ].filter((item) => `${item.label} ${item.note}`.toLowerCase().includes(wanted)).slice(0, 9);
  const chosen = Math.min(at, found.length - 1);

  const go = (to: string) => { onClose(); navigate(to); };
  const keys = (event: KeyboardEvent) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (found.length) setAt((chosen + (event.key === "ArrowDown" ? 1 : -1) + found.length) % found.length);
    } else if (event.key === "Enter" && found[chosen]) {
      event.preventDefault();
      go(found[chosen].to);
    }
  };

  return (
    <dialog ref={dialog} className="finder" aria-label="Find a paper or page" onClose={onClose}
      onClick={(event) => event.target === dialog.current && onClose()}>
      <div className="finder-field">
        <Search size={18} aria-hidden />
        <input autoFocus value={query} placeholder="Find a paper or page" role="combobox" aria-expanded aria-controls="finder-list"
          aria-activedescendant={found[chosen] ? `find-${chosen}` : undefined} aria-label="Find a paper or page"
          onChange={(event) => { setQuery(event.target.value); setAt(0); }} onKeyDown={keys} />
        <kbd>Esc</kbd>
      </div>
      <ul id="finder-list" role="listbox">
        {found.map(({ to, label, note, icon: Icon }, i) => (
          <li key={to} id={`find-${i}`} role="option" aria-selected={i === chosen} style={{ ["--i" as string]: i }}
            onPointerMove={() => setAt(i)} onClick={() => go(to)}>
            <Icon size={17} aria-hidden />
            <span>{label}</span>
            <small>{note}</small>
          </li>
        ))}
      </ul>
      {!found.length && <p className="empty">Nothing is called “{query}”.</p>}
    </dialog>
  );
}

/** System, light or dark: a radio group (arrow keys move the choice), remembered in this browser. */
function ThemeSwitch() {
  const choice = useThemeChoice();
  const move = (event: KeyboardEvent) => {
    const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const next = THEMES[(THEMES.findIndex((t) => t.value === choice) + step + THEMES.length) % THEMES.length]!;
    setThemeChoice(next.value);
    document.getElementById(`theme-${next.value}`)?.focus();
  };
  return (
    <div className="theme-switch" role="radiogroup" aria-label="Colour theme" onKeyDown={move}>
      {THEMES.map(({ value, label, icon: Icon }) => (
        <button key={value} id={`theme-${value}`} type="button" role="radio" aria-checked={choice === value} aria-label={label}
          title={label} tabIndex={choice === value ? 0 : -1} onClick={() => setThemeChoice(value)}>
          <Icon size={15} aria-hidden />
        </button>
      ))}
    </div>
  );
}
