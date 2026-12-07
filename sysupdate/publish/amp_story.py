#!/usr/bin/env python3
"""
AMP Web Story HTML builder (moved from webstory_builder.py).
Clean, modern, minimal design with strong text contrast for Google ranking
"""

from typing import List, Dict

PUBLISHER      = "System Update"
PUBLISHER_LOGO = "https://systemupdate.in/wp-content/uploads/2026/03/cropped-s.png"
SITE_URL       = "https://systemupdate.in"

AMP_BOILERPLATE = (
    "body{-webkit-animation:-amp-start 8s steps(1,end) 0s 1 normal both;"
    "-moz-animation:-amp-start 8s steps(1,end) 0s 1 normal both;"
    "-ms-animation:-amp-start 8s steps(1,end) 0s 1 normal both;"
    "animation:-amp-start 8s steps(1,end) 0s 1 normal both}"
    "@-webkit-keyframes -amp-start{from{visibility:hidden}to{visibility:visible}}"
    "@-moz-keyframes -amp-start{from{visibility:hidden}to{visibility:visible}}"
    "@-ms-keyframes -amp-start{from{visibility:hidden}to{visibility:visible}}"
    "@keyframes -amp-start{from{visibility:hidden}to{visibility:visible}}"
)

AMP_BOILERPLATE_NOSCRIPT = (
    "body{-webkit-animation:none;-moz-animation:none;-ms-animation:none;animation:none}"
)

# Clean, modern CSS — frosted card at bottom, minimal brand bar at top
CUSTOM_CSS = """
  * { box-sizing: border-box; margin: 0; padding: 0; }

  amp-story {
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto,
                 'Helvetica Neue', Arial, sans-serif;
  }

  /* ── Top brand bar ── */
  .brand-bar {
    position: absolute;
    top: 0; left: 0; right: 0;
    padding: 18px 20px 14px;
    display: flex;
    align-items: center;
    gap: 8px;
    background: linear-gradient(to bottom, rgba(0,0,0,0.55) 0%, transparent 100%);
    z-index: 2;
  }
  .brand-dot {
    width: 8px; height: 8px;
    border-radius: 50%;
    background: #3B82F6;
    flex-shrink: 0;
  }
  .brand-name {
    font-size: 11px;
    font-weight: 700;
    color: rgba(255,255,255,0.9);
    letter-spacing: 1.5px;
    text-transform: uppercase;
  }
  .slide-counter {
    margin-left: auto;
    font-size: 11px;
    color: rgba(255,255,255,0.6);
    letter-spacing: 0.5px;
  }

  /* ── Bottom frosted card ── */
  .card {
    position: absolute;
    bottom: 0; left: 0; right: 0;
    padding: 20px 22px 110px; /* 110px bottom = safe zone for progress bar */
    background: rgba(10, 10, 15, 0.82);
    backdrop-filter: blur(12px);
    -webkit-backdrop-filter: blur(12px);
    border-top: 1px solid rgba(255,255,255,0.08);
  }

  /* ── Cover card (larger) ── */
  .card-cover {
    padding: 24px 22px 110px;
    background: rgba(8, 8, 12, 0.88);
  }

  .category-tag {
    display: inline-block;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1.5px;
    text-transform: uppercase;
    color: #3B82F6;
    margin-bottom: 10px;
  }

  .headline {
    font-size: 28px;
    font-weight: 800;
    color: #FFFFFF;
    line-height: 1.25;
    letter-spacing: -0.3px;
    margin-bottom: 10px;
  }

  .headline-cover {
    font-size: 32px;
    letter-spacing: -0.5px;
    margin-bottom: 12px;
  }

  .body-text {
    font-size: 15px;
    font-weight: 400;
    color: rgba(255,255,255,0.72);
    line-height: 1.55;
  }

  .divider {
    width: 32px;
    height: 2px;
    background: #3B82F6;
    border-radius: 2px;
    margin-bottom: 14px;
  }

  /* ── CTA slide ── */
  .cta-card {
    padding: 32px 22px 48px;
    background: rgba(8, 8, 40, 0.92);
  }
  .cta-label {
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 2px;
    text-transform: uppercase;
    color: #3B82F6;
    margin-bottom: 12px;
  }
  .cta-headline {
    font-size: 30px;
    font-weight: 800;
    color: #FFFFFF;
    line-height: 1.2;
    margin-bottom: 18px;
  }
  .cta-btn {
    display: inline-block;
    padding: 12px 22px;
    background: #3B82F6;
    border-radius: 8px;
    font-size: 14px;
    font-weight: 700;
    color: #fff;
    letter-spacing: 0.3px;
  }
"""


