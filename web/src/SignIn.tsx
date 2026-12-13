import { useState, type FormEvent } from "react";
import { api, Capsule, Failure } from "./lib.tsx";

export interface Me { user: { id: number; email: string; name: string; admin: boolean } | null; accounts: boolean; signup: boolean }

/** Sign in, or create an account where this server lets people sign up. Administrators are made on the server. */
export function SignIn({ signup, onDone }: { signup: boolean; onDone: () => void }) {
  const [mode, setMode] = useState<"in" | "up">("in");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setProblem("");
    try {
      await api(mode === "in" ? "/api/auth/login" : "/api/auth/signup", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: form.get("email"), password: form.get("password"), name: form.get("name") }),
      });
      onDone();
    } catch (error) {
      setProblem((error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="signin" id="main">
      <form className="signin-card" onSubmit={submit}>
        <h1>{mode === "in" ? "Sign in to Prove" : "Create your account"}</h1>
        {mode === "up" && <label className="field">Name<input name="name" autoComplete="name" required /></label>}
        <label className="field">Email<input name="email" type="email" autoComplete="email" required /></label>
        <label className="field">
          Password
          <input name="password" type="password" minLength={mode === "up" ? 10 : undefined}
            autoComplete={mode === "in" ? "current-password" : "new-password"} required />
        </label>
        {mode === "up" && <p className="help">At least 10 characters.</p>}
        {problem && <Failure message={problem} />}
        <Capsule type="submit" busy={busy}>{mode === "in" ? "Sign in" : "Create account"}</Capsule>
        {!signup && <p className="help">No account yet? Ask the person who runs this server to create one for you.</p>}
        {signup && (
          <button type="button" className="quiet" onClick={() => { setMode(mode === "in" ? "up" : "in"); setProblem(""); }}>
            {mode === "in" ? "New here? Create an account" : "Have an account? Sign in"}
          </button>
        )}
      </form>
    </main>
  );
}
