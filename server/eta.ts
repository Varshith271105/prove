/** Estimated time left, as a range. Never a promise to the minute. */
export interface Eta {
  lowMin: number;
  highMin: number;
  basis: "history" | "default";
  runs: number;
}

/** Minutes per stage for a quick run, from one measured run; a thorough run spends more reviewing, a fast one
 * writes every section at once and leaves the reviewing for afterwards. */
export const DEFAULTS = {
  fast: [0.8, 1.5, 0.3, 1.5, 0.3],
  quick: [1, 5, 0.5, 4, 6],
  full: [1, 5, 0.5, 4, 13],
} as const;

export type Kind = keyof typeof DEFAULTS;

export interface Finished {
  kind: Kind;
  stageAt: Record<string, number>;
  finished: number;
}

const median = (values: number[]) => {
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid]! : (sorted[mid - 1]! + sorted[mid]!) / 2;
};

/** Minutes each stage took in earlier clean runs of the same kind, where there is enough to go on. */
export function stageMinutes(history: Finished[], kind: Kind): { minutes: number[]; runs: number } {
  const same = history.filter((h) => h.kind === kind);
  const minutes: number[] = [...DEFAULTS[kind]];
  const used = same.filter((h) => [1, 2, 3, 4, 5].every((n) => h.stageAt[n] !== undefined));
  if (!used.length) return { minutes, runs: 0 };
  for (let n = 1; n <= 5; n++) {
    const spans = used.map((h) => ((n < 5 ? h.stageAt[n + 1]! : h.finished) - h.stageAt[n]!) / 60);
    minutes[n - 1] = Math.max(median(spans), 0.1);
  }
  return { minutes, runs: used.length };
}

export function estimate(opts: {
  kind: Kind;
  step: number; // 0 before the first stage, else 1..5
  stageAt: Record<string, number>;
  now: number;
  history: Finished[];
}): Eta | null {
  const { minutes, runs } = stageMinutes(opts.history, opts.kind);
  const step = Math.min(Math.max(opts.step, 0), 5);
  let left = 0;
  if (step === 0) left = minutes.reduce((a, b) => a + b, 0);
  else {
    const spent = Math.max(opts.now - (opts.stageAt[step] ?? opts.now), 0) / 60;
    left = Math.max(minutes[step - 1]! - spent, minutes[step - 1]! * 0.25);
    for (let n = step + 1; n <= 5; n++) left += minutes[n - 1]!;
  }
  // delays only ever add: busy models, retries
  const low = Math.max(Math.round(left * 0.75), 1);
  const high = Math.max(Math.ceil(left * 1.5), low + 1);
  return { lowMin: low, highMin: high, basis: runs ? "history" : "default", runs };
}
