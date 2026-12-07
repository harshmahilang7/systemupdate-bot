"""SEO audit of every published post: finds what holds the whole site back in Google.

Google rates a site as a whole. A few dozen thin, duplicate or junk posts lower the ranking of the
good ones too. This audit reads every post through the public WordPress API (no model calls,
changes nothing) and gives each post one recommended action:

  DELETE   junk with no search value: delete it and 301-redirect its URL to the category
  MERGE    a weaker post on the same search as a stronger one: check, merge, 301-redirect
  REWRITE  real topic, weak page: run `python run.py refresh`, or rewrite it by hand
  FIX      good page with a small problem (missing internal links, leaked [F2] marker, category)
  OK       nothing found

`--fix-markers` removes leaked research markers such as 【F1】 or [F5] from live posts, and
`--add-links` adds a 'Related guides' list to posts that link to no other post
(both need WP_USER / WP_APP_PASSWORD in .env).
"""

import html as html_lib
import re
from datetime import datetime
from urllib.parse import urlparse

import requests

from .. import log
from ..quality import critic
from ..research.collect import UA
from .review import html_to_md

THIN_WORDS = 600
MAX_TITLE_CHARS = 65

JUNK_TITLE = re.compile(
    r"^(join for exclusives|subscribe|newsletter|powered by|best tech deals|untitled|home|"
    r"(windows|android|ios|macos|mac|linux|browser|office|security|tech) updates?)$", re.I)
FAKE_EXPERIENCE = re.compile(
    r"\b(I (?:tested|tried|disabled|enabled|installed|used|switched|bought|found|noticed|turned off)|"
    r"I've (?:tested|tried|been using|used)|my (?:laptop|phone|pc|iphone|pixel|galaxy|desktop|setup|mac))\b")


def fetch_posts(site_url: str, limit: int = 0):
    """All published posts with title, link, rendered content, category names and dates."""
    cats = {}
    try:
        r = requests.get(f"{site_url}/wp-json/wp/v2/categories", params={"per_page": 100, "_fields": "id,name,slug"},
                         headers=UA, timeout=30)
        cats = {c["id"]: c for c in r.json()} if r.status_code == 200 else {}
    except Exception:
        pass
    posts, page = [], 1
    while True:
        try:
            r = requests.get(f"{site_url}/wp-json/wp/v2/posts", params={
                "per_page": 100, "page": page,
                "_fields": "id,link,slug,title,content,modified,date,categories"}, headers=UA, timeout=60)
        except Exception as e:
            log.get().info(f"  Could not read page {page} of posts: {e}")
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
    out = []
    for p in posts[:limit] if limit else posts:
        out.append({
            "id": p["id"], "link": p["link"], "slug": p.get("slug", ""),
            "title": html_lib.unescape(re.sub(r"<[^>]+>", "", p["title"]["rendered"])).strip(),
            "html": p["content"]["rendered"], "date": p.get("date", "")[:10], "modified": p.get("modified", "")[:10],
            "categories": [cats.get(c, {}).get("slug", str(c)) for c in p.get("categories", [])],
        })
    return out


def _words(md: str) -> int:
    body = re.split(r"(?im)^##\s+(sources|related guides)\s*$", md)[0]
    body = re.sub(r"```.*?```", " ", body, flags=re.S)
    return len(re.findall(r"\b\w+\b", body))


def _internal_links(html: str, site_url: str, own_link: str) -> int:
    host = urlparse(site_url).netloc.replace("www.", "")
    n = 0
    for href in re.findall(r'<a\s[^>]*href="([^"]+)"', html):
        h = urlparse(href)
        if h.netloc.replace("www.", "") == host and href.rstrip("/") != own_link.rstrip("/") \
                and "/wp-content/" not in h.path and h.path.strip("/"):
            n += 1
    return n


