"""Revise a finished paper.

  python -m prove.revise <run_dir> status            plan, versions and decisions as JSON (no model calls)
  python -m prove.revise <run_dir> run [--rounds 3]  measure, revise, keep only what passes every gate
  python -m prove.revise <run_dir> ready [--rounds 3] revise in rounds until it meets the targets (see ready.py)
  python -m prove.revise <run_dir> restore <n>       make version n the paper again
  python -m prove.revise <run_dir> review            proposals, decision record and mode as JSON
  python -m prove.revise <run_dir> mode <autopilot|review>
  python -m prove.revise <run_dir> decide --from <file.json>   {edit id: "approve" | "reject"}, decided by the author
  python -m prove.revise <run_dir> signoff [--note "..."]      the author's final approval of the current version
"""
import argparse
import json
import sys

from .. import log
from . import Paper, ReviseError, restore


def main():
    parser = argparse.ArgumentParser(prog="python -m prove.revise")
    parser.add_argument("run_dir")
    parser.add_argument("command", choices=("status", "run", "ready", "restore", "review", "mode", "decide", "signoff"))
    parser.add_argument("n", nargs="?")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--from", dest="source")
    parser.add_argument("--note", default="")
    parser.add_argument("--review", dest="review_mode", action="store_const", const=True, default=None,
                        help="run: store gated changes as proposals for the author")
    parser.add_argument("--autopilot", dest="review_mode", action="store_const", const=False,
                        help="run: keep gated changes at once")
    args = parser.parse_args()
    from . import orchestrator, review

    try:
        if args.command == "status":
            print(json.dumps(orchestrator.status(args.run_dir), ensure_ascii=False))
        elif args.command == "restore":
            if args.n is None or not str(args.n).isdigit():
                parser.error("restore needs a version number")
            print(json.dumps(restore(Paper(args.run_dir), int(args.n))))
        elif args.command == "review":
            print(json.dumps(review.status(Paper(args.run_dir)), ensure_ascii=False))
        elif args.command == "mode":
            print(json.dumps({"mode": review.set_mode(Paper(args.run_dir).base, args.n)}))
        elif args.command == "decide":
            if not args.source:
                parser.error("decide needs --from <file.json>")
            from pathlib import Path

            try:
                decisions = json.loads(Path(args.source).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ReviseError("The decisions could not be read.") from exc
            print(json.dumps(review.decide(Paper(args.run_dir), decisions), ensure_ascii=False))
        elif args.command == "signoff":
            print(json.dumps(review.sign_off(Paper(args.run_dir), args.note), ensure_ascii=False))
        elif args.command == "ready":
            from . import ready

            ready.run(args.run_dir, max(1, min(args.rounds, 5)))
            log("Done")
        else:
            orchestrator.run(args.run_dir, max(1, min(args.rounds, 6)), review_mode=args.review_mode)
            log("Done")
    except ReviseError as exc:
        sys.exit(f"Error: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
