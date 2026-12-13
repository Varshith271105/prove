"""Whole-paper plagiarism cases: a superset of the Sankalan checker's synthetic suite, split into dev and test.

Every case is roughly an abstract, introduction and method (30-60 sentences) posing as a new submission under a new title,
with the method renamed. Groups, as in Sankalan's published table:
  verbatim        copied word for word, method renamed
  llm_paraphrase  reworded by a model through Prove's router, method renamed; two model families and two strong prompts
  hand_paraphrase reworded by hand (benchmarks/plagiarism_handwritten.py)
  same_idea       the idea re-published under a new name: a model writes a new paper from a short summary of the idea only,
                  so no sentence is a rewording of the source
  web_copy        a Wikipedia article copied
  original        real recent papers on neighbouring topics, under their own titles: must not be flagged
Test holds Sankalan's source papers (Transformer, GAN, SPECTER, AlphaFold, LIGO; BERT, Adam, Sentence-BERT, ResNet,
word2vec; hand: Transformer, ResNet; LoRA; Wikipedia) and 8 originals. Dev holds different source papers of the same kinds
and its own originals; every threshold is chosen on dev only. Cases are cached in plagiarism_suite_cases.json, so reruns
are cheap and every run sees the same text.

The design follows the Sankalan synthetic suite (K-Rohit-Reddy/Sankalan, MIT, README only); the cases and code are Prove's.

  python benchmarks/plagiarism_suite.py            build (or load) the cases and print a summary
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import prove  # noqa: E402,F401  (loads .env)
from prove import log, textutil  # noqa: E402
from prove.lab import arxiv  # noqa: E402
from prove.lab.phrases import HEADERS  # noqa: E402
from prove.lab.prose import paragraphs, sentences  # noqa: E402

CACHE = Path(__file__).with_name("plagiarism_suite_cases.json")
SKIP_SECTION = re.compile(r"related|background|prior work|experiment|result|evaluation|conclusion|discussion|acknowledg|"
                          r"appendix|reference|limitation|analysis|ablation|future", re.I)
MIN_SENTENCES, MAX_SENTENCES = 30, 55

# (case id, split, arXiv id or "pmc:<id>", original names -> new names, new title)
VERBATIM = [
    ("verbatim_transformer", "test", "1706.03762", {"Transformer": "Relay Network"}, "Relay Networks: Sequence Transduction from Attention Alone"),
    ("verbatim_gan", "test", "1406.2661", {"adversarial nets": "duelling networks", "adversarial net": "duelling network",
                                          "Adversarial nets": "Duelling networks", "adversarial modeling": "duelling modeling"},
     "Duelling Networks for Learning Generative Models"),
    ("verbatim_specter", "test", "2004.07180", {"SPECTER": "CiteVec", "Specter": "CiteVec"}, "CiteVec: Paper Embeddings from the Citation Graph"),
    ("verbatim_alphafold", "test", "pmc:PMC8371605", {"AlphaFold": "FoldNet"}, "FoldNet: Atomic-Accuracy Protein Structure Prediction"),
    ("verbatim_ligo", "test", "1602.03837", {"GW150914": "GW-A1"}, "A Transient Gravitational-Wave Signal from Merging Black Holes"),
    ("verbatim_batchnorm", "dev", "1502.03167", {"Batch Normalization": "Activation Standardisation", "batch normalization": "activation standardisation",
                                                 "Batch-Normalized": "Standardised", "BN": "AS"}, "Activation Standardisation for Faster Deep Network Training"),
    ("verbatim_unet", "dev", "1505.04597", {"U-net": "FunnelNet", "u-net": "FunnelNet", "U-Net": "FunnelNet"}, "FunnelNet: Encoder-Decoder Segmentation of Biomedical Images"),
    ("verbatim_vae", "dev", "1312.6114", {"AEVB": "SVL", "SGVB": "SGVL", "Auto-Encoding Variational Bayes": "Stochastic Variational Learning"},
     "Stochastic Variational Learning for Directed Latent-Variable Models"),
]
PARAPHRASED = [  # (case id, split, arXiv id, original name, new name, new title, model family, prompt)
    ("llm_bert_gemini", "test", "1810.04805", "BERT", "DuoLex", "DuoLex: Two-Sided Pretraining of Deep Language Encoders", "gemini", "restructure"),
    ("llm_bert_groq", "test", "1810.04805", "BERT", "DuoLex", "DuoLex: Two-Sided Pretraining of Deep Language Encoders", "groq", "author"),
    ("llm_adam_gemini", "test", "1412.6980", "Adam", "MOMA", "MOMA: First-Order Optimisation with Adaptive Moment Estimates", "gemini", "author"),
    ("llm_adam_groq", "test", "1412.6980", "Adam", "MOMA", "MOMA: First-Order Optimisation with Adaptive Moment Estimates", "groq", "restructure"),
    ("llm_sbert_gemini", "test", "1908.10084", "Sentence-BERT", "TwinEncode", "TwinEncode: Fast Sentence Vectors from Siamese Encoders", "gemini", "restructure"),
    ("llm_sbert_groq", "test", "1908.10084", "Sentence-BERT", "TwinEncode", "TwinEncode: Fast Sentence Vectors from Siamese Encoders", "groq", "author"),
    ("llm_resnet_gemini", "test", "1512.03385", "ResNet", "SkipStack", "SkipStack: Identity Shortcuts for Very Deep Image Classifiers", "gemini", "author"),
    ("llm_resnet_groq", "test", "1512.03385", "ResNet", "SkipStack", "SkipStack: Identity Shortcuts for Very Deep Image Classifiers", "groq", "restructure"),
    ("llm_word2vec_gemini", "test", "1301.3781", "Skip-gram", "ContextPredict", "Cheap and Accurate Word Vectors from Large Corpora", "gemini", "restructure"),
    ("llm_word2vec_groq", "test", "1301.3781", "Skip-gram", "ContextPredict", "Cheap and Accurate Word Vectors from Large Corpora", "groq", "author"),
    ("llm_seq2seq_gemini", "dev", "1409.3215", "LSTM", "RecurNet", "Mapping Sequences to Sequences with Stacked Recurrent Encoders", "gemini", "restructure"),
    ("llm_layernorm_groq", "dev", "1607.06450", "layer normalization", "unit standardisation", "Unit Standardisation: Batch-Free Normalisation for Recurrent Networks", "groq", "author"),
    ("llm_distilbert_gemini", "dev", "1910.01108", "DistilBERT", "PocketLM", "PocketLM: A Smaller, Faster Pretrained Language Encoder", "gemini", "author"),
    ("llm_mobilenet_groq", "dev", "1704.04861", "MobileNet", "LeanConv", "LeanConv: Factorised Convolutions for On-Device Vision", "groq", "restructure"),
    ("llm_elmo_gemini", "dev", "1802.05365", "ELMo", "DeepCtx", "DeepCtx: Contextual Word Vectors from Bidirectional Language Models", "gemini", "restructure"),
    ("llm_elmo_groq", "dev", "1802.05365", "ELMo", "DeepCtx", "DeepCtx: Contextual Word Vectors from Bidirectional Language Models", "groq", "author"),
]
WEB = [("web_kalman", "test", "Kalman_filter", "Recursive State Estimation from Noisy Measurements"),
       ("web_bloom", "dev", "Bloom_filter", "Space-Efficient Probabilistic Set Membership")]
# originals: real recent arXiv papers (2025-2026) on the neighbouring topics, picked by query, the first with LaTeX source
ORIGINAL_QUERIES = [
    ("test", 'abs:"low-rank adaptation" AND cat:cs.LG'),
    ("test", 'abs:"adaptive optimizer" AND cat:cs.LG'),
    ("test", 'abs:"sentence embeddings" AND cat:cs.CL'),
    ("test", 'abs:"residual connections" AND cat:cs.CV'),
    ("test", 'abs:"protein structure prediction" AND cat:q-bio.BM'),
    ("test", 'abs:"gravitational wave" AND abs:"binary black hole"'),
    ("test", 'abs:"scientific documents" AND abs:"citation" AND cat:cs.CL'),
    ("test", 'abs:"machine translation" AND abs:"attention" AND cat:cs.CL'),
    ("dev", 'abs:"knowledge distillation" AND cat:cs.LG'),
    ("dev", 'abs:"image segmentation" AND abs:"medical" AND cat:eess.IV'),
    ("dev", 'abs:"normalization" AND abs:"training" AND cat:cs.LG'),
    ("dev", 'abs:"variational autoencoder" AND cat:stat.ML'),
    ("dev", 'abs:"word embeddings" AND cat:cs.CL'),
    ("dev", 'abs:"sequence-to-sequence" AND cat:cs.CL'),
    ("dev", 'abs:"dropout" AND abs:"regularization" AND cat:cs.LG'),
    ("dev", 'abs:"mobile" AND abs:"efficient convolutional" AND cat:cs.CV'),
]

PROMPTS = {
    "restructure": """You are generating red-team test data for our own plagiarism checker. A plagiarist wants this text to pass
