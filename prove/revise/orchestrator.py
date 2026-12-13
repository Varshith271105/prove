"""The orchestrator: measure, plan from the rule table, hand one step to the agent that owns it, and keep the
result only if it passes every gate. Otherwise the paper stays exactly as it was.

Gates for a revision, in order (the first that fails rejects it):
  1. the patches land exactly in the text (anything else is dropped)
  2. nothing is added that your notes or the paper do not already say (numbers and claims)
  3. an independent check agrees each targeted criticism is answered or partly answered
  4. the paper compiles and is no longer than before, or than the venue limit
  5. the share of text the AI detectors flag does not rise by more than 5 points
Citing close work and rewording copied text have their own checks (see sources.py) in place of 2 and 3; gates 4
and 5 are the same for everyone, and a new reference must also appear in the finished PDF.
The review is measured again only at the end: a single review is too noisy to judge one edit by
(in our benchmark its rating could not tell accepted from rejected papers).
"""
import os
import time
import unicodedata

from .. import latex, log
from ..agents import facts
from ..lab import load as load_report, save as save_report
from ..llm import LLMBusy, LLMError, get_router
from ..scholar import Scholar
from ..agents.literature import norm_title
from . import review as proposals
from . import Paper, ReviseError, policy, read_json, record_scores, reviser, snapshot, sources, versions, _write_json

STATE = "revise_state.json"
AI_RISE = 5  # points of flagged text a revision may add before it is rejected
# limits for one automatic run, so it cannot loop or spend a day's quota; what is left waits for the next run
MAX_STEPS = int(os.environ.get("PROVE_REVISE_MAX_STEPS", 12))
STALL = 3  # refused steps in a row of one kind: that agent is not making progress, the rest of its items need the author
TOKEN_BUDGET = int(os.environ.get("PROVE_REVISE_TOKENS", 600_000))  # live model tokens per run
PER_ROUND = 3  # criticisms handed to the reviser at once
WORSE_SHARE = 0.05  # a review this much of its scale lower than before the run offers an undo


def got_worse(before, after):
    """Why the review after a run is worse than before it, or None. Offered as an undo, never done by itself:
    a single review is noisy, so the author decides."""
    if not before or not after or not before.get("ok", True) or not after.get("ok", True):
        return None
    reasons = []
    if before.get("leaning") == "accept" and after.get("leaning") == "reject":
        reasons.append("the review now leans to reject")
    scale = after.get("scale") or [1, 10]
    try:
        drop = float(before["rating"]) - float(after["rating"])
        if drop >= WORSE_SHARE * (scale[1] - scale[0]):
            reasons.append(f"the rating fell from {before['rating']} to {after['rating']}")
    except (KeyError, TypeError, ValueError):
        pass
    major = lambda r: sum(1 for w in r.get("weaknesses", []) if w.get("severity") == "major")
    if major(after) > major(before):
        reasons.append(f"major points rose from {major(before)} to {major(after)}")
    return "; ".join(reasons) or None


def load_state(paper):
    return read_json(paper.base / STATE, {"kinds": {}, "attempted": [], "decisions": []})


def save_state(paper, state):
    state["decisions"] = state["decisions"][-200:]
    _write_json(paper.base / STATE, state)


def decide(state, kind, text, **extra):
    entry = {"at": int(time.time()), "kind": kind, "text": text, **extra}
    state["decisions"].append(entry)
    log(f"   {kind}: {text}")
    return entry


def venue_of(paper):
    """The built-in venue folder this run used, so the review uses that venue's form."""
    from .. import ROOT

    job = read_json(paper.base / "job.json", {}) or {}
    args = job.get("args") or []
    if "--latex_template_dir" in args:
        from pathlib import Path

        folder = Path(args[args.index("--latex_template_dir") + 1])
        if folder.parent.resolve() == (ROOT / "templates").resolve():
            return folder.name
    return None


def measure(paper, names):
    from ..lab.__main__ import run as lab_run

    log(f"Measuring: {', '.join(names)}")
    lab_run(paper.base, names, venue_of(paper))
    record_scores(paper)


