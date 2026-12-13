"""How stable is the review? The same paper reviewed several times with fresh model answers (the cache is bypassed).

Reports the spread of the mean rating across runs, and how many of one run's major points come back in the others
(matched by meaning, as the review merges points). A review whose points change every run cannot guide revision.

  python benchmarks/review_stability.py <run folder> [--runs 3] [--venue cvpr2025]

Results go to benchmarks/review_stability.json. The idea follows Sanakalan's council_variance eval; the code is Prove's.
"""
import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import prove  # noqa: E402,F401  (loads .env)
from prove import log  # noqa: E402
from prove.lab import paper_files, venue_review  # noqa: E402
from prove.lab.overlap import embed  # noqa: E402

SAME_POINT = venue_review.SAME_POINT


def recurring(runs):
    """Share of each run's major points that another run also raised, by meaning."""
    shares = []
    for i, run in enumerate(runs):
        mine = [w["point"] for w in run["weaknesses"] if w["severity"] == "major"]
        others = [w["point"] for j, r in enumerate(runs) if j != i for w in r["weaknesses"]]
        if not mine or not others:
            continue
        a, b = embed(mine), embed(others)
        shares.append(float(((a @ b.T).max(1) >= SAME_POINT).mean()))
    return round(statistics.mean(shares), 3) if shares else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--venue")
    args = parser.parse_args()
    tex, _ = paper_files(args.run_dir)
    form = venue_review.form_of_venue(args.venue)
    runs = []
    for n in range(args.runs):
        log(f"Review {n + 1} of {args.runs}")
        runs.append(venue_review.measure(tex, form, sample=100 + n))
    ratings = [r["rating"] for r in runs]
    result = {
        "paper": Path(args.run_dir).name, "runs": args.runs, "ratings": ratings,
        "rating_spread": round(max(ratings) - min(ratings), 2), "rating_sd": round(statistics.pstdev(ratings), 2),
        "scale": runs[0]["scale"], "recommendations": [(r.get("meta") or {}).get("recommendation") for r in runs],
        "major_points_recurring": recurring(runs),
        "major_points_per_run": [sum(w["severity"] == "major" for w in r["weaknesses"]) for r in runs],
    }
    Path(__file__).with_name("review_stability.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
