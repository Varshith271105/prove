"""Check a paper against its venue's rules, fix what can be fixed, or move it to another venue.

  python -m prove.formatting <run_dir> check [--venue iclr2025]
  python -m prove.formatting <run_dir> fix [--venue iclr2025] [--no-models]
  python -m prove.formatting <run_dir> move <venue> [--no-models]
  python -m prove.formatting <run_dir> rules [--venue v]                       (prints JSON)
  python -m prove.formatting <run_dir> rules add guidelines|author --url U | --pdf P | --text T
  python -m prove.formatting <run_dir> rules remove <source id>
  python -m prove.formatting <run_dir> rules choose <fingerprint> --value V
  python -m prove.formatting venues
"""
import argparse
import json
import sys

from .. import log


def main():
    parser = argparse.ArgumentParser(prog="python -m prove.formatting")
    parser.add_argument("run_dir")
    parser.add_argument("action", nargs="?", choices=("check", "fix", "move", "rules"), default="check")
    parser.add_argument("target", nargs="?")
    parser.add_argument("extra", nargs="?")
    parser.add_argument("--url")
    parser.add_argument("--pdf")
    parser.add_argument("--text")
    parser.add_argument("--text-file")
    parser.add_argument("--value")
    parser.add_argument("--venue")
    parser.add_argument("--no-models", action="store_true")
    args = parser.parse_args()
    if args.run_dir == "venues":
        from . import rules_of, venues

        out = []
        for v in venues():
            rules = rules_of(v)
            pages = rules.get("pages") or {}
            out.append({"id": v, "name": rules.get("venue", v), "kind": rules.get("kind", "conference"),
                        "pageLimit": pages.get("max")})
        print(json.dumps(out))
        return 0
    if args.action == "rules":
        return rules_command(args)
    if args.action == "check":
        from ..lab.__main__ import run

        report = run(args.run_dir, ["template"], args.venue)["template"]
        for c in report.get("checks", []):
            if c["status"] != "pass":
                log(f"  {c['status']:7} {c['severity']:7} {c['rule']}: {c['detail']}")
        log(f"Done: {report.get('blockers', 0)} blocker(s), {report.get('warnings', 0)} warning(s)")
        return 0
    if args.action == "fix":
        from . import fix

        fix.run(args.run_dir, args.venue, use_models=not args.no_models)
        log("Done")
        return 0
    from . import move

    if not args.target:
        parser.error("move needs a venue")
    try:
        result = move.move(args.run_dir, args.target, use_models=not args.no_models)
    except (move.MoveError, ValueError) as exc:
        log(f"Could not move the paper: {exc}")
        return 2
    print("MOVED " + result["id"], flush=True)
    return 0


def rules_command(args):
    from ..llm import LLMBusy
    from ..revise import Paper
    from . import venue_of_run
    from .guidelines import SourceError
    from . import requirements

    venue = args.venue or venue_of_run(args.run_dir, Paper(args.run_dir).tex())
    if not venue:
        print("This paper does not use a built-in venue template, so there are no rules to add to.", file=sys.stderr, flush=True)
        return 2
    try:
        if args.target == "add":
            text = args.text
            if text == "-":
                text = sys.stdin.read()
            elif args.text_file:
                from pathlib import Path
                text = Path(args.text_file).read_text(encoding="utf-8", errors="replace")
            source = requirements.add_source(args.run_dir, args.extra or "guidelines", url=args.url, pdf=args.pdf, text=text)
            log(f"Read {len(source['rules'])} rule(s) from {source['label']}; {len(source['dropped'])} dropped")
        elif args.target == "remove":
            requirements.remove_source(args.run_dir, args.extra)
        elif args.target == "choose":
            requirements.choose(args.run_dir, venue, args.extra, args.value)
    except (SourceError, LLMBusy) as exc:
        print(f"Could not read the rules: {exc}", file=sys.stderr, flush=True)
        return 2
    print(json.dumps(requirements.state(args.run_dir, venue), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