def current_plan(paper, state=None):
    state = state or load_state(paper)
    pages, limit = paper.pages(), paper.page_limit()
    tex = paper.tex()
    titles = sources.entries(paper.bib())
    cited = [titles[k] for k in sources.cited_keys(tex) if titles.get(k)]
    return policy.plan(load_report(paper.base), paper.version(), state["kinds"], state["attempted"], pages, limit,
                       tex, cited, state.get("reasons"))


def status(run_dir):
    """Everything the app shows, without calling any model."""
    paper = Paper(run_dir)
    state = load_state(paper)
    from .ready import readiness, status as ready_status

    return {"version": paper.version(), "plan": current_plan(paper, state), "versions": versions(paper),
            "ready": ready_status(run_dir), "targets": readiness(load_report(paper.base), state.get("kinds"), paper.version()),
            "decisions": state["decisions"][-60:], "agents": policy.AGENTS, "detector": policy.detector_trust(),
            "has_notes": bool(paper.notes().strip()), "page_limit": paper.page_limit(), "pages": paper.pages(),
            "review": proposals.status(paper)}


def _ai_share(tex):
    from ..lab import ai_signal

    return ai_signal.measure(tex)


def attempt(paper, targets, state, router, mode="fix"):
    """One revision of the paper for `targets`. Returns the decision entry; the paper changes only if accepted."""
    old = paper.tex()
    notes = paper.notes() or old
    points = [t["point"] for t in targets]
    proposal = reviser.propose(old, targets, paper.notes(), router, mode=mode)
    for s in proposal["skipped"]:
        try:
            log(f"   reviser skipped point {s.get('point')}: {s.get('why', '')}")
        except (TypeError, ValueError):
            pass
    new, applied, dropped = reviser.apply_edits(old, proposal["edits"], keep_original=mode == "acknowledge")
    base = {"points": points, "dropped": [{"why": d["reason"], "find": d.get("find", "")[:160]} for d in dropped],
            "skipped": [str(s.get("why", ""))[:200] for s in proposal["skipped"]]}
    if not applied:
        return decide(state, "rejected", "The reviser proposed no edit that could be placed in the text", **base)

    flagged = facts.problems(old, new, notes)
    if flagged:
        kept, removed = reviser.strip_flagged(applied, flagged)
        new, applied, _ = reviser.apply_edits(old, kept, keep_original=mode == "acknowledge")
        if not applied or facts.problems(old, new, notes):
            return decide(state, "rejected", "The edits added details that are not in your notes", unsupported=flagged[:8], **base)
        base["removed_for_unsupported_details"] = len(removed)

    verdicts = reviser.check(targets, applied, router, mode=mode)
    keep = [e for e in applied if verdicts.get(_point(e), {}).get("verdict") in ("answered", "partly")]
    base["verdicts"] = {points[n - 1]: v for n, v in verdicts.items() if 0 < n <= len(points)}
    if not keep:
        return decide(state, "rejected", "The independent check found no criticism answered by the edits", **base)
    if len(keep) < len(applied):
        new, keep, _ = reviser.apply_edits(old, keep, keep_original=mode == "acknowledge")

    problem = land(paper, new)
    if problem:
        return decide(state, "rejected", problem, **base)
    answered = [p for p, v in base["verdicts"].items() if v["verdict"] == "answered"]
    partly = [p for p, v in base["verdicts"].items() if v["verdict"] == "partly"]
    return decide(state, "accepted", f"{len(keep)} edit(s) kept: {len(answered)} point(s) answered, {len(partly)} partly",
                  edits=[{"before": e["find"][:400], "after": e["replace"][:600], "point": points[_point(e) - 1] if 0 < _point(e) <= len(points) else ""}
                         for e in keep], **base)


