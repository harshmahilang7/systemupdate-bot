"""Mode runners. Each runs start to finish with no prompts."""

import json
import re

from .. import log
from ..research.cluster import cluster
from ..research.collect import collect
from ..research.demand import suggest
from ..research.screen import screen


def _out_of_quota(r) -> bool:
    """True when Groq's free daily allowance is used up: stop this run, the next one retries."""
    if any("daily limit reached" in str(x) for x in (r.reasons or [])):
        log.get().info("Groq daily limit reached on all keys: stopping this run (next scheduled run will retry).")
        return True
    return False


def find_stories(pipe, limit: int = 30):
    cfg = pipe.cfg
    items, _ = collect(pipe.opts.region, cfg.research.get("max_age_hours", 72))
    items, _ = screen(items, pipe.llm, allow_rumors=pipe.cfg.research.get("allow_rumors", False),
                      region=pipe.opts.region)
    stories = cluster(items)
    stories.sort(key=lambda s: s.score(cfg.research.get("max_age_hours", 72)), reverse=True)
    fresh = []
    for st in stories:
        if any(pipe.store.source_used(i.url) for i in st.items):
            continue
        if pipe.store.find_duplicate(st.title, pipe.opts.region):
            continue
        fresh.append(st)
        if len(fresh) >= limit:
            break
    return fresh


def run_auto(pipe, count: int):
    logger = log.get()
    logger.info("Finding stories...")
    stories = find_stories(pipe, limit=count * 4)
    if pipe.opts.article_type not in ("auto", None):
        logger.info(f"  Article type forced to: {pipe.opts.article_type}")
    logger.info(f"  {len(stories)} new stories ranked; writing up to {count}")
    produced = 0
    for st in stories:
        if produced >= count:
            break
        r = pipe.from_story(st)
        if _out_of_quota(r):
            break
        if r.status in ("published", "draft", "preview"):
            produced += 1


def run_research(pipe, count: int):
    stories = find_stories(pipe, limit=count)
    print(f"\n{'Score':>5}  {'Type':<9} {'Src':>3}  {'Age':>5}  Story")
    for st in stories:
        print(f"{st.score():>5}  {st.label:<9} {len(st.domains):>3}  {st.newest_age:>4.0f}h  {st.title[:90]}")
        print(f"{'':>26}search phrase: {st.key_phrase}")


def run_errors(pipe, count: int):
    path = pipe.cfg.root / "data" / "error_topics.json"
    topics = json.loads(path.read_text(encoding="utf-8-sig"))["topics"]
    left = [t for t in topics if not pipe.store.find_duplicate(t["topic"], pipe.opts.region)]
    if len(left) < count * 3:                       # running low: refill from Google autocomplete
        added = run_discover(pipe.cfg, pipe.store, region=pipe.opts.region, save=True)
        topics += added
    done = 0
    for t in topics:
        if done >= count:
            break
        if pipe.store.find_duplicate(t["topic"], pipe.opts.region):
            continue
        r = pipe.from_topic(t["topic"], platform=t.get("platform", "windows"), label="fix", news=False,
                            article_type="howto")
        if _out_of_quota(r):
            break
        if r.status in ("published", "draft", "preview"):
            done += 1
    if done == 0:
        log.get().info("No new error topics left (all are covered). Add more to data/error_topics.json.")


def run_discover(cfg, store, region: str = "usa", save: bool = False, per_platform: int = 15) -> list:
    """Find new fix topics people search for; with save=True append them to data/error_topics.json."""
    from ..research import discover
    logger = log.get()
    path = cfg.root / "data" / "error_topics.json"
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    fresh = discover.new_topics(data["topics"], region=region, per_platform=per_platform,
                                is_published=lambda t: bool(store.find_duplicate(t, region)))
    logger.info(f"Topic discovery: {len(fresh)} new fix topic(s) from Google autocomplete")
    for t in fresh:
        logger.info(f"  [{t['platform']}] {t['topic']}")
    if save and fresh:
        data["topics"] += fresh
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        logger.info(f"  saved to {path.name} (now {len(data['topics'])} topics)")
    return fresh