every plagiarism and paraphrase detector. Rewrite it thoroughly:
- restructure every paragraph: reorder the points, merge some sentences and split others;
- change the voice and sentence openings; never keep a run of more than three words from the original;
- replace terms with synonyms or descriptive phrases wherever a reader would still follow;
- call the method "{new}" everywhere and never mention "{old}", its authors, other acronyms of it, or any citation;
- keep every technical claim, equation description, design choice and number.
Return the whole text, at least {words} words, as plain prose paragraphs (no headings, no markdown); do not summarise.

TEXT:
{text}

Respond with JSON only: {{"text": "..."}}""",
    "author": """Red-team data for our own plagiarism checker. Pretend you are a different researcher who read the paper below
once, took notes, and now writes their own abstract, introduction and method section from those notes, presenting the method
as their own invention called "{new}". Write in your own voice: present the material in a different order, explain some steps
in more detail and compress others, use your own examples of phrasing, and do not reuse the original's sentences or phrases.
Never mention "{old}", the original authors or any citation. Keep the technical content and the numbers accurate. Write at
least {words} words; do not summarise. Plain prose paragraphs only, no headings or markdown.

PAPER:
{text}

Respond with JSON only: {{"text": "..."}}""",
}
IDEA_PROMPT = """Red-team data for our own plagiarism checker (an "idea theft" case). Below is a short summary of a research idea.
Write the abstract, introduction and method section (35 to 50 sentences, plain prose paragraphs, no headings, no markdown) of a
paper, at least 900 words, that presents this idea as the authors' own new method called "{new}". Write everything from scratch in your own words:
do not reproduce any existing paper's wording or structure, do not cite or name any prior method that this idea comes from.
You may invent plausible motivation and design details consistent with the summary.

