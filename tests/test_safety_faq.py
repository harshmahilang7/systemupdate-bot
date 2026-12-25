"""Safety rules, FAQ accordion, fix-first classification and source-repetition flag."""

from sysupdate.publish.html import faq_accordion
from sysupdate.quality import humanize, safety
from sysupdate.write.classify import choose_type


def _types(md):
    return {p["type"] for p in safety.rule_check(md)}


def test_abuse_and_unattributed_accusation():
    t = _types("Microsoft lied about the bug and these idiots ignored users for weeks.")
    assert {"abuse", "accusation"} <= t


def test_attributed_accusation_is_fine():
    assert "accusation" not in _types("According to the lawsuit, the company illegally kept user data.")
    assert "accusation" not in _types("Researchers say attackers are stealing your passwords with fake updates.")


def test_absolute_claims():
    assert "absolute claim" in _types("This update is 100% safe and never fails on any PC.")
    assert not _types("This should fix the problem for most people.")


def test_piracy_and_warning_context():
    assert "piracy" in _types("Download the KMS activator to fix licensing.")
    assert "piracy" not in _types("Avoid any KMS activator: they often carry malware.")


def test_risky_advice_needs_a_warning():
    assert "risky advice" in _types("Disable Windows Defender to install the tool.")
    assert "risky advice" not in _types("Temporarily disable Windows Defender, then turn it back on when you are done.")


def test_headings_are_not_checked():
    assert not safety.rule_check("## Is it 100% safe?\n\nIt depends on your setup.")


class _NoModel:
    def json(self, *a, **k):
        raise RuntimeError("offline")


def test_run_without_model_keeps_flags():
    md, left, info = safety.run(_NoModel(), "The patch is 100% safe for everyone.", brief=None, use_model=False)
    assert left and left[0]["type"] == "absolute claim"


def test_faq_accordion():
    html = ("<p>Intro</p><h2>Frequently asked questions</h2><h3>Is it safe?</h3><p>Yes, mostly.</p>"
            "<h3>Will it fix it?</h3><p>Usually.</p><h2>Sources</h2><ul><li>x</li></ul>")
    out = faq_accordion(html)
    assert out.count('<details class="su-faq">') == 2
    assert "<summary>Is it safe?</summary>" in out and "Yes, mostly." in out
    assert "<h2>Sources</h2>" in out and "<h3>" not in out


def test_faq_accordion_without_faq_is_unchanged():
    html = "<p>Intro</p><h2>Steps</h2><p>Do it.</p>"
    assert faq_accordion(html) == html


def test_problem_stories_become_fix_guides():
    kw = dict(requested="auto", facts_preview="")
    assert choose_type(None, topic="Android 18 Beta 1 crash issues on Pixel", label="news", **kw) == "howto"
    assert choose_type(None, topic="Windows 11 KB5050 update fails to install", label="update", **kw) == "howto"
    assert choose_type(None, topic="Chrome 140 adds tab groups sync", label="fix", **kw) == "howto"


def test_repeated_source_flag():
    t = ("ShiftDelete.Net reports the app crashes on launch for many users today. ShiftDelete.Net notes the "
         "bug hits Pixel 9 phones first and spreads. According to ShiftDelete.Net the fix is coming next week "
         "for everyone. Google has not confirmed a date yet, but a patch is in testing now for most owners.")
    assert any("ShiftDelete.Net" in f for f in humanize._section_flags(t))


def test_faq_accordion_h4_and_gutenberg_blocks():
    html = ('<!-- wp:heading --><h2 class="wp-block-heading">Frequently Asked Questions</h2><!-- /wp:heading -->\n'
            '<!-- wp:heading {"level":4} --><h4>Is it free?</h4><!-- /wp:heading -->\n'
            '<!-- wp:paragraph --><p>Yes.</p><!-- /wp:paragraph -->\n'
            '<!-- wp:heading {"level":4} --><h4>Does it work offline?</h4><!-- /wp:heading -->\n'
            '<!-- wp:paragraph --><p>No.</p><!-- /wp:paragraph -->\n'
            '<!-- wp:heading --><h2>Sources</h2><!-- /wp:heading -->')
    out = faq_accordion(html)
    assert out.count('<details class="su-faq">') == 2
    assert "<!-- wp:html -->" in out and out.count("<!-- wp:heading -->") == out.count("<!-- /wp:heading -->")
    assert faq_accordion(out) == out                      # idempotent


