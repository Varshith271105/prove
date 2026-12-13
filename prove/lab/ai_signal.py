"""How machine-like the prose looks to open AI-text detectors, run locally.

Raw detector scores mean little on their own, so each detector's alarm level is set on real human papers
published before ChatGPT (see calibrate.py): a passage is over the line when it scores higher than 95% of
human academic passages. Detectors that cannot tell human from AI papers in calibration get no vote, and at least two must
agree when more than one is left. In the December 2026 calibration only desklib was good enough; the likelihood methods need
far larger models than a laptop runs. Commercial detectors
(Turnitin, GPTZero, Originality) are different models; these numbers do not predict theirs.
"""
import json
from functools import lru_cache
from pathlib import Path

from . import MODEL_FILES, MODELS
from .prose import paragraphs, passages

CALIBRATION = Path(__file__).with_name("calibration.json")
OBSERVER, PERFORMER = "Qwen/Qwen2.5-0.5B", "Qwen/Qwen2.5-0.5B-Instruct"
DESKLIB, ROBERTA = "desklib/ai-text-detector-v1.01", "openai-community/roberta-base-openai-detector"
DETECTORS = {
    "binoculars": "Binoculars method (Qwen 0.5B pair)",
    "fast_detectgpt": "Fast-DetectGPT method (Qwen 0.5B)",
    "desklib": "desklib detector v1.01 (DeBERTa)",
    "roberta": "OpenAI RoBERTa detector (2019)",
}


class LabError(Exception):
    pass


def _local(repo):
    from huggingface_hub import snapshot_download

    try:
        return snapshot_download(repo, cache_dir=MODELS, local_files_only=True, **MODEL_FILES)
    except Exception as exc:  # noqa: BLE001
        raise LabError(f"The detector model {repo} is not downloaded. Run: python -m prove.lab.models") from exc


@lru_cache(maxsize=None)
def _causal(repo):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    path = _local(repo)
    model = AutoModelForCausalLM.from_pretrained(path, dtype=torch.float32, use_safetensors=True)
    return AutoTokenizer.from_pretrained(path), model.eval()


@lru_cache(maxsize=None)
def _roberta():
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    path = _local(ROBERTA)
    model = AutoModelForSequenceClassification.from_pretrained(path, use_safetensors=True).eval()
    fake = next(i for i, label in model.config.id2label.items() if "fake" in label.lower())
    return AutoTokenizer.from_pretrained(path), model, int(fake)


@lru_cache(maxsize=None)
def _desklib():
    """The published architecture: DeBERTa, mean pooling, one logit."""
    import torch
    from safetensors.torch import load_file
    from transformers import AutoConfig, AutoModel, AutoTokenizer

    path = _local(DESKLIB)
    encoder = AutoModel.from_config(AutoConfig.from_pretrained(path)).float()
    head = torch.nn.Linear(encoder.config.hidden_size, 1)
    weights = load_file(str(Path(path) / "model.safetensors"))
    body = {k[len("model."):]: v.float() for k, v in weights.items() if k.startswith("model.")}
    missing, _ = encoder.load_state_dict(body, strict=False)
    missing = [m for m in missing if "position_ids" not in m]
    if missing:  # a half-loaded detector would give confident nonsense
        raise LabError(f"The desklib detector did not load completely: {missing[:3]}")
    head.load_state_dict({k[len("classifier."):]: v.float() for k, v in weights.items() if k.startswith("classifier.")})
    return AutoTokenizer.from_pretrained(path), encoder.eval(), head.eval()


def likelihood_scores(text):
    """Both zero-shot scores from one pass over each model. Higher means more machine-like."""
    import torch

    tok, observer = _causal(OBSERVER)
    _, performer = _causal(PERFORMER)
    ids = tok(text, return_tensors="pt", truncation=True, max_length=700).input_ids
    with torch.inference_mode():
        obs = torch.log_softmax(observer(ids).logits[0, :-1], -1)
        perf = torch.log_softmax(performer(ids).logits[0, :-1], -1)
        target = ids[0, 1:, None]
        obs_p = obs.exp()
        # Binoculars: perplexity under the performer over the cross-perplexity of observer and performer
        ppl = -perf.gather(-1, target).mean()
        cross = -(obs_p * perf).sum(-1).mean()
        # Fast-DetectGPT: how far the text's likelihood sits above what the model would sample itself
        mean = (obs_p * obs).sum(-1)
        var = (obs_p * obs.square()).sum(-1) - mean.square()
        curve = (obs.gather(-1, target)[:, 0] - mean).sum() / var.sum().clamp_min(1e-6).sqrt()
        # perplexity-style features from the same pass, for the combined classifier
        token = obs.gather(-1, target)[:, 0]
        rank = (obs > token[:, None]).sum(-1).float()
    return {"binoculars": -float(ppl / cross), "fast_detectgpt": float(curve),
            "lik_logp": float(token.mean()),             # mean log-likelihood under the base model (minus log perplexity)
            "lik_perf_logp": float(-ppl),                # the same under the instruction-tuned model
            "lik_burst": float(token.std()),             # how unevenly surprising the tokens are
            "lik_entropy": float(-mean.mean()),          # how open the model's next-token choice was
            "lik_logrank": float(torch.log1p(rank).mean())}