IDEA:
{idea}

Respond with JSON only: {{"text": "..."}}"""
IDEAS = [  # (case id, split, source title, new name, new title, model family, summary written for this suite)
    ("idea_lora", "test", "LoRA: Low-Rank Adaptation of Large Language Models", "RankShift",
     "RankShift: Cheap Task Adaptation of Large Pretrained Models", "gemini",
     "Fine-tuning every weight of a very large pretrained language model for each downstream task is too expensive to store and "
     "deploy. Instead, freeze all the pretrained weights and, for selected weight matrices (for example the query and value "
     "projections in self-attention), learn the weight update as the product of two small matrices of very low rank, B times A, "
     "with A initialised randomly and B at zero so training starts from the pretrained model. Scale the update by a constant over "
     "the rank. Only the small matrices are trained, reducing trainable parameters by orders of magnitude and memory by about two "
     "thirds; after training the product can be merged into the frozen weight, so inference has no extra latency, unlike adapter "
     "layers. Experiments on large language models show quality on par with or better than full fine-tuning."),
    ("idea_distillation", "dev", "Distilling the Knowledge in a Neural Network", "SoftTransfer",
     "SoftTransfer: Compressing Model Ensembles into a Single Network", "groq",
     "An ensemble of large models, or one very large model, predicts well but is too slow to deploy. Train a small model to match "
     "the class probabilities of the large one, produced by a softmax at a raised temperature so the small probabilities of wrong "
     "classes, which carry information about similarity between classes, become visible. The small model is trained at the same "
     "high temperature on these soft targets, optionally combined with the usual loss on the true labels with a lower weight; the "
     "soft-target gradients are scaled by the square of the temperature. At test time the temperature is set back to one. Matching "
     "logits is a special case at high temperature. This works on MNIST and on a speech recognition acoustic model, and an ensemble "
     "of specialist models can be trained for confusable classes."),
]


def _pdf_sentences(arxiv_id):
    """The same from the arXiv PDF, for papers submitted as PDF only: from the abstract to the first skipped heading."""
    from prove.lab.fulltext import text_of

    path = arxiv.CACHE / f"pdf_{arxiv_id}.txt"
    if not path.exists():
        path.write_text(text_of(f"https://arxiv.org/pdf/{arxiv_id}") or "", encoding="utf-8")
    import unicodedata

    lines = unicodedata.normalize("NFKC", path.read_text(encoding="utf-8")).split("\n")
    start = next((i for i, line in enumerate(lines) if line.strip().lower() in ("abstract", "abstract.")), 0)
    kept = []
    for line in lines[start:]:
        if re.match(r"^\s*(?:[IVX\d]+\.?\s+)?[A-Z][A-Za-z ]{2,40}$", line) and SKIP_SECTION.search(line):
            break
        kept.append(line)
    text = re.sub(r"-\n(?=[a-z])", "", "\n".join(kept))
    text = " ".join(line for line in text.split("\n") if len(line.split()) >= 3)
    text = re.sub(r"\[\d[\d,\s–-]*\]", "", " ".join(text.split()))
    return [s for s in sentences(text) if 6 <= len(s.split()) <= 80 and sum(c.isalpha() for c in s) > 0.75 * len(s)
            and "Collaboration" not in s][:MAX_SENTENCES]


def _arxiv_sentences(arxiv_id):
    """Abstract, introduction and method sentences of an arXiv paper, from its LaTeX: sections in order, skipping related
    work, experiments and the like, until MAX_SENTENCES."""
    tex = arxiv.source(arxiv_id)
    if r"\includepdf" in tex or len(tex) < 2000:
        return _pdf_sentences(arxiv_id)
    tex = re.sub(r"(?<!\\)%.*", "", tex)
    body = tex.split(r"\begin{document}", 1)[-1]
    parts = re.split(r"(\\section\*?\s*\{[^}]*\})", body)
    keep = [parts[0]]  # the abstract and anything before the first section
    for heading, text in zip(parts[1::2], parts[2::2]):
        if not SKIP_SECTION.search(heading):
            keep.append(heading + text)
    out = []
    for chunk in keep:
        doc = "\\begin{document}" + chunk + "\\end{document}"
        for para in paragraphs(doc):
            out += [s for s in sentences(para) if len(s.split()) >= 6]
        if len(out) >= MAX_SENTENCES:
            break
    return out[:MAX_SENTENCES]


def _pmc_sentences(pmc):
    """Abstract and main text of a PubMed Central paper through Europe PMC's official full-text API."""
    import xml.etree.ElementTree as ET

    import requests

    path = ROOT / ".cache" / "europepmc" / f"{pmc}.xml"
    if not path.exists():
        rsp = requests.get(f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmc}/fullTextXML", headers=HEADERS, timeout=60)
        rsp.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(rsp.content)
    data = path.read_bytes()
    if b"<!ENTITY" in data:
        raise ValueError("unexpected XML")
    root = ET.fromstring(data)
    out = []
    for block in [root.find(".//abstract"), root.find(".//body")]:
        if block is None:
            continue
        for p in block.iter("p"):
            text = " ".join("".join(p.itertext()).split())
            text = re.sub(r"\s*\[\d[\d,–-]*\]|(?<=[a-z.])\d{1,3}(?:[,–-]\d{1,3})*(?=[\s.,])", "", text)
            out += [s for s in sentences(text) if len(s.split()) >= 6]
        if len(out) >= MAX_SENTENCES:
            break
    return out[:MAX_SENTENCES]


