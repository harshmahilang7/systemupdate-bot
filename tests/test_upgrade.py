"""Tests for the Dec 2026 upgrade: SEO fields, style detector, reality checks, images, screening."""

import random
from types import SimpleNamespace

import pytest

from sysupdate.publish import images
from sysupdate.quality import humanize, reality
from sysupdate.research.screen import rule_reject
from sysupdate.write import seo_meta


# ---------------------------------------------------------------- SEO fields

@pytest.mark.parametrize("focus,why", [
    ("samsung expands one", "stray"),           # cut-off title prefix ("one" is fine, but ends oddly)
    ("snap s specs", "stray letter"),
    ("ifixit teardown reveals", "cut-off headline"),
    ("cisa adds three new exploited vulnerabilities", "headline"),
    ("windows", "too short"),
])
def test_bad_focus_catches_title_fragments(focus, why):
    assert seo_meta.bad_focus(focus)


def test_good_focus_passes():
    assert seo_meta.bad_focus("windows 11 kb5051987 install error", "How to fix Windows 11 KB5051987 install error") == ""
    assert seo_meta.bad_focus("1password backend breach", "1Password backend breach exposes source code") == ""


def test_check_flags_the_live_site_problems():
    p = seo_meta.check("CISA Known Exploited Vulnerabilities Catalog Update...",
                       "cisa known exploited vulnerabilities catalog update adds three high-risk KEV entries. "
                       "Find out which flaws were added, their impact, and steps to protect",
                       "cisa known exploited vulnerabilities catalog")
    text = " ".join(p)
    assert "lowercase" in text and "full sentence" in text and "'...'" in text
    assert any("first person" in x for x in seo_meta.check(
        "iPhone 18 Pro Teardown Shows Variable Aperture Camera",
        "I break down the iPhone 18 Pro teardown and explain the new variable aperture and why the "
        "repair score fell to four out of ten.", "iphone 18 pro teardown"))


def test_check_accepts_good_values():
    assert seo_meta.check("Windows 11 KB5051987 Install Error: Steps to Fix It",
                          "Windows 11 KB5051987 install error 0x800f0922 stops the update at 35%. These steps "
                          "clear the update cache and get the patch installed.",
                          "windows 11 kb5051987 install error") == []
    assert not seo_meta.check("iFixit Teardown iPhone 18 Pro Shows Variable Aperture",
                              "iFixit took apart the iPhone 18 Pro and its teardown shows a variable aperture "
                              "camera that lowers the repair score for owners.", "ifixit teardown iphone 18 pro")


def test_trim_never_uses_ellipsis_or_cuts_sentences():
    t = seo_meta.trim_title("iFixit Teardown Reveals iPhone 18 Pro's Variable Aperture and Repair Concerns - 2026")
    assert len(t) <= 60 and "..." not in t and not t.endswith(("and", "-"))
    d = seo_meta.trim_description("First sentence is here and it is long enough to matter for readers who "
                                  "search. Second sentence keeps going with more detail about the update "
                                  "rollout. Third one would be too much.")
    assert d.endswith(".") and len(d) <= 158 and "Third" not in d


def test_clean_and_casing():
    assert seo_meta.clean("Impact &amp; steps...") == "Impact and steps"
    assert seo_meta.natural_case("ios 27 bug") == "iOS 27 bug"
    assert seo_meta.special_case("the 7-zip rce flaw", "7-Zip fixes RCE flaw") == "the 7-Zip RCE flaw"
    assert seo_meta.lowercase_brands("Microsoft said that microsoft removes wsus") == ["microsoft", "wsus"]


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)

    def json(self, *a, **k):
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def test_build_retries_with_feedback_then_succeeds():
    bad = {"focus_keyword": "ios 27 bug", "meta_title": "ios 27 bug...", "meta_description": "short."}
    good = {"focus_keyword": "ios 27 bug",
            "meta_title": "iOS 27 Bug Freezes iPhones: What to Do Now",
            "meta_description": "An iOS 27 bug freezes some iPhones on a black screen after the update. "
                                "Here is how to restart the phone and install Apple's fix."}
    out = seo_meta.build(FakeLLM([bad, good]), title="iOS 27 Bug Freezes iPhones", focus="ios 27 bug",
                         summary="")
    assert out["problems"] == [] and out["meta_title"].startswith("iOS 27 Bug")


