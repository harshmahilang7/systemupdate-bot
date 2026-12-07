"""JSON-LD added to the post body. Rank Math already outputs Article schema, so only FAQPage and
HowTo are added here (they need the article's own questions and steps)."""

import json
import re

from .html import first_ordered_list


def _clean(text):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>|[*`]", "", text)).strip()


def json_ld(outline: dict, faq: list, article_type: str, html: str) -> str:
    blocks = []
    if faq:
        blocks.append({
            "@context": "https://schema.org", "@type": "FAQPage",
            "mainEntity": [{"@type": "Question", "name": _clean(f["q"]),
                            "acceptedAnswer": {"@type": "Answer", "text": _clean(f["a"])}} for f in faq],
        })
    if article_type == "howto":
        steps = first_ordered_list(html)
        if len(steps) >= 3:
            blocks.append({
                "@context": "https://schema.org", "@type": "HowTo", "name": outline["title"],
                "step": [{"@type": "HowToStep", "position": i, "text": _clean(s)[:500]}
                         for i, s in enumerate(steps[:12], 1)],
            })
    return "\n".join(f'<script type="application/ld+json">{json.dumps(b, ensure_ascii=False)}</script>'
                     for b in blocks)
