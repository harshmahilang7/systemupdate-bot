"""Article images: planned from the article, generated, cleaned, checked, then branded.

1. Plan   - the model writes one prompt per image role from the article (hero, concept, context).
            sanitize() then removes brand and model names: an image model asked for an
            "iPhone 18 Pro" invents a phone that does not exist, which readers notice. Images show
            generic devices and concepts instead; the article text names the product.
2. Make   - Hugging Face Z-Image-Turbo (primary) + Cloudflare Workers AI FLUX.2 / Qwen / NVIDIA NIM
            fallbacks by default, with a conservative daily neuron budget. Set images.provider in settings.json.
3. Clean  - a thin strip is cropped from the right and bottom edge (where generators put their
            visible mark), the image is cut to 16:9 and saved at 1600x900 as a fresh JPEG.
4. Check  - Python: size, not blank, not blurry, not a near-copy of another image.
            Groq vision model: no readable text, logos, watermarks, branded or invented products,
            deformed hands/devices, and it matches the prompt. A failed image is regenerated once
            with a stricter prompt; if it fails again it is not used.
5. Brand  - "systemupdate.in" badge in the bottom-right corner.

If no image passes, the pipeline keeps the article as a draft (images.require_for_live).
"""

import hashlib
import html as html_lib
import importlib.util
import io
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests

from .. import log

STYLE = ("Photorealistic editorial photograph for a technology news site, sharp focus, "
         "one single 16:9 wide frame (not a collage, grid, split screen or multiple panels). "
         "Absolutely no text, no letters, no numbers, no logos, no brand marks, no watermarks, "
         "and no readable screens or fake app interfaces.")
STRICT = (" Keep any screen dark or showing pure abstract soft light waves. Plain unbranded devices. "
          "Simple clear subject matching the headline; side or angled perspective so no screen text or logo shows.")

VISUAL_THEMES = [
    ("dark_indigo", "Deep midnight indigo and cobalt-blue studio ambient rim light on a clean dark tabletop (subtle editorial tech mood)"),
    ("daylight_oak", "Crisp bright morning daylight from a window across matte pale oak wood and brushed aluminum"),
    ("charcoal_studio", "Matte charcoal studio surface with crisp directional softbox lighting and clean neutral contrast"),
    ("warm_sandstone", "Warm architectural studio light over textured sandstone and slate props with soft shadows"),
    ("datacenter_cyan", "Clean architectural glass and brushed steel background with subtle cool teal ambient reflections"),
    ("slate_flatlay", "Clean overhead three-quarter studio lighting over matte dark slate stone with neat cable organization"),
]

# Diverse topic-specific physical subjects (no repetitive laptop-on-desk scenes across unrelated topics)
TOPIC_SCENES = {
    "cpu_silicon": {
        "hero": "macro editorial shot of a gold-pinned desktop processor resting beside an open motherboard socket and metallic VRM heatsink fins",
        "concept": "close-up of a precision copper heat-pipe cooling block and anodized motherboard capacitors",
        "context": "clean computer hardware test bench with thermal paste tube, processor tray, and cooling fan",
    },
    "storage_nvme": {
        "hero": "sleek bare M.2 NVMe solid-state drive circuit module beside an anodized black ribbed heatsink and precision screwdriver on an anti-static mat",
        "concept": "compact dual-bay aluminum NAS enclosure and brushed metal external SSD drive with braided cable",
        "context": "organized storage workbench showing microSD cards, an M.2 enclosure, and matte USB-C data cable",
    },
    "gpu_gaming": {
        "hero": "three-quarter view of a matte triple-fan graphics card cooling shroud resting on a sleek test bench beside copper heatpipes",
        "concept": "clean anodized wireless game controller beside an ultra-wide monitor edge with subtle soft ambient backlight",
        "context": "modern studio workstation showing a compact mechanical keyboard and curved display frame from the side",
    },
    "security_cve": {
        "hero": "anodized metal USB-C hardware security key beside dark fiber-optic patch cables inside a glass server corridor",
        "concept": "clean enterprise network rack patch panel with neat teal optical cables and matte steel latch",
        "context": "frosted glass office security console with a glowing dark privacy filter and smartcard reader",
    },
    "network_cloud": {
        "hero": "matte-black multi-antenna mesh wireless router beside neat braided Ethernet cables on a floating architectural shelf",
        "concept": "bright aisle of clean brushed aluminum server racks inside a modern data center",
        "context": "compact dual-port fiber gateway hub and coaxial surge protector neatly mounted on a wall panel",
    },
    "windows_desktop": {
        "hero": "angled over-the-shoulder view of a minimalist frameless desktop monitor displaying soft abstract blue light waves beside a custom mechanical keyboard",
        "concept": "brushed aluminum mini-PC workstation with a matte metal USB recovery flash drive plugged into the front port",
        "context": "bright studio dual-monitor workstation back profile with sculpted ergonomic mouse and desk lamp",
    },
    "browser_web": {
        "hero": "sleek slate tabletop with a modern wireless trackpad, matte ergonomic mouse, and angled thin laptop showing pure soft abstract light",
        "concept": "macro detail of a glass prism refracting light next to an unbranded tablet with a sliding privacy camera cover",
        "context": "clean modern study setup with headphones resting beside an angled external display",
    },
    "mobile_power": {
        "hero": "compact matte GaN multi-port wall charger and neatly coiled braided USB-C cable beside a clean magnetic charging puck",
        "concept": "side-edge macro of a brushed titanium device frame and precision speaker grilles without full body or camera array",
        "context": "tidy bedside architectural tray with sleek wireless charging stand and matte power bank",
    },
    "linux_dev": {
        "hero": "compact anodized aluminum developer workstation node stacked beside split ergonomic keycaps and coiled aviator cable",
        "concept": "single-board computer anodized cooling case with brass standoffs and ribbon connector on an ESD mat",
        "context": "clean industrial studio setup with side-angled tall monitor and matte wireless trackball",
    },
    "apple_mac": {
        "hero": "sleek edge-profile aluminum desktop tower and wireless trackpad on a clean minimalist studio desk with ambient backlighting",
        "concept": "anodized Thunderbolt desk dock with braided cable next to closed clam-shell aluminum laptop edges",
        "context": "architectural creative studio desk with studio monitors, matte metal stand, and soft indirect glow",
    },
    "general": {
        "hero": "sleek unbranded mini-PC workstation, mechanical keyboard, and soft abstract ambient display in clean framing",
        "concept": "macro detail of precision brushed aluminum casing, copper heatpipes, and modern optical ports",
        "context": "clean modern architectural desk with an unbranded tablet stand and matte desk lamp",
    },
}

SCENES = {
    "windows": TOPIC_SCENES["windows_desktop"]["hero"],
    "android": TOPIC_SCENES["mobile_power"]["hero"],
    "apple": TOPIC_SCENES["apple_mac"]["hero"],
    "mac": TOPIC_SCENES["apple_mac"]["hero"],
    "security": TOPIC_SCENES["security_cve"]["hero"],
    "browser": TOPIC_SCENES["browser_web"]["hero"],
    "linux": TOPIC_SCENES["linux_dev"]["hero"],
    "office": TOPIC_SCENES["windows_desktop"]["context"],
    "hardware": TOPIC_SCENES["cpu_silicon"]["hero"],
    "general": TOPIC_SCENES["general"]["hero"],
}
ROLES = [
    ("hero", "Editorial hero photograph illustrating {topic}: {scene}. Styling: {theme}. "
             "Frame the complete subject cleanly with breathing room around all edges (no cropped devices). Mood: {mood}."),
    ("concept", "Editorial close-up photograph for {topic}: {concept_scene}. Styling: {theme}. "
                "Crisp macro detail and shallow depth of field."),
    ("context", "Clean secondary workspace photograph for {topic}: {context_scene}. Styling: {theme}. "
                "Natural composition with zero cropped hardware edges and zero hands/faces."),
]
MOODS = {"howto": "calm problem-solving", "news": "timely and informative", "explainer": "clear and curious",
         "comparison": "balanced, crisp side-by-side layout", "roundup": "organized and bright",
         "guide": "comprehensive and trustworthy"}

_TOPIC_KEYWORDS = [
    ("cpu_silicon", re.compile(r"\b(?:cpu|processor|popcnt|sse4|chip|silicon|ryzen|core\s*ultra|snapdragon|npu|intel|amd|winpopbit|thermal)\b", re.I)),
    ("storage_nvme", re.compile(r"\b(?:nvme|ssd|scsi|hard\s*drive|disk|storage|partition|bitlocker|nas|backup)\b", re.I)),
    ("gpu_gaming", re.compile(r"\b(?:gpu|graphics|rtx|radeon|geforce|gaming|frame\s*rate|fps|xbox|playstation|ps5|switch|steam\s*deck|rog\s*ally|monitor)\b", re.I)),
    ("security_cve", re.compile(r"\b(?:cve|security|breach|ransomware|malware|phish|zero[- ]day|exploit|vulnerability|firewall|vpn|password|2fa|passkey|cisa)\b", re.I)),
    ("network_cloud", re.compile(r"\b(?:wi-?fi|router|dns|ethernet|network|cloud|server|outage|latency|fiber|mesh|bluetooth)\b", re.I)),
    ("browser_web", re.compile(r"\b(?:chrome|firefox|edge|safari|browser|extension|cookie|privacy|sync)\b", re.I)),
    ("mobile_power", re.compile(r"\b(?:battery|charg(?:er|ing)|usb-?c|mag?safe|qi2|iphone|ipad|galaxy|pixel|android|ios|wearable)\b", re.I)),
    ("linux_dev", re.compile(r"\b(?:linux|ubuntu|kernel|terminal|bash|cli|python|docker|git|phoronix|open[- ]source)\b", re.I)),
    ("apple_mac", re.compile(r"\b(?:macbook|macos|imac|mac\s+mini|mac\s+studio|finder|apple\s+silicon)\b", re.I)),
    ("windows_desktop", re.compile(r"\b(?:windows|kb\d{5,8}|start\s*menu|taskbar|explorer|registry|bsod|defender|winpe|winre|copilot)\b", re.I)),
]

