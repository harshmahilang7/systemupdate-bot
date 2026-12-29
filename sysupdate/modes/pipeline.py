"""The article pipeline: brief -> type -> outline -> sections -> checks -> gate -> publish."""

import html as html_lib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

import requests

from .. import config as config_mod
from .. import log
from ..llm import LLM, LLMError
from ..publish import images as images_mod
from ..publish import links, schema
from ..publish.html import faq_accordion, insert_before_sources, to_html, trust_box
from ..publish.wordpress import WordPress, WordPressError
from ..quality import commands, critic, facts, gate, humanize, originality, reality, safety, seo
from ..quality.vendor import content_quality
from ..research.brief import build_brief, is_sufficient
from ..store import Store
from ..write import length_range
from ..write.classify import choose_type
from ..write.draft import assemble_markdown, write_article
from ..write.outline import plan
from ..write.polish import fix_focus_phrase, polish


@dataclass
class Options:
    article_type: str = "auto"
    region: str = "usa"
    draft_only: bool = False
    dry_run: bool = False
    images: bool = True
    webstory: bool = True


@dataclass
class Result:
    topic: str
    status: str                       # published | draft | skipped | failed | preview
    title: str = ""
    url: str = ""
    article_type: str = ""
    reasons: list = field(default_factory=list)
    seo_score: int = 0
    content_quality: int = 0
    words: int = 0
    sources: int = 0
    facts: int = 0
    webstory_url: str = ""
    preview_path: str = ""


