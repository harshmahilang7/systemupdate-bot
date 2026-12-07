"""Check articles that are already live.

review <url>  - one article: fresh research on its topic + rule checks + the review model.
                Writes a report; changes nothing on the site.
audit         - every published post on the site: rule checks only (no model calls, fast, free).
                Finds leftover [F2] markers, DISM /Online in boot guides, malformed KB numbers...
"""

import html as html_lib
import re
from datetime import datetime
from urllib.parse import urlparse

import requests

from .. import log
from ..quality import critic
from ..research.collect import UA


def html_to_md(html: str) -> str:
    """Small HTML -> Markdown for rule checks: headings, lists, code and paragraphs."""
    h = re.sub(r"(?is)<(script|style|figure)[^>]*>.*?</\1>", " ", html or "")
    h = re.sub(r"(?is)<pre[^>]*>(.*?)</pre>", lambda m: "\n```\n" + re.sub(r"<[^>]+>", "", m.group(1)) + "\n```\n", h)
    h = re.sub(r"(?is)<code[^>]*>(.*?)</code>", lambda m: "`" + re.sub(r"<[^>]+>", "", m.group(1)) + "`", h)
    for n in range(1, 7):
        h = re.sub(rf"(?is)<h{n}[^>]*>(.*?)</h{n}>", lambda m, n=n: "\n\n" + "#" * max(2, n) + " " + m.group(1) + "\n\n", h)
    h = re.sub(r"(?is)<li[^>]*>", "\n- ", h)
    h = re.sub(r"(?is)</(p|div|ul|ol|table|tr)>|<br\s*/?>", "\n\n", h)
    h = re.sub(r"<[^>]+>", "", h)
    h = html_lib.unescape(h)
    h = re.sub(r"[ \t]+", " ", h)
    return re.sub(r"\n{3,}", "\n\n", h).strip() + "\n"


def _wp_post_by_url(site_url: str, url: str):
    slug = [p for p in urlparse(url).path.split("/") if p]
    if not slug:
        return None
    try:
        r = requests.get(f"{site_url}/wp-json/wp/v2/posts", params={
            "slug": slug[-1], "_fields": "id,link,title,content,excerpt,modified"}, headers=UA, timeout=20)
        data = r.json() if r.status_code == 200 else []
    except Exception:
        return None
    return data[0] if data else None


def fetch_article(cfg, url: str):
    """Return (title, markdown, meta_description) for an article URL."""
    if urlparse(url).netloc.replace("www.", "") == urlparse(cfg.site_url).netloc.replace("www.", ""):
        post = _wp_post_by_url(cfg.site_url, url)
        if post:
            title = html_lib.unescape(re.sub(r"<[^>]+>", "", post["title"]["rendered"]))
            excerpt = html_lib.unescape(re.sub(r"<[^>]+>", "", post.get("excerpt", {}).get("rendered", ""))).strip()
            return title, html_to_md(post["content"]["rendered"]), excerpt
    import trafilatura
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    md = trafilatura.extract(r.content, url=r.url, output_format="markdown", include_formatting=True,
                             include_tables=True, include_comments=False) or ""
    meta = trafilatura.extract_metadata(r.content, default_url=r.url)
    return (meta.title if meta and meta.title else url), md, (meta.description if meta else "") or ""


def _platform(text: str) -> str:
    t = text.lower()
    for key, words in (("windows", ("windows", " kb5", "winre")), ("android", ("android", "pixel", "galaxy")),
                       ("apple", ("iphone", "ios ", "ipad")), ("mac", ("macos", "macbook")),
                       ("browser", ("chrome", "firefox", "edge browser")), ("security", ("cve-",)),
                       ("linux", ("linux", "ubuntu")), ("office", ("outlook", "microsoft 365", "excel", "word"))):
        if any(w in t for w in words):
            return key
    return "general"


def review_url(pipe, url: str) -> str:
    from ..research.brief import build_brief
    logger = log.get()
    title, md, meta = fetch_article(pipe.cfg, url)
    if not md.strip():
        raise ValueError("could not read the article text")
    logger.info(f"\n> Reviewing: {title}\n  {url}")
    key_phrase = re.sub(r"^(how to (fix|solve|repair|resolve)|how to|what is|why)\s+", "", title.strip(), flags=re.I).lower()
    brief = build_brief(pipe.llm, pipe.cfg, topic=title, key_phrase=key_phrase, platform=_platform(title + " " + md[:2000]),
                        label="fix" if re.search(r"\bfix|error|loop|not working\b", title, re.I) else "news",
                        region=pipe.opts.region, news=True)
    rules = critic.deterministic(md, title, brief.topic)
    result = critic.review(pipe.llm, md, title=title, meta_description=meta, brief=brief,
                           today=brief.researched_at or datetime.now().strftime("%B %d, %Y"))
    return _write_review_report(pipe.cfg, url, title, rules, result, brief)