def test_trust_box_and_placement():
    from sysupdate.publish.html import insert_before_sources, trust_box
    box = trust_box(checked="December 8, 2026", n_sources=4, n_official=2, site_url="https://systemupdate.in/")
    assert "4 sources (2 official)" in box and "https://systemupdate.in/corrections-policy/" in box
    out = insert_before_sources("<p>x</p><h2>Sources</h2><ul></ul>", box)
    assert out.index("su-trust") < out.index("<h2>Sources</h2>")


def test_drop_dead_links(monkeypatch):
    from sysupdate.publish import links
    monkeypatch.setattr(links, "_alive", lambda u: "dead" not in u)
    md = ("See [the guide](https://example.com/dead-page) and [docs](https://learn.microsoft.com/x) "
          "and [our post](https://systemupdate.in/a/).")
    out, dead = links.drop_dead_links(md, "https://systemupdate.in", keep=[])
    assert dead == ["https://example.com/dead-page"]
    assert "the guide and [docs](https://learn.microsoft.com/x)" in out and "(https://systemupdate.in/a/)" in out


def test_discover_filters_vague_and_duplicates():
    from sysupdate.research import discover
    fake = {"how to fix iphone": ["how to fix iphone error 4013", "how to fix iphone not working properly",
                                  "iphone 17 pro review"]}
    got = discover.new_topics([{"topic": "How to fix iPhone error 4013 restore", "platform": "apple"}],
                              suggest_fn=lambda q, r: fake.get(q, ["iphone keeps crashing after update"]))
    topics = [t["topic"] for t in got]
    assert "How to fix iphone keeps crashing after update" in topics
    assert not any("properly" in t or "review" in t or "4013" in t for t in topics)


def test_winre_dism_online_is_flagged():
    from sysupdate.quality import reality
    md = ("## If Windows won't start\n\nBoot from the installation USB and open Command Prompt.\n\n"
          "Run `DISM /Online /Cleanup-Image /RestoreHealth`.\n\n## Sources\n")
    assert any("DISM /Online" in i for i in reality.check(md, "How to fix error 0x8007000d", ""))
    ok = md.replace("DISM /Online", "DISM /Image:C:\\")
    assert not reality.check(ok, "How to fix error 0x8007000d", "")


def test_ai_label_written(tmp_path):
    from PIL import Image
    from sysupdate.publish import images
    p = tmp_path / "x.jpg"
    Image.new("RGB", (1600, 900), (40, 90, 160)).save(p)
    images.add_badge(str(p))
    x = Image.open(p).info.get("xmp") or b""
    assert b"trainedAlgorithmicMedia" in (x if isinstance(x, bytes) else x.encode())


def test_vendored_content_quality():
    from sysupdate.quality.vendor.content_quality import analyse
    good = ("Microsoft released KB5050094 on January 28, 2026 for Windows 11 24H2. It fixes error 0x8007000d "
            "in Windows Update and raises the build to 26100.3037. ") * 20
    assert analyse(good)["overall_quality"] >= 65


def test_us_focus_drops_non_us_stories():
    from sysupdate.research.screen import rule_reject
    assert rule_reject("Samsung Galaxy S27 India launch date and price") == "non-us"
    assert rule_reject("Jio users report network outage") == "non-us"
    assert rule_reject("Verizon outage hits iPhone users") is None
    assert rule_reject("Jio users report network outage", region="india") != "non-us"


def test_title_card(tmp_path):
    from PIL import Image
    from sysupdate.publish import images
    out = tmp_path / "card.jpg"
    images.title_card("How to Fix Windows Update Error 0x8007000d", "windows", "howto", str(out))
    im = Image.open(out)
    assert im.size == (1600, 900)
    assert b"trainedAlgorithmicMedia" not in (im.info.get("xmp") or b"")   # not AI, not labelled AI
    assert not images.python_checks(str(out))                                # passes blank/blur checks
    assert images._card_label("iPhone Wi-Fi Calling not working", "apple", "howto")[0].startswith("IPHONE")