# Generalised named product extraction across phones, laptops, chips, GPUs, consoles and OS versions
_PRODUCT_PATTERNS = [
    ("hardware", re.compile(r"\b((?:Apple\s+)?iPhone\s+\d{1,2}[a-z]?(?:\s+(?:Pro\s+Max|Pro|Plus|Mini|Air|Ultra|e))?)\b", re.I)),
    ("hardware", re.compile(r"\b((?:Apple\s+)?iPad\s+(?:Pro|Air|Mini|\d+)(?:\s+M\d)?)\b", re.I)),
    ("hardware", re.compile(r"\b((?:Apple\s+)?MacBook\s+(?:Pro|Air)(?:\s+\d{2})?(?:\s+M\d)?|Mac\s+(?:Studio|Mini)|iMac(?:\s+M\d)?)\b", re.I)),
    ("hardware", re.compile(r"\b((?:Samsung\s+)?Galaxy\s+(?:S|Z\s*Fold|Z\s*Flip|A|Tab)\s*\d{1,2}[a-z]?(?:\s+(?:Ultra|Plus|FE|Edge))?)\b", re.I)),
    ("hardware", re.compile(r"\b((?:Google\s+)?Pixel\s+\d{1,2}[a-z]?(?:\s+(?:Pro\s+XL|Pro\s+Fold|Pro|Fold|a))?)\b", re.I)),
    ("hardware", re.compile(r"\b(OnePlus\s+\d{1,2}[RT]?|Xiaomi\s+\d{1,2}(?:\s+(?:Ultra|Pro))?|Nothing\s+Phone\s+\(\d\w*\))\b", re.I)),
    ("hardware", re.compile(r"\b((?:Microsoft\s+)?Surface\s+(?:Pro|Laptop|Go|Studio)(?:\s+\d+)?)\b", re.I)),
    ("hardware", re.compile(r"\b(Nintendo\s+Switch(?:\s+2)?|PlayStation\s+\d|PS5(?:\s+Pro)?|Xbox\s+Series\s+[XS]|Steam\s+Deck(?:\s+OLED)?|ROG\s+Ally(?:\s+X)?)\b", re.I)),
    ("hardware", re.compile(r"\b((?:NVIDIA\s+)?(?:GeForce\s+)?RTX\s+\d{4}(?:\s+(?:Ti\s+SUPER|Ti|SUPER))?|(?:AMD\s+)?(?:Radeon\s+)?RX\s+\d{4}(?:\s+(?:XTX|XT))?)\b", re.I)),
    ("hardware", re.compile(r"\b((?:AMD\s+)?Ryzen\s+(?:\d\s+)?\d{4}\w*|(?:Intel\s+)?Core\s+Ultra\s+\d\s+\d{3}\w*|Qualcomm\s+Snapdragon\s+\d\s*(?:Elite|Gen\s*\d)?|Apple\s+M\d(?:\s+(?:Pro|Max|Ultra))?|Raspberry\s+Pi\s+\d)\b", re.I)),
    ("software", re.compile(r"\b(Windows\s+(?:11|10)(?:\s+(?:Start\s+Menu|Taskbar|File\s+Explorer|\d{2}H\d))?|macOS\s+[A-Z][a-z]+|Android\s+\d{2}|iOS\s+\d{2}|One\s+UI\s+\d(?:\.\d)?)\b", re.I)),
]

_REAL_IMG_DOMAINS = (
    "apple.com", "blogs.windows.com", "news.samsung.com", "blog.google",
    "developer.apple.com", "microsoft.com", "intel.com", "amd.com", "nvidia.com",
    "ubuntu.com", "blog.mozilla.org", "android-developers.googleblog.com",
)
_BAD_PRESS_IMG = re.compile(r"logo|favicon|avatar|icon|sprite|placeholder|default[-_]?(?:social|og|share)|\.svg(?:$|\?)", re.I)
_ALLOWED_WIKI_LICENSE = re.compile(r"^(?:cc0|public\s+domain|pd[- ]|cc[- ]by(?:[- ]sa)?\s*[0-9.]+)", re.I)
_BLOCKED_WIKI_LICENSE = re.compile(r"\b(?:nc|nd|non[- ]?commercial|fair\s*use|copyrighted|all\s+rights\s+reserved)\b", re.I)
_WIKI_UA = {"User-Agent": "SystemUpdateBot/2.0 (https://systemupdate.in; editorial@systemupdate.in)"}


def extract_product_focus(title: str, topic: str = "") -> dict | None:
    """Identify a specific named hardware device/chip or OS release in the title/topic."""
    text = f"{title or ''} {topic or ''}".strip()
    for kind, pat in _PRODUCT_PATTERNS:
        m = pat.search(text)
        if m:
            name = re.sub(r"\s+", " ", m.group(1)).strip()
            tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9]+", name) if len(t) >= 1]
            # Strict identifier tokens (numbers or model codes like s25, rtx, m4, ps5)
            model_tokens = [t for t in tokens if any(c.isdigit() for c in t) or t in ("pro", "ultra", "fold", "flip", "mini", "air", "max", "oled")]
            return {"name": name, "kind": kind, "tokens": tokens, "model_tokens": model_tokens}
    return None


def _pick_topic_key(title: str, topic: str, platform: str) -> str:
    blob = f"{title or ''} {topic or ''} {platform or ''}"
    for key, pat in _TOPIC_KEYWORDS:
        if pat.search(blob):
            return key
    fallback_map = {
        "windows": "windows_desktop", "security": "security_cve", "browser": "browser_web",
        "linux": "linux_dev", "apple": "apple_mac", "mac": "apple_mac",
        "android": "mobile_power", "hardware": "cpu_silicon", "office": "windows_desktop",
    }
    return fallback_map.get((platform or "").lower(), "general")


def _pick_theme(slug: str, role: str) -> tuple[str, str]:
    role_offset = {"hero": 0, "concept": 2, "context": 4}.get(role, 0)
    digest = int(hashlib.sha256((slug or role or "default").encode("utf-8")).hexdigest()[:8], 16)
    return VISUAL_THEMES[(digest + role_offset) % len(VISUAL_THEMES)]

# Brand and product names that make image models invent products, logos or fake UI.
GENERIC = [
    (r"\b(?:apple\s+)?iphone(?:\s+\d+[a-z]?)?(?:\s+(?:pro|max|plus|mini|air|ultra|e))*\b", "a modern smartphone"),
    (r"\b(?:samsung\s+)?galaxy(?:\s+[a-z]?\d+[a-z]?)?(?:\s+(?:ultra|plus|fe|edge|fold\d*|flip\d*))*\b",
     "a modern smartphone"),
    (r"\b(?:google\s+)?pixel(?:\s+\d+[a-z]?)?(?:\s+(?:pro|xl|fold|a))*\b", "a modern smartphone"),
    (r"\b(?:apple\s+)?ipad(?:\s+(?:pro|air|mini))?\b", "a tablet"),
    (r"\b(?:apple\s+)?(?:macbook(?:\s+(?:pro|air))?|imac|mac mini|mac studio)\b", "a thin aluminium laptop"),
    (r"\b(?:microsoft\s+)?surface(?:\s+(?:pro|laptop|go))?(?:\s+\d+)?\b", "a laptop"),
    (r"\b(?:apple watch|galaxy watch|pixel watch|airpods|galaxy buds)(?:\s+(?:pro|ultra|series\s+\d+|\d+))*\b",
     "a small wearable device"),
    (r"\b(?:xbox|playstation|ps5|nintendo switch|steam deck|rog ally)\b", "a game controller"),
    (r"\b(?:rtx|gtx|radeon)\s*\d*\b", "a graphics card"),
    (r"\b(?:windows|macos|ios|ipados|android|one ui|chromeos|linux|ubuntu)(?:\s+\d+(?:\.\d+)?)?\b", ""),
    (r"\b(?:apple|samsung|google|microsoft|nvidia|intel|amd|meta|openai|cisco|1password|mozilla|"
     r"firefox|chrome|microsoft edge|whatsapp|youtube|gmail|outlook|microsoft teams|onedrive|copilot|siri|"
     r"gemini)\b", ""),
    (r"\b(?:kb\d{5,8}|cve-\d{4}-\d{3,7}|0x[0-9a-f]{6,8})\b", ""),
    (r"\blogos?\b", ""), (r"\b(?:screenshot|interface|ui|app screen|text|caption|headline|title)s?\b", ""),
]