class Pipeline:
    def __init__(self, cfg=None, opts: Options = None, mode: str = "run"):
        self.cfg = cfg or config_mod.load()
        self.cfg.require_llm()
        self.opts = opts or Options()
        self.log = log.get(self.cfg.root)
        self.llm = LLM(self.cfg)
        self.store = Store(self.cfg.root / "posts.db")
        self.wp = None if self.opts.dry_run else WordPress(self.cfg)
        self.run_id = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
        self.mode = mode
        self.started = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.results = []

    # ------------------------------------------------------------------ entry points

    def from_story(self, story) -> Result:
        lead = story.lead
        self.log.info(f"\n> Story: {lead.title}  [{story.label}, {len(story.domains)} source(s)]")
        brief = build_brief(self.llm, self.cfg, topic=lead.title, key_phrase=story.key_phrase,
                            platform=story.platform, label=story.label, region=self.opts.region,
                            seed_urls=[i.url for i in story.items], news=True)
        return self._finish(self.produce(brief))

    def from_topic(self, topic: str, *, platform: str = "general", label: str = "", news: bool = True,
                   article_type: str = None, extra_links=None, update_wp_id: int = None) -> Result:
        self.log.info(f"\n> Topic: {topic}")
        key_phrase = re.sub(r"^(how to (fix|solve|repair|resolve)|how to|what is|why)\s+", "", topic.strip(),
                            flags=re.I).lower()
        brief = build_brief(self.llm, self.cfg, topic=topic, key_phrase=key_phrase, platform=platform,
                            label=label or ("fix" if re.search(r"\bfix|error|not working\b", topic, re.I) else "news"),
                            region=self.opts.region, news=news)
        return self._finish(self.produce(brief, requested_type=article_type, extra_links=extra_links,
                                         update_wp_id=update_wp_id))

    def _finish(self, result: Result) -> Result:
        self.results.append(result)
        icon = {"published": "LIVE", "draft": "DRAFT", "preview": "PREVIEW"}.get(result.status, result.status.upper())
        self.log.info(f"  => {icon}: {result.title or result.topic} {result.url or result.preview_path}")
        for r in result.reasons:
            self.log.info(f"     - {r}")
        return result

    # ------------------------------------------------------------------ core

    def produce(self, brief, requested_type=None, extra_links=None, update_wp_id=None) -> Result:
        res = Result(topic=brief.topic, status="skipped", sources=len(brief.sources), facts=len(brief.facts))
        ok, why = is_sufficient(brief, self.cfg)
        if not ok:
            res.reasons.append(f"not enough research: {why}")
            return res
        rumor = reality.rumor_status(brief)
        brief.rumor = rumor["rumor"]
        if rumor["rumor"]:
            if self.mode == "auto" and not self.cfg.research.get("allow_rumors", False):
                res.reasons.append(f"skipped: unconfirmed rumor ({rumor['why']})")
                return res
            brief.open_questions.insert(0, "Has the company officially confirmed any of this? No: every "
                                           "detail comes from leaks or reports. Say 'reportedly' and name who "
                                           "reported each detail; never describe the product as released.")
        try:
            article_type = choose_type(self.llm, requested=requested_type or self.opts.article_type,
                                       topic=brief.topic, label=brief.label,
                                       facts_preview=brief.facts_block()[:1500])
            res.article_type = article_type
            outline = plan(self.llm, brief, article_type, list(self.cfg.categories))
            res.title = outline["title"]
            from ..research.cluster import tokens as _tok
            topic_t = _tok(brief.topic)
            if topic_t and not (_tok(outline["focus_keyword"]) & topic_t and _tok(outline["title"]) & topic_t):
                res.reasons.append(f"off-story: focus keyword '{outline['focus_keyword']}' / title do not match "
                                   f"the story '{brief.topic}' (mixed-up research)")
                if self.mode in ("auto", "errors", "cluster"):
                    return res
            if update_wp_id is None:
                dup, gone = self.store.find_duplicate(outline["title"], self.opts.region), []
                while dup and not self._still_on_site(dup):
                    gone.append(dup["id"])
                    if self.opts.dry_run:
                        self.log.info(f"  '{dup['title']}' is no longer on the site; ignored (dry run, not saved)")
                    else:
                        self.log.info(f"  '{dup['title']}' was deleted from WordPress; marked deleted")
                        self.store.update_post(dup["id"], {"status": "deleted", "wp_status": "deleted"})
                    dup = self.store.find_duplicate(outline["title"], self.opts.region, exclude_ids=gone)
                if dup:
                    res.reasons.append(f"already covered: '{dup['title']}' (similarity {dup['score']:.0%})")
                    return res
                owner = self.store.find_by_focus_keyword(outline["focus_keyword"], self.opts.region)
                if owner and self._still_on_site(owner):
                    res.reasons.append(f"focus keyword '{outline['focus_keyword']}' is already targeted by "
                                       f"'{owner['title']}' ({owner.get('wordpress_url')}); refresh that post "
                                       "instead of writing a second one that competes with it")
                    return res
            self.log.info(f"  Writing {article_type}: {outline['title']} ({len(outline['sections'])} sections)")
            article = write_article(self.llm, brief, outline, article_type)
        except (LLMError, ValueError, KeyError, json.JSONDecodeError) as e:
            res.status = "failed"
            res.reasons.append(f"writing failed: {e}")
            return res

        site_names = [s.get("site", "") for s in brief.sources]
        md = polish(fix_focus_phrase(assemble_markdown(article, brief), outline["focus_keyword"], outline["title"]))
        md = humanize.strip_source_citations(md, site_names)
        md, fact_issues, n_fact = facts.fix(self.llm, md, brief, outline)
        md, overlap, copied, n_orig = originality.fix(self.llm, md, brief.source_texts, self.cfg.quality)
        self.log.info(f"  Checks: {n_fact} sentence(s) fact-fixed, {n_orig} paraphrased, "
                      f"{overlap:.1%} phrase overlap with sources")

        # Style: rewrite sections that read as machine-written, then re-check facts and originality.
        style = humanize.analyze(md)
        if style["sections"]:
            md, n_style = humanize.rewrite(self.llm, md, style, brief, article_type,
                                           max_sections=int(self.cfg.quality.get("style_fix_sections", 4)))
            if n_style:
                md = humanize.strip_source_citations(polish(md), site_names)
                md, fact_issues, _ = facts.fix(self.llm, md, brief, outline)
                md, overlap, copied, _ = originality.fix(self.llm, md, brief.source_texts, self.cfg.quality)
            self.log.info(f"  Style: score {style['score']} -> {humanize.analyze(md)['score']} "
                          f"({n_style} section(s) rewritten)")

        review_findings, review_info = [], {}
        if self.cfg.critic != "off" and self.cfg.quality.get("review", True):
            md, review_findings, review_info = critic.run(
                self.llm, md, outline=outline, brief=brief, article_type=article_type,
                today=brief.researched_at or datetime.now().strftime("%B %d, %Y"),
                fix_rounds=int(self.cfg.quality.get("review_fix_rounds", 1)))
            if review_info.get("fixed_sections"):    # rewritten text gets the same checks again
                md = polish(md)
                md, fact_issues, _ = facts.fix(self.llm, md, brief, outline)
                md, overlap, copied, _ = originality.fix(self.llm, md, brief.source_texts, self.cfg.quality)

        # Safety: abuse, defamation, false/absolute claims, piracy, risky advice (Python + Groq safeguard).
        md, safety_left, safety_info = safety.run(self.llm, md, brief,
                                                  use_model=self.cfg.quality.get("safety_model_check", True))
        if safety_info.get("fixed"):
            md = polish(md)
            md, fact_issues, _ = facts.fix(self.llm, md, brief, outline)

        related = list(extra_links or [])
        related += [p for p in links.related_posts(self._searcher(), title=outline["title"],
                                                   focus=outline["focus_keyword"],
                                                   exclude_ids=[update_wp_id] if update_wp_id else ())
                    if p["url"] not in {x["url"] for x in related}]
        related = related[:4]
        cat_link = links.category_link(self.cfg.site_url, self.cfg.category(outline["category"]))
        if cat_link:
            related.append(cat_link)
        md = links.add_related_section(md, related)
        md = polish(md)
        if self.cfg.quality.get("drop_dead_links", True):
            md, dead = links.drop_dead_links(md, self.cfg.site_url, keep=[s["url"] for s in brief.sources])
            if dead:
                self.log.info(f"  Links: removed {len(dead)} dead link(s): {', '.join(dead)[:200]}")

        body_html = to_html(md, self.cfg.site_url)
        lr = length_range(article_type)
        seo_result = seo.score(md, outline, lr, internal_links=len(related))
        category_ok = outline["category"] in self.cfg.categories
        command_issues = commands.check(md, f"{outline['title']} {brief.topic}")
        passed, reasons = gate.evaluate(brief=brief, cfg=self.cfg, fact_issues=fact_issues, overlap=overlap,
                                        copied=copied, seo_result=seo_result, md=md, html=body_html,
                                        length_range=lr, category_ok=category_ok,
                                        command_issues=command_issues)
        # Extra Python checks: product reality, SEO fields, machine-written style, rumor headline.
        for p in safety_left:
            reasons.append(f"safety ({p['type']}): {p['why']} - \"{p['quote'][:90]}\"")
        for issue in reality.check(md, outline["title"], brief.topic):
            reasons.append(f"reality check: {issue}")
        for issue in outline.get("meta_problems", []):
            reasons.append(f"SEO field: {issue}")
        final_style = humanize.analyze(md)
        max_style = int(self.cfg.quality.get("max_ai_style_score", 35))
        if final_style["score"] > max_style:
            reasons.append(f"reads as machine-written (style score {final_style['score']} > {max_style}): "
                           + " | ".join(final_style["summary"][:2]))
        # Google Quality Rater Guidelines signals (scaled content / filler / low information density),
        # scored by claude-seo's content_quality.py (vendored, MIT).
        cq = content_quality.analyse(re.sub(r"[#*`>|\[\]()_-]", " ",
                                            re.split(r"(?mi)^##\s+(?:Sources|Related guides)\s*$", md)[0]))
        res.content_quality = cq["overall_quality"]
        min_cq = int(self.cfg.quality.get("min_content_quality", 65))
        if cq["overall_quality"] < min_cq:
            reasons.append(f"content quality {cq['overall_quality']} < {min_cq} (flags: {', '.join(cq['flags'])})")
        elif "low-density" in cq["flags"]:
            self.log.info(f"  Content quality {cq['overall_quality']}: few concrete facts (information density "
                          f"{cq['information_density']})")
        if getattr(brief, "rumor", False) and not reality.hedged(outline["title"]):
            reasons.append("rumor story, but the headline does not say it is unconfirmed (reportedly/rumor/leak)")
        passed = passed and not reasons
        block_on = set(self.cfg.quality.get("review_block_on", ["certain"]))
        for f in review_findings:
            if f["severity"] in block_on:
                passed = False
                reasons.append(f"review ({f['severity']}): {f['problem']}"
                               + (f" - \"{f['quote'][:80]}\"" if f["quote"] else ""))
        notes = [f"review note ({f['severity']}): {f['problem']}" for f in review_findings
                 if f["severity"] not in block_on and f["severity"] != "guess"]
        if review_info.get("error"):
            notes.append(f"review step could not run: {review_info['error'][:120]}")
        res.seo_score, res.words, res.reasons = seo_result["score"], seo_result["words"], reasons + notes
        page_html = faq_accordion(body_html)
        if self.cfg.trust.get("enabled", True):
            page_html = insert_before_sources(page_html, trust_box(
                checked=datetime.now().strftime("%B %d, %Y").replace(" 0", " "),
                n_sources=len(brief.sources), n_official=brief.official_count, site_url=self.cfg.site_url,
                policy_path=self.cfg.trust.get("policy_path", "/editorial-policy/"),
                report_path=self.cfg.trust.get("report_path", "/corrections-policy/")))
        full_html = page_html + "\n" + schema.json_ld(outline, article["faq"], article_type, body_html)

        if self.opts.dry_run:
            res.status = "preview"
            res.preview_path = self._write_preview(outline, md, full_html, brief, passed, res.reasons, seo_result,
                                                   review_findings)
            return res

        auto_pub = self.cfg.quality.get("auto_publish", False)
        status = "publish" if (passed or auto_pub) and not self.opts.draft_only else "draft"
        if self.opts.draft_only and passed:
            res.reasons.append("saved as draft because of --draft-only")
        return self._publish(res, brief, outline, article, md, full_html, article_type, status,
                             passed, reasons, seo_result, update_wp_id)

    # ------------------------------------------------------------------ publishing

    def _publish(self, res, brief, outline, article, md, html, article_type, status, passed, reasons,
                 seo_result, update_wp_id):
        cat = self.cfg.category(outline["category"])
        media, hero_path = [], ""
        if self.opts.images and update_wp_id is None:
            summary = " ".join(f.text for f in brief.facts[:6])
            official_urls = [s["url"] for s in getattr(brief, "sources", []) if s.get("official") and s.get("url")]
            for img in images_mod.generate_images(self.cfg, title=outline["title"], topic=outline["focus_keyword"],
                                                  platform=brief.platform, article_type=article_type,
                                                  slug=outline["slug"], llm=self.llm, summary=summary,
                                                  rumor=getattr(brief, "rumor", False),
                                                  source_urls=official_urls):
                try:
                    up = self.wp.upload_media(img["path"], alt=img["alt"], caption=img.get("credit", ""))
                    media.append({**up, "role": img["role"], "credit": img.get("credit", "")})
                    if not hero_path and img.get("role") == "hero":
                        hero_path = img["path"]
                except WordPressError as e:
                    self.log.info(f"    Image upload failed: {str(e)[:150]}")
            needs_image = self.cfg.images.get("enabled", True) and self.cfg.images.get("require_for_live", True)
            if status == "publish" and needs_image and not media:
                status, passed = "draft", False
                reasons.append("no image passed the image checks; saved as draft (images.require_for_live)")
                res.reasons.append(reasons[-1])
        html = _insert_inline_images(html, media[1:])
        if update_wp_id:
            html = (f'<p class="su-updated"><em>Updated {datetime.now():%B %d, %Y} with the latest '
                    f'information.</em></p>\n' + html)

        payload = {
            "title": outline["title"], "content": html, "status": status,
            "excerpt": outline["meta_description"], "categories": [cat["id"]],
            "tags": self.wp.tag_ids(outline["tags"]), "author": self.cfg.author_wp_id,
            "comment_status": "open",
        }
        if update_wp_id is None:
            payload["slug"] = outline["slug"]
        if media:
            payload["featured_media"] = media[0]["id"]
        try:
            post = (self.wp.update_post(update_wp_id, payload) if update_wp_id
                    else self.wp.create_post(payload))
        except WordPressError as e:
            res.status = "failed"
            res.reasons.append(f"WordPress refused the post: {str(e)[:200]}")
            return res

        self.wp.set_rank_math(post["id"], outline["meta_title"], outline["meta_description"],
                              outline["focus_keyword"])
        live = post.get("status") == "publish"
        res.status = "published" if live else "draft"
        res.url = post.get("link", "")
        res.title = outline["title"]

        record = {
            "title": outline["title"], "slug": outline["slug"], "primary_keyword": outline["focus_keyword"],
            "category": cat["name"], "word_count": seo_result["words"], "seo_score": seo_result["score"],
            "status": "published" if live else "draft", "source": "ai-v2", "platform": brief.platform,
            "research_data": brief.to_dict(), "region": self.opts.region, "article_type": article_type,
            "focus_keyword": outline["focus_keyword"], "sources": [s["url"] for s in brief.sources],
            "gate_passed": int(passed), "gate_reasons": reasons, "run_id": self.run_id,
        }
        db_id = None
        if update_wp_id:
            existing = [p for p in self.store.published_posts(0, 10000) if p.get("wordpress_id") == update_wp_id]
            if existing:
                db_id = existing[0]["id"]
                self.store.update_post(db_id, {"seo_score": seo_result["score"], "word_count": seo_result["words"],
                                               "sources": record["sources"], "gate_passed": int(passed),
                                               "gate_reasons": reasons})
        else:
            db_id = self.store.add_post(record)
            if db_id == -1:   # same title/slug in history: keep the WP post, store with run suffix
                record["title"] += f" ({self.run_id})"
                record["slug"] += f"-{self.run_id[-4:]}"
                db_id = self.store.add_post(record)
        if db_id and db_id > 0:
            self.store.update_post(db_id, {"wordpress_id": post["id"], "wordpress_url": res.url,
                                           "wp_status": post.get("status"), "wp_slug": post.get("slug"),
                                           "post_images": media,
                                           **({"published_at": post.get("date_gmt")} if live else {})})
            self.store.mark_sources(record["sources"], db_id)

        if live and update_wp_id is None and res.url:
            from ..publish import telegram as telegram_mod
            telegram_mod.share_post(self.cfg, title=outline["title"], url=res.url,
                                    summary=outline.get("meta_description", ""),
                                    image_path=hero_path, logger=self.log)

        if live and self.opts.webstory and media:
            from ..publish.webstory import publish_story
            try:
                res.webstory_url = publish_story(self.llm, self.wp, self.cfg, self.store, outline=outline,
                                                 brief=brief, article_url=res.url, article_post_id=post["id"],
                                                 media=media) or ""
            except Exception as e:
                self.log.info(f"  Web Story failed: {str(e)[:200]}")
        return res

    # ------------------------------------------------------------------ helpers

    def _still_on_site(self, row) -> bool:
        """False only when WordPress says the post is gone (trashed or deleted). Unknown = still there."""
        wp_id = row.get("wordpress_id")
        if not wp_id:
            return True
        if self.wp:
            try:
                return self.wp.get_post(wp_id, edit=True).get("status") != "trash"
            except WordPressError as e:
                return "HTTP 404" not in str(e) and "HTTP 410" not in str(e)
            except requests.RequestException as e:
                self.log.info(f"    WordPress check skipped for post {wp_id}: {str(e)[:120]}")
                return True
        try:   # dry run: public API answers 200 for a live post; 401 (trashed/unpublished) or 404 (deleted)
            r = requests.get(f"{self.cfg.site_url}/wp-json/wp/v2/posts/{wp_id}", params={"_fields": "id"},
                             timeout=20)
            if row.get("status") == "published":
                return r.status_code not in (401, 403, 404, 410)
            return r.status_code not in (404, 410)
        except Exception:
            return True

    def _searcher(self):
        """Object with search_posts(): the WP client, or a public read-only search for dry runs."""
        if self.wp:
            return self.wp
        site = self.cfg.site_url

        class Public:
            @staticmethod
            def search_posts(query, per_page=10, status="publish"):
                try:
                    r = requests.get(f"{site}/wp-json/wp/v2/posts", params={
                        "search": query, "per_page": per_page, "_fields": "id,link,title"}, timeout=20)
                    return r.json() if r.status_code == 200 else []
                except Exception:
                    return []
        return Public()

    def _write_preview(self, outline, md, html, brief, passed, reasons, seo_result, review_findings=()) -> str:
        out = self.cfg.root / "output"
        out.mkdir(exist_ok=True)
        base = out / f"{datetime.now():%Y%m%d-%H%M}-{outline['slug'][:60]}"
        verdict = "PASS - would publish live" if passed else "FAIL - would save as draft"
        conf = ", ".join(f"{c}: {sum(1 for f in brief.facts if f.confidence == c)}"
                         for c in ("confirmed", "reported", "single"))
        page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html_lib.escape(outline['title'])}</title>
