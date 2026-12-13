"""Write many papers: python -m prove.batch --root_input_folder datasets/x --output_dir outputs/x ...

Each subfolder of the root holds raw_materials/. Papers that already succeeded
are skipped, so a batch can be resumed. Runs one paper at a time by default
because free-tier quotas are shared.
"""
import argparse
import json
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import log
from .cli import add_options, options_from, prepare
from .pipeline import write_paper


def load_papers(root_input_folder=None, paper_info_path=None):
    if paper_info_path:
        base = Path(paper_info_path).parent
        papers = json.loads(Path(paper_info_path).read_text(encoding="utf-8"))
        return [{"paper_id": p["paper_id"], "content_folder": base / p["content_folder"]} for p in papers]
    return [{"paper_id": d.name, "content_folder": d / "raw_materials"}
            for d in sorted(Path(root_input_folder).iterdir()) if (d / "raw_materials").is_dir()]


def run(papers, output_dir, template_dir, options, max_workers=1):
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    log_path = output / "paper_writing_log.json"
    status = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {}
    todo = [p for p in papers if not (status.get(p["paper_id"], {}).get("status") == "success"
                                      and Path(status[p["paper_id"]]["paper_path"]).exists())]
    log(f"{len(todo)} paper(s) to write, {len(papers) - len(todo)} already done")

    def one(paper):
        base = prepare(paper["content_folder"], output / paper["paper_id"])
        return write_paper(base, template_dir, options)["final_pdf"]

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(one, p): p["paper_id"] for p in todo}
        for future in as_completed(futures):
            paper_id = futures[future]
            try:
                status[paper_id] = {"status": "success", "paper_path": future.result()}
            except Exception as exc:
                traceback.print_exc()
                status[paper_id] = {"status": "failed", "paper_path": "", "error": str(exc)[:500]}
            log_path.write_text(json.dumps(status, indent=2), encoding="utf-8")
    return log_path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--root_input_folder")
    group.add_argument("--paper_info_path")
    parser.add_argument("--output_dir", required=True)
    parser.add_argument("--n_papers", type=int, default=-1)
    parser.add_argument("--max_workers", type=int, default=1)
    add_options(parser)
    args = parser.parse_args(argv)
    papers = load_papers(args.root_input_folder, args.paper_info_path)
    if args.n_papers >= 0:
        papers = papers[: args.n_papers]
    log(f"Log: {run(papers, args.output_dir, args.latex_template_dir, options_from(args), args.max_workers)}")


if __name__ == "__main__":
    main()
