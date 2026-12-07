"""Internal links: find related published posts on the site and add a 'Related guides' section.

A post counts as related only if it shares at least two meaningful words with the new article
(generic words like 'latest', 'guide' or 'fix' don't count).
"""

import html as html_lib
import re

STOP = set("""how to fix fixes fixed the a an in on for and of with your you is are what why when new not
error errors update updates updated latest guide guides step steps quick quickly easy best way ways
complete full now get using use windows microsoft google apple android iphone app apps tech news
issue issues problem problems working""".split())
OLD_SUFFIX = re.compile(r"\s*[-–|]\s*(Latest Updates? & Guide|Complete Guide.*|System Update.*)$", re.I)


def _terms(text):
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 2}


def clean_title(title: str) -> str:
    return OLD_SUFFIX.sub("", html_lib.unescape(re.sub(r"<[^>]+>", "", title))).strip()


def related_posts(wp, *, title: str, focus: str, exclude_ids=(), limit: int = 4, min_overlap: int = 2):
    terms = _terms(title + " " + focus)
    if not terms:
        return []
    ranked = sorted(terms, key=len, reverse=True)
    queries = list(dict.fromkeys([focus, " ".join(ranked[:2])] + ranked[:3]))
    seen, scored = set(exclude_ids), []
    for q in queries:
        if not q.strip():
            continue
        for p in wp.search_posts(q, per_page=10):
            if p["id"] in seen:
                continue
            seen.add(p["id"])
            ptitle = clean_title(p["title"]["rendered"])
            overlap = len(terms & _terms(ptitle))
            if overlap >= min_overlap:
                scored.append((overlap, ptitle, p["link"]))
    scored.sort(key=lambda x: -x[0])
    return [{"title": t, "url": u} for _, t, u in scored[:limit]]


_CAT_LINKS = {}


def category_link(site_url: str, cat: dict):
    """Public archive URL for a category (cached). Returns {'title', 'url'} or None."""
    if cat["id"] not in _CAT_LINKS:
        try:
            import requests
            r = requests.get(f"{site_url}/wp-json/wp/v2/categories/{cat['id']}",
                             params={"_fields": "link,count"}, timeout=15)
            data = r.json() if r.status_code == 200 else {}
            _CAT_LINKS[cat["id"]] = data.get("link") if data.get("count", 0) else None
        except Exception:
            _CAT_LINKS[cat["id"]] = None
    url = _CAT_LINKS[cat["id"]]
    return {"title": f"More {cat['name']} on {site_url.split('//')[-1]}", "url": url} if url else None


def add_inline_link(md: str, post) -> str:
    """Put one 'Related:' line inside the body, before the third section heading.

    A link inside the text tells Google more about how pages relate than a list at the end does."""
    heads = [m.start() for m in re.finditer(r"(?m)^## ", md)]
    if len(heads) < 4:
        return md
    at = heads[2]
    return md[:at] + f"**Related:** [{post['title']}]({post['url']})\n\n" + md[at:]


def add_related_section(md: str, posts) -> str:
    """Insert one related link inside the body, and '## Related guides' before the FAQ (or Sources)."""
    if not posts:
        return md
    articles = [p for p in posts if "/category/" not in p["url"]]
    if len(articles) >= 2:
        inline = articles[0]
        md = add_inline_link(md, inline)
        posts = [p for p in posts if p is not inline]
    block = "## Related guides\n\n" + "\n".join(f"- [{p['title']}]({p['url']})" for p in posts) + "\n"
    for marker in ("## Frequently asked questions", "## Sources"):
        if marker in md:
            return md.replace(marker, block + "\n" + marker, 1)
    return md.rstrip() + "\n\n" + block


MD_LINK = re.compile(r"(?<!!)\[([^\]]+)\]\((https?://[^)\s]+)\)")


def _alive(url: str) -> bool:
    """False only for links that are clearly dead (404/410, unknown host). 403/429 from bot blocking
    count as alive: the page exists, it just refuses scripts."""
    import requests
    headers = {"User-Agent": "Mozilla/5.0 (compatible; SystemUpdateLinkCheck/1.0)"}
    try:
        r = requests.head(url, headers=headers, timeout=10, allow_redirects=True)
        if r.status_code in (405, 400, 501):
            r = requests.get(url, headers=headers, timeout=12, allow_redirects=True, stream=True)
        return r.status_code not in (404, 410)
    except requests.exceptions.ConnectionError:
        return False
    except Exception:
        return True                       # timeouts etc.: don't punish a slow site


def drop_dead_links(md: str, site_url: str, keep=()) -> tuple:
    """Unlink external links in the body that are dead; the link text stays. Source-list links the
    research step already read (keep) are not re-checked. Returns (markdown, removed_urls)."""
    from concurrent.futures import ThreadPoolExecutor
    host = re.sub(r"^https?://", "", site_url).split("/")[0]
    keep = set(keep)
    urls = sorted({u for _, u in MD_LINK.findall(md) if host not in u and u not in keep})
    if not urls:
        return md, []
    with ThreadPoolExecutor(max_workers=8) as pool:
        dead = {u for u, ok in zip(urls, pool.map(_alive, urls)) if not ok}
    if not dead:
        return md, []
    md = MD_LINK.sub(lambda m: m.group(1) if m.group(2) in dead else m.group(0), md)
    return md, sorted(dead)