PLAN_SYSTEM = """You plan the images for one article on a tech news site. Return JSON:
{"images": [{"role": "hero|concept|context", "prompt": "...", "alt": "..."}]}
Prompt rules (an image model will draw exactly what you write):
- Describe a realistic editorial photograph: subject, physical environment, lighting style, camera angle. 25-60 words.
- NEVER name a brand, product, model, app, operating system or company. Say "a modern smartphone",
  "a desktop monitor", "a processor chip", "an NVMe solid-state drive", "a server rack", "a wireless router".
- If UNVERIFIED HARDWARE is flagged, NEVER ask for a whole smartphone, tablet or branded laptop body/back
  (AI draws outdated models). Show ONLY precision hardware internals, processor chips, metal edges, or glass optics.
- Avoid repeating "silver laptop on a wooden desk": match the actual topic (CPU/motherboard macro for CPU fixes,
  M.2 NVMe drive for storage, fiber patch panel for security, desktop monitor + mechanical keyboard for Windows,
  GaN charger/USB-C for power) and follow the assigned VISUAL THEME for each slot so images vary across articles.
- Vary camera framing across slots (e.g. wide studio desk shot, tight component macro, overhead slate flat-lay, server corridor).
- Never ask for screens with readable text, logos, charts or UI. Screens stay dark or glow with smooth abstract waves.
- No faces or close-up hands; keep main subjects complete inside the frame. Real objects only: never 3D shapes or collages.
Alt rules: describe what the image shows in plain words (8-16 words), connecting clearly to the topic
(e.g. "Close-up of a desktop processor next to a motherboard socket during a compatibility upgrade")."""


def sanitize(prompt: str) -> str:
    """Replace brand/product names with generic words and drop words that invite text or logos."""
    p = " " + (prompt or "") + " "
    for pat, rep in GENERIC:
        p = re.sub(pat, rep, p, flags=re.I)
    # image models can't write real text: screens never "show" errors, commands, dialogs or code
    p = re.sub(r"[\"'`][^\"'`]{2,80}[\"'`]", " ", p)                        # quoted text
    p = re.sub(r"(?<!\w)(?:/\w[\w:.-]*|0x[0-9a-f]{3,}|[A-Z]{2,}[-_]?\d+\w*|\w+\.(?:exe|dll|log|wim|cab))", " ", p,
               flags=re.I)                                                    # commands, codes, files
    p = re.sub(r"\b(screen|monitor|display|laptop screen|phone screen)\s+(?:that\s+)?(?:showing|displaying|"
               r"with|reading|filled with)\b[^,.;]{0,80}", r"\1 glowing softly with abstract color", p, flags=re.I)
    p = re.sub(r"\b(?:an?\s+)?(?:error\s+(?:dialog|message|pop-?up|window|screen|code)|command(?:\s+(?:line|prompt"
               r"|window))?|terminal(?:\s+window)?|code\s+on\s+(?:the\s+)?screen|progress\s+bar\s+with\s+text|"
               r"dialog\s+box|notification|pop-?up)\b", "a softly glowing screen", p, flags=re.I)
    p = re.sub(r"(softly glowing screen|abstract color)\s+(?:reading|showing|displaying|that says|saying)\b"
               r"[^,.;]{0,60}", r"\1", p, flags=re.I)
    p = re.sub(r"[\"'`]{2}", " ", p)
    p = re.sub(r"\b(a [a-z ]{3,30}?)(?:\s+(?:and|next to|beside)\s+\1)+\b", r"\1", p)
    p = re.sub(r"\b(\w+)\s+\1\b", r"\1", p)                     # "update update"
    p = re.sub(r"\b(a|an|the)\s+(a|an)\s+", r"\2 ", p, flags=re.I)
    p = re.sub(r"\s+([,.;:])", r"\1", p)
    p = re.sub(r"\s{2,}", " ", p).strip(" ,.;")
    p = re.sub(r"(?:\s+(?:with|and|of|the|a|an|showing|on))+$", "", p, flags=re.I)
    return p


def plan_prompts(llm, *, title, summary, topic, platform, article_type, count, rumor=False,
                 slug="", unverified_hardware=False) -> list:
    """[{role, prompt, alt, strict_device}] - light-model planned when available, diverse topic templates otherwise."""
    topic_key = _pick_topic_key(title, topic, platform)
    t_scenes = TOPIC_SCENES.get(topic_key, TOPIC_SCENES["general"])
    hero_theme = _pick_theme(slug or topic, "hero")[1]
    concept_theme = _pick_theme(slug or topic, "concept")[1]
    context_theme = _pick_theme(slug or topic, "context")[1]
    plans = []
    if llm is not None:
        user_prompt = (
            f"ARTICLE TITLE: {title}\nTOPIC: {topic}\nTOPIC CATEGORY: {topic_key}\nPLATFORM: {platform}\n"
            f"VISUAL THEME FOR HERO: {hero_theme}\n"
            f"VISUAL THEME FOR CONCEPT: {concept_theme}\n"
            f"VISUAL THEME FOR CONTEXT: {context_theme}\n"
            f"{'UNVERIFIED HARDWARE OR RUMOR: show NO full phone/laptop body or camera array; show silicon chip, brushed metal edge or studio optics only.' if (rumor or unverified_hardware) else ''}\n"
            f"SUMMARY: {summary[:1200]}\nIMAGES NEEDED: {count} "
            f"(roles in order: {', '.join(r for r, _ in ROLES[:count])})"
        )
        try:
            try:
                data = llm.json(PLAN_SYSTEM, user_prompt, max_tokens=900, temperature=0.5, role="light")
            except TypeError:
                data = llm.json(PLAN_SYSTEM, user_prompt, max_tokens=900, temperature=0.5)
            for item in data.get("images", [])[:count]:
                if item.get("prompt") and item.get("role") in {r for r, _ in ROLES}:
                    plans.append({"role": item["role"], "prompt": item["prompt"],
                                  "alt": re.sub(r"\s+", " ", item.get("alt") or "").strip()[:125]})
        except Exception as e:
            log.get().info(f"    Image planning fell back to templates ({str(e)[:80]})")
    have = {p["role"] for p in plans}
    for role, tmpl in ROLES[:count]:
        if role not in have:
            _, theme_desc = _pick_theme(slug or topic, role)
            scene_text = (
                "tight macro studio photograph of an optical glass lens chamfer and gold-plated silicon chip edge (no whole phone or screen)"
                if (role == "hero" and (rumor or unverified_hardware))
                else t_scenes["hero"]
            )
            plans.append({
                "role": role,
                "prompt": tmpl.format(
                    topic=topic,
                    scene=scene_text,
                    concept_scene=t_scenes["concept"],
                    context_scene=t_scenes["context"],
                    theme=theme_desc,
                    mood=MOODS.get(article_type, "clear"),
                ),
                "alt": f"{title}" if role == "hero" else f"Illustration for {topic}",
            })
    order = [r for r, _ in ROLES]
    plans.sort(key=lambda p: order.index(p["role"]))
    for p in plans:
        theme_name, theme_desc = _pick_theme(slug or topic, p["role"])
        p["prompt"] = sanitize(p["prompt"]) + " " + STYLE
        p["theme"] = theme_name
        p["strict_device"] = bool(rumor or unverified_hardware)
        if not p["alt"]:
            p["alt"] = title if p["role"] == "hero" else f"Illustration for {topic}"
    return plans[:count]


def _extract_og_image(html_text: str) -> str:
    for pat in (
        r'<meta[^>]+property=["\']og:image(?::secure_url)?["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image(?::secure_url)?["\']',
        r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
    ):
        m = re.search(pat, html_text, re.I)
        if m:
            return html_lib.unescape(m.group(1)).strip()
    return ""


def _download_real_image(url: str, raw_path: str, headers: dict | None = None) -> tuple[bool, int, int]:
    from PIL import Image
    try:
        r = requests.get(url, headers=headers or {}, timeout=25)
    except requests.RequestException:
        return False, 0, 0
    if r.status_code != 200 or len(r.content) < 15_000:
        return False, 0, 0
    ctype = (r.headers.get("content-type") or "").lower()
    if ctype and not ctype.startswith("image/") or "svg" in ctype:
        return False, 0, 0
    try:
        with Image.open(io.BytesIO(r.content)) as im:
            im = im.convert("RGB")
            w, h = im.size
            if w < 850 or h < 450 or (w / max(1, h)) < 1.1:
                return False, w, h
            im.save(raw_path, "PNG")
        return True, w, h
    except Exception:
        return False, 0, 0


def _official_press_photo(source_urls, raw_path: str) -> tuple[str | None, str]:
    """Fetch official og:image only from allowlisted vendor newsroom/blog domains."""
    for u in source_urls or ():
        host = (urlparse(u).hostname or "").lower()
        if not any(host == d or host.endswith("." + d) for d in _REAL_IMG_DOMAINS):
            continue
        try:
            r = requests.get(u, headers={"User-Agent": "SystemUpdateBot/2.0"}, timeout=15)
        except requests.RequestException:
            continue
        if r.status_code != 200:
            continue
        img_url = _extract_og_image(r.text)
        if not img_url or not img_url.startswith(("http://", "https://")) or _BAD_PRESS_IMG.search(img_url):
            continue
        ok, _, _ = _download_real_image(img_url, raw_path, headers={"User-Agent": "SystemUpdateBot/2.0"})
        if ok:
            return raw_path, f"Official announcement visual ({host})"
    return None, ""


