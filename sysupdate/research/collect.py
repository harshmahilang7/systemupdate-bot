"""Fetch feeds in parallel, parse dates correctly (UTC), keep recent items, remove duplicates."""

import calendar
import html
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode

import feedparser
import requests

from .. import log
from .feeds import feeds_for

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"}


@dataclass
class Item:
    title: str
    url: str
    site: str
    platform: str
    published: datetime
    summary: str = ""
    official: bool = False
    label: str = ""          # filled by screen.py
    key_phrase: str = ""     # filled by screen.py
    extra: dict = field(default_factory=dict)

    @property
    def age_hours(self) -> float:
        return (datetime.now(timezone.utc) - self.published).total_seconds() / 3600


def canonical_url(url: str) -> str:
    p = urlparse(url.strip())
    query = [(k, v) for k, v in parse_qsl(p.query) if not k.lower().startswith(("utm_", "ref", "fbclid"))]
    return urlunparse((p.scheme, p.netloc.lower(), p.path.rstrip("/"), "", urlencode(query), ""))


def _clean(text: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def _entry_time(entry):
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            # feedparser returns UTC struct_time; timegm keeps it UTC (the old code used local time).
            return datetime.fromtimestamp(calendar.timegm(t), tz=timezone.utc)
    return None


def fetch_feed(feed: dict, timeout: int = 12):
    try:
        r = requests.get(feed["url"], headers=UA, timeout=timeout)
        r.raise_for_status()
        parsed = feedparser.parse(r.content)
    except Exception as e:
        return feed, [], f"{type(e).__name__}: {str(e)[:80]}"
    items = []
    for e in parsed.entries:
        title = _clean(e.get("title", ""))
        link = e.get("link", "")
        when = _entry_time(e)
        if not title or not link or not when:
            continue              # undated items are skipped, never treated as "newest"
        summary = _clean(e.get("summary", "") or (e.get("content") or [{}])[0].get("value", ""))
        items.append(Item(title=title, url=link, site=feed["site"], platform=feed["platform"],
                          published=when, summary=summary[:700], official=feed.get("official", False)))
    return feed, items, None


def collect(region: str = "usa", max_age_hours: int = 72):
    """Return (items, feed_report). Items are recent, de-duplicated and newest first."""
    logger = log.get()
    feeds = feeds_for(region)
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_hours)
    future = datetime.now(timezone.utc) + timedelta(hours=2)
    report, all_items = [], []
    with ThreadPoolExecutor(max_workers=10) as pool:
        for feed, items, err in pool.map(fetch_feed, feeds):
            recent = [i for i in items if cutoff <= i.published <= future]
            report.append({"site": feed["site"], "items": len(items), "recent": len(recent), "error": err})
            all_items.extend(recent)

    seen_urls, seen_titles, unique = set(), set(), []
    for it in sorted(all_items, key=lambda i: i.published, reverse=True):
        cu = canonical_url(it.url)
        tkey = re.sub(r"[^a-z0-9]+", " ", it.title.lower()).strip()
        if cu in seen_urls or tkey in seen_titles:
            continue
        seen_urls.add(cu)
        seen_titles.add(tkey)
        it.url = cu
        unique.append(it)

    failed = [r["site"] for r in report if r["error"]]
    logger.info(f"  Feeds: {len(feeds) - len(failed)}/{len(feeds)} working, "
                f"{len(unique)} recent items (last {max_age_hours}h)")
    if failed:
        logger.info(f"  Feeds that failed: {', '.join(failed)}")
    return unique, report
