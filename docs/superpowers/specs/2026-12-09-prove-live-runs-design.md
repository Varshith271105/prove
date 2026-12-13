# Prove: live runs, resume without waste, readiness check

Approved in conversation on 2026-12-09 ("I agree to whatever decision that you are taking").
Builds on `2026-12-08-prove-design.md` and the TypeScript app (`server/`, `web/`).

## Intent
Papers take 15 to 40 minutes on free keys. The user must never be confused or idle while one
is written, must be able to steer it while it runs, and must never pay twice for work already
done when a model quota runs out or the process stops.

## Goals
1. **Resume without waste.** A quota or outage pauses the run (state `paused`, reason, time it will
   retry) and the worker retries by itself. Nothing already answered is asked again.
2. **Token ledger.** Count tokens spent and tokens reused, per run, and show them.
3. **Estimated time left.** A range, from the user's own earlier runs when there are any, else defaults.
4. **Readiness check.** Beside the outline stage, a reviewer lists what would strengthen the paper
   (missing baseline, ablation, significance, data or compute detail, limitations). Each item can be
   answered, skipped or ignored. Drafting never waits for it (approach B).
5. **Live instructions.** The user can send an instruction at any time. The engine reads new ones
   at stage boundaries and in every review round. User instructions override the venue template.
6. **Honest ending.** Items still unanswered when the review runs are given to the reviewer as
   evidence gaps, may lower Soundness and Significance, and are listed in the report.

## Non-goals (later slices)
Provider screen for any API or local model; post-draft chat that edits the paper with versions and
undo; the template compliance gate; plugin points. This slice's instruction file is the
mechanism the chat will reuse.

## Anti-goals
Inventing an answer the user skipped. Spending tokens again on resume. A pause the user cannot see.
Promising a time to the minute.

## Design
- **Pause.** The router raises `LLMBusy(reason, retry_after)` when no model can answer for a reason
  that time fixes (daily quota, long rate limit, outage). It is a kind of `LLMError`, but refinement,
  plotting and the fact check let it through. The CLI exits with code 75. The worker marks the job
  `paused`, stores `resumeAt`, and adds a delayed queue job. After 24 pauses it fails.
- **Resume.** Every model answer is cached by exact prompt, so a rerun replays finished work from disk.
  Instructions are fixed per stage in `steering_state.json` on first use, so a rerun builds the same
  prompts and hits the cache.
- **Steering.** `instructions.jsonl` (written by the server) and `readiness.json` and
  `steering_state.json` (written by the engine) live in the run folder. The engine folds instructions
  into the notes it passes to stages 2, 4 and 5 as "author additions".
- **Markers.** Engine lines starting `@@` are for the app, not the user: they refresh the page.
- **ETA.** Worker records when each stage first started. The server takes the median stage durations
  of earlier clean runs in the same mode, else built-in defaults, and shows 0.75x to 1.5x the
  remaining time.

## Left to the builder
Wording of the interface; the exact readiness prompt; default stage timings (from one measured quick run).
