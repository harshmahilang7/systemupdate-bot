"""Create a Google Web Story for a published article.

Slides are written from the article's verified facts; images reuse the article's uploaded images,
so a story costs no extra image generations.
"""

import re

from .. import log
from .amp_story import WebStoryBuilder
from .story_data import StoryData

SLIDES_SYSTEM = """Write a 7-slide Google Web Story that summarizes a tech help article.
Slides 1-6: each has a headline (max 7 words) and body (max 22 words) with one useful fact or step.
Slide 1 is the cover (the main point). Slide 7 is the call to action to read the full article.
Use only the facts given. Plain US English, no hype, no emojis.
Return JSON: {"slides": [{"headline": "...", "body": "..."}]}"""


def _cut(text, n):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0].rstrip(",;:") + "..."


def publish_story(llm, wp, cfg, store, *, outline, brief, article_url, article_post_id, media):
    logger = log.get()
    if not cfg.webstory.get("enabled", True):
        return None
    if not media:
        logger.info("  Web Story skipped: the article has no images to use as slides.")
        return None
    data = llm.json(SLIDES_SYSTEM, f"ARTICLE: {outline['title']}\n\nFACTS:\n{brief.facts_block(show_ids=False)}",
                    max_tokens=1200)
    slides = [{"headline": _cut(s.get("headline"), 60), "body": _cut(s.get("body"), 140)}
              for s in data.get("slides", []) if s.get("headline")][:7]
    if len(slides) < 4:
        logger.info("  Web Story skipped: not enough slides were written.")
        return None
    items = [media[i % len(media)] for i in range(len(slides))]
    category = cfg.category(outline["category"])["name"]
    amp = WebStoryBuilder().build(title=outline["title"], slides=slides, image_urls=[m["url"] for m in items],
                                  canonical_url=article_url, article_url=article_url, category=category)
    story_json = StoryData(wp)._generate_story_data(slides, items)
    payload = {
        "title": outline["title"], "content": amp, "excerpt": outline["meta_description"],
        "status": "publish", "story_data": story_json, "featured_media": items[0]["id"],
    }
    try:
        res = wp._req("POST", f"{cfg.site_url}/wp-json/web-stories/v1/web-story", json=payload)
    except Exception as e:
        logger.info(f"  Web Story failed: {str(e)[:200]}")
        return None
    url = res.get("link", "")
    store.add_webstory({"title": outline["title"], "slug": res.get("slug"), "category": category,
                        "meta_desc": outline["meta_description"], "status": res.get("status"),
                        "wordpress_id": res.get("id"), "wordpress_url": url, "article_url": article_url,
                        "article_post_id": article_post_id, "featured_image_url": items[0]["url"],
                        "featured_image_id": items[0]["id"], "images": items, "slide_count": len(slides)})
    logger.info(f"  Web Story published: {url}")
    return url