def _wiki_tokens_match(product: dict, hay: str) -> bool:
    low = hay.lower()
    if not product:
        return False
    # Primary family token (e.g. "iphone", "galaxy", "pixel", "rtx", "switch") + all strict model tokens must match
    for tok in product["model_tokens"]:
        if not re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", low):
            return False
    # Require brand/line stem too
    stem = product["tokens"][0]
    if stem in ("apple", "samsung", "google", "microsoft", "nvidia", "amd", "intel") and len(product["tokens"]) > 1:
        stem = product["tokens"][1]
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(stem)}(?![a-z0-9])", low))


def _wikimedia_product_photo(product: dict, raw_path: str) -> tuple[str | None, str]:
    """Find a verified CC0 / Public Domain / CC-BY landscape photo on Wikimedia Commons."""
    if not product or product.get("kind") != "hardware":
        return None, ""
    try:
        r = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrnamespace": "6",
                "gsrsearch": f'"{product["name"]}"',
                "gsrlimit": "8",
                "prop": "imageinfo",
                "iiprop": "url|size|mime|extmetadata",
                "iiurlwidth": "1800",
            },
            headers=_WIKI_UA,
            timeout=15,
        )
    except requests.RequestException:
        return None, ""
    if r.status_code != 200:
        return None, ""
    pages = (r.json().get("query") or {}).get("pages") or {}
    for page in pages.values():
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        if info.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
            continue
        if (info.get("width") or 0) < 1000 or (info.get("height") or 0) < 500:
            continue
        meta = info.get("extmetadata") or {}
        lic = re.sub(r"<[^>]+>", "", (meta.get("LicenseShortName") or {}).get("value", "")).strip()
        if not lic or _BLOCKED_WIKI_LICENSE.search(lic) or not _ALLOWED_WIKI_LICENSE.search(lic):
            continue
        desc = re.sub(r"<[^>]+>", " ", (meta.get("ImageDescription") or {}).get("value", ""))
        hay = f"{page.get('title', '')} {desc}"
        if not _wiki_tokens_match(product, hay):
            continue
        dl_url = info.get("thumburl") or info.get("url")
        if not dl_url:
            continue
        ok, _, _ = _download_real_image(dl_url, raw_path, headers=_WIKI_UA)
        if ok:
            artist = re.sub(r"<[^>]+>", "", (meta.get("Artist") or {}).get("value", "")).strip()
            artist = re.sub(r"\s+", " ", artist)[:60]
            credit = f"Photo: {artist} ({lic}) via Wikimedia Commons" if artist else f"Photo ({lic}) via Wikimedia Commons"
            return raw_path, credit
    return None, ""


# ---------------------------------------------------------------------------- providers

def gflow_path(cfg) -> str:
    candidates = [cfg.gflow_cmd, shutil.which("gflow"), shutil.which("gflow.exe"),
                  str(Path.home() / ".local" / "bin" / "gflow.exe"), str(Path.home() / ".local" / "bin" / "gflow")]
    return next((c for c in candidates if c and Path(c).exists()), "")


def higgsfield_path() -> str:
    return os.getenv("HIGGSFIELD_CMD") or shutil.which("higgsfield") or shutil.which("higgsfield.cmd") or ""


_GFLOW_WAF_BLOCKED = False
_GFLOW_LAST_CALL_TS = 0.0
_GFLOW_PROJECT_CACHE: dict[str, str] = {}
_GFLOW_WAF_TOKENS = ("WafRejectionError", "PUBLIC_ERROR_UNUSUAL_ACTIVITY", "account-safety")


def _gflow_has_display() -> bool:
    return sys.platform != "linux" or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _gflow_env() -> dict[str, str]:
    env = {
        **os.environ,
        "GFLOW_CLI_EXIT_CODES": "2",
        "GFLOW_CLI_WIRE_READS": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    env.setdefault("GFLOW_CLI_JITTER_RANGE", "10-30")
    if _gflow_has_display():
        env["GFLOW_CLI_BROWSER_VISIBILITY"] = "headed"
    return env


def _gflow_vis_args() -> list[str]:
    return ["--browser-visibility", "headed"] if _gflow_has_display() else []


def _mark_gflow_waf_hit() -> None:
    global _GFLOW_WAF_BLOCKED
    _GFLOW_WAF_BLOCKED = True
    try:
        marker = Path("/tmp/gflow_waf_hit")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("waf_403\n", encoding="utf-8")
    except Exception:
        pass


def _pick_gflow_project(cmd: str, profile: str, env: dict[str, str]) -> str:
    key = profile or "default"
    if key in _GFLOW_PROJECT_CACHE:
        return _GFLOW_PROJECT_CACHE[key]
    pid = ""
    try:
        lst_args = [cmd, "project", "list", "--limit", "5", "--json"]
        if profile:
            lst_args.extend(["--profile", profile])
        res = subprocess.run(lst_args, capture_output=True, text=True, timeout=20, env=env,
                             encoding="utf-8", errors="replace")
        if res.returncode == 0 and res.stdout:
            data = json.loads(res.stdout)
            for pr in data.get("projects") or []:
                cand = str(pr.get("project_id") or "").strip()
                if cand:
                    pid = cand
                    break
    except Exception:
        pass
    _GFLOW_PROJECT_CACHE[key] = pid
    return pid


def _gflow(cfg, prompt: str, raw_path: str):
    global _GFLOW_LAST_CALL_TS
    if _GFLOW_WAF_BLOCKED:
        return None, "gflow paused after WAF refusal (cooldown active)"
    cmd = gflow_path(cfg)
    if not cmd:
        return None, "gflow-cli not found (install: uv tool install gflow-cli)"
    if _GFLOW_LAST_CALL_TS > 0:
        elapsed = time.monotonic() - _GFLOW_LAST_CALL_TS
        gap = random.uniform(8.0, 14.0)
        if elapsed < gap:
            time.sleep(gap - elapsed)
    env = _gflow_env()
    vis_args = _gflow_vis_args()
    project_id = _pick_gflow_project(cmd, cfg.gflow_profile, env)
    args = [cmd, "image", "t2i", prompt, "--aspect", "16:9", "--model", cfg.images.get("gflow_model", "nano2"),
            "--count", "1", *vis_args, "--out-file", raw_path, "--json"]
    if cfg.gflow_profile:
        args += ["--profile", cfg.gflow_profile]
    if project_id:
        args += ["--project", project_id]
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=600, env=env,
                             encoding="utf-8", errors="replace")
    except (subprocess.TimeoutExpired, OSError) as e:
        return None, f"gflow: {e}"
    finally:
        _GFLOW_LAST_CALL_TS = time.monotonic()
    combined = (res.stdout or "") + "\n" + (res.stderr or "")
    if res.returncode == 10 or any(tok in combined for tok in _GFLOW_WAF_TOKENS):
        _mark_gflow_waf_hit()
        return None, "gflow WAF refusal (paused cleanly for cooldown)"
    if res.returncode == 3:
        return None, "gflow: not signed in to Google Flow (run: gflow auth login)"
    if res.returncode != 0 or not Path(raw_path).exists():
        tail = (res.stderr or res.stdout or "").strip().splitlines()[-1:] or [""]
        return None, f"gflow exit {res.returncode}: {tail[0][:200]}"
    return raw_path, None


def _higgsfield(cfg, prompt: str, raw_path: str):
    cli = higgsfield_path()
    if not cli:
        return None, "Higgsfield CLI not found"
    try:
        res = subprocess.run([cli, "generate", "create", "gpt_image_2", "--prompt", prompt, "--aspect_ratio", "16:9",
                              "--resolution", "1k", "--quality", cfg.images.get("quality", "low"), "--wait"],
                             capture_output=True, text=True, timeout=420)
    except (subprocess.TimeoutExpired, OSError) as e:
        return None, str(e)
    if res.returncode != 0:
        return None, (res.stderr or res.stdout).strip()[:200]
    m = re.search(r"https?://\S+?\.(?:png|jpe?g|webp)", res.stdout, re.I) or \
        re.search(r"https?://\S*(?:higgsfield|cloudfront)\S*", res.stdout, re.I)
    if not m:
        return None, "no image URL in CLI output"
    try:
        Path(raw_path).write_bytes(requests.get(m.group(0).rstrip(").,\"'"), timeout=60).content)
        return raw_path, None
    except Exception as e:
        return None, str(e)


CF_MODEL = "@cf/black-forest-labs/flux-2-klein-4b"     # FLUX.2: sharper, native 16:9, ~156 neurons/image
CF_HERO_MODEL = "@cf/black-forest-labs/flux-2-klein-9b" # FLUX.2 9B: higher fidelity for hero slot
CF_FALLBACK = "@cf/black-forest-labs/flux-1-schnell"   # square only, ~96 neurons/image
CF_SIZE = (1536, 864)                                  # multiples of 16; 6 tiles of 512
CF_DAILY_BUDGET_NEURONS = 9_200                        # reserve 800/day for other account usage
CF_USAGE_FILE = "cloudflare-image-usage.json"
ZIMAGE_SPACE = "Tongyi-MAI/Z-Image-Turbo"
QWEN_SPACE = "Qwen/Qwen-Image-2512"
NVIDIA_FLUX_URL = "https://integrate.api.nvidia.com/v1/genai/black-forest-labs/flux.1-dev"


def cloudflare_ready() -> bool:
    return bool(os.getenv("CF_ACCOUNT_ID", "").strip() and os.getenv("CF_API_TOKEN", "").strip())


