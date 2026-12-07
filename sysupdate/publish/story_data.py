"""Web Stories editor JSON (story_data) and font metrics, moved from webstory_publisher.py.

The Web Stories plugin needs this JSON next to the AMP HTML so the story stays editable.
"""

from typing import List


class StoryData:
    def __init__(self, wp):
        self.wp = wp
        self.fonts_api = f"{wp.cfg.site_url}/wp-json/web-stories/v1/fonts"
        self._font_cache = {}
    def _fetch_font(self, family: str, fallback: dict) -> dict:
        """
        Fetch exact font definition from the Web Stories plugin font API.
        Returns the plugin's own font object (with correct metrics) so that
        text elements don't shift position when edited in the editor.
        Falls back to the hardcoded definition if the API call fails.
        """
        if family in self._font_cache:
            return self._font_cache[family]

        try:
            r = self.wp.session.get(self.fonts_api,
                
                params={"search": family, "per_page": 5},
                timeout=10,
            )
            if r.status_code == 200:
                fonts = r.json()
                for f in fonts:
                    if f.get("family", "").lower() == family.lower():
                        self._font_cache[family] = f
                        pass
                        return f
        except Exception as e:
            pass

        # API failed — use hardcoded fallback
        pass
        self._font_cache[family] = fallback
        return fallback

    # Saira Semi Condensed — used for headlines (h2), matches site font
    _SAIRA_FONT = {
        "family": "Saira Semi Condensed",
        "service": "fonts.google.com",
        "weights": [100, 200, 300, 400, 500, 600, 700, 800, 900],
        "styles": ["regular"],
        "variants": [
            [0, 100], [0, 200], [0, 300], [0, 400],
            [0, 500], [0, 600], [0, 700], [0, 800], [0, 900],
        ],
        "fallbacks": ["Arial Narrow", "Arial", "sans-serif"],
        "metrics": {
            "upm": 1000, "asc": 1050, "des": -300,
            "tAsc": 900,  "tDes": -250, "tLGap": 0,
            "wAsc": 1050, "wDes": 300,
            "xH": 520, "capH": 710,
            "yMin": -300, "yMax": 1100,
            "hAsc": 1050, "hDes": -300, "lGap": 0,
        },
    }

    # Roboto — used for body/paragraph text
    _ROBOTO_FONT = {
        "family": "Roboto",
        "service": "fonts.google.com",
        "weights": [100, 300, 400, 500, 700, 900],
        "styles": ["italic", "regular"],
        "variants": [
            [0, 100], [1, 100],
            [0, 300], [1, 300],
            [0, 400], [1, 400],
            [0, 500], [1, 500],
            [0, 700], [1, 700],
            [0, 900], [1, 900],
        ],
        "fallbacks": ["Arial", "sans-serif"],
        "metrics": {
            "upm": 2048, "asc": 1900, "des": -500,
            "tAsc": 1536, "tDes": -512, "tLGap": 0,
            "wAsc": 1946, "wDes": 512,
            "xH": 1082, "capH": 1456,
            "yMin": -555, "yMax": 2163,
            "hAsc": 1900, "hDes": -500, "lGap": 0,
        },
    }

    def _generate_story_data(self, slides: List[dict], media_items: List[dict]) -> dict:
        """Build the Web Stories editor JSON (story_data) for all slides."""
        import uuid

        # Fetch exact font definitions from the plugin — prevents position shift on edit
        saira = self._fetch_font("Saira Semi Condensed", self._SAIRA_FONT)
        roboto = self._fetch_font("Roboto", self._ROBOTO_FONT)

        pages = []
        for i, slide in enumerate(slides):
            media    = media_items[i] if i < len(media_items) else {"url": "", "id": 0, "alt": ""}
            img_url  = media["url"]
            media_id = media["id"]
            headline = slide.get("headline", "")
            body     = slide.get("body", "")
            alt      = media.get("alt", headline)

            bg_id       = str(uuid.uuid4())
            headline_id = str(uuid.uuid4())
            body_id     = str(uuid.uuid4())
            page_id     = str(uuid.uuid4())

            # Image resource — editor needs sizes + poster to reload image on edit
            img_resource = {
                "type": "image",
                "mimeType": "image/jpeg",
                "src": img_url,
                "width": 1080,
                "height": 1920,
                "alt": alt,
                "poster": img_url,
                "isExternal": False,
                "needsProxy": False,
                "sizes": {
                    "full": {
                        "source_url": img_url,
                        "width": 1080,
                        "height": 1920,
                        "mime_type": "image/jpeg",
                    }
                },
            }
            if media_id:
                img_resource["id"]       = media_id
                img_resource["posterId"] = media_id

            elements = [
                # Background image — full bleed portrait
                {
                    "id": bg_id,
                    "type": "image",
                    "x": 0, "y": 0,
                    "width": 412, "height": 732,
                    "rotationAngle": 0,
                    "isBackground": True,
                    "scale": 100,
                    "focalX": 50, "focalY": 50,
                    "opacity": 100,
                    "flip": {"vertical": False, "horizontal": False},
                    "mask": {"type": "rectangle"},
                    "border": None,
                    "borderRadius": None,
                    "link": {"url": "", "desc": "", "needsProxy": False},
                    "resource": img_resource,
                },
                # Headline — Saira Semi Condensed (site heading font)
                # Canvas = 412×732. Bottom safe zone ~100px (progress bar).
                # Safe content area: y 0–632. Headline sits at y=432.
                {
                    "id": headline_id,
                    "type": "text",
                    "x": 20, "y": 432,
                    "width": 372, "height": 120,
                    "rotationAngle": 0,
                    "opacity": 100,
                    "content": f'<span style="font-weight: 700; color: #ffffff">{self._esc(headline)}</span>',
                    "fontSize": 34,
                    "font": saira,
                    "lineHeight": 1.2,
                    "textAlign": "left",
                    "padding": {
                        "vertical": 8, "horizontal": 12,
                        "locked": False, "hasHiddenPadding": False,
                    },
                    "backgroundTextMode": "NONE",
                    "tagName": "h2",
                    "color": {"color": {"r": 255, "g": 255, "b": 255}},
                    "border": None,
                    "borderRadius": None,
                    "flip": {"vertical": False, "horizontal": False},
                },
                # Body — Roboto. Sits at y=560, ends at y=632 (right at safe zone boundary)
                {
                    "id": body_id,
                    "type": "text",
                    "x": 20, "y": 560,
                    "width": 372, "height": 72,
                    "rotationAngle": 0,
                    "opacity": 100,
                    "content": f'<span style="color: rgba(255,255,255,0.88)">{self._esc(body)}</span>',
                    "fontSize": 17,
                    "font": roboto,
                    "lineHeight": 1.5,
                    "textAlign": "left",
                    "padding": {
                        "vertical": 4, "horizontal": 12,
                        "locked": False, "hasHiddenPadding": False,
                    },
                    "backgroundTextMode": "NONE",
                    "tagName": "p",
                    "color": {"color": {"r": 215, "g": 215, "b": 215}},
                    "border": None,
                    "borderRadius": None,
                    "flip": {"vertical": False, "horizontal": False},
                },
            ]

            pages.append({
                "id": page_id,
                "backgroundColor": {"color": {"r": 17, "g": 17, "b": 17}},
                "elements": elements,
                "animations": [],
                "overlay": None,
                "backgroundOverlay": None,
                "type": "page",
                "autoAdvanceDuration": 7,
            })

        return {
            "version": 36,
            "pages": pages,
            "autoAdvance": True,
            "defaultPageDuration": 7,
            "currentStoryStyles": {"colors": []},
            "backgroundAudio": {"resource": None, "loop": True, "volume": 0},
            "metadata": {"publisher": "System Update"},
        }

    @staticmethod
    def _esc(text: str) -> str:
        return (text
                .replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
                .replace('"', "&quot;"))