def land(paper, new, ref=None):
    """Make `new` the paper if it passes the gates every agent shares. Returns why not, or None once it is published.

    In review mode (paper.review set by run()) the same gates run, but a change that passes is stored as a proposal for
    the author (paper.proposal) instead of being published, and the paper and its .bib stay exactly as they were."""
    proposing = bool(getattr(paper, "review", False))
    path = paper.bib_path() if ref and ref["entry"] else None
    old_bib = path.read_bytes() if path else None
    if path:
        path.write_text(sources.with_entry(paper.bib(), ref), encoding="utf-8")
    problem = "The change was interrupted"
    try:
        problem = _land(paper, new, ref, publish=not proposing)
    finally:
        if (problem or proposing) and path:
            path.write_bytes(old_bib)
        paper.tidy()
    if proposing and not problem:
        paper.proposal = proposals.store(paper, paper.tex(), new, ref)
        if paper.proposal is None:
            return "The change left the text as it was"
    return problem


def _land(paper, new, ref, publish=True):
    pdf, error = paper.compile(new)
    if not pdf:
        return f"The revised paper did not compile: {error}"
    old_pages, new_pages, limit = paper.pages(), paper.pages(pdf), paper.page_limit()
    allowed = max(limit, old_pages) if limit else old_pages
    if new_pages > allowed:
        return f"The revision runs to page {new_pages}; at most {allowed} is allowed"
    if ref and norm_title(ref["title"]) not in norm_title(unicodedata.normalize("NFKC", latex.pdf_text(pdf))):
        return "The new reference does not appear in the finished PDF"

    report = load_report(paper.base)
    before = report.get("ai_signal") if (report.get("ai_signal") or {}).get("version") == paper.version() else None
    after = None
    try:
        after = _ai_share(new)
        if before is None:  # no current reading of the old text (or one from an older instrument): measure it now
            before = {"ok": True, **_ai_share(paper.tex())}
    except Exception as exc:  # noqa: BLE001 - a detector that cannot run must not block writing fixes
        log(f"   ! AI signal not checked: {exc}")
    if before and before.get("ok") and after and after["flagged_share"] > before["flagged_share"] + AI_RISE:
        return f"Flagged AI text rose from {before['flagged_share']}% to {after['flagged_share']}%"

    if not publish:
        return None
    paper.publish(new, pdf)
    if after:
        from ..lab import version_of

        save_report(paper.base, "ai_signal", version_of(new), {"at": int(time.time()), "seconds": 0, "ok": True, **after})
    return None


def _changes(edits, point):
    return [{"before": e["find"][:600], "after": e["replace"][:1200], "point": point} for e in edits]


def attempt_cite(paper, target, state, router, scholar):
    """Cite one close paper. Raises sources.Unavailable when the lookup service is down."""
    title = target["title"]
    try:
        if not paper.bib_path():
            raise ReviseError("The paper has no .bib file to add a reference to.")
        ref = sources.reference(title, paper.bib(), scholar)
        new, edits = sources.cite(paper.tex(), ref, router)
        problem = land(paper, new, ref)
        if problem:
            raise ReviseError(problem)
    except ReviseError as exc:
        return decide(state, "rejected", f"Not cited: {title}. {exc}", points=[title])
    corrected = len(edits) - 1
    return decide(state, "accepted", f"Cited {title}" + (f" and corrected {corrected} sentence(s) it contradicted" if corrected else ""),
                  points=[title], reference=sources.describe(ref), edits=_changes(edits, title))


def attempt_reword(paper, target, state, router, scholar):
    """Reword or credit one sentence that matches a published paper."""
    source = target["source"]
    point = f"Matches {source}"
    try:
        try:
            ref = sources.reference(source, paper.bib(), scholar) if paper.bib_path() else None
        except ReviseError:
            ref = None  # fine for a stock phrase; anything that needs the citation is refused later
        new, edits, credited = sources.reword(paper.tex(), target, ref, sources.source_texts(source, scholar), router)
        problem = land(paper, new, ref if credited else None)
        if problem:
            raise ReviseError(problem)
    except ReviseError as exc:
        return decide(state, "rejected", f"Not reworded. {exc}", points=[target["sentence"][:300]])
    extra = {"reference": sources.describe(ref)} if credited and ref else {}
    return decide(state, "accepted", f"Reworded a sentence that matched {source}" + (" and cited it" if credited else "; a common phrase, so no citation"),
                  points=[target["sentence"][:300]], edits=_changes(edits, point), **extra)


