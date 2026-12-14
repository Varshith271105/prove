import { useState } from "react";
import { api, useApi } from "./lib.tsx";

interface Status { provider: "claude" | "codex"; status: "connected" | "connecting" | "expired" | "disconnected" | "not_installed"; url: string | null; code: string | null; detail: string | null; error: string | null }
const NAME = { claude: "Claude (Pro or Max)", codex: "ChatGPT (Codex)" };
const INSTALL = { claude: "npm install -g @anthropic-ai/claude-code", codex: "npm install -g @openai/codex" };

/** Sign in with your own Claude or ChatGPT subscription through its official CLI (only when Prove runs for you alone). */
export function Connect() {
  const { data, reload } = useApi<{ local: boolean; providers: Status[] }>("/api/connect", 5000);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  if (!data) return null;

  const act = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setProblem("");
    try {
      await work();
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      setBusy(false);
      reload();
    }
  };
  const start = (p: Status["provider"]) => act(async () => {
    const { url } = await api<{ url: string }>(`/api/connect/${p}`, { method: "POST" });
    window.open(url, "_blank", "noopener,noreferrer");
  });

  return (
    <fieldset>
      <legend>Or use your subscription</legend>
      <p className="help">
        Sign in with your own Claude or ChatGPT plan instead of an API key. Each service's official app does the sign-in;
        Prove never sees your password. A personal plan is for your own use, so this works only when Prove runs for you alone.
      </p>
      {!data.local ? <p className="notice">This server has accounts turned on, so use API keys above.</p> : (
        <ul className="targets">
          {data.providers.map((s) => (
            <li key={s.provider}>
              <strong>{NAME[s.provider]}</strong>{" "}
              <span className={`tag ${s.status === "connected" ? "done" : s.status === "expired" ? "failed" : ""}`}>
                {s.status === "connected" ? "Connected" : s.status === "connecting" ? "Waiting for sign-in" : s.status === "expired" ? "Expired"
                  : s.status === "not_installed" ? "Not installed" : "Not connected"}
              </span>
              {s.detail && <small>{s.detail}</small>}
              {s.status === "not_installed" && <small>Install it first: <code>{INSTALL[s.provider]}</code></small>}
              {s.status === "connecting" && s.provider === "codex" && (
                <small>Open <a href={s.url ?? "#"} target="_blank" rel="noreferrer">{s.url}</a> and enter the code <code>{s.code}</code>. This page updates once you have.</small>
              )}
              {s.status === "connecting" && s.provider === "claude" && (
                <div className="steer-row">
                  <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="Paste the code claude.ai shows" autoComplete="off" spellCheck={false} aria-label="Code from claude.ai" />
                  <button type="button" className="btn primary" disabled={busy || !code.trim()}
                    onClick={() => act(async () => { await api(`/api/connect/claude/code`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code }) }); setCode(""); })}>
                    Submit code
                  </button>
                </div>
              )}
              {s.error && s.status !== "connected" && <small className="problem">{s.error}</small>}
              <div className="send">
                {s.status !== "not_installed" && s.status !== "connected" && (
                  <button type="button" className="quiet" disabled={busy} onClick={() => start(s.provider)}>{s.status === "connecting" ? "Open sign-in again" : "Connect"}</button>
                )}
                {(s.status === "connected" || s.status === "expired" || s.status === "connecting") && (
                  <button type="button" className="quiet" disabled={busy} onClick={() => act(() => api(`/api/connect/${s.provider}`, { method: "DELETE" }))}>Disconnect</button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {problem && <p className="notice bad">{problem}</p>}
    </fieldset>
  );
}
