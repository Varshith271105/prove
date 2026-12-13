"""Stands in for the engine so the app can be exercised without spending model quota.

  $env:PROVE_ENGINE = "tests.fake_engine"
  $env:FAKE_PAUSE = "1"    # pause once at stage 3, as if the free quota ran out
"""
import json
import os
import shutil
import sys
import time
from pathlib import Path

from prove.steering import Steering, author_block

STAGES = ["Outline", "Literature review", "Figures", "Writing sections", "Review and refinement"]
ITEMS = [
    {"id": "baseline", "kind": "baseline", "title": "No stronger baseline", "severity": "high",
     "why": "Reviewers will ask how this compares with the strongest published method.",
     "question": "Do you have numbers for the strongest baseline you know of?"},
    {"id": "variance", "kind": "statistics", "title": "No variance across seeds", "severity": "medium",
     "why": "A single run does not show the gain is stable.",
     "question": "Did you run more than one seed? What was the spread?"},
]


def main(argv):
    out = Path(argv[argv.index("--output_dir") + 1])
    steer = Steering(out)
    for number, stage in enumerate(STAGES, 1):
        print(f"[{number}/5] {stage}", flush=True)
        replay = (out / f"fake_stage_{number}").exists()
        if number == 1 and not steer.readiness_exists():
            time.sleep(3)
            steer.save_readiness(ITEMS)
            print(f"   {len(ITEMS)} suggestion(s) that could strengthen the paper (optional)", flush=True)
            print("@@ readiness", flush=True)
        if number in (2, 4, 5):
            taken = steer.take(str(number))
            if taken:
                print(f"   applying {len(taken)} instruction(s) from you", flush=True)
                print("@@ steering", flush=True)
                print("   " + author_block(taken).strip().splitlines()[-1][:80], flush=True)
        for step in range(4):
            time.sleep(0.2 if replay else 3)
            print(f"   working on {stage.lower()}, part {step + 1} of 4", flush=True)
        if number == 3 and os.environ.get("FAKE_PAUSE") and not (out / "fake_paused").exists():
            (out / "fake_paused").write_text("1")
            (out / "pause.json").write_text(json.dumps({"reason": "the free model quota is used up", "retry_after": 60}))
            print("[PAUSED] the free model quota is used up; try again in about 1 min", flush=True)
            sys.exit(75)
        (out / f"fake_stage_{number}").write_text("1")
    shutil.copy("templates/cvpr2025/template.tex", out / "final_paper.tex")
    print("Done (test run, no paper written)", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
