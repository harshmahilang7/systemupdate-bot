"""Download a page and extract its full readable text with trafilatura."""

from dataclasses import dataclass
from urllib.parse import urlparse

import requests
import trafilatura

from .collect import UA
from .feeds import is_official


@dataclass
class Source:
    url: str
    title: str
    site: str
    text: str
    published: str = ""
    official: bool = False

    @property
    def domain(self):
        return urlparse(self.url).netloc.replace("www.", "")


def fetch_source(url: str, max_chars: int = 9000, timeout: int = 20):
    """Return a Source with full article text, or None if the page can't be read."""
    try:
        r = requests.get(url, headers=UA, timeout=timeout, allow_redirects=True)
        if r.status_code >= 400 or "html" not in r.headers.get("content-type", "html"):
            return None
        html = r.content          # bytes: trafilatura detects the encoding (r.text often guesses Latin-1)
        final_url = r.url
    except Exception:
        return None
    text = trafilatura.extract(html, url=final_url, include_comments=False, include_tables=True,
                               favor_precision=True, deduplicate=True)
    if not text or len(text.split()) < 120:
        return None
    letters = [c for c in text if c.isalpha()]
    if letters and sum(1 for c in letters if c.isascii()) / len(letters) < 0.9:
        return None                       # not an English page
    meta = trafilatura.extract_metadata(html, default_url=final_url)
    site, official = site_name(final_url, meta.sitename if meta else "")
    return Source(
        url=final_url,
        title=(meta.title if meta and meta.title else "")[:200],
        site=site,
        text=text[:max_chars],
        published=(meta.date if meta and meta.date else ""),
        official=official,
    )


def cve_source(cve: str, timeout: int = 15):
    """Build a Source from the official CVE.org record (NVD pages need JavaScript, so use the JSON API)."""
    cve = cve.upper()
    try:
        r = requests.get(f"https://cveawg.mitre.org/api/cve/{cve}", headers=UA, timeout=timeout)
        if r.status_code != 200:
            return None
        data = r.json()
    except Exception:
        return None
    cna = data.get("containers", {}).get("cna", {})
    meta = data.get("cveMetadata", {})
    lines = [f"{cve} official CVE record."]
    if cna.get("title"):
        lines.append(f"Title: {cna['title']}.")
    for d in cna.get("descriptions", []):
        if d.get("lang", "en").startswith("en") and d.get("value"):
            lines.append(d["value"].strip())
    for a in cna.get("affected", [])[:8]:
        vers = ", ".join(
            " ".join(x for x in (v.get("version"), f"before {v['lessThan']}" if v.get("lessThan") else "") if x)
            for v in a.get("versions", [])[:4])
        lines.append(f"Affected product: {a.get('vendor', '')} {a.get('product', '')}"
                     + (f" ({vers})" if vers else "") + ".")
    for m in cna.get("metrics", [])[:2]:
        for k, v in m.items():
            if isinstance(v, dict) and v.get("baseScore"):
                lines.append(f"{k} base score {v['baseScore']} ({v.get('baseSeverity', '')}).")
    for pt in cna.get("problemTypes", [])[:2]:
        for d in pt.get("descriptions", [])[:2]:
            if d.get("description"):
                lines.append(f"Weakness: {d['description']}.")
    if meta.get("datePublished"):
        lines.append(f"Published {meta['datePublished'][:10]}.")
    text = "\n".join(lines)
    if len(text.split()) < 15:
        return None
    return Source(url=f"https://www.cve.org/CVERecord?id={cve}", title=f"{cve} record", site="CVE.org",
                  text=text, published=meta.get("datePublished", "")[:10], official=True)


KNOWN_SITES = [
    ("learn.microsoft.com/en-us/answers", "Microsoft Q&A", False),   # community answers
    ("msrc.microsoft.com", "Microsoft Security Response Center", True),
    ("cve.org", "CVE.org", True),
    ("support.mozilla.org", "Mozilla Support", True),
    ("source.android.com", "Android Open Source Project", True),
    ("answers.microsoft.com", "Microsoft Community", False),
    ("techcommunity.microsoft.com", "Microsoft Tech Community", True),
    ("learn.microsoft.com", "Microsoft Learn", True),
    ("support.microsoft.com", "Microsoft Support", True),
    ("blogs.windows.com", "Windows Blog", True),
    ("support.google.com", "Google Help", True),
    ("support.apple.com", "Apple Support", True),
    ("developer.apple.com", "Apple Developer", True),
    ("chromereleases.googleblog.com", "Chrome Releases", True),
    ("cisa.gov", "CISA", True),
]


def site_name(url: str, meta_site: str = ""):
    """Return (readable site name, is_official) for a URL."""
    low = url.lower()
    for marker, name, official in KNOWN_SITES:
        if marker in low:
            return name, official
    host = urlparse(url).netloc.replace("www.", "")
    from .feeds import FEEDS
    for f in FEEDS:                                    # names we already know from the feed list
        if urlparse(f["url"]).netloc.replace("www.", "").replace("feeds.feedburner.com", "") == host:
            return f["site"], f.get("official", False) or is_official(url)
    clean = (meta_site or "").strip()
    if not clean or len(clean) > 40 or clean.isupper() or clean.islower() or clean.replace(" ", "").lower() == host.split(".")[0]:
        clean = {"thehackernews.com": "The Hacker News", "theregister.com": "The Register",
                 "digitaltrends.com": "Digital Trends", "thedroidguy.com": "The Droid Guy"}.get(host, host)
    return clean, is_official(url)
