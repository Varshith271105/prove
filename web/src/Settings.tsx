import { Eye, EyeOff, KeyRound } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Connect } from "./Connect.tsx";
import { hasModelKey, KEY_FIELDS, loadKeys, saveKeys, type Keys } from "./keys.ts";

/** Your own API keys: saved in this browser only, sent with your requests, never stored on the server. */
export function Settings() {
  const [keys, setKeys] = useState<Keys>(loadKeys);
  const [shown, setShown] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    saveKeys(keys);
    setSaved(true);
  };
  const clear = () => {
    saveKeys({});
    setKeys({});
    setSaved(true);
  };

  return (
    <>
      <header className="paper-head">
        <div className="paper-head-text">
          <h1>Settings</h1>
          <p>Your API keys</p>
        </div>
      </header>
      <form className="new" onSubmit={submit}>
        <fieldset>
          <legend>Your API keys</legend>
          <p className="help">
            Prove uses your own keys for everything it writes and measures. They are saved only in this browser, sent with
            your requests, and never stored on the server. One model key is enough; Gemini and Groq both have free keys.
          </p>
          {!hasModelKey(keys) && <p className="notice bad"><strong>Add at least one model key</strong> (Gemini, Groq, Claude, OpenAI or OpenRouter) to write papers.</p>}
          <div className="two">
            {KEY_FIELDS.map((field) => (
              <label key={field.name} className="field">
                <span><KeyRound size={14} aria-hidden /> {field.label}{field.model ? "" : field.name === "SEMANTIC_SCHOLAR_API_KEY" ? " (recommended)" : " (optional)"}</span>
                <div className="steer-row">
                  <input type={shown === field.name ? "text" : "password"} autoComplete="off" spellCheck={false}
                    value={keys[field.name] ?? ""} placeholder="Paste your key"
                    onChange={(e) => { setKeys({ ...keys, [field.name]: e.target.value }); setSaved(false); }} />
                  <button type="button" className="icon" aria-label={shown === field.name ? `Hide ${field.label} key` : `Show ${field.label} key`}
                    onClick={() => setShown(shown === field.name ? null : field.name)}>
                    {shown === field.name ? <EyeOff size={16} aria-hidden /> : <Eye size={16} aria-hidden />}
                  </button>
                </div>
                <small className="help"><a href={field.url} target="_blank" rel="noreferrer">{field.help}</a></small>
              </label>
            ))}
          </div>
        </fieldset>
        <Connect />
        <div className="send">
          <button type="submit" className="btn primary">Save keys</button>
          <button type="button" className="quiet" onClick={clear}>Remove all keys from this browser</button>
          {saved && <p role="status">Saved in this browser.</p>}
        </div>
      </form>
    </>
  );
}