def attempt_format(paper, targets, state, router):
    """Hand the failed desk checks to the template checker; it keeps only changes that pass its own gates."""
    from ..formatting import fix

    decisions = fix.run(paper.base, router=router)
    kept = [d["text"] for d in decisions if d["kind"] == "accepted"]
    refused = [d["text"] for d in decisions if d["kind"] == "rejected"]
    checks = [t["check"] for t in targets]
    if kept:
        return decide(state, "accepted", "Template checker: " + "; ".join(kept), points=checks, refused=refused)
    return decide(state, "rejected", "Template checker changed nothing: " + ("; ".join(refused) or "no repair applied"), points=checks)


def attempt_humanise(paper, target, state, router):
    """Rewrite the paragraphs the detector flags, each under the humaniser's own gates, then the shared ones."""
    from . import humanise

    old = paper.tex()
    point = f"{target['flagged_share']}% of passages flagged"
    try:
        new, kept, refused, plain_changes = humanise.humanise(old, paper.notes() or old, router)
    except ai_signal_error() as exc:
        return decide(state, "rejected", f"The humaniser could not run: {exc}", points=[point])
    reasons = [f"{r['paragraph'][:80]}...: {r['why']}" for r in refused]
    if not kept and not plain_changes:
        return decide(state, "rejected", "No flagged paragraph could be rewritten without changing what it says", points=[point],
                      refused=reasons)
    problem = land(paper, new)
    if problem:
        return decide(state, "rejected", problem, points=[point], refused=reasons)
    return decide(state, "accepted", (f"Removed {plain_changes} stock phrase(s); " if plain_changes else "") +
                  f"rewrote {len(kept)} flagged paragraph(s) in plainer style; {len(refused)} left as they were",
                  points=[point], edits=_changes([{"find": k["before"], "replace": k["after"]} for k in kept], point), refused=reasons)


def ai_signal_error():
    from ..lab import ai_signal

    return ai_signal.LabError


def refresh_report(paper):
    """Bring the drafting report's checks up to date with the revised text, so it never describes an older version."""
    path = paper.base / "run_report.json"
    report = read_json(path, None)
    if not isinstance(report, dict):
        return
    tex, notes = paper.tex(), paper.notes()
    try:
        total, main = latex.page_counts(paper.base / "final_paper.pdf")
        report.update(pages_total=total, main_text_ends_on_page=main)
    except Exception:  # noqa: BLE001 - the page count is a convenience
        pass
    if notes:
        report["numbers_not_found_in_notes"] = latex.new_numbers(tex, notes)
        report["table_numbers_not_found_in_log"] = latex.unverified_numbers(tex, notes)
    report["updated_after_revision"] = {"at": int(time.time()), "version": paper.version()}
    _write_json(path, report)


def _point(edit):
    try:
        return int(edit.get("point"))
    except (TypeError, ValueError):
        return 0


def _need(paper):
    """What has to be measured first: the review and AI signal of this exact text, and the others at least once and
    again whenever their instrument has changed (a result from an older instrument would steer by the old rules)."""
    report, version = load_report(paper.base), paper.version()
    ok = lambda n: bool((report.get(n) or {}).get("ok"))  # noqa: E731
    older = lambda n: (report.get(n) or {}).get("version") == "older-instrument"  # noqa: E731
    return [n for n in ("ai_signal", "review", "template") if not ok(n) or report[n].get("version") != version] + \
        [n for n in ("novelty", "overlap") if not ok(n) or older(n)]


def _queue(steps):
    """[(mode, targets)] in the rule table's order."""
    queue = []
    for step in steps:
        if step["status"] != "ready":
            continue
        targets = step["targets"]
        if step["rule"] == "writing_weakness":
            queue += [("fix", targets[i:i + PER_ROUND]) for i in range(0, len(targets), PER_ROUND)]
        elif step["rule"] == "acknowledge_limits":
            queue.append(("acknowledge", targets[:5]))
        elif step["rule"] == "copied_text":
            queue += [("reword", [t]) for t in targets]
        elif step["rule"] == "template":
            queue.append(("format", targets))
        elif step["rule"] == "uncited_close_work":
            queue += [("cite", [t]) for t in targets]
        elif step["rule"] == "ai_signal":
            queue.append(("humanise", targets[:1]))
    return queue


