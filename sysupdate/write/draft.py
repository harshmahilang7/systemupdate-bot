"""Write the article one section at a time from the outline and the Research Brief.

Writing per section keeps each request small (fits Groq's per-minute token budget) and lets each
section hit its own word target, which fixes the short-article problem.
"""

import re
from datetime import datetime

from . import writer_system

SECTION_TMPL = """ARTICLE: {title}
TODAY: {today} (research done today; write "as of {today}" if you state a current status)
FOCUS KEYWORD: {focus}
ARTICLE OUTLINE (for context): {outline}

WRITE THIS PART NOW: {part}
{goal}
Target length: about {words} words. Format: {fmt}.

RESEARCH FACTS (use the ones listed for this part first; you may use others if they fit):
{facts}

Previous text ends with:
{previous}

Return only the Markdown for this part. {start_rule}"""

TAKEAWAYS_SYSTEM_EXTRA = """
Write the "Key takeaways" box shown right under the opening. Google often quotes lines like these
in featured snippets and AI Overviews, so each one must stand alone and answer something directly.
- 3 or 4 bullets, each one sentence of at most 25 words.
- Each bullet states one concrete fact from the list (what changed, who is affected, what to do,
  what is still unconfirmed). Name the product or version; never write "this update" or "it".
- Only facts from the list. No numbers, versions or dates that are not in the facts.
- For a fix guide the first bullet says what fixes the problem for most people.
Return JSON: {"takeaways": ["...", "..."]}"""

FAQ_SYSTEM_EXTRA = """
Write the FAQ answers. Each answer: 2-4 sentences, direct first sentence, only facts from the list
or generic well-known guidance. Return JSON: {"faq": [{"q": "...", "a": "..."}]}"""


def _facts_for(brief, ids):
    """Facts without their [F1] labels, so labels can't leak into the article text."""
    preferred = brief.facts_block(set(ids), show_ids=False) if ids else ""
    rest = brief.facts_block(show_ids=False)
    block = f"FOR THIS PART:\n{preferred}\n\nALL FACTS:\n{rest}" if preferred else rest
    if getattr(brief, "open_questions", None):
        block += "\n\n" + brief.open_questions_block()
    return block


def _strip_heading_dupes(md: str, heading: str) -> str:
    md = md.strip()
    md = re.sub(r"^#\s+.*\n", "", md)                       # no H1s
    if heading and not md.startswith("## "):
        md = f"## {heading}\n\n{md}"
    return md


def write_article(llm, brief, outline: dict, article_type: str) -> dict:
    system = writer_system(article_type)
    today = getattr(brief, "researched_at", "") or datetime.now().strftime("%B %d, %Y")
    headings = " | ".join(s["heading"] for s in outline["sections"])
    parts = []

    intro = llm.complete(system, SECTION_TMPL.format(
        title=outline["title"], focus=outline["focus_keyword"], outline=headings, today=today,
        part="the opening, before the first heading",
        goal=f"The first sentence must name the story itself ({brief.topic[:120]}): who or what is affected and "
             f"what happened, with the most concrete fact (version, device, error code). Then say in "
             f"one sentence why it matters to the reader. Use the exact phrase '{outline['focus_keyword']}' "
             "once in the first two sentences (adjust capitalization only). Two short paragraphs at most. "
             + ("End with a bold 'Quick fix:' line that gives the single most likely fix."
                if article_type == "howto" else
                "Do not add a 'Quick fix' line; this is not a fix guide."),
        words=110, fmt="prose", facts=_facts_for(brief, []), previous="(start of article)",
        start_rule="Do not start with a heading."), max_tokens=900, temperature=0.5, role="writer")
    parts.append(re.sub(r"^#+\s.*\n", "", intro.strip()))

    try:
        data = llm.json(system + TAKEAWAYS_SYSTEM_EXTRA,
                        f"ARTICLE: {outline['title']}\nFOCUS KEYWORD: {outline['focus_keyword']}\n"
                        f"SECTIONS: {headings}\n\nRESEARCH FACTS:\n" + _facts_for(brief, []),
                        max_tokens=600, role="writer")
        takeaways = [re.sub(r"\s+", " ", t).strip(" -*") for t in data.get("takeaways", [])
                     if isinstance(t, str) and 20 < len(t) < 260][:4]
        if len(takeaways) >= 3:
            parts.append("**Key takeaways**\n\n" + "\n".join(f"- {t}" for t in takeaways))
    except Exception:
        pass

    for sec in outline["sections"]:
        text = llm.complete(system, SECTION_TMPL.format(
            title=outline["title"], focus=outline["focus_keyword"], outline=headings, today=today,
            part=f"the section '## {sec['heading']}'", goal=f"Goal: {sec.get('goal', '')}",
            words=sec["words"], fmt=sec.get("format", "prose"), facts=_facts_for(brief, sec["facts"]),
            previous=parts[-1][-500:], start_rule=f"Start with the line: ## {sec['heading']}"),
            max_tokens=max(700, int(sec["words"] * 2.6)), temperature=0.5, role="writer")
        parts.append(_strip_heading_dupes(text, sec["heading"]))

    faq = []
    if outline.get("faq"):
        try:
            data = llm.json(system + FAQ_SYSTEM_EXTRA,
                            "QUESTIONS:\n" + "\n".join(outline["faq"]) + "\n\nRESEARCH FACTS:\n"
                            + _facts_for(brief, []), max_tokens=1600, role="writer")
            faq = [{"q": x["q"].strip(), "a": x["a"].strip()} for x in data.get("faq", [])
                   if x.get("q") and x.get("a")]
        except Exception:
            faq = []

    return {"body": "\n\n".join(p for p in parts if p.strip()), "faq": faq}


def assemble_markdown(article: dict, brief) -> str:
    """Body + FAQ + Sources as one Markdown document (used for checks and HTML)."""
    md = [article["body"].strip()]
    if article.get("faq"):
        md.append("## Frequently asked questions")
        for item in article["faq"]:
            md.append(f"### {item['q']}\n\n{item['a']}")
    if brief.sources:
        lines = [f"- [{s['site']}: {s['title'] or s['url']}]({s['url']})" for s in brief.sources]
        md.append("## Sources\n\n" + "\n".join(lines))
    return "\n\n".join(md) + "\n"