def _cf_prompt(prompt: str) -> str:
    return ("Wide shot from a slight distance, the whole subject fully visible and centered vertically, "
            "nothing cut off. " + prompt + " Plain unbranded surfaces with no lettering anywhere; edge-to-edge "
            "screens with no bezel logo and no taskbar. Shallow depth of field: keyboards, bezels and small "
            "parts softly out of focus.")[:2000]


def _cf_neuron_reservation(model: str, cfg) -> int:
    """Reserve above published per-model estimates before each billable request."""
    images = cfg.images
    if "flux-2-klein-9b" in model:
        w, h = images.get("flux2_size", CF_SIZE)
        # Published Cloudflare pricing: 1,363.64 neurons first MP + 181.82 per extra MP
        mp = max(1.0, (w * h) / 1_000_000.0)
        estimate = 1363.64 + max(0.0, mp - 1.0) * 181.82
    elif "flux-2" in model:
        w, h = images.get("flux2_size", CF_SIZE)
        estimate = math.ceil(w / 512) * math.ceil(h / 512) * 26.05
    elif "flux-1" in model:
        estimate = 4.8 + 9.6 * int(images.get("flux_steps", 8))
    elif "phoenix" in model or "lucid-origin" in model:
        w, h = images.get("leonardo_size", (1024, 576))
        tiles = math.ceil(w / 512) * math.ceil(h / 512)
        if "phoenix" in model:
            estimate = tiles * 530 + int(images.get("leonardo_steps", 25)) * 10
        else:
            estimate = tiles * 636 + int(images.get("leonardo_steps", 20)) * 12
    else:
        return CF_DAILY_BUDGET_NEURONS
    return math.ceil(estimate * 1.35)


def _cf_usage_state(cfg, logger):
    path = Path(cfg.root) / CF_USAGE_FILE
    today = datetime.now(timezone.utc).date().isoformat()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        state = {}
    except (OSError, json.JSONDecodeError) as e:
        logger.info(f"  Cloudflare images skipped: usage ledger cannot be read ({e})")
        return path, None
    if not isinstance(state, dict):
        logger.info("  Cloudflare images skipped: usage ledger has an invalid format")
        return path, None
    if state.get("utc_date") != today:
        state = {"utc_date": today, "reserved_neurons": 0, "blocked": False}
    used = state.get("reserved_neurons", 0)
    if type(used) is not int or used < 0:
        logger.info("  Cloudflare images skipped: usage ledger has an invalid neuron count")
        return path, None
    state["blocked"] = state.get("blocked") is True
    return path, state


def _save_cf_usage(path: Path, state, logger) -> bool:
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(state), encoding="utf-8")
        temporary.replace(path)
    except OSError as e:
        logger.info(f"  Cloudflare images skipped: usage ledger cannot be saved ({e})")
        return False
    return True


def _reserve_cf_neurons(cfg, model: str, logger) -> bool:
    path, state = _cf_usage_state(cfg, logger)
    if state is None:
        return False
    if state["blocked"]:
        logger.info("  Cloudflare images skipped: the account reached its daily limit earlier today")
        return False
    reserve = _cf_neuron_reservation(model, cfg)
    used = state["reserved_neurons"]
    if used + reserve > CF_DAILY_BUDGET_NEURONS:
        logger.info(f"  Cloudflare images skipped: this bot reached its {CF_DAILY_BUDGET_NEURONS:,}-neuron daily budget")
        return False
    state["reserved_neurons"] = used + reserve
    return _save_cf_usage(path, state, logger)


def _block_cf_for_today(cfg, logger) -> None:
    path, state = _cf_usage_state(cfg, logger)
    if state is not None:
        state["blocked"] = True
        _save_cf_usage(path, state, logger)


def _cf_call(model: str, cfg, prompt: str):
    """One Workers AI call. FLUX.2 models take multipart form data, FLUX.1 takes JSON."""
    account, token = os.getenv("CF_ACCOUNT_ID", "").strip(), os.getenv("CF_API_TOKEN", "").strip()
    url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}"
    headers = {"Authorization": f"Bearer {token}"}
    if "flux-2" in model:
        w, h = cfg.images.get("flux2_size", CF_SIZE)
        form = {"prompt": (None, _cf_prompt(prompt)), "width": (None, str(w)), "height": (None, str(h))}
        return requests.post(url, headers=headers, files=form, timeout=180)
    return requests.post(url, headers=headers, timeout=120,
                         json={"prompt": _cf_prompt(prompt), "steps": int(cfg.images.get("flux_steps", 8))})


def _cloudflare(cfg, prompt: str, raw_path: str, *, cf_models: list[str] | None = None):
    """FLUX on Cloudflare Workers AI (free 10,000 neurons/day, reset 00:00 UTC). Tries FLUX.2 models
    first, then FLUX.1-schnell if FLUX.2 errors for a reason other than the daily limit."""
    import base64
    base_models = cf_models if cf_models is not None else [cfg.images.get("cf_model", CF_MODEL), CF_FALLBACK]
    models = list(dict.fromkeys(base_models))
    err = "no model tried"
    for model in models:
        logger = log.get()
        if not _reserve_cf_neurons(cfg, model, logger):
            err = "Cloudflare daily image budget unavailable"
            continue
        try:
            r = _cf_call(model, cfg, prompt)
        except requests.RequestException as e:
            err = f"Cloudflare request failed: {str(e)[:150]}"
            continue
        if r.status_code != 200:
            err = f"Cloudflare HTTP {r.status_code} ({model.split('/')[-1]}): {r.text[:150]}"
            if r.status_code == 429 or "daily free allocation" in r.text:
                _block_cf_for_today(cfg, logger)
                return None, err                          # account-wide limit: no other model will work
            continue
        try:
            img = (r.json().get("result") or {}).get("image")
            if not img:
                err = f"Cloudflare returned no image ({model})"
                continue
            Path(raw_path).write_bytes(base64.b64decode(img))
            return raw_path, None
        except (ValueError, TypeError) as e:
            err = f"Cloudflare reply unreadable: {e}"
    return None, err


LEONARDO = {"phoenix": "@cf/leonardo/phoenix-1.0", "lucid": "@cf/leonardo/lucid-origin"}
LEO_NEG = ("text, letters, words, numbers, logo, brand name, watermark, signature, taskbar, user interface, "
           "collage, deformed hands, extra fingers")


def _leonardo(cfg, prompt: str, raw_path: str, which: str = ""):
    """Leonardo Phoenix / Lucid Origin on Cloudflare Workers AI. Best photo quality, but ~2,400-2,800
    neurons per 1024x576 image (free allowance: 10,000/day), so settings use it for the hero image only."""
    import base64
    which = which or cfg.images.get("leonardo_model", "phoenix")
    model = LEONARDO.get(which, which)
    logger = log.get()
    if not _reserve_cf_neurons(cfg, model, logger):
        return None, "Cloudflare daily image budget unavailable"
    account, token = os.getenv("CF_ACCOUNT_ID", "").strip(), os.getenv("CF_API_TOKEN", "").strip()
    w, h = cfg.images.get("leonardo_size", (1024, 576))
    body = {"prompt": _cf_prompt(prompt), "width": w, "height": h,
            "num_steps": int(cfg.images.get("leonardo_steps", 25 if "phoenix" in model else 20))}
    if "phoenix" in model:
        body["negative_prompt"] = LEO_NEG
    try:
        r = requests.post(f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}",
                          headers={"Authorization": f"Bearer {token}"}, json=body, timeout=180)
    except requests.RequestException as e:
        return None, f"Leonardo request failed: {str(e)[:150]}"
    if r.status_code != 200:
        if r.status_code == 429 and "daily free allocation" in r.text.lower():
            _block_cf_for_today(cfg, logger)
        return None, f"Leonardo HTTP {r.status_code}: {r.text[:150]}"
    try:
        if r.headers.get("content-type", "").startswith("image/"):
            data = r.content                                   # Phoenix: raw JPEG
        else:
            img = (r.json().get("result") or {}).get("image")   # Lucid Origin: JSON base64
            if not img:
                return None, "Leonardo returned no image"
            data = base64.b64decode(img)
        Path(raw_path).write_bytes(data)
        return raw_path, None
    except (ValueError, TypeError) as e:
        return None, f"Leonardo reply unreadable: {e}"


def _cloudflare_hq(cfg, prompt: str, raw_path: str):
    """Cloudflare FLUX.2-klein-9B for featured hero images; drops to 4B if neuron budget is tight."""
    return _cloudflare(cfg, prompt, raw_path,
                       cf_models=[CF_HERO_MODEL, cfg.images.get("cf_model", CF_MODEL), CF_FALLBACK])


def _hf_gradio_ready() -> bool:
    return importlib.util.find_spec("gradio_client") is not None


def _nvidia_ready() -> bool:
    return bool(os.getenv("NVIDIA_API_KEY", "").strip())


def _extract_gradio_path(res) -> str:
    """Pull a local image path or URL out of a Gradio predict() return payload."""
    if isinstance(res, str):
        return res
    if isinstance(res, dict):
        for key in ("path", "url"):
            if isinstance(res.get(key), str):
                return res[key]
        if "image" in res:
            return _extract_gradio_path(res["image"])
    if isinstance(res, (list, tuple)):
        for item in res:
            found = _extract_gradio_path(item)
            if found:
                return found
    return ""