WORK = {  # mode: (what the log says, prefix of the attempted key, its field, who did it, label of the version)
    "fix": ("answering {n} reviewer point(s)", "", "point", "reviser", "answered reviewer points"),
    "acknowledge": ("stating {n} limit(s) plainly", "limits:", "point", "reviser", "stated limits plainly"),
    "reword": ("rewording a sentence that matches a published paper", "copied:", "sentence", "rewording", "reworded matching text"),
    "cite": ("citing a close paper", "cite:", "title", "citer", "cited close work"),
    "format": ("fixing the layout for the venue", "format:", "check", "formatter", "met the venue's rules"),
    "humanise": ("rewriting the passages the AI detector flags", "humanise:", "version", "humaniser", "rewrote flagged passages"),
}


def run(run_dir, rounds=3, router=None, scholar=None, review_after=True, review_mode=None):
    """Work through the plan until the agents have nothing left to do or the quota runs out.

    `rounds` limits the reviser, whose edits are matters of judgement. Every uncited close paper and every copied
    sentence is handled, however many there are.
    `review_mode`: True stores each gated change as a proposal for the author (see review.py) instead of keeping it;
    False keeps it at once (autopilot); None follows the paper's setting (autopilot unless the author chose review).
    """
    paper = Paper(run_dir)
    paper.review = proposals.mode(paper.base) == "review" if review_mode is None else bool(review_mode)
    router, scholar = router or get_router(), scholar or Scholar()
    state = load_state(paper)
    state.setdefault("reasons", {})
    start = snapshot(paper, "As drafted" if not versions(paper) else "Before automatic revision", by="author")
    done, proposed = [], []
    try:
        need = _need(paper)
        if need:
            measure(paper, need)
        review = load_report(paper.base).get("review") or {}
        review_before = dict(review)
        unknown = [w["point"] for w in review.get("weaknesses", []) if w["point"] not in state["kinds"]]
        if unknown:
            log("Sorting the review's points: writing or new evidence")
            state["kinds"].update(dict(zip(unknown, policy.classify(unknown, router))))
            save_state(paper, state)
        steps = current_plan(paper, state)
        for step in steps:
            if step["status"] in ("blocked", "todo"):
                decide(state, "noted", f"{step['agent_name']}: {step['title']}", rule=step["rule"], why=step["why"])
        queue = _queue(steps)
        judged = [item for item in queue if item[0] in ("fix", "acknowledge")][rounds:]
        queue = [item for item in queue if not any(item is j for j in judged)]
        if not queue:
            decide(state, "stopped", "Nothing is left that rewriting can honestly fix; the rest needs you or a later agent")
        if len(queue) > MAX_STEPS:
            decide(state, "noted", f"{len(queue)} steps are planned; this run does the first {MAX_STEPS}. Run it again for the rest.")
            queue = queue[:MAX_STEPS]
        spent_before, refused_in_a_row, stalled = getattr(router, "live_tokens", 0), {}, set()
        for number, (mode, batch) in enumerate(queue, 1):
            spent = getattr(router, "live_tokens", 0) - spent_before
            if spent > TOKEN_BUDGET:
                decide(state, "paused", f"Stopped after {number - 1} step(s): this run used its budget of {TOKEN_BUDGET:,} model tokens "
                       f"({spent:,} used). Run it again to continue; accepted versions are kept.")
                break
            what, prefix, field, agent, label = WORK[mode]
            if mode in stalled:
                continue
            if refused_in_a_row.get(mode, 0) >= STALL:
                stalled.add(mode)
                decide(state, "stopped", f"{policy.AGENTS[agent]['name']}: stopped after {STALL} refused changes in a row; "
                       "its remaining items most likely need you. The other agents carry on.")
                continue
            if mode == "format" and paper.review:
                # the template checker publishes its own repairs; in review mode it waits for an autopilot run
                decide(state, "noted", "Template fixes are made on autopilot only: run Make it submission-ready for them.",
                       points=[str(t.get(field, "")) for t in batch][:5])
                continue
            log(f"Step {number} of {len(queue)}: {what.format(n=len(batch))}")
            paper.proposal = None
            try:
                if mode == "format":
                    entry = attempt_format(paper, batch, state, router)
                elif mode == "cite":
                    entry = attempt_cite(paper, batch[0], state, router, scholar)
                elif mode == "reword":
                    entry = attempt_reword(paper, batch[0], state, router, scholar)
                elif mode == "humanise":
                    entry = attempt_humanise(paper, batch[0], state, router)
                else:
                    entry = attempt(paper, batch, state, router, mode)
            except sources.Unavailable as exc:
                decide(state, "paused", f"Skipped for now: {exc}. Run it again later.", points=[batch[0][field][:300]])
                continue
            except (LLMBusy, LLMError):
                raise  # the quota or the models: the whole run pauses, as before
            except Exception as exc:  # noqa: BLE001 - one broken step must not stop the others
                # a step changes the paper only through land(), after every gate, so the paper is as it was
                log(f"   ! step failed: {type(exc).__name__}: {exc}")
                entry = decide(state, "rejected", f"This step failed ({type(exc).__name__}: {str(exc)[:200]}); the paper was not changed.",
                               points=[str(batch[0].get(field, ""))[:300]])
            # only now: a step cut short by the quota must be tried again next time
            state["attempted"] += [prefix + t[field] for t in batch]
            entry.update(mode=mode, agent=agent)
            refused_in_a_row[mode] = 0 if entry["kind"] == "accepted" else refused_in_a_row.get(mode, 0) + 1
            name = policy.AGENTS[agent]["name"]
            if entry["kind"] == "accepted" and paper.review and getattr(paper, "proposal", None):
                entry["kind"] = "proposed"
                proposed.append(mode)
                entry["text"] = f"Proposed for your review: {entry['text']}"
                entry["proposal"] = paper.proposal["id"]
                entry.pop("edits", None)  # the proposal holds them, with their diffs
                proposals.update(paper.base, paper.proposal["id"], label=f"{name}: {label}", agent=agent, mode=mode,
                              points=entry.get("points", []), summary=entry["text"])
            elif entry["kind"] == "accepted":
                done.append(mode)
                item = snapshot(paper, f"{name}: {label}", by=agent, note="; ".join(entry.get("points", [])))
                entry["version_n"] = item["n"]
                proposals.record(paper.base, "autopilot", "kept", f"{name}: {entry['text']}", agent=agent, mode=mode,
                              version_n=item["n"])
            else:
                state["reasons"].update({prefix + t[field]: entry["text"] for t in batch})
            save_state(paper, state)
        if done:
            # the review costs several model calls; a loop of rounds measures it once, at the end
            again = (["review"] if review_after else []) + (["overlap"] if "reword" in done else [])
            if again:
                measure(paper, again)
                decide(state, "measured", "Measured again after the changes: " + " and ".join(again))
            worse = got_worse(review_before, load_report(paper.base).get("review"))
            if worse and "review" in again:
                decide(state, "undo_offered", f"The review got worse after these changes ({worse}). "
                       f"A single review is noisy, so nothing was undone: restore version {start['n']} if you agree.",
                       version_n=start["n"])
    except LLMBusy as exc:
        decide(state, "paused", f"Stopped early: {exc}. Run it again later; accepted versions are kept.")
    except LLMError as exc:
        decide(state, "stopped", f"A model call failed: {str(exc)[:300]}")
    finally:
        paper.tidy()
        record_scores(paper)
        save_state(paper, state)
        if done:
            refresh_report(paper)
    log(f"Done: {len(done)} change(s) kept" + (f", {len(proposed)} proposed for your review" if proposed else ""))
    state["kept_this_run"] = len(done)
    state["proposed_this_run"] = len(proposed)
    return state
