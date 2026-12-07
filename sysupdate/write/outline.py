"""Plan the article from the Research Brief: title, meta, tags, category and sections."""

import re
from datetime import datetime

from . import length_range, seo_meta, skill

SYSTEM_TMPL = """You are the senior editor at System Update (systemupdate.in), a US tech help site.
Plan ONE original article from the research facts. Follow the article-type skill below.

{skill}

Return JSON with exactly these keys:
{{
  "title": "reader-first headline, max 70 characters, contains the focus keyword or a close variant",
  "meta_title": "max 60 characters, focus keyword near the start",
  "meta_description": "140-158 characters, says what the reader gets, contains the focus keyword",
  "slug": "3-7 lowercase words joined by hyphens, no stop words",
  "tags": ["4 to 6 short topic tags"],
  "category": "one of: {categories}",
  "sections": [
    {{"heading": "specific heading", "goal": "what this section must achieve",
      "facts": ["F1", "F4"], "words": 180, "format": "prose|steps|list|table"}}
  ],
  "faq": ["3 to 5 real reader questions; prefer the PEOPLE ASK list"]
}}
Rules:
- 4 to 8 sections. Headings must be specific to this topic (never "Introduction", "Conclusion",
  "Final thoughts", "Method 1"). Do not include the opening paragraph or FAQ as sections.
- At least one section heading must contain the focus keyword (or all of its main words).
- Assign every important fact to the section that uses it. A section may use generic how-to
  steps only if the type is howto/explainer.
- Section word targets must add up to about {target} words.
- Do not put a year in the title unless the facts are about a dated release.
- Never promise results: no "proven", "guaranteed", "100%", "works every time", "definitive",
  "ultimate" in the title or meta tags. Prefer "steps to try", "how to fix".
- Facts marked "single source" are reports, not confirmed facts; a cause is confirmed only if a
  fact says "confirmed by" an official source.
- For a fix guide, order the fix sections from least risky and easiest to most risky; any
  reinstall or reset that can lose data comes last.
- Today is {today}."""


def plan(llm, brief, article_type: str, categories: list) -> dict:
    low, high = length_range(article_type)
    target = int((low + high) / 2)
    system = SYSTEM_TMPL.format(skill=skill(article_type), categories=", ".join(categories),
                                target=target, today=datetime.now().strftime("%B %d, %Y"))
    d = brief.demand
    user = (
        f"TOPIC: {brief.topic}\nFOCUS KEYWORD: {d.get('focus_keyword')}\n"
        f"RELATED SEARCHES: {', '.join(d.get('related', []))}\n"
        f"PEOPLE ASK: {' | '.join(d.get('questions', []))}\n"
        f"PLATFORM: {brief.platform}\nREGION: {'India' if brief.region == 'india' else 'United States'}\n\n"
        f"RESEARCH FACTS:\n{brief.facts_block()}\n\n{brief.open_questions_block()}"
    )
    data = llm.json(system, user, max_tokens=2500, temperature=0.4, role="writer")
    out = normalize(data, brief, categories, target)
    return fix_meta(llm, out, brief)


def fix_meta(llm, out: dict, brief=None) -> dict:
    """Focus keyword, SEO title and meta description: written, checked, retried (see seo_meta)."""
    summary = " ".join([out.get("meta_description", "")] +
                       [f.text for f in (getattr(brief, "facts", None) or [])[:4]])
    suggestions = []
    if brief is not None:
        suggestions = [brief.demand.get("focus_keyword", "")] + list(brief.demand.get("related", []))
    first = {"focus_keyword": out["focus_keyword"], "meta_title": out["meta_title"],
             "meta_description": out["meta_description"]}
    first["meta_title"] = seo_meta.trim_title(tone_down(first["meta_title"]), 60, first["focus_keyword"])
    first["meta_description"] = seo_meta.trim_description(tone_down(first["meta_description"]))
    problems = seo_meta.check(first["meta_title"], first["meta_description"], first["focus_keyword"])
    if problems or seo_meta.bad_focus(first["focus_keyword"], out["title"]):
        first = seo_meta.build(llm, title=out["title"], focus=out["focus_keyword"],
                               summary=summary, suggestions=[x for x in suggestions if x])
    out["focus_keyword"] = first["focus_keyword"] or out["focus_keyword"]
    out["meta_title"] = tone_down(first["meta_title"])
    out["meta_description"] = tone_down(first["meta_description"])
    if len(out["meta_description"]) > seo_meta.DESC_MAX:            # last resort: whole sentences, hard cut
        out["meta_description"] = seo_meta.trim_description(out["meta_description"], hard=True)
    if len(out["meta_title"]) > seo_meta.TITLE_MAX:
        out["meta_title"] = seo_meta.trim_title(out["meta_title"], seo_meta.TITLE_MAX, out["focus_keyword"])
    out["meta_problems"] = seo_meta.check(out["meta_title"], out["meta_description"], out["focus_keyword"])
    return out


def _slug(text: str) -> str:
    stop = {"a", "an", "the", "to", "of", "in", "on", "for", "and", "or", "your", "you", "how", "is", "with"}
    words = [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in stop]
    return "-".join(words[:7]) or "article"


OVERPROMISE = [
    (r"\bproven (?:steps|fixes|methods|ways)\b", "steps to try"),
    (r"\b(?:proven|guaranteed|definitive|ultimate|foolproof)\s+", ""),
    (r"\b100%\s*", ""),
    (r",?\s*\bworks every time\b", ""),
]


def tone_down(text: str) -> str:
    """Remove promises the article can't back up ("proven steps", "guaranteed fix")."""
    for pat, rep in OVERPROMISE:
        text = re.sub(pat, rep, text, flags=re.I)
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text[:1].upper() + text[1:] if text else text


def _cut(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(" ,:;-|")


def normalize(data: dict, brief, categories: list, target: int) -> dict:
    focus = brief.demand.get("focus_keyword") or brief.key_phrase
    title = seo_meta.trim_title(tone_down(seo_meta.clean(data.get("title") or brief.topic)), 75)
    for key in ("meta_title", "meta_description"):
        if data.get(key):
            data[key] = tone_down(data[key])
    sections = [s for s in data.get("sections", []) if s.get("heading")][:8]
    if not sections:
        raise ValueError("outline has no sections")
    total = sum(int(s.get("words") or 0) for s in sections) or 1
    for s in sections:
        s["words"] = max(90, int(int(s.get("words") or 0) / total * target)) if total > 1 else target // len(sections)
        s["facts"] = [f for f in s.get("facts", []) if isinstance(f, str)]
        s["heading"] = _cut(seo_meta.clean(s["heading"].lstrip("# ").strip()), 90)
    category = data.get("category") if data.get("category") in categories else (
        brief.platform if brief.platform in categories else "general")
    tags = [t.strip() for t in data.get("tags", []) if isinstance(t, str) and 2 < len(t.strip()) < 40][:6]
    faq = [q.strip().rstrip("?") + "?" for q in data.get("faq", []) if isinstance(q, str) and len(q) > 10][:5]
    return {
        "title": title,
        "meta_title": _cut(data.get("meta_title") or title, 60),
        "meta_description": _cut(data.get("meta_description") or "", 158),
        "slug": _slug(data.get("slug") or title),
        "tags": tags,
        "category": category,
        "focus_keyword": focus,
        "sections": sections,
        "faq": faq,
    }
