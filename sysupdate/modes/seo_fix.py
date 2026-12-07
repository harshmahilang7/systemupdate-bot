"""seo-fix: repair Rank Math focus keyword, SEO title and meta description on published posts.

Report only by default. With --apply the new values are written through Rank Math's REST route.
Only posts whose current values fail seo_meta.check() are touched; good values are left alone.
Post text is never changed by this mode.
"""

import html
import re
from datetime import datetime

from .. import log
from ..llm import LLM
from ..publish.wordpress import WordPress
from ..research.demand import suggest
from ..write import seo_meta


def _text(raw_html: str, limit: int = 1200) -> str:
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_html or "", flags=re.S)
    t = re.sub(r"</(h[1-6]|p|li|figcaption|td)>", ". ", t, flags=re.I)   # block ends become sentence ends
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    t = re.sub(r"\s+", " ", t)
    return re.sub(r"(\s*\.\s*){2,}", ". ", t).strip(" .")[:limit]


def _raw(field) -> str:
    if isinstance(field, dict):
        return field.get("raw") or field.get("rendered") or ""
    return field or ""


def run(cfg, limit: int = 0, apply: bool = False, only_missing: bool = False):
    logger = log.get(cfg.root)
    wp = WordPress(cfg)
    llm = LLM(cfg)
    rows, changed, skipped_ok, failed = [], 0, 0, 0
    logger.info(f"SEO fix on {cfg.site_url} ({'APPLY' if apply else 'report only'})")
    for post in wp.iter_posts(limit=limit):
        meta = post.get("meta") or {}
        title = seo_meta.clean(_raw(post.get("title")))
        cur = {"focus_keyword": (meta.get("rank_math_focus_keyword") or "").split(",")[0].strip().lower(),
               "meta_title": meta.get("rank_math_title") or "",
               "meta_description": meta.get("rank_math_description") or ""}
        problems = seo_meta.check(cur["meta_title"], cur["meta_description"], cur["focus_keyword"])
        if cur["focus_keyword"] and seo_meta.bad_focus(cur["focus_keyword"], title):
            problems.append(f"focus keyword: {seo_meta.bad_focus(cur['focus_keyword'], title)}")
        if not problems or (only_missing and all(cur.values())):
            skipped_ok += 1
            continue
        body = _text(_raw(post.get("content")))
        summary = body[:1200]
        seed = cur["focus_keyword"] if not seo_meta.bad_focus(cur["focus_keyword"], title) else \
            seo_meta._focus_from_title(title)
        suggestions = suggest(seed, cfg.region)[:6] if seed else []
        new = seo_meta.build(llm, title=title, focus=seed, summary=summary, suggestions=suggestions)
        row = {"id": post["id"], "link": post.get("link", ""), "title": title, "before": cur, "after": new,
               "problems_before": problems, "problems_after": new["problems"], "applied": False}
        if apply and len(new["problems"]) < len(problems):
            ok = wp.set_rank_math(post["id"], new["meta_title"], new["meta_description"], new["focus_keyword"])
            row["applied"] = ok
            changed += int(ok)
            failed += int(not ok)
        rows.append(row)
        logger.info(f"  [{post['id']}] {title[:60]}: {len(problems)} -> {len(new['problems'])} problem(s)"
                    + (" (saved)" if row["applied"] else ""))
    path = _report(cfg, rows, skipped_ok, apply)
    logger.info(f"\nSEO fix: {len(rows)} post(s) needed work, {skipped_ok} already fine, "
                f"{changed} saved, {failed} failed. Report: {path}")
    return rows


def _report(cfg, rows, skipped_ok, apply) -> str:
    out = cfg.root / "reports"
    out.mkdir(exist_ok=True)
    path = out / f"seo-fix-{datetime.now():%Y%m%d-%H%M}.md"
    lines = [f"# SEO fix ({'applied' if apply else 'report only'}) - {cfg.site_url}", "",
             f"{len(rows)} post(s) needed work; {skipped_ok} were already fine.", ""]
    for r in rows:
        b, a = r["before"], r["after"]
        lines += [f"## {r['title']}", f"{r['link']}  {'(saved)' if r['applied'] else ''}", "",
                  "| | Before | After |", "|---|---|---|",
                  f"| Focus keyword | {b['focus_keyword'] or '-'} | {a['focus_keyword']} |",
                  f"| SEO title | {b['meta_title'] or '-'} ({len(b['meta_title'])}) | {a['meta_title']} ({len(a['meta_title'])}) |",
                  f"| Description | {b['meta_description'] or '-'} ({len(b['meta_description'])}) | "
                  f"{a['meta_description']} ({len(a['meta_description'])}) |", "",
                  "Problems before: " + "; ".join(r["problems_before"]),
                  "Problems after: " + ("; ".join(r["problems_after"]) or "none"), ""]
    path.write_text("\n".join(lines), encoding="utf-8")
    return str(path)
