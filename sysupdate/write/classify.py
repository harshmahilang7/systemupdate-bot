"""Choose the article type. --type always wins; otherwise map the research label or ask the model."""

import re

from . import TYPES

# A story about a problem readers can hit (crash, bug, error) becomes a fix guide, not plain news.
PROBLEM = re.compile(r"\b(crash\w*|bug\w*|errors?|not working|fails?|failing|failed|broken|breaks|freez\w*|"
                     r"stuck|won'?t (?:install|boot|open|start|update)|black screen|blue screen|bsod|"
                     r"drain\w*|glitch\w*|issues?|problems?|known issue)\b", re.I)

LABEL_TO_TYPE = {"fix": "howto", "update": "news", "security": "news", "explainer": "explainer"}

SYSTEM = """Pick the best article type for a US tech help site.
Types:
- howto: the reader has a problem or task and needs steps (errors, fixes, how to enable/disable)
- news: something just happened (an update shipped, a bug was confirmed, a patch or advisory)
- explainer: the reader wants to understand a feature, change or technology
- comparison: the reader is choosing between named options
- roundup: a list of several features, fixes or tips on one theme
- guide: a broad topic that needs a long overview page
Return JSON: {"type": "<type>", "reason": "<one short sentence>"}"""


def choose_type(llm, *, requested: str, topic: str, label: str, facts_preview: str) -> str:
    if requested and requested != "auto":
        return requested
    if label in ("fix", "update", "news") and PROBLEM.search(topic):
        return "howto"
    if label in LABEL_TO_TYPE and label != "update":
        return LABEL_TO_TYPE[label]
    try:
        data = llm.json(SYSTEM, f"Topic: {topic}\nResearch label: {label}\nKey facts:\n{facts_preview}",
                        max_tokens=300)
        t = data.get("type")
        return t if t in TYPES else LABEL_TO_TYPE.get(label, "news")
    except Exception:
        return LABEL_TO_TYPE.get(label, "news")