def post_issues(p: dict, site_url: str) -> dict:
    """Problems with one post. Returns {'delete': [...], 'rewrite': [...], 'fix': [...], 'words': n}."""
    title, md = p["title"], html_to_md(p["html"])
    words = _words(md)
    out = {"delete": [], "rewrite": [], "fix": [], "words": words}
    if JUNK_TITLE.match(title.strip(" .!")):
        out["delete"].append(f"junk title '{title}' (not a topic anyone searches for)")
    if words < THIN_WORDS:
        out["rewrite"].append(f"thin content: {words} words (aim for 900+ with real detail)")
    if len(title.split()) < 4 and not out["delete"]:
        out["rewrite"].append("title too short/vague to rank: say exactly what the reader gets")
    if title == title.lower() and re.search(r"[a-z]", title):
        out["rewrite"].append("title is all lowercase: use proper Title Case")
    if BOILERPLATE.search(title):
        out["fix"].append("title ends with boilerplate ('Latest Updates & Guide'): remove it, it wastes "
                          "the part of the title Google shows")
    if len(title) > MAX_TITLE_CHARS:
        out["fix"].append(f"title is {len(title)} characters; Google cuts titles after about 60")
    m = FAKE_EXPERIENCE.search(title + "\n" + md)
    if m:
        out["rewrite"].append(f"claims first-hand experience the site did not have: '{m.group(0)}' "
                              "(Google's quality raters treat fake experience as low trust)")
    if "?p=" in p["link"]:
        out["fix"].append("URL is ?p=<id>: set Settings > Permalinks to 'Post name'")
    if "uncategorized" in p["categories"] or "/uncategorized/" in p["link"]:
        out["fix"].append("in 'Uncategorized': move it to a real category (keeps topical structure clear)")
    if len(p["slug"]) > 75:
        out["fix"].append(f"slug is {len(p['slug'])} characters and cut off: use 3-6 keywords")
    if not re.search(r"(?m)^##\s", md):
        out["rewrite"].append("no subheadings (H2): Google and readers can't scan the page")
    if _internal_links(p["html"], site_url, p["link"]) == 0:
        out["fix"].append("no internal links to other posts: add 2-3 links to related guides")
    for issue in critic.deterministic(md, title):
        out["fix"].append(issue)
    return out


# Words every post on this site shares; two titles that only share these are different stories.
GENERIC = set("""microsoft windows apple google android ios iphone ipad mac macos linux chrome edge firefox
samsung galaxy pixel update updates updated new now latest guide fix fixes how get gets got release released
releases rolling rollout out finally more users pc pcs feature features what know need you your 2025 2026 2027
11 10 more end what why when real actually doing insights smart expectations expect should every major
first look things thing ways way here heres explained everything big huge""".split())
BOILERPLATE = re.compile(r"\s*[-–—|:]\s*(Latest Updates? & Guide|Complete Guide.*|System Update.*)$", re.I)


def topic_words(title: str) -> set:
    from ..store import Store
    return {w for w in Store.normalize(BOILERPLATE.sub("", title)).split() if w not in GENERIC}


def _numbers(title: str) -> set:
    """Version-like numbers in a title (not years): '7.0' and '7' count as the same."""
    nums = re.findall(r"(?<![\w.])(\d{1,3}(?:\.\d+)?)(?![\w.])", title)
    return {n[:-2] if n.endswith(".0") else n for n in nums}


def same_search(a: str, b: str) -> bool:
    """True when two titles target the same Google search (keyword cannibalization)."""
    from ..store import Store, _identifiers
    ida, idb = _identifiers(a), _identifiers(b)
    if ida and idb and not ida & idb:              # different KB / CVE / error code
        return False
    na, nb = _numbers(a), _numbers(b)
    if na and nb and not na & nb:                  # One UI 9 vs One UI 7.0, iOS 18 vs iOS 19
        return False
    # every word of a short title inside a longer one: "iPhone 18 Pro Max specs" vs
    # "iPhone 18 Pro Max Specs: Striking Apple Upgrade"
    wa = set(Store.normalize(BOILERPLATE.sub("", a)).split())
    wb = set(Store.normalize(BOILERPLATE.sub("", b)).split())
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    if len(short) >= 3 and short <= long_:
        return True
    ta, tb = topic_words(a), topic_words(b)
    shared = ta & tb
    small = min(len(ta), len(tb))
    return (len(shared) >= 2 and len(shared) / max(1, len(ta | tb)) >= 0.5   # mostly the same words
            or len(shared) >= 2 and len(shared) == small                     # one title's topic inside the other
            or len(shared) >= 3 and len(shared) / max(1, small) >= 0.6)


