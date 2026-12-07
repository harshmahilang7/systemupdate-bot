"""Publish gate: an article goes live only if every check passes."""

import re


def evaluate(*, brief, cfg, fact_issues, overlap, copied, seo_result, md, html, length_range, category_ok,
             command_issues=()):
    q = cfg.quality
    reasons = []
    for issue in command_issues:
        reasons.append(f"step/command problem: {issue}")
    if re.search(r"[【】]|\[\s*F\d{1,3}\b|\bsee F\d{1,3}\b|\(F\d{1,3}\)", md):
        reasons.append("research fact markers (like [F2]) left in the text")
    site, share = brief.dominant_source() if hasattr(brief, "dominant_source") else ("", 0.0)
    limit = cfg.research.get("max_single_source_share", 0.5)
    if share > limit:
        reasons.append(f"{share:.0%} of facts rely only on {site} (limit {limit:.0%}); find more sources")
    if fact_issues:
        details = sorted({t for it in fact_issues for t in it["unsupported"]})
        fp = sum(1 for it in fact_issues if it["first_person"])
        reasons.append("unsupported details remain: " + (", ".join(details[:8]) or "-")
                       + (f"; {fp} first-person sentence(s)" if fp else ""))
    if overlap > q.get("max_shingle_overlap", 0.08):
        reasons.append(f"too close to a source ({overlap:.0%} shared phrasing)")
    if copied:
        reasons.append(f"{len(copied)} sentence(s) still copied from sources")
    if seo_result["score"] < q.get("min_seo_score", 70):
        reasons.append(f"SEO score {seo_result['score']} < {q.get('min_seo_score', 70)} "
                       f"({'; '.join(seo_result['failed'][:4])})")
    low, high = length_range
    if seo_result["words"] < low * 0.85:
        reasons.append(f"too short ({seo_result['words']} words, need {low}+)")
    visible = re.sub(r"<(pre|code)[^>]*>.*?</\1>", " ", html, flags=re.S)
    visible = re.sub(r"<[^>]+>", " ", visible)
    if re.search(r"\|\s*:?-{3,}", visible):
        reasons.append("broken table formatting in HTML")
    if "```" in visible or md.count("```") % 2:
        reasons.append("broken code block formatting")
    if re.search(r"(^|\s)#{2,6}\s\w", visible):
        reasons.append("raw Markdown heading left in HTML")
    if re.search(r"TOPIC REJECTED|as an ai language model", md, re.I):
        reasons.append("model refused or added meta text")
    if not category_ok:
        reasons.append("category not in the category map")
    min_src = cfg.research.get("min_sources", 2)
    if len(brief.sources) < min_src and brief.official_count < 1:
        reasons.append(f"only {len(brief.sources)} source(s)")
    return (not reasons), reasons
