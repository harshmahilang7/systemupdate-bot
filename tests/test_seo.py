from sysupdate.modes import seo_audit
from sysupdate.publish.links import add_related_section
from sysupdate.store import Store

SITE = "https://systemupdate.in"
GOOD_BODY = ("<p>" + "Windows 11 update text with real detail. " * 150 + "</p>"
             "<h2>What changed</h2><p>Details.</p>"
             f'<p>See <a href="{SITE}/windows-updates/other-post/">this guide</a>.</p>')


def post(pid, title, html=GOOD_BODY, link=None, cats=("windows-updates",), modified="2026-11-01"):
    slug = title.lower().replace(" ", "-")[:40]
    return {"id": pid, "title": title, "html": html, "slug": slug, "link": link or f"{SITE}/x/{slug}/",
            "date": modified, "modified": modified, "categories": list(cats)}


def test_seo_audit_flags_junk_thin_fake_experience_and_missing_links():
    junk = seo_audit.post_issues(post(1, "Join for Exclusives"), SITE)
    assert junk["delete"]
    thin = seo_audit.post_issues(post(2, "Windows 11 Start Menu Gets New Layout",
                                      html="<p>Short post.</p><h2>A</h2>"), SITE)
    assert any("thin" in x for x in thin["rewrite"])
    assert any("internal links" in x for x in thin["fix"])
    fake = seo_audit.post_issues(post(3, "Android Auto got better after I disabled these 3 features"), SITE)
    assert any("first-hand" in x for x in fake["rewrite"])
    assert any("lowercase" in x for x in seo_audit.post_issues(post(4, "no more unlimited 5g plans"), SITE)["rewrite"])
    unc = seo_audit.post_issues(post(5, "Windows 11 Start Menu Gets New Layout", cats=("uncategorized",)), SITE)
    assert any("Uncategorized" in x for x in unc["fix"])


def test_seo_audit_clean_post_is_ok():
    rows = seo_audit.analyze([post(1, "Windows 11 Start Menu Gets New Layout")], SITE)
    assert rows[0]["action"] == "OK", rows[0]["reasons"]


def test_seo_audit_keeps_strongest_duplicate_and_redirects_the_rest():
    weak = post(1, "iPhone 18 Pro Max specs", html="<p>Short.</p>")
    strong = post(2, "iPhone 18 Pro Max Specs: Striking Apple Upgrade")
    other = post(3, "Chrome adds tab groups on Android")
    rows = {r["post"]["id"]: r for r in seo_audit.analyze([weak, strong, other], SITE)}
    assert rows[1]["action"] == "MERGE" and rows[1]["keep"] is strong
    assert rows[2]["action"] == "OK"
    assert rows[3]["keep"] is None


def test_related_section_puts_one_link_inside_the_body():
    md = "Intro.\n\n## A\n\nx\n\n## B\n\nx\n\n## C\n\nx\n\n## D\n\nx\n\n## Frequently asked questions\n\nq\n"
    posts = [{"title": "Post one", "url": f"{SITE}/a/"}, {"title": "Post two", "url": f"{SITE}/b/"},
             {"title": "More Windows", "url": f"{SITE}/category/windows/"}]
    out = add_related_section(md, posts)
    assert out.index("**Related:** [Post one]") < out.index("## C")
    related = out.split("## Related guides")[1]
    assert "Post one" not in related and "Post two" in related and "More Windows" in related
    assert out.index("## Related guides") < out.index("## Frequently asked questions")


def test_focus_keyword_owner_blocks_competing_post(tmp_path):
    store = Store(tmp_path / "t.db")
    pid = store.add_post({"title": "Fix Windows 11 KB5132061 Boot Loop", "slug": "a", "primary_keyword": "x",
                          "region": "usa", "status": "published", "focus_keyword": "kb5132061 boot loop"})
    store.update_post(pid, {"wordpress_id": 99})
    assert store.find_by_focus_keyword("KB5132061  Boot Loop", "usa")["id"] == pid
    assert store.find_by_focus_keyword("kb5132061 boot loop", "usa", exclude_wp_id=99) is None
    assert store.find_by_focus_keyword("chrome 140 release", "usa") is None


def test_same_search_ignores_shared_brand_words():
    assert not seo_audit.same_search("Microsoft admits 8GB RAM is fine for Windows 11",
                                     "Microsoft Boosts File Explorer Launch Speed in Windows 11")
    assert not seo_audit.same_search("Fix Windows 11 KB5132061 boot loop", "Fix Windows 11 KB5089573 boot loop")
    assert seo_audit.same_search("Microsoft Urges IT Admins to Prepare for Windows 11 Version 26H2 Rollout",
                                 "Microsoft confirms Windows 11 26H2, urges IT admins to prepare for release")
    assert not seo_audit.same_search("Samsung Expands One UI 9 Rollout to Older Galaxy S and Z Series",
                                     "Samsung One UI 7.0 Beta Program: Registration Opens for Galaxy S24 Series")
    assert seo_audit.same_search("No more unlimited 5g - Latest Updates & Guide",
                                 "End of Unlimited 5G: What Jio and Airtel Are Actually Doing Now")
    assert seo_audit.same_search("iOS 19 compatible phone list - Latest Updates & Guide",
                                 "iOS 19 compatible phone list")