def duplicate_groups(posts, strength):
    """Groups of posts on the same search. The strongest post of each group comes first; a post
    joins a group only if it matches that first post directly (no chaining through others)."""
    ranked = sorted(posts, key=strength, reverse=True)
    taken, groups = set(), []
    for keep in ranked:
        if keep["id"] in taken:
            continue
        group = [keep] + [p for p in ranked if p["id"] not in taken and p is not keep
                          and same_search(keep["title"], p["title"])]
        if len(group) > 1:
            taken.update(p["id"] for p in group)
            groups.append(group)
    return groups


def analyze(posts, site_url: str):
    """Return a list of rows: {post, action, reasons, keep (for duplicates)} sorted by action."""
    info = {p["id"]: post_issues(p, site_url) for p in posts}
    rows = {p["id"]: {"post": p, "action": "OK", "reasons": [], "keep": None} for p in posts}
    for p in posts:
        i, row = info[p["id"]], rows[p["id"]]
        for action, key in (("DELETE", "delete"), ("REWRITE", "rewrite"), ("FIX", "fix")):
            if i[key] and row["action"] == "OK":
                row["action"] = action
        row["reasons"] = i["delete"] + i["rewrite"] + i["fix"]

    def strength(p):     # fewest serious problems, then most words, then newest
        i = info[p["id"]]
        return (-len(i["delete"]) * 10 - len(i["rewrite"]), i["words"], p["modified"])

    for group in duplicate_groups(posts, strength):
        keep = group[0]
        rows[keep["id"]]["reasons"].append(
            f"best of {len(group)} posts on the same search; the others should redirect here")
        for p in group[1:]:
            row = rows[p["id"]]
            row["action"], row["keep"] = "MERGE", keep
            row["reasons"].insert(0, f"looks like the same search as a stronger post: '{keep['title']}'")
    order = {"DELETE": 0, "MERGE": 1, "REWRITE": 2, "FIX": 3, "OK": 4}
    return sorted(rows.values(), key=lambda r: (order[r["action"]], r["post"]["title"].lower()))


def write_report(cfg, rows) -> str:
    out = cfg.root / "reports"
    out.mkdir(exist_ok=True)
    path = out / f"seo-audit-{datetime.now():%Y%m%d-%H%M}.md"
    count = {a: sum(1 for r in rows if r["action"] == a) for a in ("DELETE", "MERGE", "REWRITE", "FIX", "OK")}
    lines = [
        f"# SEO audit - {datetime.now():%Y-%m-%d %H:%M}", "",
        f"{len(rows)} published posts: **{count['DELETE']} delete**, **{count['MERGE']} merge**, "
        f"**{count['REWRITE']} rewrite**, "
        f"**{count['FIX']} fix**, {count['OK']} OK.", "",
        "Google ranks the whole site, so weak and duplicate posts pull the good ones down.",
        "Work top to bottom:", "",
        "1. **DELETE**: junk with no search value. Move it to Trash in WordPress, then in Rank Math > "
        "Redirections add a 301 from its URL to the category page. Never leave a 404 for a URL that "
        "had visitors.",
        "2. **MERGE (check first)**: two posts chasing the same Google search split each other's "
        "ranking. If they really answer the same question, copy anything useful into the post named "
        "in *merge into*, trash this one and add a 301 redirect to that post. If they are different "
        "stories, give this one a more specific title instead.",
        "3. **REWRITE**: `python run.py refresh` rewrites old posts with fresh research, or edit by hand.",
        "4. **FIX**: small edits in the WordPress editor. `python run.py seo-audit --fix-markers` removes "
        "leaked 【F1】 markers and `--add-links` adds related-guide links to posts that have none.",
        "5. After the clean-up, open Google Search Console > Sitemaps and resubmit the sitemap.", "",
    ]
    for action in ("DELETE", "MERGE", "REWRITE", "FIX"):
        sel = [r for r in rows if r["action"] == action]
        if not sel:
            continue
        lines += [f"## {action} ({len(sel)})", ""]
        for r in sel:
            p = r["post"]
            lines.append(f"### [{p['title']}]({p['link']})")
            lines.append(f"Published {p['date']}, last modified {p['modified']}")
            if r["keep"]:
                lines.append(f"\n**Merge into:** {r['keep']['link']}")
            lines += [""] + [f"- {x}" for x in r["reasons"]] + [""]
    ok = [r for r in rows if r["action"] == "OK"]
    if ok:
        lines += [f"## OK ({len(ok)})", ""] + [f"- [{r['post']['title']}]({r['post']['link']})" for r in ok]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def fix_markers(cfg, posts) -> int:
    """Remove leaked research markers (【F1】, [F5], see F3) from live posts. Returns posts changed."""
    from ..publish.wordpress import WordPress, WordPressError
    from ..write.polish import MARKER_RE, strip_fact_markers
    wp, logger, changed = WordPress(cfg), log.get(), 0
    for p in posts:
        if not MARKER_RE.search(html_to_md(p["html"])):
            continue
        try:
            raw = wp.get_post(p["id"], edit=True)["content"]["raw"]
            new = "\n".join(strip_fact_markers(line) for line in raw.split("\n"))
            if new != raw:
                wp.update_post(p["id"], {"content": new})
                changed += 1
                logger.info(f"  Removed markers: {p['title']}")
        except (WordPressError, KeyError) as e:
            logger.info(f"  Could not fix '{p['title']}': {str(e)[:150]}")
    return changed