def _save_gradio_output(res, raw_path: str) -> bool:
    """Copy a Gradio output file or URL to raw_path and verify it is non-empty."""
    src = _extract_gradio_path(res)
    if not src:
        return False
    dst = Path(raw_path)
    if src.startswith(("http://", "https://")):
        r = requests.get(src, timeout=90)
        if r.status_code != 200 or len(r.content) < 5_000:
            return False
        dst.write_bytes(r.content)
        return True
    src_path = Path(src)
    if not src_path.is_file() or src_path.stat().st_size < 5_000:
        return False
    shutil.copy2(src_path, dst)
    return True


def _zimage(cfg, prompt: str, raw_path: str, *, resolution: str = "1536x864 ( 16:9 )"):
    """Tongyi-MAI/Z-Image-Turbo on Hugging Face ZeroGPU (native 16:9 up to 2048x1152, no watermark)."""
    try:
        from gradio_client import Client
    except ImportError as e:
        return None, f"gradio_client unavailable: {e}"
    token = os.getenv("HF_TOKEN", "").strip() or None
    seed = random.randint(1, 2_147_483_647)
    try:
        client = Client(ZIMAGE_SPACE, token=token)
        res = client.predict(
            _cf_prompt(prompt), resolution, seed, 8, 3.0, True, [], api_name="/generate",
        )
        if _save_gradio_output(res, raw_path):
            return raw_path, None
        return None, "Z-Image-Turbo returned no image file"
    except Exception as e:
        return None, f"Z-Image-Turbo failed: {str(e)[:160]}"


def _zimage_hq(cfg, prompt: str, raw_path: str):
    """Tongyi-MAI/Z-Image-Turbo at native 2048x1152 (2K) for featured hero images."""
    return _zimage(cfg, prompt, raw_path, resolution="2048x1152 ( 16:9 )")


def _qwen(cfg, prompt: str, raw_path: str):
    """Qwen/Qwen-Image-2512 on Hugging Face ZeroGPU (native 16:9 1664x928, no watermark)."""
    try:
        from gradio_client import Client
    except ImportError as e:
        return None, f"gradio_client unavailable: {e}"
    token = os.getenv("HF_TOKEN", "").strip() or None
    try:
        client = Client(QWEN_SPACE, token=token)
        res = client.predict(
            _cf_prompt(prompt), 0, True, "16:9", 4.0, 28, True, api_name="/infer",
        )
        if _save_gradio_output(res, raw_path):
            return raw_path, None
        return None, "Qwen-Image-2512 returned no image file"
    except Exception as e:
        return None, f"Qwen-Image-2512 failed: {str(e)[:160]}"


def _nvidia(cfg, prompt: str, raw_path: str):
    """FLUX.1-dev on NVIDIA NIM API (free credits, 1344x768 16:9, no watermark)."""
    import base64
    key = os.getenv("NVIDIA_API_KEY", "").strip()
    if not key:
        return None, "NVIDIA_API_KEY not set"
    body = {
        "prompt": _cf_prompt(prompt),
        "width": 1344,
        "height": 768,
        "seed": random.randint(1, 2_147_483_647),
        "steps": int(cfg.images.get("nvidia_steps", 25)),
        "cfg_scale": 3.5,
    }
    try:
        r = requests.post(
            NVIDIA_FLUX_URL,
            headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
            json=body,
            timeout=120,
        )
    except requests.RequestException as e:
        return None, f"NVIDIA NIM request failed: {str(e)[:150]}"
    if r.status_code != 200:
        return None, f"NVIDIA NIM HTTP {r.status_code}: {r.text[:150]}"
    try:
        artifacts = r.json().get("artifacts") or []
        b64 = artifacts[0].get("base64") if artifacts else None
        if not b64:
            return None, "NVIDIA NIM returned no image"
        Path(raw_path).write_bytes(base64.b64decode(b64))
        return raw_path, None
    except (ValueError, TypeError, IndexError) as e:
        return None, f"NVIDIA NIM reply unreadable: {e}"


PROVIDERS = {
    "gflow": _gflow,
    "cloudflare": _cloudflare,
    "cloudflare_hq": _cloudflare_hq,
    "zimage": _zimage,
    "zimage_hq": _zimage_hq,
    "qwen": _qwen,
    "nvidia": _nvidia,
    "leonardo": _leonardo,
    "higgsfield": _higgsfield,
}
CROP = {
    "gflow": None,
    "cloudflare": 0.0,
    "cloudflare_hq": 0.0,
    "zimage": 0.0,
    "zimage_hq": 0.0,
    "qwen": 0.0,
    "nvidia": 0.0,
    "leonardo": 0.0,
    "higgsfield": 0.0,
}    # None = settings crop_edge (Flow watermark)


def _provider_ready(name: str, cfg) -> bool:
    if name == "gflow":
        return bool(gflow_path(cfg))
    if name == "higgsfield":
        return bool(higgsfield_path())
    if name in ("cloudflare", "cloudflare_hq", "leonardo"):
        return cloudflare_ready()
    if name in ("zimage", "zimage_hq", "qwen"):
        return _hf_gradio_ready()
    if name == "nvidia":
        return _nvidia_ready()
    return False


def available_providers(cfg) -> list:
    order = [cfg.images.get("provider", "gflow")] + [p for p in cfg.images.get("fallback", ["higgsfield"])]
    return [p for p in dict.fromkeys(order) if _provider_ready(p, cfg)]


# ---------------------------------------------------------------------------- clean, check, brand

