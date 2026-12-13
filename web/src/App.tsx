import { Activity, FilePlus2, Files, KeyRound, LayoutTemplate, LogOut, Monitor, Moon, Sun } from "lucide-react";
import { useCallback, useEffect, useState, type KeyboardEvent } from "react";
import type { RunSummary } from "../../shared/types.ts";
import { api, Link, STATUS_LABEL, useApi, usePath, when } from "./lib.tsx";
import { Preloader } from "./motion.tsx";
import { SignIn, type Me } from "./SignIn.tsx";
import { NewPaper } from "./NewPaper.tsx";
import { Papers } from "./Papers.tsx";
import { System, Venues } from "./Pages.tsx";
import { Settings } from "./Settings.tsx";
import { setThemeChoice, useThemeChoice, type ThemeChoice } from "./theme.ts";

const NAV = [
  { to: "/", label: "Papers", icon: Files },
  { to: "/new", label: "New paper", icon: FilePlus2 },
  { to: "/venues", label: "Venues", icon: LayoutTemplate },
  { to: "/system", label: "System", icon: Activity },
  { to: "/settings", label: "Settings", icon: KeyRound },
];

export function App() {
  const [me, setMe] = useState<Me | null>(null);
  const refresh = useCallback(() => { api<Me>("/api/auth/me").then(setMe, () => setMe({ user: null, accounts: true, signup: false })); }, []);
  useEffect(() => {
    refresh();
    window.addEventListener("prove:signin", refresh); // a session that expired brings the sign-in screen back
    return () => window.removeEventListener("prove:signin", refresh);
  }, [refresh]);
  if (!me) return null;
  if (me.accounts && !me.user) return <SignIn signup={me.signup} onDone={refresh} />;
  return <Shell me={me} onSignOut={async () => { await api("/api/auth/logout", { method: "POST" }).catch(() => {}); refresh(); }} />;
}

function Shell({ me, onSignOut }: { me: Me; onSignOut: () => void }) {
  const path = usePath();
  const paper = /^\/papers\/([\w-]+)$/.exec(path)?.[1];
  const active = paper ? "/" : path;

  useEffect(() => {
    const here = NAV.find((n) => n.to === active);
    document.title = here ? `${here.label} · Prove` : "Prove";
  }, [active]);

  return (
    <div className="shell">
      <Preloader />
      <a className="skip" href="#main">Skip to content</a>
      <nav className="rail" aria-label="Main">
        <Link to="/" className="brand">
          <svg viewBox="0 0 32 32" width="28" height="28" aria-hidden>
            <rect x="7" y="4" width="18" height="24" rx="2" className="brand-back" />
            <rect x="4" y="7" width="18" height="24" rx="2" className="brand-front" />
            <path d="M8 14h10M8 18h10M8 22h6" className="brand-lines" />
          </svg>
          Prove
        </Link>
        {NAV.map(({ to, label, icon: Icon }) => (
          <Link key={to} to={to} className="rail-item" current={active === to}>
            <Icon size={18} aria-hidden />
            <span>{label}</span>
          </Link>
        ))}
        <Recent current={paper} />
        <p className="rail-note">Drafts are a starting point. Read every claim before you submit.</p>
        <ThemeSwitch />
        {me.accounts && me.user && (
          <div className="rail-user">
            <span title={me.user.email}>{me.user.name}{me.user.admin ? " (admin)" : ""}</span>
            <button type="button" className="rail-item" onClick={onSignOut}><LogOut size={16} aria-hidden /><span>Sign out</span></button>
          </div>
        )}
      </nav>
      <main id="main" key={active}>
        {path === "/new" ? <NewPaper />
          : path === "/venues" ? <Venues />
          : path === "/settings" ? <Settings />
          : path === "/system" ? <System />
          : <Papers id={paper} />}
      </main>
    </div>
  );
}

const THEMES: { value: ThemeChoice; label: string; icon: typeof Sun }[] = [
  { value: "system", label: "Theme: follow the system", icon: Monitor },
  { value: "light", label: "Theme: light", icon: Sun },
  { value: "dark", label: "Theme: dark", icon: Moon },
];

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

/** The five most recent papers, always one click away, each with its state in words. */
function Recent({ current }: { current?: string }) {
  const { data } = useApi<RunSummary[]>("/api/runs", 15_000);
  if (!data?.length) return null;
  return (
    <div className="rail-recent">
      <h2>Recent</h2>
      <ul>
        {data.slice(0, 5).map((r) => (
          <li key={r.id}>
            <Link to={`/papers/${r.id}`} current={r.id === current}>
              <span className={`dot ${r.status}`} aria-hidden />
              <span className="rail-recent-title">{r.title}</span>
              <small>{[STATUS_LABEL[r.status], r.venue, when(r.created)].filter(Boolean).join(" · ")}</small>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