<style>body{{font:17px/1.65 system-ui,sans-serif;max-width:760px;margin:2rem auto;padding:0 1rem;color:#1b1b1b}}
.box{{background:#f4f6f8;border:1px solid #d8dde3;border-radius:8px;padding:1rem;margin-bottom:2rem;font-size:14px}}
code,pre{{background:#f0f0f0;border-radius:4px}} pre{{padding:.8rem;overflow:auto}} table{{border-collapse:collapse}}
td,th{{border:1px solid #ccc;padding:.4rem .6rem}} h2{{margin-top:2.2rem}}</style></head><body>
<div class="box"><b>Gate:</b> {verdict}<br><b>Reasons:</b> {html_lib.escape('; '.join(reasons) or 'none')}<br>
<b>SEO:</b> {seo_result['score']}/100 &middot; <b>Words:</b> {seo_result['words']} &middot;
<b>Sources:</b> {len(brief.sources)} &middot; <b>Facts:</b> {len(brief.facts)}<br>
<b>Meta title:</b> {html_lib.escape(outline['meta_title'])}<br>
<b>Meta description:</b> {html_lib.escape(outline['meta_description'])}<br>
<b>Focus keyword:</b> {html_lib.escape(outline['focus_keyword'])} &middot; <b>Category:</b> {outline['category']}
&middot; <b>Tags:</b> {html_lib.escape(', '.join(outline['tags']))}<br>
<b>Fact confidence:</b> {html_lib.escape(conf)}<br>
<b>Open questions:</b> {html_lib.escape(' | '.join(brief.open_questions) or 'none')}</div>
<h1>{html_lib.escape(outline['title'])}</h1>
{html}</body></html>"""
        base.with_suffix(".html").write_text(page, encoding="utf-8")
        base.with_suffix(".md").write_text(md, encoding="utf-8")
        if review_findings:
            (base.parent / (base.name + ".review.json")).write_text(
                json.dumps(review_findings, indent=2, ensure_ascii=False), encoding="utf-8")
        (base.parent / (base.name + ".brief.json")).write_text(
            json.dumps(brief.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        return str(base.with_suffix(".html"))

    def summary(self) -> dict:
        counts = {}
        for r in self.results:
            counts[r.status] = counts.get(r.status, 0) + 1
        return {"counts": counts, "llm_calls": self.llm.calls, "tokens": self.llm.tokens}


def _insert_inline_images(html: str, media) -> str:
    """Place extra images before the 2nd, 4th and 6th H2 so they spread through the article."""
    if not media:
        return html
    parts = re.split(r"(?=<h2[ >])", html)
    targets = [2, 4, 6]
    for img, idx in zip(media, targets):
        if idx < len(parts):
            cap = f'<figcaption>{html_lib.escape(img["credit"])}</figcaption>' if img.get("credit") else ""
            fig = (f'<figure class="wp-block-image size-large"><img src="{img["url"]}" alt="{html_lib.escape(img["alt"])}" '
                   f'class="wp-image-{img["id"]}"/>{cap}</figure>\n')
            parts[idx] = fig + parts[idx]
    return "".join(parts)
