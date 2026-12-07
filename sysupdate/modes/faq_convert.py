"""Turn the FAQ section of existing posts into click-to-open accordions.

Report only unless apply=True. Only the FAQ section changes; the rest of each post is left byte-for-byte.
A post is skipped when it has no FAQ heading, no h3/h4 questions, or is already converted.
"""

from datetime import datetime

from .. import log
from ..publish.html import faq_accordion
from ..publish.wordpress import WordPress


def _raw(field) -> str:
    if isinstance(field, dict):
        return field.get("raw") or field.get("rendered") or ""
    return field or ""


def run(cfg, limit: int = 0, apply: bool = False) -> dict:
    logger = log.get()
    wp = WordPress(cfg)
    stats = {"checked": 0, "converted": 0, "skipped": 0, "failed": 0}
    rows = []
    for post in wp.iter_posts(fields="id,link,title,content", limit=limit):
        stats["checked"] += 1
        raw = _raw(post.get("content"))
        new = faq_accordion(raw)
        if new == raw:
            stats["skipped"] += 1
            continue
        n = new.count('<details class="su-faq">')
        title = _raw(post.get("title"))[:80]
        if apply:
            try:
                wp.update_post(post["id"], {"content": new})
                stats["converted"] += 1
                rows.append(f"| {post['id']} | {title} | {n} | converted |")
                logger.info(f"  #{post['id']} FAQ -> {n} accordion item(s)")
            except Exception as e:
                stats["failed"] += 1
                rows.append(f"| {post['id']} | {title} | {n} | FAILED: {str(e)[:80]} |")
        else:
            stats["converted"] += 1
            rows.append(f"| {post['id']} | {title} | {n} | would convert |")
    out = cfg.root / "reports" / f"faq-convert-{datetime.now():%Y%m%d-%H%M}.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("# FAQ accordion conversion\n\n"
                   f"Mode: {'APPLIED' if apply else 'report only (add --apply to save)'}  \n"
                   f"Checked {stats['checked']}, {'converted' if apply else 'to convert'} {stats['converted']}, "
                   f"skipped {stats['skipped']}, failed {stats['failed']}\n\n"
                   "| Post | Title | FAQ items | Result |\n|---|---|---|---|\n" + "\n".join(rows) + "\n",
                   encoding="utf-8")
    logger.info(f"FAQ convert: {stats} -> {out}")
    return stats