class WebStoryBuilder:
    """Build clean, modern AMP Web Story HTML"""

    def build(
        self,
        title: str,
        slides: List[Dict],
        image_urls: List[str],
        canonical_url: str = "",
        article_url: str = "",
        category: str = "Tech Update",
    ) -> str:
        canonical = canonical_url or SITE_URL
        poster    = image_urls[0] if image_urls else PUBLISHER_LOGO
        pages_html = self._build_pages(slides, image_urls, article_url, category)

        return f"""<!DOCTYPE html>
<html amp lang="en">
<head>
  <meta charset="utf-8">
  <script async src="https://cdn.ampproject.org/v0.js"></script>
  <script async custom-element="amp-story"
    src="https://cdn.ampproject.org/v0/amp-story-1.0.js"></script>
  <link rel="canonical" href="{canonical}">
  <meta name="viewport" content="width=device-width,minimum-scale=1,initial-scale=1">
  <style amp-boilerplate>{AMP_BOILERPLATE}</style>
  <noscript><style amp-boilerplate>{AMP_BOILERPLATE_NOSCRIPT}</style></noscript>
  <title>{self._esc(title)}</title>
  <style amp-custom>{CUSTOM_CSS}</style>
</head>
<body>
  <amp-story
    standalone
    title="{self._esc(title)}"
    publisher="{PUBLISHER}"
    publisher-logo-src="{PUBLISHER_LOGO}"
    poster-portrait-src="{poster}">

{pages_html}
  </amp-story>
</body>
</html>"""

    # ------------------------------------------------------------------

    def _build_pages(self, slides, image_urls, article_url, category):
        content_slides = slides[:-1]  # all except last
        cta_slide      = slides[-1]   # last = CTA
        total_content  = len(content_slides)
        parts          = []

        for i, slide in enumerate(content_slides):
            img      = image_urls[i] if i < len(image_urls) else PUBLISHER_LOGO
            headline = self._esc(slide.get("headline", ""))
            body     = self._esc(slide.get("body", ""))
            page_id  = "cover" if i == 0 else f"slide-{i}"
            counter  = f"{i + 1}/{total_content}"
            is_cover = (i == 0)

            card_class    = "card card-cover" if is_cover else "card"
            headline_class = "headline headline-cover" if is_cover else "headline"

            parts.append(f"""    <amp-story-page id="{page_id}" auto-advance-after="7s">
      <amp-story-grid-layer template="fill">
        <amp-img src="{img}" width="720" height="1280" layout="fill"
          alt="{headline}"></amp-img>
      </amp-story-grid-layer>
      <amp-story-grid-layer template="vertical">
        <div class="brand-bar">
          <div class="brand-dot"></div>
          <span class="brand-name">{PUBLISHER}</span>
          <span class="slide-counter">{counter}</span>
        </div>
        <div style="flex:1"></div>
        <div class="{card_class}">
          <div class="category-tag">{self._esc(category)}</div>
          <div class="divider"></div>
          <h2 class="{headline_class}">{headline}</h2>
          <p class="body-text">{body}</p>
        </div>
      </amp-story-grid-layer>
    </amp-story-page>""")

        # CTA slide
        cta_img  = image_urls[-1] if image_urls else PUBLISHER_LOGO
        cta_head = self._esc(cta_slide.get("headline", "Read the full story"))
        cta_body = self._esc(cta_slide.get("body", f"Full article on {PUBLISHER}"))

        attachment = ""
        if article_url:
            attachment = (
                f'\n      <amp-story-page-attachment layout="nodisplay" '
                f'href="{article_url}" cta-text="Read Full Article">'
                f'</amp-story-page-attachment>'
            )

        parts.append(f"""    <amp-story-page id="cta" auto-advance-after="8s">
      <amp-story-grid-layer template="fill">
        <amp-img src="{cta_img}" width="720" height="1280" layout="fill"
          alt="{cta_head}"></amp-img>
      </amp-story-grid-layer>
      <amp-story-grid-layer template="vertical">
        <div class="brand-bar">
          <div class="brand-dot"></div>
          <span class="brand-name">{PUBLISHER}</span>
        </div>
        <div style="flex:1"></div>
        <div class="card cta-card">
          <div class="cta-label">Full Story</div>
          <h2 class="cta-headline">{cta_head}</h2>
          <p class="body-text" style="margin-bottom:20px">{cta_body}</p>
          <div class="cta-btn">Read on systemupdate.in →</div>
        </div>
      </amp-story-grid-layer>{attachment}
    </amp-story-page>""")

        return "\n".join(parts)

    @staticmethod
    def _esc(text: str) -> str:
        return (text
                .replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
                .replace('"', "&quot;"))
