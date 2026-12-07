"""Find source pages for a topic (topic, errors, cluster, refresh modes and the research gap pass).

Providers (all free, no key):
- Microsoft Learn search API (official docs)
- Bing News RSS (recent coverage; links unwrapped to the publisher URL)
- Bing web results (links unwrapped from Bing's redirect)
- DuckDuckGo HTML results (links unwrapped)

The query is widened into several variants (workaround, known issues, official-site searches),
every provider runs in parallel, results are de-duplicated and official pages come first.
Official pages for KB numbers (support.microsoft.com/help/<n>) are added directly.
"""

import base64
import html
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import feedparser
import requests

from .collect import UA, canonical_url
from .feeds import is_official

SKIP_DOMAINS = ("youtube.com", "reddit.com", "facebook.com", "x.com", "twitter.com", "quora.com",
                "pinterest.com", "tiktok.com", "amazon.com", "bing.com", "duckduckgo.com",
                "systemupdate.in", "msn.com", "note.com", "medium.com", "scribd.com",
                "catalog.update.microsoft.com", "wikipedia.org", "wikimedia.org", "sarkariresult.com",
                "says.com", "linkedin.com", "instagram.com", "slideshare.net", "studocu.com", "brainly.com",
                "fandom.com", "blogspot.com", "wordpress.com", "substack.com")

# Official help sites to search directly for each platform.
OFFICIAL_SITES = {
    "windows": ["support.microsoft.com", "learn.microsoft.com"],
    "office": ["support.microsoft.com", "learn.microsoft.com"],
    "security": ["msrc.microsoft.com", "cisa.gov"],
    "android": ["support.google.com", "source.android.com"],
    "apple": ["support.apple.com"],
    "mac": ["support.apple.com"],
    "browser": ["support.google.com", "support.mozilla.org"],
    "linux": ["ubuntu.com", "help.ubuntu.com"],
    "hardware": [],
    "general": ["support.microsoft.com"],
}

KB_RE = re.compile(r"\bKB\s?(\d{6,7})\b", re.I)
ERROR_RE = re.compile(r"\b0x[0-9a-f]{6,8}\b", re.I)