def test_cloudflare_provider(monkeypatch, tmp_path):
    import base64, io
    from PIL import Image
    from sysupdate.publish import images
    buf = io.BytesIO()
    Image.new("RGB", (1024, 1024), (90, 120, 160)).save(buf, "JPEG")

    class R:
        status_code = 200
        text = ""
        def json(self):
            return {"success": True, "result": {"image": base64.b64encode(buf.getvalue()).decode()}}

    seen = {}
    monkeypatch.setenv("CF_ACCOUNT_ID", "acc")
    monkeypatch.setenv("CF_API_TOKEN", "tok")
    monkeypatch.setattr(images.requests, "post", lambda url, **k: seen.update(url=url, k=k) or R())
    cfg = type("C", (), {"images": {"flux_steps": 8}, "root": tmp_path})()
    path, err = images._cloudflare(cfg, "a laptop on a desk", str(tmp_path / "raw.jpg"))
    assert err is None and "flux-2-klein-4b" in seen["url"]                     # FLUX.2 first, multipart
    assert seen["k"]["files"]["width"] == (None, "1536") and "prompt" in seen["k"]["files"]
    cfg.images["cf_model"] = "@cf/black-forest-labs/flux-1-schnell"
    path, err = images._cloudflare(cfg, "a laptop on a desk", str(tmp_path / "raw.jpg"))
    assert err is None and "flux-1-schnell" in seen["url"] and seen["k"]["json"]["steps"] == 8

    class Quota(R):
        status_code = 429
        text = "you have used up your daily free allocation of 10,000 neurons"
    urls = []
    monkeypatch.setattr(images.requests, "post", lambda url, **k: urls.append(url) or Quota())
    cfg.images.pop("cf_model")
    assert images._cloudflare(cfg, "x", str(tmp_path / "r.jpg"))[0] is None and len(urls) == 1
    assert images._cloudflare(cfg, "x", str(tmp_path / "r2.jpg"))[0] is None and len(urls) == 1
    images.clean_image(path, str(tmp_path / "out.jpg"), crop=0.0)
    assert Image.open(tmp_path / "out.jpg").size == (1600, 900)
    assert "cloudflare" in images.available_providers(type("C", (), {"images": {"provider": "gflow",
                                                                                  "fallback": ["cloudflare"]},
                                                                      "gflow_cmd": "/nope"})())


def test_cloudflare_budget_reserves_neurons_before_request(monkeypatch, tmp_path):
    import base64, io
    from PIL import Image
    from sysupdate.publish import images
    buf = io.BytesIO()
    Image.new("RGB", (1024, 1024), (90, 120, 160)).save(buf, "JPEG")

    class Response:
        status_code = 200
        text = ""
        def json(self):
            return {"result": {"image": base64.b64encode(buf.getvalue()).decode()}}

    calls = []
    monkeypatch.setenv("CF_ACCOUNT_ID", "acc")
    monkeypatch.setenv("CF_API_TOKEN", "tok")
    monkeypatch.setattr(images, "CF_DAILY_BUDGET_NEURONS", 212)
    monkeypatch.setattr(images.requests, "post", lambda url, **kwargs: calls.append(url) or Response())
    cfg = type("C", (), {"images": {}, "root": tmp_path})()

    assert images._cloudflare(cfg, "a laptop", str(tmp_path / "first.jpg"))[0]
    assert images._cloudflare(cfg, "a phone", str(tmp_path / "second.jpg"))[0] is None
    assert len(calls) == 1
    state = __import__("json").loads((tmp_path / images.CF_USAGE_FILE).read_text(encoding="utf-8"))
    assert state["reserved_neurons"] == 212


def test_groq_daily_limit_skips_waiting(monkeypatch):
    """A per-day 429 must mark the key as done and fall back / stop without sleeping."""
    import types
    import groq
    from sysupdate import llm as llm_mod

    class Resp:
        status_code = 429
        headers = {"retry-after": "3000"}
        request = None

    def boom(*a, **k):
        raise groq.RateLimitError("Rate limit reached ... tokens per day (TPD): Limit 200000", response=Resp(),
                                  body=None)

    calls = []

    class FakeGroq:
        def __init__(self, api_key, max_retries=0):
            self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self.create))
        def create(self, model, **k):
            calls.append(model)
            if model == "big":
                boom()
            msg = types.SimpleNamespace(content="ok")
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)], usage=None)

    monkeypatch.setattr(groq, "Groq", FakeGroq)
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("slept")))
    cfg = types.SimpleNamespace(groq_keys=["k1", "k2"], groq_model="big", groq_light_model="small",
                                writer="groq", critic="groq")
    client = llm_mod.LLM(cfg)
    assert client.complete("s", "u", role="light") == "ok"                      # light model works
    try:
        client.complete("s", "u", role="writer")
        raise AssertionError("expected DailyLimit")
    except llm_mod.DailyLimit as e:
        assert "daily limit reached" in str(e)
    assert calls.count("big") == 2                                               # each key tried once


