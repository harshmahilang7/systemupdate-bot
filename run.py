#!/usr/bin/env python3
"""System Update content system - one command, no prompts, no timers.

Examples:
  python run.py auto --count 3                 research today's stories and publish the best 3
  python run.py auto --count 2 --type howto    same, but write every article as a how-to
  python run.py topic "How to fix Windows 11 update error 0x800f0922" --type howto
  python run.py cluster "windows update errors" --size 4
  python run.py errors --count 5               evergreen fix-it articles from data/error_topics.json
  python run.py refresh --count 3 --older-than 90
  python run.py research --count 10            show ranked stories only (writes nothing)
  python run.py review https://systemupdate.in/some-post/   check one live article; writes a report
  python run.py audit                          rule-check every published post; writes a report
  python run.py seo-audit                      find posts that hold the site back in Google (delete/rewrite/fix)
  python run.py seo-fix --apply                rewrite broken/missing SEO title, description, focus keyword
  python run.py status

Common options: --dry-run (save an HTML preview in output/, touch nothing online),
--draft-only (never publish live), --no-images, --no-webstory, --region usa|india
"""

import argparse
import sys

TYPES = ["auto", "howto", "news", "explainer", "comparison", "roundup", "guide"]


def build_parser():
    p = argparse.ArgumentParser(prog="run.py", description="Research, write, check and publish articles.",
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = p.add_subparsers(dest="mode", required=True)

    def common(sp, count_default=1):
        sp.add_argument("--count", type=int, default=count_default, help="how many articles (default %(default)s)")
        sp.add_argument("--type", default="auto", choices=TYPES, help="article type (default: auto)")
        sp.add_argument("--region", default=None, choices=["usa", "india"], help="audience (default from settings)")
        sp.add_argument("--dry-run", action="store_true", help="write an HTML preview only")
        sp.add_argument("--draft-only", action="store_true", help="never publish live; save drafts")
        sp.add_argument("--no-images", action="store_true", help="skip image generation")
        sp.add_argument("--no-webstory", action="store_true", help="skip the Web Story")

    common(sub.add_parser("auto", help="find today's best stories and write them"))
    t = sub.add_parser("topic", help="write one article on a topic you choose")
    t.add_argument("topic")
    t.add_argument("--platform", default="general",
                   choices=["windows", "android", "apple", "mac", "security", "browser", "linux", "office",
                            "hardware", "general"])
    common(t)
    c = sub.add_parser("cluster", help="pillar guide + linked how-to articles")
    c.add_argument("root")
    c.add_argument("--size", type=int, default=4)
    c.add_argument("--platform", default="general")
    common(c)
    common(sub.add_parser("errors", help="evergreen fix-it articles from data/error_topics.json"))
    r = sub.add_parser("refresh", help="update older published posts with fresh research")
    r.add_argument("--older-than", type=int, default=90, help="days (default 90)")
    common(r)
    common(sub.add_parser("research", help="show ranked stories; writes nothing"), count_default=10)
    rv = sub.add_parser("review", help="review one live article (research + checks + review model); report only")
    rv.add_argument("url")
    rv.add_argument("--region", default=None, choices=["usa", "india"])
    au = sub.add_parser("audit", help="rule-check every published post on the site; report only, no model calls")
    au.add_argument("--limit", type=int, default=0, help="check only the newest N posts (default: all)")
    sa = sub.add_parser("seo-audit", help="SEO check of every published post: what to delete, rewrite or fix")
    sa.add_argument("--limit", type=int, default=0, help="check only the newest N posts (default: all)")
    sa.add_argument("--fix-markers", action="store_true",
                    help="also remove leaked research markers like [F5] from live posts")
    sa.add_argument("--add-links", action="store_true",
                    help="also add a 'Related guides' list to live posts that link to no other post")
    sf = sub.add_parser("seo-fix", help="repair Rank Math focus keyword, SEO title and description on live posts")
    sf.add_argument("--limit", type=int, default=0, help="only the newest N posts (default: all)")
    sf.add_argument("--apply", action="store_true", help="save the new values (default: report only)")
    fc = sub.add_parser("faq-convert", help="turn the FAQ section of existing posts into click-to-open accordions")
    fc.add_argument("--limit", type=int, default=0, help="only the newest N posts (default: all)")
    fc.add_argument("--apply", action="store_true", help="save the changes (default: report only)")
    dc = sub.add_parser("discover", help="find new fix topics from Google autocomplete")
    dc.add_argument("--save", action="store_true", help="append them to data/error_topics.json")
    dc.add_argument("--region", default=None, choices=["usa", "india"])
    sub.add_parser("status", help="show database and last run")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    from sysupdate import config, log
    from sysupdate.config import ConfigError
    try:
        cfg = config.load()
    except ConfigError as e:
        print(f"Setup problem: {e}")
        return 2
    log.get(cfg.root)

    if args.mode == "status":
        from sysupdate.modes.runners import run_status
        from sysupdate.store import Store
        run_status(cfg, Store(cfg.root / "posts.db"))
        return 0
    if args.mode == "audit":
        from sysupdate.modes.review import audit
        audit(cfg, args.limit)
        return 0
    if args.mode == "seo-audit":
        from sysupdate.modes import seo_audit
        seo_audit.run(cfg, args.limit, fix=args.fix_markers, link=args.add_links)
        return 0
    if args.mode == "seo-fix":
        from sysupdate.modes import seo_fix
        try:
            cfg.require_llm()
            seo_fix.run(cfg, args.limit, apply=args.apply)
        except ConfigError as e:
            print(f"Setup problem: {e}")
            return 2
        return 0
    if args.mode == "faq-convert":
        from sysupdate.modes import faq_convert
        faq_convert.run(cfg, args.limit, apply=args.apply)
        return 0
    if args.mode == "discover":
        from sysupdate.modes.runners import run_discover
        from sysupdate.store import Store
        run_discover(cfg, Store(cfg.root / "posts.db"), region=args.region or cfg.region, save=args.save)
        return 0
    if args.mode == "review":
        from sysupdate.modes.pipeline import Options, Pipeline
        from sysupdate.modes.review import review_url
        try:
            pipe = Pipeline(cfg, Options(region=args.region or cfg.region, dry_run=True), mode="review")
            review_url(pipe, args.url)
        except (ConfigError, ValueError) as e:
            print(f"Review failed: {e}")
            return 2
        return 0

    from sysupdate.modes import runners
    from sysupdate.modes.pipeline import Options, Pipeline
    from sysupdate.modes.report import write_report

    opts = Options(article_type=args.type, region=args.region or cfg.region,
                   draft_only=args.draft_only, dry_run=args.dry_run or args.mode == "research",
                   images=not args.no_images, webstory=not args.no_webstory)
    try:
        pipe = Pipeline(cfg, opts, mode=args.mode)
    except ConfigError as e:
        print(f"Setup problem: {e}")
        return 2

    if args.mode == "research":
        runners.run_research(pipe, args.count)
        return 0
    if args.mode == "auto":
        runners.run_auto(pipe, args.count)
    elif args.mode == "topic":
        pipe.from_topic(args.topic, platform=args.platform,
                        article_type=None if args.type == "auto" else args.type)
    elif args.mode == "cluster":
        runners.run_cluster(pipe, args.root, args.size, args.platform)
    elif args.mode == "errors":
        runners.run_errors(pipe, args.count)
    elif args.mode == "refresh":
        runners.run_refresh(pipe, args.count, args.older_than)

    report = write_report(pipe)
    s = pipe.summary()
    print("\nDone: " + (", ".join(f"{v} {k}" for k, v in s["counts"].items()) or "nothing produced")
          + f". Report: {report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
