import { Check, SendHorizontal } from "lucide-react";
import { useState, type FormEvent } from "react";
import type { Instruction, ReadinessItem, RunDetail } from "../../shared/types.ts";
import { api, Failure } from "./lib.tsx";

export const STAGE_NAME: Record<string, string> = { "2": "Literature", "4": "Writing", "5": "Review" };
const used = (stage: string | null) => (stage ? `Used in ${STAGE_NAME[stage] ?? "a stage"}` : "Will be used at the next step");

/** Both boxes post to the run and let the server's state event refresh the page. */
async function post(run: RunDetail, what: "instructions" | "answers", body: object) {
  await api(`/api/runs/${run.id}/${what}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
}

export function Steer({ run, refresh }: { run: RunDetail; refresh: () => void }) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [problem, setProblem] = useState("");
  const closed = run.step >= 5; // instructions are read before stages 2, 4 and 5

  const send = async (event: FormEvent) => {
    event.preventDefault();
    if (!text.trim()) return;
    setSending(true);
    setProblem("");
    try {
      await post(run, "instructions", { text });
      setText("");
      refresh();
    } catch (error) {
      setProblem((error as Error).message);
    }
    setSending(false);
  };

  return (
    <div className="steer">
      <form onSubmit={send}>
        <label htmlFor="steer">Tell the writer something</label>
        <div className="steer-row">
          <input id="steer" type="text" value={text} onChange={(e) => setText(e.target.value)} disabled={closed}
            placeholder={closed ? "Final review has begun" : "A fact, a request, a style: it is read at the next step"} />
          <button type="submit" className="icon send" disabled={closed || sending || !text.trim()} aria-label="Send">
            <SendHorizontal size={18} aria-hidden />
          </button>
        </div>
      </form>
      <p className="help">
        {closed
          ? "Instructions are read before each stage, and this paper is in its last one."
          : "Your words override the venue template where they conflict. They are never written into the paper as instructions."}
      </p>
      {problem && <Failure message={problem} />}
      {run.instructions.length > 0 && (
        <ul className="sent">
          {run.instructions.map((i: Instruction) => (
            <li key={i.id} className={i.applied ? "applied" : ""}>
              <span>{i.text}</span>
              <small>{used(i.applied)}</small>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function Readiness({ run, refresh }: { run: RunDetail; refresh: () => void }) {
  const open = run.readiness.filter((i) => i.state === "open");
  if (!run.readiness.length) return null;
  const late = run.step >= 5;
  return (
    <section className="panel readiness">
      <h2>Could any of these strengthen your paper?</h2>
      <p className="help">
        {late ? "The final review has begun, so new answers would not reach this draft."
          : "Optional. Writing has already started and does not wait. Answers are used at the next step; anything left is counted as a gap by the reviewer."}
      </p>
      <ul>
        {run.readiness.map((item) => <Question key={item.id} run={run} item={item} late={late} refresh={refresh} />)}
      </ul>
      {open.length === 0 && <p className="help">Nothing left to answer.</p>}
    </section>
  );
}

function Question({ run, item, late, refresh }: { run: RunDetail; item: ReadinessItem; late: boolean; refresh: () => void }) {
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const act = async (skip: boolean) => {
    setBusy(true);
    setProblem("");
    try {
      await post(run, "answers", { itemId: item.id, answer, skip });
      refresh();
    } catch (error) {
      setProblem((error as Error).message);
    }
    setBusy(false);
  };

  if (item.state !== "open")
    return (
      <li className="question done">
        <span className="dot ok" aria-hidden>{item.state === "answered" ? <Check size={14} /> : "–"}</span>
        <div>
          <strong>{item.title}</strong>
          <small>{item.state === "answered" ? `${used(item.applied)}: ${item.answer}` : "Skipped"}</small>
        </div>
      </li>
    );
  return (
    <li className="question">
      <div>
        <strong>{item.title}</strong>
        <span className={`tag sev-${item.severity}`}>{item.severity}</span>
      </div>
      <p>{item.why}</p>
      <label htmlFor={`a-${item.id}`}>{item.question}</label>
      <textarea id={`a-${item.id}`} rows={2} value={answer} disabled={late || busy} onChange={(e) => setAnswer(e.target.value)} />
      {problem && <Failure message={problem} />}
      <div className="question-actions">
        <button type="button" className="quiet" disabled={late || busy || !answer.trim()} onClick={() => act(false)}>Add answer</button>
        <button type="button" className="link" disabled={late || busy} onClick={() => act(true)}>Skip</button>
      </div>
    </li>
  );
}