def add_links(cfg, rows) -> int:
    """Add a 'Related guides' list to live posts that link to no other post. Returns posts changed.

    Posts marked DELETE get no links and are never used as link targets."""
    from ..publish import links
    from ..publish.wordpress import WordPress, WordPressError
    wp, logger, changed = WordPress(cfg), log.get(), 0
    doomed = [r["post"]["id"] for r in rows if r["action"] in ("DELETE", "MERGE")]
    for r in rows:
        p = r["post"]
        if r["action"] in ("DELETE", "MERGE") or _internal_links(p["html"], cfg.site_url, p["link"]) > 0:
            continue
        related = links.related_posts(wp, title=p["title"], focus=p["title"], exclude_ids=[p["id"], *doomed])
        if not related:
            logger.info(f"  No related posts found for: {p['title']}")
            continue
        block = ('<h2 class="wp-block-heading">Related guides</h2>\n<ul>\n'
                 + "".join(f'<li><a href="{x["url"]}">{html_lib.escape(x["title"])}</a></li>\n' for x in related)
                 + "</ul>\n")
        try:
            raw = wp.get_post(p["id"], edit=True)["content"]["raw"]
            m = re.search(r'(?:<!-- wp:heading[^>]*-->\s*)?<h2[^>]*>\s*(?:Frequently asked questions|FAQs?|Sources)\b',
                          raw, re.I)
            new = raw[:m.start()] + block + "\n" + raw[m.start():] if m else raw.rstrip() + "\n\n" + block
            wp.update_post(p["id"], {"content": new})
            changed += 1
            logger.info(f"  Added {len(related)} related link(s): {p['title']}")
        except (WordPressError, KeyError) as e:
            logger.info(f"  Could not add links to '{p['title']}': {str(e)[:150]}")
    return changed


def run(cfg, limit: int = 0, fix: bool = False, link: bool = False) -> str:
    logger = log.get()
    logger.info("Reading published posts from the site...")
    posts = fetch_posts(cfg.site_url, limit)
    if not posts:
        print("No published posts could be read from the site.")
        return ""
    rows = analyze(posts, cfg.site_url)
    path = write_report(cfg, rows)
    count = {a: sum(1 for r in rows if r["action"] == a) for a in ("DELETE", "MERGE", "REWRITE", "FIX", "OK")}
    print(f"\nSEO audit of {len(posts)} posts: {count['DELETE']} delete, {count['MERGE']} merge, "
          f"{count['REWRITE']} rewrite, "
          f"{count['FIX']} fix, {count['OK']} OK.\nReport: {path}")
    if fix:
        n = fix_markers(cfg, posts)
        print(f"Removed leaked research markers from {n} post(s).")
    if link:
        n = add_links(cfg, rows)
        print(f"Added related-guide links to {n} post(s).")
    return path