CLUSTER_SYSTEM ="""You plan a topic cluster for a US tech help site.
Given a root topic and real Google searches, pick:
- pillar: one broad "complete guide" title on the root topic
- articles: {size} specific how-to titles, each matching one real search, no overlap
Titles: plain, specific, max 70 characters.
Return JSON: {{"pillar": "...", "articles": [{{"title": "...", "search": "..."}}]}}"""


def run_cluster(pipe, root: str, size: int, platform: str = "general"):
    logger = log.get()
    searches = []
    for q in (root, f"how to fix {root}", f"{root} not working", f"{root} error", f"how to {root}"):
        searches += suggest(q, pipe.opts.region)
    searches = list(dict.fromkeys(searches))[:25]
    if not searches:
        logger.info("No search suggestions found for this root topic; try a more common phrase.")
        return
    plan = pipe.llm.json(CLUSTER_SYSTEM.format(size=size),
                         f"ROOT TOPIC: {root}\nREAL SEARCHES:\n" + "\n".join(searches), max_tokens=1200)
    articles = [a for a in plan.get("articles", []) if a.get("title")][:size]
    logger.info(f"Cluster plan: pillar '{plan.get('pillar')}' + {len(articles)} articles")
    children = []
    for a in articles:
        r = pipe.from_topic(a["title"], platform=platform, label="fix", news=False, article_type="howto")
        if r.url:
            children.append({"title": r.title, "url": r.url})
    if plan.get("pillar"):
        pillar = pipe.from_topic(plan["pillar"], platform=platform, news=False, article_type="guide",
                                 extra_links=children)
        if pillar.url and pipe.wp and children:
            _link_children_to_pillar(pipe, children, pillar)


def _link_children_to_pillar(pipe, children, pillar):
    for child in children:
        row = next((p for p in pipe.store.published_posts(0, 10000) if p.get("wordpress_url") == child["url"]), None)
        wp_id = row and row.get("wordpress_id")
        if not wp_id:
            continue
        try:
            post = pipe.wp.get_post(wp_id, edit=True)
            content = post["content"]["raw"]
            note = (f'<p class="su-pillar"><em>Part of our guide: <a href="{pillar.url}">{pillar.title}</a>'
                    f'</em></p>\n')
            if pillar.url not in content:
                pipe.wp.update_post(wp_id, {"content": note + content})
        except Exception as e:
            log.get().info(f"  Could not link '{child['title']}' to the pillar: {str(e)[:120]}")


def run_refresh(pipe, count: int, older_than: int):
    logger = log.get()
    posts = pipe.store.published_posts(older_than, limit=count)
    if not posts:
        logger.info(f"No published posts older than {older_than} days to refresh.")
        return
    from ..research.screen import rule_reject
    for p in posts:
        title = re.sub(r"\s*\(\d{8}-\d{6}-\w{4}\)$", "", p["title"])
        if len(title.split()) < 4 or rule_reject(title) or re.search(
                r"join for exclusives|powered by|best tech deals|subscribe|newsletter", title, re.I):
            logger.info(f"  Skipped refresh of '{title}': the title looks like junk - review that post by hand "
                        f"({p.get('wordpress_url')})")
            continue
        pipe.from_topic(title, platform=p.get("platform") or "general", news=True,
                        article_type=p.get("article_type"), update_wp_id=p["wordpress_id"])


def run_status(cfg, store):
    s = store.stats()
    print("\nSystem Update - status")
    print(f"  Site:       {cfg.site_url}")
    print(f"  Writer:     {cfg.writer} ({cfg.claude_model if cfg.writer == 'claude' else cfg.groq_model})")
    print(f"  Groq keys:  {len(cfg.groq_keys)}")
    print(f"  Posts:      " + ", ".join(f"{k}: {v}" for k, v in s["by_status"].items()))
    print(f"  Types:      " + ", ".join(f"{k}: {v}" for k, v in s["by_type"].items()))
    print(f"  Regions:    " + ", ".join(f"{k}: {v}" for k, v in s["by_region"].items()))
    print(f"  Web Stories: {s['web_stories']}")
    if s["last_run"]:
        lr = s["last_run"]
        print(f"  Last run:   {lr['mode']} at {lr['started_at']} -> {lr['summary']}")