@lru_cache(maxsize=None)
def _observer():
    """The base Qwen model alone, in bfloat16 (about 1 GB): all the combined detector needs from a language model."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    path = _local(OBSERVER)
    model = AutoModelForCausalLM.from_pretrained(path, dtype=torch.bfloat16, use_safetensors=True)
    return AutoTokenizer.from_pretrained(path), model.eval()


OBSERVER_SCORES = ("fast_detectgpt", "lik_logp", "lik_burst", "lik_entropy", "lik_logrank")


def observer_scores(text):
    """Fast-DetectGPT's analytic curvature and perplexity-style statistics from one pass of the base model. Higher
    fast_detectgpt means more machine-like."""
    import torch

    tok, observer = _observer()
    ids = tok(text, return_tensors="pt", truncation=True, max_length=512).input_ids
    with torch.inference_mode():
        obs = torch.log_softmax(observer(ids).logits[0, :-1].float(), -1)
        target = ids[0, 1:, None]
        obs_p = obs.exp()
        mean = (obs_p * obs).sum(-1)
        var = (obs_p * obs.square()).sum(-1) - mean.square()
        token = obs.gather(-1, target)[:, 0]
        curve = (token - mean).sum() / var.sum().clamp_min(1e-6).sqrt()
        rank = (obs > token[:, None]).sum(-1).float()
    return {"fast_detectgpt": float(curve), "lik_logp": float(token.mean()), "lik_burst": float(token.std()),
            "lik_entropy": float(-mean.mean()), "lik_logrank": float(torch.log1p(rank).mean())}


def desklib_score(text):
    import torch

    tok, encoder, head = _desklib()
    batch = tok(text, return_tensors="pt", truncation=True, max_length=768)
    with torch.inference_mode():
        hidden = encoder(input_ids=batch.input_ids, attention_mask=batch.attention_mask).last_hidden_state
        mask = batch.attention_mask[..., None].float()
        return float(head((hidden * mask).sum(1) / mask.sum(1))[0, 0])


def roberta_score(text):
    import torch

    tok, model, fake = _roberta()
    with torch.inference_mode():
        logits = model(**tok(text, return_tensors="pt", truncation=True, max_length=512)).logits[0]
    return float(logits[fake] - logits[1 - fake])


def score(text, names=tuple(DETECTORS)):
    """Scores from the named detectors only, so models without a vote are never loaded for a real paper."""
    out = likelihood_scores(text) if {"binoculars", "fast_detectgpt"} & set(names) else {}
    if COMBINED in names:
        return {**score(text, [n for n in names if n != COMBINED]), **combined_score(text)}
    for name, fn in (("desklib", desklib_score), ("roberta", roberta_score)):
        if name in names:
            out[name] = fn(text)
    return {n: v for n, v in out.items() if n in names}


# The combined detector (December 2026): a logistic model on writing habits and the local models' scores, fitted on
# development papers by benchmarks/ai_detection_eval.py. Its feature names say where each value comes from:
# "s:<habit>" from style.features, "n:<score>" from the models above, "len" the log of the word count.
COMBINED = "combined"
# typographic characters a model emits but LaTeX source rarely holds (gpt-oss writes U+2011 hyphens): scored as plain ASCII,
# so the detector never learns to tell writers apart by their keyboard
_PLAIN = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": " - ", "\u2212": "-",
                        "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u00a0": " ", "\u202f": " ",
                        "\u2009": " ", "\u2026": "..."})


def plain_text(text):
    import unicodedata

    return " ".join(unicodedata.normalize("NFKC", text.translate(_PLAIN)).split())


def combined_value(model, habits, raw, words):
    """The model's score from already measured values; above the stored threshold is flagged."""
    import math

    total = model["bias"]
    for name, w, mu, sd in zip(model["features"], model["weights"], model["means"], model["sds"]):
        kind, _, key = name.partition(":")
        value = math.log(max(words, 1)) if name == "len" else habits[key] if kind == "s" else raw[key]
        total += w * (value - mu) / sd
    return total


