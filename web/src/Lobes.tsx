import { Check, Pause, X } from "lucide-react";
import { STAGES, type Status } from "../../shared/types.ts";

/** The five stages as a track: a line fills toward the stage being worked on; each stage says its state in words. */
export function Lobes({ step, status }: { step: number; status: Status }) {
  const stopped = status === "failed" || status === "interrupted" || status === "cancelled";
  const current = status === "done" ? 6 : Math.max(step, 1);
  const filled = status === "done" ? 1 : status === "queued" ? 0 : (current - 1) / (STAGES.length - 1);
  return (
    <ol className={`stages ${status}`} aria-label="Progress" style={{ ["--filled" as string]: filled }}>
      {STAGES.map((name, i) => {
        const number = i + 1;
        const state = number < current ? "done" : number > current || status === "queued" ? "ahead"
          : stopped ? "stopped" : status === "paused" ? "paused" : "now";
        const word = state === "done" ? "Done" : state === "now" ? "Working" : state === "stopped" ? "Stopped" : state === "paused" ? "Paused" : "Waiting";
        return (
          <li key={name} className={`stage ${state}`} aria-current={state === "now" ? "step" : undefined}>
            <span className="stage-mark" aria-hidden>
              {state === "done" ? <Check size={14} strokeWidth={3} />
                : state === "stopped" ? <X size={14} strokeWidth={3} />
                : state === "paused" ? <Pause size={12} strokeWidth={3} /> : number}
            </span>
            <strong>{name}</strong>
            <small>{word}</small>
          </li>
        );
      })}
    </ol>
  );
}
