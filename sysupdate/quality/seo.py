"""On-page SEO score (0-100) against the focus keyword from search-demand data."""

import re

from . import prose_lines, strip_inline


def _variants(focus: str):
    f = focus.lower().strip()
    out = [f]
    out += re.findall(r"0x[0-9a-f]{6,8}|kb\d{6,8}|cve-\d{4}-\d{4,7}", f)
    words = [w for w in re.findall(r"[a-z0-9]+", f) if w not in {"how", "to", "fix", "the", "a", "on", "in"}]
    if len(words) >= 3:
        out.append(" ".join(words[-3:]))
    return list(dict.fromkeys(out))


def _has(text: str, variants) -> bool:
    t = text.lower()
    return any(v in t for v in variants)


def score(md: str, outline: dict, length_range: tuple, internal_links: int = 0) -> dict:
    focus = outline.get("focus_keyword", "")
    v = _variants(focus)
    body = " ".join(strip_inline(l) for _, l in prose_lines(md))
    words = len(re.findall(r"\b\w+\b", body))
    first100 = " ".join(body.split()[:100])
    h2 = re.findall(r"^##\s+(.+)$", md, re.M)
    count = max(body.lower().count(x) for x in v) if v else 0
    density = count / max(1, words) * 100 * max(1, len(focus.split()))
    low, high = length_range
    checks = {
        "focus keyword in title": (_has(outline["title"], v), 15),
        "focus keyword in meta title": (_has(outline["meta_title"], v), 10),
        "focus keyword in meta description": (_has(outline["meta_description"], v), 10),
        "focus keyword in first 100 words": (_has(first100, v), 10),
        "focus keyword in a subheading": (any(_has(h, v) for h in h2), 10),
        "keyword use is natural (0.4-3%)": (0.4 <= density <= 3.0, 10),
        f"length {low}-{high} words": (low * 0.9 <= words <= high * 1.25, 15),
        "at least 4 sections": (len(h2) >= 4, 5),
        "FAQ section": ("frequently asked questions" in md.lower(), 5),
        "meta title <= 60 and description 120-160 chars":
            (len(outline["meta_title"]) <= 60 and 120 <= len(outline["meta_description"]) <= 160, 5),
        "internal links": (internal_links >= 1, 5),
    }
    total = sum(w for ok, w in checks.values() if ok)
    return {"score": total, "words": words, "failed": [k for k, (ok, _) in checks.items() if not ok]}