def _write_review_report(cfg, url, title, rules, result, brief) -> str:
    out = cfg.root / "reports"
    out.mkdir(exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60]
    path = out / f"review-{datetime.now():%Y%m%d-%H%M}-{slug}.md"
    f = result["findings"]
    count = {s: sum(1 for x in f if x["severity"] == s) for s in ("certain", "likely", "guess")}
    lines = [f"# Review: {title}", "", f"- URL: {url}", f"- Reviewed: {datetime.now():%Y-%m-%d %H:%M}",
             f"- Verdict: {'FIX BEFORE KEEPING LIVE' if rules or count['certain'] else 'no certain problems found'}",
             f"- Review model findings: {count['certain']} certain, {count['likely']} likely, {count['guess']} guess",
             f"- Fresh research: {len(brief.sources)} sources, {len(brief.facts)} facts", ""]
    if result.get("summary"):
        lines += [f"**Summary:** {result['summary']}", ""]
    if result.get("error"):
        lines += [f"**The review model could not run:** {result['error']}", ""]
    lines += ["## Rule checks", ""] + ([f"- {r}" for r in rules] or ["- none"]) + [""]
    lines += ["## Review findings", ""]
    for sev in ("certain", "likely", "guess"):
        for x in (y for y in f if y["severity"] == sev):
            lines.append(f"- **[{sev.capitalize()}] {x['category']}:** {x['problem']}")
            if x["quote"]:
                lines.append(f"  - Article says: \"{x['quote']}\"")
            if x["fix"]:
                lines.append(f"  - Fix: {x['fix']}")
    if not f:
        lines.append("- none")
    if brief.open_questions:
        lines += ["", "## Still unconfirmed (no source answers these)", ""] + [f"- {q}" for q in brief.open_questions]
    lines += ["", "## Sources checked", ""] + [f"- [{s['site']}]({s['url']}){' (official)' if s['official'] else ''}"
                                               for s in brief.sources]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nReview of '{title}': {len(rules)} rule problem(s); review model: {count['certain']} certain, "
          f"{count['likely']} likely, {count['guess']} guess.\nReport: {path}")
    return str(path)


def audit(cfg, limit: int = 0) -> str:
    """Rule-check every published post through the public WordPress API."""
    logger = log.get()
    posts, page = [], 1
    while True:
        try:
            r = requests.get(f"{cfg.site_url}/wp-json/wp/v2/posts", params={
                "per_page": 100, "page": page, "_fields": "id,link,title,content,modified"}, headers=UA, timeout=40)
        except Exception as e:
            logger.info(f"  Could not read page {page} of posts: {e}")
            break
        if r.status_code != 200:
            break
        batch = r.json()
        if not batch:
            break
        posts += batch
        if (limit and len(posts) >= limit) or len(batch) < 100:
            break
        page += 1
    posts = posts[:limit] if limit else posts
    rows = []
    for p in posts:
        title = html_lib.unescape(re.sub(r"<[^>]+>", "", p["title"]["rendered"]))
        issues = critic.deterministic(html_to_md(p["content"]["rendered"]), title)
        if issues:
            rows.append((title, p["link"], p.get("modified", "")[:10], issues))
    out = cfg.root / "reports"
    out.mkdir(exist_ok=True)
    path = out / f"audit-{datetime.now():%Y%m%d-%H%M}.md"
    lines = [f"# Site audit - {datetime.now():%Y-%m-%d %H:%M}", "",
             f"Checked {len(posts)} published post(s); {len(rows)} need fixing.",
             "Re-check each one with `python run.py review <url>` before editing.", ""]
    for title, link, mod, issues in sorted(rows, key=lambda r: -len(r[3])):
        lines.append(f"## [{title}]({link})\n\nLast modified {mod}\n")
        lines += [f"- {i}" for i in issues] + [""]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nAudit: {len(rows)} of {len(posts)} published post(s) have problems. Report: {path}")
    return str(path)