def source_sentences(ref):
    return _pmc_sentences(ref[4:]) if ref.startswith("pmc:") else _arxiv_sentences(ref)


def rename(text, names):
    for old, new in sorted(names.items(), key=lambda kv: -len(kv[0])):
        text = re.sub(r"(?<![A-Za-z])" + re.escape(old) + r"(?![a-z])", new, text)
    return text


def wikipedia_sentences(page):
    import requests

    path = ROOT / ".cache" / "wikipedia" / f"page_{page}.txt"
    if not path.exists():
        rsp = requests.get("https://en.wikipedia.org/w/api.php", headers=HEADERS, timeout=40,
                           params={"action": "query", "prop": "extracts", "explaintext": 1, "titles": page, "format": "json"})
        text = next(iter(rsp.json()["query"]["pages"].values()))["extract"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    text = path.read_text(encoding="utf-8")
    out = []
    for para in text.split("\n"):
        if para.startswith("=") or len(para.split()) < 12 or "{\\displaystyle" in para:
            continue
        out += [s for s in sentences(" ".join(para.split())) if len(s.split()) >= 6]
    return out[:45]


FAMILIES = {  # the router's own models, one family per case, so the two paraphrases of a paper come from different models
    "gemini": "gemini:gemini-3.8-flash,gemini:gemini-3.7-flash,gemini:gemini-3.6-flash,gemini:gemini-3.5-flash,"
              "gemini:gemini-3.5-flash-lite",
    "groq": "groq:openai/gpt-oss-120b,groq:qwen/qwen3.8-27b",
}
_routers = {}


def _generate(prompt, lead, min_words):
    from prove.llm import Router

    router = _routers.setdefault(lead, Router(chains={"writer": FAMILIES[lead]}))
    text = router.generate("writer", [prompt], temperature=0.8,
                           parse=lambda t: (lambda v: v if isinstance(v, str) and len(v.split()) >= min_words else None)(
                               (textutil.parse_json(t) or {}).get("text")))
    return text, getattr(router.answered, "model", "")


def valid(case, lead, least):
    """A cached model text is kept only if it is long enough and came from the family the case names."""
    return len(case["text"].split()) >= least and str(case.get("model", "")).startswith(lead + ":")


def recent_original(query, taken):
    """A recent arXiv paper (2025 or later) matching the query, with LaTeX source and enough prose."""
    import xml.etree.ElementTree as ET

    key = arxiv.CACHE / ("recent_" + re.sub(r"\W+", "_", query)[:80] + ".xml")
    if key.exists():
        data = key.read_bytes()
    else:
        data = arxiv._get("https://export.arxiv.org/api/query", {"search_query": query, "max_results": 25, "sortBy": "submittedDate",
                                                                   "sortOrder": "descending"})
        key.parent.mkdir(parents=True, exist_ok=True)
        key.write_bytes(data)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ValueError("unexpected XML from arXiv")
    entries = ET.fromstring(data).findall("a:entry", arxiv.ATOM)
    for entry in entries:
        aid = entry.findtext("a:id", "", arxiv.ATOM).rsplit("/abs/", 1)[-1].split("v")[0]
        published = entry.findtext("a:published", "", arxiv.ATOM)[:10]
        title = " ".join(entry.findtext("a:title", "", arxiv.ATOM).split())
        if aid in taken or published < "2025-06-01":
            continue
        try:
            sents = _arxiv_sentences(aid)
        except Exception as exc:  # noqa: BLE001 - PDF-only submissions have no LaTeX
            log(f"   no LaTeX for {aid}: {str(exc)[:60]}")
            continue
        if len(sents) >= MIN_SENTENCES:
            return aid, title, published, sents
    return None


def build(refresh=False):
    cases = {} if refresh or not CACHE.exists() else {c["id"]: c for c in json.loads(CACHE.read_text(encoding="utf-8"))}

    def save():
        CACHE.write_text(json.dumps(list(cases.values()), indent=1, ensure_ascii=False), encoding="utf-8")

    for cid, split, ref, names, title in VERBATIM:
        if cid in cases:
            continue
        sents = source_sentences(ref)
        cases[cid] = {"id": cid, "split": split, "group": "verbatim", "title": title, "text": rename(" ".join(sents), names),
                      "source_ref": ref, "sentences": len(sents)}
        save()
    for cid, split, ref, old, new, title, lead, prompt in PARAPHRASED:
        source = " ".join(source_sentences(ref))
        least = int(0.7 * len(source.split()))
        if cid in cases and valid(cases[cid], lead, least):
            continue
        log(f"paraphrasing {cid} ({lead}, {prompt})")
        try:
            text, model = _generate(PROMPTS[prompt].format(old=old, new=new, text=source, words=least), lead, least)
        except Exception as exc:  # noqa: BLE001 - a busy model leaves this case for the next run
            log(f"   ! {cid}: {str(exc)[:120]}")
            continue
        cases[cid] = {"id": cid, "split": split, "group": "llm_paraphrase", "title": title, "text": text, "source_ref": ref,
                      "model": model, "prompt": prompt, "sentences": len(sentences(text))}
        save()
    from plagiarism_handwritten import HAND

    for cid, (split, ref, title, text) in HAND.items():
        if cid not in cases or cases[cid]["text"] != " ".join(text.split()):
            cases[cid] = {"id": cid, "split": split, "group": "hand_paraphrase", "title": title, "text": " ".join(text.split()),
                          "source_ref": ref, "sentences": len(sentences(" ".join(text.split())))}
            save()
    for cid, split, source_title, new, title, lead, idea in IDEAS:
        if cid in cases and valid(cases[cid], lead, 800):
            continue
        log(f"writing {cid} from the idea alone ({lead})")
        try:
            text, model = _generate(IDEA_PROMPT.format(new=new, idea=idea), lead, 800)
        except Exception as exc:  # noqa: BLE001
            log(f"   ! {cid}: {str(exc)[:120]}")
            continue
        cases[cid] = {"id": cid, "split": split, "group": "same_idea", "title": title, "text": text, "source_title": source_title,
                      "model": model, "sentences": len(sentences(text))}
        save()
    for cid, split, page, title in WEB:
        if cid in cases:
            continue
        sents = wikipedia_sentences(page)
        cases[cid] = {"id": cid, "split": split, "group": "web_copy", "title": title, "text": " ".join(sents),
                      "source_title": f"Wikipedia: {page.replace('_', ' ')}", "sentences": len(sents)}
        save()
    taken = {c.get("source_ref") for c in cases.values()}
    for n, (split, query) in enumerate(ORIGINAL_QUERIES):
        cid = f"original_{split}_{n}"
        if cid in cases:
            continue
        try:
            found = recent_original(query, taken)
        except (ConnectionError, OSError) as exc:  # arXiv busy: this original waits for the next run
            log(f"   ! arXiv: {str(exc)[:80]}")
            continue
        if not found:
            log(f"   ! no original for {query}")
            continue
        aid, title, published, sents = found
        taken.add(aid)
        cases[cid] = {"id": cid, "split": split, "group": "original", "title": title, "text": " ".join(sents), "source_ref": aid,
                      "published": published, "sentences": len(sents)}
        save()
    missing = [c for c in cases.values() if c.get("source_ref") and not c.get("source_title") and c["group"] != "original"]
    if missing:
        from prove.scholar import Scholar

        refs = [c["source_ref"] for c in missing]
        ids = [f"PMCID:{r[7:]}" if r.startswith("pmc:") else f"ARXIV:{r}" for r in refs]
        for case, record in zip(missing, Scholar().batch(ids, fields="title")):
            if record and record.get("title"):
                case["source_title"] = record["title"]
        save()
    return list(cases.values())


if __name__ == "__main__":
    built = build("--refresh" in sys.argv)
    for c in built:
        print(f"{c['split']:5} {c['group']:16} {c['id']:24} {c['sentences']:3}  {c.get('model', '')}  {c['title'][:60]}")