def combined_score(text, cal=None):
    """{"combined": score, plus every component it used}, loading only the models the stored model needs."""
    from . import style

    text = plain_text(text)
    model = ((cal or calibration())["detectors"].get(COMBINED) or {}).get("model")
    if not model:
        raise LabError("The combined detector is not calibrated. Run: python -m benchmarks.ai_detection_eval --write")
    needed = {n.split(":", 1)[1] for n in model["features"] if n.startswith("n:")}
    raw = {}
    if needed - set(OBSERVER_SCORES) - {"desklib", "roberta"}:  # the observer-performer pair (Binoculars): about 4 GB
        raw.update(likelihood_scores(text))
    elif needed & set(OBSERVER_SCORES):
        raw.update(observer_scores(text))
    raw.update(score(text, [n for n in ("desklib", "roberta") if n in needed]))
    value = combined_value(model, style.features(text), raw, len(text.split()))
    return {COMBINED: value, **{n: raw[n] for n in needed}}


def verdict(value, words, ref):
    """"ai", "uncertain" or "human" for one passage, from the combined detector's stored operating point.
    Short passages and scores in the band just under the alarm level are uncertain, never called AI."""
    if words < ref.get("min_words", 0):
        return "uncertain"
    if value > ref["threshold"]:
        return "ai"
    return "uncertain" if value > ref.get("uncertain_above", ref["threshold"]) else "human"


def calibration():
    if not CALIBRATION.exists():
        raise LabError("The detectors are not calibrated yet. Run: python -m prove.lab.calibrate")
    return json.loads(CALIBRATION.read_text(encoding="utf-8"))


def judge(scores, cal):
    """Compare raw scores with human papers. Only detectors that proved useful in calibration get a vote."""
    over, percentile, uncertain = [], {}, False
    for name, value in scores.items():
        ref = cal["detectors"].get(name)
        if not ref or not ref["used"]:
            continue
        human = ref["human_quantiles"]
        percentile[name] = round(100 * sum(value > q for q in human) / len(human))
        if value > ref["threshold"]:
            over.append(name)
        elif value > ref.get("uncertain_above", ref["threshold"]):
            uncertain = True
    out = {"percentile": percentile, "over": over, "flagged": len(over) >= cal["votes_needed"]}
    if uncertain and not out["flagged"]:
        out["uncertain"] = True  # just under an alarm level: not called AI, not called human either
    return out


def measure(tex, score_fn=score, cal=None):
    cal = cal or calibration()
    parts = passages(paragraphs(tex))
    if not parts:
        raise LabError("No prose was found in this paper.")
    if score_fn is score:
        score_fn = lambda text: score(text, [n for n, d in cal["detectors"].items() if d["used"]])  # noqa: E731
    from . import style

    profile = cal.get("style")  # writing habits: they say why; since December 2026 they vote inside the combined detector
    votes = bool(profile) and profile.get("vote", True)
    shortest = max([d.get("min_words", 0) for d in cal["detectors"].values() if d["used"]] + [0])
    items, total = [], sum(len(p.split()) for p in parts)
    for text in parts:
        raw = score_fn(text)
        item = {"text": text, "words": len(text.split()), "scores": {k: round(v, 4) for k, v in raw.items()}, **judge(raw, cal)}
        if profile:
            habits = style.judge(text, profile)
            item["style"] = habits
            if votes and habits["flagged"]:
                item["over"] = item["over"] + ["style"]
                item["flagged"] = True
            elif item["flagged"] and not habits["reasons"]:
                habits["reasons"] = style.reasons(text, profile)
        if item["words"] < shortest:  # too short for any detector here to say anything reliable
            item.update(flagged=False, over=[], uncertain=True)
        items.append(item)
    share = lambda keep: round(100 * sum(i["words"] for i in items if keep(i)) / total)  # noqa: E731
    used = [n for n, d in cal["detectors"].items() if d["used"]] + (["style"] if votes else [])
    held = profile["held_out"] if profile else {}
    baseline = {"papers": cal["held_out"].get("papers"),
                **({"human": round(100 * held["human_with_detector"]), "generic": round(100 * held["generic_with_detector"]),
                    "from_notes": round(100 * held["from_notes_with_detector"])} if held.get("human_with_detector") is not None
                   else {k: v for k, v in cal["held_out"].items() if k != "papers"})}
    return {
        "flagged_share": share(lambda i: i["flagged"]),
        "uncertain_share": share(lambda i: i.get("uncertain", False)),
        "by_detector": {n: share(lambda i, n=n: n in i["over"]) for n in used},
        "words": total, "passages": items,
        "baseline": baseline,
        "votes_needed": cal["votes_needed"],
        "not_measured": ["Turnitin", "iThenticate", "GPTZero", "Originality.ai"],
    }

