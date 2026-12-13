"""Which embedding model finds a paper's real prior work best? A retrieval check for the novelty instrument.

For each seed paper (found by topic, across fields): candidates are the papers it cites plus papers from a keyword search
on its own title that it does not cite (hard negatives, same topic). Each model ranks the candidates by similarity to
the seed's title and abstract; we report mean average precision and recall at 10. Candidate lists are cached in
benchmarks/novelty_candidates.json so every model sees exactly the same data.

python benchmarks/novelty_embedders.py
"""
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import prove  # noqa: E402,F401  (loads .env)

from prove.scholar import Scholar  # noqa: E402

TOPICS = ["retrieval augmented generation evaluation", "graph neural network molecule property prediction", "federated learning privacy",
          "protein structure prediction deep learning", "monetary policy inflation expectations", "single-cell RNA sequencing clustering",
          "climate model downscaling", "transformer speech recognition", "reinforcement learning robot manipulation",
          "misinformation social media detection", "battery state of charge estimation", "medical image segmentation"]
CACHE = Path(__file__).with_name("novelty_candidates.json")


def text(p):
    return f"{p['title']}. {p.get('abstract') or ''}"


def build(per_topic=2):
    s = Scholar()
    seeds = []
    for topic in TOPICS:
        found = (s._get("/paper/search", {"query": topic, "limit": 100, "fields": "title,abstract,year,referenceCount"}) or {}).get("data") or []
        pool = [p for p in found if p.get("abstract")]
        picked = [p for p in pool if (p.get("referenceCount") or 0) >= 20][:per_topic]
        for seed in picked:
            refs = (s._get(f"/paper/{seed['paperId']}/references", {"fields": "title,abstract", "limit": 100}) or {}).get("data") or []
            cited = [r["citedPaper"] for r in refs if (r.get("citedPaper") or {}).get("abstract")]
            if len(cited) < 8:
                continue
            ids = {c["paperId"] for c in cited} | {seed["paperId"]}
            # hard negatives: papers on the same topic that this paper does not cite
            negatives = [p for p in pool if p["paperId"] not in ids][:30]
            if len(negatives) < 15:
                continue
            random.Random(seed["paperId"]).shuffle(cited)
            seeds.append({"topic": topic, "seed": seed, "cited": cited[:15], "negatives": negatives})
            print(f"{topic}: {seed['title'][:70]} ({len(cited[:15])} cited, {len(negatives)} near)", flush=True)
    CACHE.write_text(json.dumps(seeds, indent=1), encoding="utf-8")
    return seeds


def minilm(texts):
    from prove.lab.overlap import embed

    return embed(texts)


def specter2(texts, adapter=False):
    """SPECTER2's base model. Its proximity adapter needs the `adapters` package, which pins an older transformers
    than the detectors use, so it is not tried here."""
    import torch
    from transformers import AutoModel, AutoTokenizer

    tok = AutoTokenizer.from_pretrained("allenai/specter2_base")
    model = AutoModel.from_pretrained("allenai/specter2_base")
    if adapter:
        model.load_adapter("allenai/specter2", source="hf", load_as="proximity", set_active=True)
    model.eval()
    rows = []
    with torch.inference_mode():
        for i in range(0, len(texts), 16):
            batch = tok([t.replace(". ", tok.sep_token, 1) for t in texts[i: i + 16]], return_tensors="pt", truncation=True,
                        max_length=512, padding=True)
            rows.append(torch.nn.functional.normalize(model(**batch).last_hidden_state[:, 0, :], dim=-1))
    return torch.cat(rows).numpy()


def score(seeds, embed_fn):
    aps, recalls = [], []
    for item in seeds:
        candidates = item["cited"] + item["negatives"]
        relevant = set(range(len(item["cited"])))
        vectors = embed_fn([text(item["seed"])] + [text(c) for c in candidates])
        sims = vectors[1:] @ vectors[0]
        order = sorted(range(len(candidates)), key=lambda i: -sims[i])
        hits, precisions = 0, []
        for rank, i in enumerate(order, 1):
            if i in relevant:
                hits += 1
                precisions.append(hits / rank)
        aps.append(sum(precisions) / len(relevant))
        recalls.append(len(relevant & set(order[:10])) / min(10, len(relevant)))
    return {"map": round(sum(aps) / len(aps), 3), "recall_at_10": round(sum(recalls) / len(recalls), 3), "seeds": len(seeds)}


if __name__ == "__main__":
    seeds = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else build()
    results = {"minilm": score(seeds, minilm)}
    print("minilm", results["minilm"], flush=True)
    for name, fn in (("specter2_base", specter2),):
        try:
            results[name] = score(seeds, fn)
            print(name, results[name], flush=True)
        except Exception as exc:  # noqa: BLE001
            print(name, "could not run:", exc, flush=True)
    Path(__file__).with_name("novelty_embedders.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