def test_vision_zoom_catches_bezel_letters_and_abstract(tmp_path):
    from PIL import Image
    from sysupdate.publish import images
    p = tmp_path / "x.jpg"
    Image.new("RGB", (1600, 900), (60, 80, 120)).save(p)

    class V:
        def __init__(self, first, zoom):
            self.first, self.zoom, self.calls = first, zoom, 0
        def vision_json(self, prompt, path):
            self.calls += 1
            return self.zoom if "zoomed-in crop" in prompt else self.first

    v = V({}, {"letters": True, "what": "KI on the bezel"})
    assert any("zoom" in x for x in images.vision_check(v, str(p), "a monitor")) and v.calls == 2
    assert not (tmp_path / "x.jpg.zoom.jpg").exists()
    v = V({"not_a_photo": True}, {"letters": False})
    assert images.vision_check(v, str(p), "x") == ["abstract, not a photo"] and v.calls == 1
    assert images.vision_check(V({}, {"letters": False}), str(p), "x") == []


def test_zoom_ignores_plain_key_legends():
    from sysupdate.publish.images import _ONLY_KEYS
    assert _ONLY_KEYS("Single letter key legends like A, S, D on the keyboard keys")
    assert not _ONLY_KEYS("a small brand logo on the bottom bezel, plus keyboard keys")


def test_telegram_share_skips_without_token_and_posts_with_token(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from sysupdate.publish import telegram

    cfg = SimpleNamespace(telegram={"enabled": True, "chat_id": "-1003940676601"})
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    assert telegram.share_post(cfg, title="Test Post", url="https://systemupdate.in/test/") is False

    calls = []

    class Resp:
        ok = True
        status_code = 200
        text = "{}"

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return Resp()

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "dummy-token")
    monkeypatch.setattr(telegram.requests, "post", fake_post)
    img = tmp_path / "hero.jpg"
    img.write_bytes(b"fakejpg")
    assert telegram.share_post(cfg, title="A & B", url="https://systemupdate.in/a/",
                               summary="Quick summary", image_path=str(img)) is True
    assert calls[-1][0].endswith("/sendPhoto")
    assert calls[-1][1]["data"]["chat_id"] == "-1003940676601"
    assert "A &amp; B" in calls[-1][1]["data"]["caption"]

    assert telegram.share_post(cfg, title="No Image", url="https://systemupdate.in/b/") is True
    assert calls[-1][0].endswith("/sendMessage")
    assert calls[-1][1]["json"]["chat_id"] == "-1003940676601"


def test_wordpress_retries_and_falls_back_to_ipv4_on_unreachable(monkeypatch, tmp_path):
    import errno
    import socket
    from types import SimpleNamespace
    import requests
    import urllib3.util.connection as urllib3_conn
    from sysupdate.publish.wordpress import WordPress

    cfg = SimpleNamespace(
        site_url="https://systemupdate.in",
        api_url="https://systemupdate.in/wp-json/wp/v2",
        wp_user="u",
        wp_app_password="p",
        require_wordpress=lambda: None,
    )
    wp = WordPress(cfg)
    families_seen = []

    class Resp:
        status_code = 200
        text = "{}"
        content = b'{"id": 4152, "status": "publish"}'

        @staticmethod
        def json():
            return {"id": 4152, "status": "publish"}

    def fake_request(method, url, **kwargs):
        families_seen.append(urllib3_conn.allowed_gai_family())
        if len(families_seen) == 1:
            raise requests.exceptions.ConnectionError(
                OSError(errno.ENETUNREACH, "Network is unreachable")
            )
        return Resp()

    monkeypatch.setattr(wp.session, "request", fake_request)
    monkeypatch.setattr("sysupdate.publish.wordpress.time.sleep", lambda s: None)
    data = wp.get_post(4152, edit=True)
    assert data["id"] == 4152
    assert wp._force_ipv4 is True
    assert families_seen[-1] == socket.AF_INET


def test_pipeline_still_on_site_ignores_transient_connection_error(tmp_path):
    import logging
    from types import SimpleNamespace
    import requests
    from sysupdate.modes.pipeline import Pipeline

    p = Pipeline.__new__(Pipeline)
    p.log = logging.getLogger("test_still_on_site")
    p.wp = SimpleNamespace(
        get_post=lambda wp_id, edit=False: (_ for _ in ()).throw(
            requests.exceptions.ConnectionError("Network is unreachable")
        )
    )
    assert p._still_on_site({"wordpress_id": 4152, "status": "published"}) is True