def test_build_falls_back_without_model():
    out = seo_meta.build(FakeLLM([RuntimeError("down")]), title="Chrome 140 Update Fixes Zero-Day Exploited in Attacks",
                         focus="", summary="Google released Chrome 140 to fix a zero-day that attackers already "
                                           "use. The update reaches Windows, Mac and Linux over the coming days.")
    assert out["meta_title"] and out["meta_description"].endswith(".")
    assert "..." not in out["meta_title"]


# ---------------------------------------------------------------- style

AI_TEXT = """## What changed

Additionally, this update is a game-changer for users. Moreover, it offers a seamless experience.
The update brings robust security. The update also helps you unlock new features. The update is crucial.
The update arrives now. Furthermore, whether you're a beginner or a pro, it's worth noting that the
landscape has changed (SecurityWeek, The Hacker News). Overall, the update is pivotal for everyone.
"""

HUMAN_TEXT = """## What changed

Microsoft shipped KB5051987 on Tuesday. It fixes the Start menu crash that hit some PCs after the
January update, and it closes two security holes that attackers were already using.

If your PC restarted into a black screen last week, this is the patch you want. Install it from
Settings > Windows Update; it needs one restart. Microsoft says the rollout reaches every supported
Windows 11 PC within a few days, so a missing patch today does not mean your PC was skipped.
"""


def test_style_detector_separates_ai_from_human():
    a, h = humanize.analyze(AI_TEXT), humanize.analyze(HUMAN_TEXT)
    assert a["score"] > 35 and a["sections"]
    assert h["score"] < 15 and not h["sections"]


def test_strip_source_citations_keeps_acronyms():
    md = "The attackers stole tokens (SecurityWeek, The Hacker News). Turn on MFA (multi-factor) now (Digital Trends)."
    out = humanize.strip_source_citations(md, ["SecurityWeek", "The Hacker News", "Digital Trends"])
    assert "(SecurityWeek" not in out and "(Digital Trends)" not in out and "(multi-factor)" in out


# ---------------------------------------------------------------- reality

def test_reality_catches_the_iphone_18_article():
    md = ("Remove the two pentalobe screws next to the Lightning port. For US office users, enable BitLocker "
          "and Intune remote-wipe policies. Check Apple's iOS 18.3 release notes.")
    issues = reality.check(md, "iFixit Teardown Reveals iPhone 18 Pro's Variable Aperture")
    joined = " ".join(issues)
    assert "Lightning" in joined and "desktop-only" in joined and "iOS 18.3" in joined


def test_reality_quiet_on_windows_article():
    assert reality.check("Run sfc /scannow in Command Prompt.", "Fix Windows 11 KB5051987 install error") == []


def test_rumor_status():
    brief = SimpleNamespace(official_count=0, topic="iPhone 18 Pro could get a variable aperture",
                            sources=[{"title": "Leak: iPhone 18 Pro renders"}], source_texts=["A tipster says..."])
    assert reality.rumor_status(brief)["rumor"]
    brief.official_count = 1
    assert not reality.rumor_status(brief)["rumor"]
    assert reality.hedged("iPhone 18 Pro reportedly gets a variable aperture")


def test_screen_rejects_rumors_and_hobby_posts():
    assert rule_reject("Galaxy S27 Ultra leaked in new renders") == "rumor"
    assert rule_reject("DIY Nixie-Inspired ESP32 Clock Shows Time") == "off-niche"
    assert rule_reject("Microsoft confirms leak of customer data") is None
    assert rule_reject("Galaxy S27 Ultra leaked in new renders", allow_rumors=True) is None


# ---------------------------------------------------------------- images

def test_sanitize_removes_products_and_brands():
    p = images.sanitize("Close-up of the Apple iPhone 18 Pro next to a Samsung Galaxy S27 Ultra showing the "
                        "Windows 11 KB5051987 update screen with logo")
    low = p.lower()
    for word in ("iphone", "galaxy", "samsung", "apple", "windows", "kb5051987", "logo"):
        assert word not in low
    assert "smartphone" in low