def _ok(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    if any(w in host for w in ("sarkari", "naukri", "lyrics", "torrent", "apkpure", "apkmirror")):
        return False
    return url.startswith("http") and not any(host == d or host.endswith("." + d) for d in SKIP_DOMAINS)


def english_url(url: str) -> str:
    """Point Microsoft/Apple/Google help pages at their US-English version."""
    return re.sub(r"^(https?://(?:support|learn)\.microsoft\.com)/[a-z]{2}-[a-z]{2}/", r"\1/en-us/", url, flags=re.I)


def microsoft_learn(query: str, limit: int = 4):
    try:
        r = requests.get("https://learn.microsoft.com/api/search",
                         params={"search": query, "locale": "en-us", "$top": limit},
                         headers=UA, timeout=15)
        r.raise_for_status()
        return [x["url"] for x in r.json().get("results", []) if x.get("url")]
    except Exception:
        return []


def bing_news(query: str, limit: int = 6):
    try:
        r = requests.get(f"https://www.bing.com/news/search?q={quote_plus(query)}&format=rss&mkt=en-US",
                         headers=UA, timeout=15)
        feed = feedparser.parse(r.content)
    except Exception:
        return []
    urls = []
    for e in feed.entries[:limit * 2]:
        link = e.get("link", "")
        qs = parse_qs(urlparse(link).query)
        if "url" in qs:
            link = unquote(qs["url"][0])
        urls.append(link)
    return urls[:limit]


def unwrap_bing(href: str) -> str:
    """Bing web results link to bing.com/ck/a?...&u=a1<base64url of the real URL>."""
    href = html.unescape(href)
    qs = parse_qs(urlparse(href).query)
    u = (qs.get("u") or [""])[0]
    if not u.startswith("a1"):
        return href
    data = u[2:]
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8")
    except Exception:
        return href


def bing_web(query: str, limit: int = 8):
    try:
        r = requests.get("https://www.bing.com/search", params={"q": query, "setlang": "en-US", "cc": "US"},
                         headers=UA, timeout=15)
    except Exception:
        return []
    links = re.findall(r'<h2[^>]*><a[^>]+href="(https?://[^"]+)"', r.text)
    return [unwrap_bing(h) for h in links][:limit]


def duckduckgo(query: str, limit: int = 6):
    try:
        r = requests.post("https://html.duckduckgo.com/html/", data={"q": query, "kl": "us-en"},
                          headers=UA, timeout=15)
    except Exception:
        return []
    urls = []
    for href in re.findall(r'class="result__a"[^>]*href="([^"]+)"', r.text):
        href = html.unescape(href)
        qs = parse_qs(urlparse(href).query)
        if "uddg" in qs:
            href = unquote(qs["uddg"][0])
        if "duckduckgo.com/y.js" in href:      # ads
            continue
        urls.append(href)
    return urls[:limit]


def official_seeds(text: str):
    """Official pages that can be built directly from identifiers in the topic."""
    return [f"https://support.microsoft.com/help/{n}" for n in dict.fromkeys(KB_RE.findall(text or ""))]


def query_variants(query: str, platform: str = "general", news: bool = True):
    """Widen one query into several searches, each tagged with the providers to run it on."""
    q = re.sub(r"\s+", " ", query).strip()
    ids = KB_RE.findall(q)
    variants = [(q, ("learn", "bing_news", "bing", "ddg"))]
    if ids:
        kb = f"KB{ids[0]}"
        variants += [(f"{kb} known issues", ("bing", "ddg")), (f"{kb} workaround fix", ("bing", "ddg"))]
    elif ERROR_RE.search(q) or re.search(r"\b(fix|error|not working|fails?|stuck|crash)", q, re.I):
        variants += [(f"{q} fix", ("bing",)), (f"{q} workaround", ("ddg",))]
    else:
        variants += [(f"{q} latest", ("bing",))]
    for site in OFFICIAL_SITES.get(platform, OFFICIAL_SITES["general"])[:2]:
        variants.append((f"{q} site:{site}", ("ddg", "bing")))
    if not news:
        variants = [(v, tuple(p for p in provs if p != "bing_news")) for v, provs in variants]
    return variants


PROVIDERS = {
    "learn": lambda q: microsoft_learn(q),
    "bing_news": lambda q: bing_news(q),
    "bing": lambda q: bing_web(q),
    "ddg": lambda q: duckduckgo(q),
}


def find_sources(query: str, platform: str = "general", news: bool = True, limit: int = 20):
    """Return candidate source URLs for `query`: official ones first, then the order found."""
    jobs = []
    for variant, provs in query_variants(query, platform, news):
        for p in provs:
            if p == "learn" and platform not in ("windows", "office", "security", "general"):
                continue
            jobs.append((p, variant))
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda j: PROVIDERS[j[0]](j[1]), jobs))
    # interleave providers so one engine's ranking doesn't crowd out the others
    candidates = official_seeds(query)
    for rank in range(max((len(r) for r in results), default=0)):
        for r in results:
            if rank < len(r):
                candidates.append(r[rank])
    seen, urls = set(), []
    for u in candidates:
        if not _ok(u):
            continue
        cu = canonical_url(english_url(u))
        if cu in seen:
            continue
        seen.add(cu)
        urls.append(cu)
    return diversify(urls, limit)


def site_key(url: str) -> str:
    p = urlparse(url)
    host = p.netloc.lower().replace("www.", "")
    if host == "learn.microsoft.com" and "/answers/" in p.path:
        return host + "/answers"
    return host


def diversify(urls, limit):
    """Wide, not deep: first page of every site (official sites first), then second pages, and so on.

    Without this, one big site (for example 8 Microsoft Q&A threads) fills every slot and the
    independent reports and workarounds never get read.
    """
    by_site = {}
    for u in urls:
        by_site.setdefault(site_key(u), []).append(u)
    sites = sorted(by_site, key=lambda k: 0 if is_official(by_site[k][0]) else 1)
    out, depth = [], 0
    while len(out) < limit and any(len(v) > depth for v in by_site.values()):
        for k in sites:
            if depth < len(by_site[k]):
                out.append(by_site[k][depth])
        depth += 1
    return out[:limit]