def _font(size: int):
    from PIL import ImageFont
    for name in ("arialbd.ttf", "seguisb.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def clean_image(raw_path: str, out_path: str, crop: float = 0.13, size=(1600, 900)):
    """Crop the generator's corner mark away, cut to 16:9, resize, save as a fresh JPEG (no metadata)."""
    from PIL import Image
    with Image.open(raw_path) as im:
        im = im.convert("RGB")
        w, h = im.size
        im = im.crop((0, 0, int(w * (1 - crop)), int(h * (1 - crop))))   # right and bottom strip
        w, h = im.size
        target = size[0] / size[1]
        if w / h > target:
            nw = int(h * target)
            im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
        else:
            nh = int(w / target)
            im = im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
        im = im.resize(size, Image.LANCZOS)
        im.save(out_path, "JPEG", quality=95, optimize=True, progressive=True)
    return out_path


def ai_label_xmp(site: str = "systemupdate.in") -> bytes:
    """IPTC DigitalSourceType = trainedAlgorithmicMedia: the standard 'made by AI' label Google reads
    (it can show 'AI-generated' in image results). Honest labelling, idea from claude-seo's iptc_ai_label."""
    return (
        '<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/" '
        'xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'Iptc4xmpExt:DigitalSourceType="http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia" '
        f'photoshop:Credit="AI-generated illustration for {site}">'
        f'<dc:rights><rdf:Alt><rdf:li xml:lang="x-default">{site}</rdf:li></rdf:Alt></dc:rights>'
        '</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>').encode("utf-8")


CARD_COLORS = {"windows": (12, 62, 128), "apple": (44, 44, 52), "iphone": (44, 44, 52), "mac": (44, 44, 52),
               "android": (14, 92, 62), "browser": (88, 44, 140), "security": (128, 20, 36),
               "general": (30, 41, 59)}


def _card_label(title: str, platform: str, article_type: str) -> tuple:
    t = title.lower()
    for words, name, key in ((("iphone", "ios", "ipad"), "IPHONE", "apple"), (("macos", "macbook", " mac "), "MAC", "mac"),
                             (("android", "pixel", "galaxy", "play store"), "ANDROID", "android"),
                             (("chrome",), "CHROME", "browser"), (("edge",), "EDGE", "browser"),
                             (("firefox",), "FIREFOX", "browser"), (("outlook", "teams", "onedrive", "office", "excel"),
                                                                    "MICROSOFT 365", "windows"),
                             (("windows", "kb5", "bsod"), "WINDOWS", "windows"),
                             (("cve-", "vulnerab", "exploit", "breach", "malware", "patch"), "SECURITY", "security")):
        if any(w in f" {t} " for w in words):
            label, key_ = name, key
            break
    else:
        label, key_ = (platform or "tech").upper(), platform or "general"
    kind = {"howto": "FIX GUIDE" if re.search(r"\bfix|error|not working|crash", t) else "HOW-TO",
            "news": "NEWS", "explainer": "EXPLAINED", "guide": "GUIDE", "comparison": "COMPARED",
            "roundup": "ROUNDUP"}.get(article_type, "GUIDE")
    return f"{label}  ·  {kind}", CARD_COLORS.get(key_, CARD_COLORS["general"])


def title_card(title: str, platform: str, article_type: str, out_path: str, size=(1600, 900)) -> str:
    """Featured image made in Python: title on a dark platform-colour background, no AI and no
    devices, so it can never show a product that doesn't exist. Used when no photo tool is available
    (e.g. on GitHub's servers) or no generated photo passed the checks."""
    from PIL import Image, ImageDraw
    w, h = size
    label, (r, g, b) = _card_label(title, platform, article_type)
    im = Image.new("RGB", size)
    d = ImageDraw.Draw(im)
    for y in range(h):                                  # diagonal-feel vertical gradient
        f = y / h
        d.line([(0, y), (w, y)], fill=(int(r * (1 - f) * 0.9 + 8 * f), int(g * (1 - f) * 0.9 + 10 * f),
                                       int(b * (1 - f) * 0.9 + 16 * f)))
    accent = (min(255, r + 110), min(255, g + 110), min(255, b + 130))
    for i, rad in enumerate((520, 380, 250)):           # soft rings, top-right
        d.ellipse((w - 300 - rad, -180 - rad // 3, w - 300 + rad, -180 + rad * 5 // 3 - rad // 3),
                  outline=(*accent, ), width=2 + i)
    # Safe area: themes crop thumbnails to 3:2, 4:3 (cuts up to 12.5% per side) or show them small,
    # so everything sits centred inside the middle 66% of the width.
    safe = int(w * 0.17)
    cx = w // 2
    chip_font = _font(32)
    cb = d.textbbox((0, 0), label, font=chip_font)
    chip_w, chip_h = cb[2] - cb[0] + 48, cb[3] - cb[1] + 28
    text = re.sub(r"\s+", " ", title).strip()
    for fs in range(92, 44, -4):                        # biggest size that fits in 4 lines
        font = _font(fs)
        lines, cur = [], ""
        for word in text.split():
            trial = f"{cur} {word}".strip()
            if d.textlength(trial, font=font) <= w - 2 * safe or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
        if len(lines) <= 4 and all(d.textlength(x, font=font) <= w - 2 * safe for x in lines):
            break
    lines = lines[:4]
    line_h = int(fs * 1.2)
    block = chip_h + 48 + line_h * len(lines) + 40 + 8
    y = max(70, (h - 90 - block) // 2)
    d.rounded_rectangle((cx - chip_w // 2, y, cx + chip_w // 2, y + chip_h), radius=chip_h // 2, fill=accent)
    d.text((cx - (cb[2] - cb[0]) // 2 - cb[0], y + 14 - cb[1]), label, font=chip_font, fill=(10, 14, 22))
    y += chip_h + 48
    for line in lines:
        d.text((cx - d.textlength(line, font=font) / 2, y), line, font=font, fill=(255, 255, 255))
        y += line_h
    y += 40
    d.rectangle((cx - 80, y, cx + 80, y + 8), fill=accent)
    im.save(out_path, "JPEG", quality=94, optimize=True, progressive=True)
    add_badge(out_path, ai=False)
    return out_path


def add_badge(path: str, text: str = "systemupdate.in", ai: bool = True):
    """White 'systemupdate.in' on a dark rounded pill in the bottom-right corner, plus (for AI images)
    the IPTC AI-generated label."""
    from PIL import Image, ImageDraw
    with Image.open(path) as im:
        im = im.convert("RGBA")
        layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        font = _font(max(18, im.width // 46))
        box = d.textbbox((0, 0), text, font=font)
        tw, th = box[2] - box[0], box[3] - box[1]
        pad_x, pad_y, margin = int(th * 0.9), int(th * 0.55), max(24, im.width // 50)
        x1, y1 = im.width - margin, im.height - margin
        x0, y0 = x1 - tw - 2 * pad_x, y1 - th - 2 * pad_y
        d.rounded_rectangle((x0, y0, x1, y1), radius=(y1 - y0) // 2, fill=(10, 14, 22, 185))
        d.text((x0 + pad_x - box[0], y0 + pad_y - box[1]), text, font=font, fill=(255, 255, 255, 245))
        Image.alpha_composite(im, layer).convert("RGB").save(path, "JPEG", quality=94, optimize=True,
                                                             progressive=True,
                                                             **({"xmp": ai_label_xmp(text)} if ai else {}))
    return path


def dhash(path: str) -> int:
    from PIL import Image
    with Image.open(path) as im:
        g = im.convert("L").resize((9, 8), Image.LANCZOS)
        px = list(g.tobytes())
    return sum(1 << i for i in range(64) if px[(i // 8) * 9 + i % 8] > px[(i // 8) * 9 + i % 8 + 1])


def python_checks(path: str, other_hashes=()) -> list:
    """Problems a script can see: too small, blank, blurry, duplicate."""
    from PIL import Image, ImageFilter, ImageStat
    problems = []
    with Image.open(path) as im:
        if im.width < 1200 or im.height < 600:
            problems.append(f"too small ({im.width}x{im.height})")
        g = im.convert("L")
        if ImageStat.Stat(g).stddev[0] < 18:
            problems.append("almost blank (very low contrast)")
        edges = ImageStat.Stat(g.resize((800, 450)).filter(ImageFilter.FIND_EDGES)).mean[0]
        if edges < 3.0:
            problems.append(f"blurry or empty (edge score {edges:.1f})")
    h = dhash(path)
    if any(bin(h ^ o).count("1") <= 6 for o in other_hashes):
        problems.append("near-duplicate of another image")
    return problems


VISION_PROMPT = """You check an image before it is published on a tech news site.
{context_block}The image was made for this brief: "{prompt}"
Look carefully, then return JSON:
{{"readable_text": true/false,          // any letters, words or numbers you can read, anywhere
  "logo_or_brand": true/false,           // a company logo, brand mark or recognisable product branding
  "watermark": true/false,               // a generator mark, sparkle icon, signature or stamp
  "invented_product": true/false,        // a device that looks like a specific real product but wrong/outdated
                                         // (e.g. phone with impossible camera layout, dated notch/home button, or fake logo)
  "deformed": true/false,                // extra or melted fingers, warped or half-cut-off/cropped device shapes, broken geometry
  "off_topic": true/false,               // true if the main subject clearly mismatches the brief OR contradicts the article topic
  "not_a_photo": true/false,             // abstract art, patterns, tiles or shapes instead of a realistic
                                         // photo of real objects
  "problems": ["short description of each problem"]}}
The image is always one single photograph: do not report collages, panels, split images or aspect ratio.
Zoom in on device bezels, the area under a screen, lids, stands and screens: even tiny made-up letters
there count as readable_text. Keyboards: ordinary single-letter key legends are fine and never count;
only whole made-up words printed on keys count. A row of app icons (a dock or taskbar) that looks like a specific operating
system counts as logo_or_brand.{strict_clause}"""

REAL_PHOTO_VISION_PROMPT = """You verify a real photograph/press image for a tech news article.
ARTICLE TITLE: "{title}"
TOPIC: "{topic}"
This comes from a verified official newsroom or Wikimedia Commons source (authentic logos/screens are OK).
Return JSON:
{{"watermark": true/false,              // intrusive stock/third-party watermark across the photo
  "wrong_model_or_era": true/false,      // e.g. shows a clearly older phone/hardware generation (such as an old home-button/notch phone for a modern model) or wrong product entirely
  "off_topic": true/false,               // unrelated generic graphic, banner, chart screenshot, or completely different subject
  "deformed": true/false,                // severely cropped, corrupted, or broken image
  "problems": ["short description"]}}"""

_LAYOUT_CLAIM = re.compile(r"collage|panel|split|composite|stacked|16:9|aspect|single frame|wide frame", re.I)


def vision_check(llm, path: str, prompt: str, *, title: str = "", topic: str = "",
                 source_kind: str = "ai", strict_no_legacy_device: bool = False):
    """List of problems the vision model sees; None if the check could not run."""
    if llm is None or not hasattr(llm, "vision_json"):
        return None
    if source_kind == "real":
        try:
            data = llm.vision_json(
                REAL_PHOTO_VISION_PROMPT.format(title=(title or "")[:180], topic=(topic or "")[:120]),
                path,
            )
        except Exception as e:
            log.get().info(f"    Vision check unavailable: {str(e)[:120]}")
            return None
        problems = []
        for key, label in (("watermark", "watermark"),
                           ("wrong_model_or_era", "wrong model/era for article"),
                           ("off_topic", "off topic for article"),
                           ("deformed", "corrupted/cropped image")):
            if data.get(key) is True:
                problems.append(label)
        notes = [str(x) for x in data.get("problems") or [] if not _LAYOUT_CLAIM.search(str(x))]
        if problems and notes:
            problems.append("; ".join(notes[:2])[:160])
        return problems

    context_block = f'ARTICLE TITLE: "{title[:180]}"\nTOPIC: "{topic[:120]}"\n' if title else ""
    strict_clause = (
        " STRICT DEVICE ACCURACY: because this article mentions a specific named product/generation, "
        "set invented_product=true if any outdated wide notch, circular home button, thick bezel, or full recognizable phone body/camera bump appears."
        if strict_no_legacy_device else ""
    )
    try:
        data = llm.vision_json(
            VISION_PROMPT.format(context_block=context_block, prompt=prompt[:400], strict_clause=strict_clause),
            path,
        )
    except Exception as e:
        log.get().info(f"    Vision check unavailable: {str(e)[:120]}")
        return None
    problems = []
    for key, label in (("readable_text", "readable text"), ("logo_or_brand", "logo or brand mark"),
                       ("watermark", "watermark"), ("invented_product", "invented/fake product"),
                       ("deformed", "deformed shapes")):
        if data.get(key) is True:
            problems.append(label)
    if data.get("off_topic") is True:
        problems.append("off topic")
    if data.get("not_a_photo") is True:
        problems.append("abstract, not a photo")
    notes = [str(x) for x in data.get("problems") or [] if not _LAYOUT_CLAIM.search(str(x))]
    if problems and notes:
        problems.append("; ".join(notes[:2])[:160])
    if not problems:                                   # second look: zoomed centre, where fake letters hide
        problems += _zoom_text_check(llm, path)
    return problems


ZOOM_PROMPT = """This is a zoomed-in crop of a photo. Look very closely at every surface: monitor and
laptop bezels, the strip under a screen, keyboards, stands, boxes, screen contents and taskbars.
Return JSON: {"letters": true/false, "what": "where you see them"}
letters = true if you can see ANY letters, words, numbers, brand names or logo marks, even tiny, blurry
or made-up ones (like "KI", "VWLL") on bezels, lids, stands, boxes, screens or taskbars.
Keyboards: ordinary single-letter key legends are fine; only whole made-up words on keys count."""


def _zoom_text_check(llm, path: str) -> list:
    """FLUX hides small fake brand letters on bezels; a 2x zoom of the centre makes them visible."""
    from PIL import Image
    tmp = path + ".zoom.jpg"
    try:
        im = Image.open(path).convert("RGB")
        w, h = im.size
        crop = im.crop((int(w * 0.2), int(h * 0.3), int(w * 0.8), int(h * 0.95)))
        crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS).save(tmp, quality=92)
        data = llm.vision_json(ZOOM_PROMPT, tmp)
    except Exception as e:
        log.get().info(f"    Zoom check unavailable: {str(e)[:100]}")
        return []
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    what = str(data.get("what") or "")
    if data.get("letters") is True and not _ONLY_KEYS(what):
        return [f"readable text (zoom): {what[:100]}"]
    return []


def _ONLY_KEYS(what: str) -> bool:
    """The model reports ordinary key legends despite being told not to: those are fine."""
    return bool(re.search(r"\bkey(?:s|board| legends?)\b", what, re.I)) and not re.search(
        r"bezel|screen|display|lid|logo|brand|taskbar|dock|stand|box|label|sticker|word", what, re.I)


# ---------------------------------------------------------------------------- main entry

def generate_images(cfg, *, title, topic, platform, article_type, slug, count=None, llm=None,
                    summary="", rumor=False, source_urls=()):
    """Return [{path, role, alt, provider, checks, credit?}] for images that passed every check."""
    logger = log.get()
    if not cfg.images.get("enabled", True):
        return []
    providers = available_providers(cfg)

    def card_only(why):
        if not cfg.images.get("card_fallback", True):
            logger.info(f"  Images skipped: {why}")
            return []
        out_dir = cfg.root / "images"
        out_dir.mkdir(exist_ok=True)
        path = str(out_dir / f"{slug[:40]}-card-{uuid.uuid4().hex[:6]}.jpg")
        try:
            title_card(title, platform, article_type, path)
        except Exception as e:
            logger.info(f"  Title card failed: {e}")
            return []
        logger.info(f"  Images: {why}; made a title card instead")
        return [{"path": path, "role": "hero", "alt": title[:125], "provider": "card", "checks": "python"}]

    out_dir = cfg.root / "images"
    out_dir.mkdir(exist_ok=True)
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(exist_ok=True)
    crop = float(cfg.images.get("crop_edge", 0.13))
    use_vision = cfg.images.get("vision_check", True)
    attempts = int(cfg.images.get("attempts", 2))
    hero_prov = cfg.images.get("hero_provider", "")

    product = extract_product_focus(title, topic)
    results, hashes = [], []
    real_hero_done = False

    # Try authentic pressroom / Wikimedia photo first when the story covers a specific named device/OS
    if product and not rumor and cfg.images.get("real_product_photos", True):
        candidates = []
        if source_urls:
            candidates.append(lambda p: _official_press_photo(source_urls, p) + ("official_press",))
        if product["kind"] == "hardware":
            candidates.append(lambda p: _wikimedia_product_photo(product, p) + ("wikimedia",))
        for fetch_fn in candidates:
            uid = uuid.uuid4().hex[:6]
            real_raw = str(raw_dir / f"{slug[:40]}-real-{uid}.png")
            real_final = str(out_dir / f"{slug[:40]}-hero-{uid}.jpg")
            r_path, credit, r_prov = fetch_fn(real_raw)
            if not r_path:
                continue
            try:
                clean_image(r_path, real_final, crop=0.0)
                probs = python_checks(real_final, hashes)
                vis = vision_check(llm, real_final, product["name"], title=title, topic=topic, source_kind="real") if (use_vision and not probs) else None
                probs += vis or []
                if not probs:
                    add_badge(real_final, ai=False)
                    hashes.append(dhash(real_final))
                    logger.info(f"    Image 'hero' accepted: provider={r_prov} model={product['name']} ({credit})")
                    results.append({
                        "path": real_final,
                        "role": "hero",
                        "alt": f"{title}"[:125],
                        "provider": r_prov,
                        "model": product["name"],
                        "credit": credit,
                        "checks": "python+vision" if vis is not None else "python",
                    })
                    real_hero_done = True
                    break
                logger.info(f"    Real photo ({r_prov}) rejected: {'; '.join(probs)[:180]}")
                os.remove(real_final)
            except Exception as e:
                logger.info(f"    Real photo unusable: {e}")

    if not providers and not results:
        return card_only("no configured image provider (zimage / cloudflare / qwen / nvidia)")

    count = max(1, min(3, count or int(cfg.images.get("per_article", 3))))
    unverified_hardware = bool(product and product["kind"] == "hardware" and not real_hero_done)
    plans = plan_prompts(llm, title=title, summary=summary, topic=topic, platform=platform,
                         article_type=article_type, count=count, rumor=rumor,
                         slug=slug, unverified_hardware=unverified_hardware)
    if real_hero_done:
        plans = [p for p in plans if p["role"] != "hero"]
    if not providers:
        plans = []

    for plan in plans:
        prompt = plan["prompt"]
        strict_guard = bool(plan.get("strict_device") and plan["role"] == "hero")
        for attempt in range(attempts):
            uid = uuid.uuid4().hex[:6]
            raw = str(raw_dir / f"{slug[:40]}-{plan['role']}-{uid}.png")
            final = str(out_dir / f"{slug[:40]}-{plan['role']}-{uid}.jpg")
            path, err, used = None, "", ""
            provs = list(providers)
            if plan["role"] == "hero" and attempt == 0:
                if hero_prov and hero_prov not in provs and _provider_ready(hero_prov, cfg):
                    provs = [hero_prov] + provs        # premium model gets one try at the featured image
                # Upgrade default provider slot to HQ variant for hero on first attempt
                provs = [
                    "zimage_hq" if (p == "zimage" and cfg.images.get("zimage_hero_2k", True))
                    else "cloudflare_hq" if (p == "cloudflare" and "cf_model" not in cfg.images and cfg.images.get("cf_hero_9b", True))
                    else p
                    for p in provs
                ]
            for prov in provs:
                path, err = PROVIDERS[prov](cfg, prompt, raw)
                if path:
                    used = prov
                    break
                logger.info(f"    Image '{plan['role']}' via {prov} failed: {err}")
            if not path:
                break                                    # every provider failed: no point retrying
            try:
                clean_image(path, final, crop=crop if CROP.get(used) is None else CROP[used])
            except Exception as e:
                logger.info(f"    Image '{plan['role']}' unreadable: {e}")
                continue
            problems = python_checks(final, hashes)
            vis = (
                vision_check(llm, final, prompt, title=title, topic=topic, source_kind="ai", strict_no_legacy_device=strict_guard)
                if (use_vision and not problems) else None
            )
            vision_missing = strict_guard and use_vision and vis is None and not problems
            if vision_missing:
                problems.append("strict device accuracy requires vision verification")
            problems += vis or []
            if not problems:
                add_badge(final)
                hashes.append(dhash(final))
                model_tags = {
                    "gflow": cfg.images.get("gflow_model", "nano2"),
                    "cloudflare": cfg.images.get("cf_model", "flux-2-klein-4b"),
                    "cloudflare_hq": "flux-2-klein-9b",
                    "zimage": "Z-Image-Turbo",
                    "zimage_hq": "Z-Image-Turbo-2K",
                    "qwen": "Qwen-Image-2512",
                    "nvidia": "flux.1-dev-nim",
                    "leonardo": cfg.images.get("leonardo_model", "phoenix"),
                }
                model_tag = model_tags.get(used, used)
                prov_out = "zimage" if used == "zimage_hq" else "cloudflare" if used == "cloudflare_hq" else used
                logger.info(f"    Image '{plan['role']}' accepted: provider={prov_out} model={model_tag} theme={plan.get('theme', '-')}")
                results.append({"path": final, "role": plan["role"], "alt": plan["alt"][:125], "provider": prov_out,
                                "model": model_tag, "checks": "python+vision" if vis is not None else "python"})
                break
            logger.info(f"    Image '{plan['role']}' rejected (attempt {attempt + 1}): {'; '.join(problems)[:200]}")
            try:
                os.remove(final)
            except OSError:
                pass
            if vision_missing:
                break
            prompt = plan["prompt"] + STRICT
    breakdown = ", ".join(
        f"{k}:{sum(1 for r in results if r['provider'] == k)}"
        for k in dict.fromkeys(r["provider"] for r in results)
    )
    logger.info(f"  Images: {len(results)}/{len(plans)} passed checks [{breakdown or 'none'}]")
    if not any(r["role"] == "hero" for r in results):
        results = card_only("no generated hero photo passed") + results
    return results