def _noise_image(path, seed):
    from PIL import Image, ImageDraw
    rnd = random.Random(seed)
    im = Image.new("RGB", (1920, 1080), (rnd.randint(0, 255), 90, 140))
    d = ImageDraw.Draw(im)
    for _ in range(400):
        x, y = rnd.randint(0, 1900), rnd.randint(0, 1060)
        d.rectangle((x, y, x + rnd.randint(5, 120), y + rnd.randint(5, 120)),
                    fill=(rnd.randint(0, 255), rnd.randint(0, 255), rnd.randint(0, 255)))
    im.save(path)


def test_clean_badge_and_checks(tmp_path):
    from PIL import Image
    raw, out = tmp_path / "raw.png", tmp_path / "out.jpg"
    _noise_image(raw, 1)
    images.clean_image(str(raw), str(out))
    assert Image.open(out).size == (1600, 900)
    assert images.python_checks(str(out)) == []
    h = images.dhash(str(out))
    images.add_badge(str(out))
    assert "near-duplicate" in " ".join(images.python_checks(str(out), [h]))
    blank = tmp_path / "blank.png"
    Image.new("RGB", (1600, 900), (200, 200, 200)).save(blank)
    assert any("blank" in x for x in images.python_checks(str(blank)))


def test_hd_providers_and_9b_budget(monkeypatch, tmp_path):
    import base64
    import io
    import sys
    from types import ModuleType
    from PIL import Image

    monkeypatch.setenv("CF_ACCOUNT_ID", "acc")
    monkeypatch.setenv("CF_API_TOKEN", "tok")
    monkeypatch.setenv("NVIDIA_API_KEY", "nv-tok")
    monkeypatch.setattr(images, "_hf_gradio_ready", lambda: True)
    cfg = SimpleNamespace(
        images={"provider": "zimage", "fallback": ["cloudflare", "qwen", "nvidia"]},
        gflow_cmd="/nope",
        root=tmp_path,
    )
    assert images.available_providers(cfg) == ["zimage", "cloudflare", "qwen", "nvidia"]
    assert images._cf_neuron_reservation(images.CF_HERO_MODEL, cfg) > images._cf_neuron_reservation(images.CF_MODEL, cfg)

    src_png = tmp_path / "gradio_out.png"
    _noise_image(src_png, 7)

    seen_calls = []

    class FakeClient:
        def __init__(self, space, token=None):
            self.space = space
        def predict(self, *args, api_name=None):
            seen_calls.append((self.space, api_name, args))
            if self.space == images.ZIMAGE_SPACE:
                return ([{"image": {"path": str(src_png)}}], "seed")
            return str(src_png)

    fake_gc = ModuleType("gradio_client")
    fake_gc.Client = FakeClient
    monkeypatch.setitem(sys.modules, "gradio_client", fake_gc)

    p1, e1 = images._zimage(cfg, "Clean laptop on matte desk", str(tmp_path / "z.png"))
    assert e1 is None and p1 and seen_calls[-1][0] == images.ZIMAGE_SPACE and seen_calls[-1][1] == "/generate"

    p2, e2 = images._qwen(cfg, "Server rack in cool blue light", str(tmp_path / "q.png"))
    assert e2 is None and p2 and seen_calls[-1][0] == images.QWEN_SPACE and seen_calls[-1][1] == "/infer"

    buf = io.BytesIO()
    Image.new("RGB", (1344, 768), (50, 90, 120)).save(buf, "PNG")

    class NVResp:
        status_code = 200
        text = ""
        def json(self):
            return {"artifacts": [{"base64": base64.b64encode(buf.getvalue()).decode()}]}

    monkeypatch.setattr(images.requests, "post", lambda url, **k: NVResp())
    p3, e3 = images._nvidia(cfg, "Smartphone on wooden desk", str(tmp_path / "nv.png"))
    assert e3 is None and p3 and (tmp_path / "nv.png").exists()
