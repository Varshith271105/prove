import { useCallback, useEffect, useState } from "react";
import { Ambient } from "./Ambient.tsx";
import { Dock, NAV } from "./Dock.tsx";
import { useGlass } from "./glass.ts";
import { Landing } from "./Landing.tsx";
import { api, usePath } from "./lib.tsx";
import { Preloader } from "./motion.tsx";
import { SignIn, type Me } from "./SignIn.tsx";
import { NewPaper } from "./NewPaper.tsx";
import { Papers } from "./Papers.tsx";
import { Venues } from "./Pages.tsx";
import { Settings } from "./Settings.tsx";

export function App() {
  const [me, setMe] = useState<Me | null>(null);
  const refresh = useCallback(() => { api<Me>("/api/auth/me").then(setMe, () => setMe({ user: null, accounts: true, signup: false })); }, []);
  useEffect(() => {
    refresh();
    window.addEventListener("prove:signin", refresh); // a session that expired brings the sign-in screen back
    return () => window.removeEventListener("prove:signin", refresh);
  }, [refresh]);
  const path = usePath();
  if (path === "/") return <Landing />; // the home screen is for everyone, signed in or not
  if (!me) return null;
  if (me.accounts && !me.user) return <><Ambient /><SignIn signup={me.signup} onDone={refresh} /></>;
  return <Shell me={me} onSignOut={async () => { await api("/api/auth/logout", { method: "POST" }).catch(() => {}); refresh(); }} />;
}

function Shell({ me, onSignOut }: { me: Me; onSignOut: () => void }) {
  const path = usePath();
  const paper = /^\/papers\/([\w-]+)$/.exec(path)?.[1];
  useGlass();
  const active = paper ? "/papers" : path;

  useEffect(() => {
    const here = NAV.find((n) => n.to === active);
    document.title = here ? `${here.label} · Prove` : "Prove";
  }, [active]);

  return (
    <div className="shell">
      <Preloader />
      <Ambient />
      <a className="skip" href="#main">Skip to content</a>
      <Dock me={me} active={active} onSignOut={onSignOut} />
      <main id="main" key={active}>
        {path === "/new" ? <NewPaper />
          : path === "/venues" ? <Venues />
          : path === "/settings" ? <Settings />
          : <Papers id={paper} />}
      </main>
      <footer className="foot">Drafts are a starting point. Read every claim before you submit.</footer>
    </div>
  );
}

