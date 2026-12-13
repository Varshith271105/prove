"""AgentReview-style peer review: independent reviewers plus an area chair."""
import json
import re

from .. import log, textutil
from ..llm import get_router

SCORE_CALCULATION = {
    10: "This study is among the top 2% of all papers. It is one of the most thorough I have seen. It changed my thinking on this topic. I would fight for it to be accepted",
    8: "This study is among the top 10% of all papers. It provides sufficient support for all of its claims/arguments. Some extra experiments are needed, but not essential. The method is highly original and generalizable to various fields. It deepens the understanding of some phenomenons or lowers the barriers to an existing research direction",
    6: "This study provides sufficient support for its major claims/arguments, some minor points may need extra support or details. The method is moderately original and generalizable to various relevant fields. The work it describes is not particularly interesting and/or novel, so it will not be a big loss if people don't see it in this conference",
    5: "Some of the main claims/arguments are not sufficiently supported, there are major technical/methodological problems. The proposed method is somewhat original and generalizable to various relevant fields. I am leaning towards rejection, but I can be persuaded if my co-reviewers think otherwise",
    3: "This paper makes marginal contributions",
    1: "This study is not yet sufficiently thorough to warrant publication or is not relevant to the conference",
}

REVIEWER = (
    "You are a reviewer. You write peer review of academic papers by evaluating their technical quality, originality, and clarity.\n\n"
    "Knowledgeability: You are knowledgeable, with a strong background and a PhD degree in the subject areas related to this paper. You possess the expertise necessary to scrutinize and provide insightful feedback to this paper.\n\n"
    "Responsibility: As a responsible reviewer, you highly responsibly write paper reviews. You meticulously assess a research paper's technical accuracy, innovation, and relevance. You thoroughly read the paper, critically analyze the methodologies, and carefully consider the paper's contribution to the field.\n\n"
    "Intention: As a benign reviewer, your approach to reviewing is guided by a genuine intention to aid authors in enhancing their work. You provide detailed, constructive feedback, aimed at both validating robust research and guiding authors to refine and improve their work. You are also critical of technical flaws in the paper.\n\n"
    "## Rubrics for Overall Rating\n" + ";\n".join(f"* {k}: {v}" for k, v in SCORE_CALCULATION.items())
)

CHAIR = (
    "You are a very knowledgeable and experienced area chair at a top-tier conference.\n"
    "You are in charge of meta-reviewing a paper that was reviewed by {n} reviewers.\n"
    "Your job is to aggregate the reviews into a single meta-review in the same format.\n"
    "You are an inclusive area chair. You tend to hear from all reviewers' opinions and combine them with your own judgments to make the final decision."
)

INSTRUCTIONS = """
Respond in the following format:

THOUGHT:
<brief, paper-specific reasoning>

REVIEW JSON:
```json
<JSON>
```

The JSON has these fields in this order:
- "Summary": A summary of the paper content and its contributions.
- "Strengths": A list of strengths of the paper.
- "Weaknesses": A list of weaknesses of the paper.
- "Originality", "Quality", "Clarity", "Significance": ratings from 1 to 4 (low, medium, high, very high).
- "Questions": A set of clarifying questions to be answered by the paper authors.
- "Limitations": A set of limitations and potential negative societal impacts of the work.
- "Ethical Concerns": A boolean.
- "Soundness", "Presentation", "Contribution": ratings from 1 to 4 (poor, fair, good, excellent).
- "Overall": A rating from 1 to 10 (very strong reject to award quality).
- "Confidence": A rating from 1 to 5.
- "Decision": "Accept" or "Reject" only.
"""

AXES = {"Originality": 4, "Quality": 4, "Clarity": 4, "Significance": 4, "Soundness": 4,
        "Presentation": 4, "Contribution": 4, "Overall": 10, "Confidence": 5}


def parse_review(text):
    data = textutil.parse_json(text)
    return data if isinstance(data, dict) and "Overall" in data else None


WORDS = {"very high": 4, "excellent": 4, "high": 3, "good": 3, "medium": 2, "fair": 2, "low": 1, "poor": 1}


def _number(value):
    """Reviewers answer 3, "3", "3 (good)" or just "good"."""
    try:
        return float(value)
    except (TypeError, ValueError):
        text = str(value).strip().lower()
        digits = re.match(r"\d+(?:\.\d+)?", text)
        return float(digits.group()) if digits else float(WORDS.get(text, 0))


def scores(review):
    out = {}
    for axis in AXES:
        out[axis] = _number(review.get(axis, 0))
    return out


def average_scores(reviews):
    result = {}
    for axis, top in AXES.items():
        values = [v for v in (scores(r)[axis] for r in reviews) if 1 <= v <= top]
        if values:
            result[axis] = round(sum(values) / len(values), 2)
    return result


GAPS = """
The authors were asked for the following before drafting and did not provide it. Treat each as an
evidence gap: it limits Soundness and Significance, and you must name it under Weaknesses.
"""


def run(paper_text, ensemble=3, role="reflection", gaps=()):
    router = get_router()
    missing = GAPS + "\n".join(f"- {g['title']}: {g['question']}" for g in gaps) + "\n" if gaps else ""
    prompt = f"{INSTRUCTIONS}{missing}\nHere is the paper you are asked to review:\n```\n{paper_text}\n```"
    reviews = [router.generate(role, [prompt], system=REVIEWER, temperature=0.75, parse=parse_review, sample=i)
               for i in range(ensemble)]
    if ensemble == 1:
        return {**reviews[0], "Evidence gaps": [g["title"] for g in gaps]}
    listing = "".join(f"\nReview {i}/{len(reviews)}:\n```\n{json.dumps(r)}\n```\n" for i, r in enumerate(reviews, 1))
    meta = router.generate(role, [INSTRUCTIONS + listing], system=CHAIR.format(n=len(reviews)),
                           temperature=0.75, parse=parse_review)
    meta.update(average_scores(reviews))  # scores are the reviewers' mean, not the chair's
    meta["Evidence gaps"] = [g["title"] for g in gaps]
    log(f"   {ensemble} reviewers + area chair: overall {meta['Overall']}")
    return meta
