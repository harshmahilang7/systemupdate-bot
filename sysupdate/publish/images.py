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

import requests

from .. import log

STYLE = ("Photorealistic editorial photograph for a technology news site, natural light, sharp focus, "
         "clean modern setting, one single 16:9 wide frame (not a collage, grid, split screen or "
         "multiple panels). Absolutely no text, no letters, no numbers, "
         "no logos, no brand marks, no watermarks, no readable screens or app interfaces.")
STRICT = (" Keep any screen dark or showing only soft abstract color. Plain unbranded devices. "
          "Simple composition with one clear subject. Camera angle from the side or above, so no screen, "
          "bezel or lid faces the camera.")

SCENES = {
    "windows": "a modern unbranded laptop on a wooden desk", "android": "a modern unbranded smartphone held in a hand",
    "apple": "a modern unbranded smartphone and a thin aluminium laptop on a clean desk",
    "mac": "a thin aluminium laptop on a clean desk",
    "security": "a laptop in a dim room with soft blue light and a subtle padlock shape in the reflections",
    "browser": "a laptop with an abstract glowing screen", "linux": "a developer workstation with soft monitor glow",
    "office": "a laptop in a bright office", "hardware": "computer components on a workbench",
    "general": "a laptop and a smartphone on a desk",
}
ROLES = [
    ("hero", "Hero image for an article about {topic}: {scene}, wide-angle shot showing the complete device "
             "cleanly centered on the desk with space around it (do not crop the device edges), mood: {mood}."),
    ("concept", "Clean editorial photo for an article about {topic}: a complete everyday tech setup "
                "(a laptop beside a router or desk lamp on a wooden desk), shallow depth of field, "
                "{scene} softly blurred behind."),
    ("context", "Realistic modern workspace scene for {topic}: a complete laptop and smartphone on a clean "
                "desk with soft natural window light, no cropped devices, no hands or faces."),
]
MOODS = {"howto": "calm problem-solving", "news": "timely and informative", "explainer": "clear and curious",
         "comparison": "balanced, two devices side by side", "roundup": "organized and bright",
         "guide": "comprehensive and trustworthy"}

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
- Describe a realistic photo: subject, setting, light, camera angle. 25-60 words.
- NEVER name a brand, product, model, app, operating system or company. Say "a modern smartphone",
  "a thin laptop", "a graphics card", "a server rack". Image models invent fake products when given
  names, and readers spot them.
- Never ask for screens with readable content, text, logos, charts or UI. Screens are dark or glow softly.
  Prefer angles where the screen faces away or is seen from the side; never a straight-on monitor with a
  bezel, taskbar or dock in view (the image model writes fake letters there).
- No faces or close-up hands; keep devices complete and centered inside the frame (never crop off half a laptop). No famous people. No weapons or gore.
- Always a real photograph of real objects: never abstract art, patterns, tiles, light trails or 3D shapes.
- Composition that works: wide or medium-wide desk shot showing the full device cleanly with breathing room around all edges, screen dark or softly blurred.
- hero: the complete main device on a clean desk, framed with margin on all sides. concept: a clean secondary tech object (router, desk lamp, tablet) on a desk. context: a tidy workspace with a complete laptop and smartphone in natural light.
Alt rules: describe what the image shows in plain words (8-16 words), and connect it to the topic
(e.g. "Hands holding a smartphone while a software update installs"). Alt text MAY name the product
from the article title when the image plausibly illustrates it."""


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


def plan_prompts(llm, *, title, summary, topic, platform, article_type, count, rumor=False) -> list:
    """[{role, prompt, alt}] - model-planned when possible, template otherwise. Prompts are sanitized."""
    scene = SCENES.get(platform, SCENES["general"])
    plans = []
    if llm is not None:
        try:
            data = llm.json(PLAN_SYSTEM, f"ARTICLE TITLE: {title}\nTOPIC: {topic}\nPLATFORM: {platform}\n"
                                         f"{'THIS STORY IS AN UNCONFIRMED RUMOR: show no specific device.' if rumor else ''}\n"
                                         f"SUMMARY: {summary[:1200]}\nIMAGES NEEDED: {count} "
                                         f"(roles in order: {', '.join(r for r, _ in ROLES[:count])})",
                            max_tokens=900, temperature=0.5)
            for item in data.get("images", [])[:count]:
                if item.get("prompt") and item.get("role") in {r for r, _ in ROLES}:
                    plans.append({"role": item["role"], "prompt": item["prompt"],
                                  "alt": re.sub(r"\s+", " ", item.get("alt") or "").strip()[:125]})
        except Exception as e:
            log.get().info(f"    Image planning fell back to templates ({str(e)[:80]})")
    have = {p["role"] for p in plans}
    for role, tmpl in ROLES[:count]:
        if role not in have:
            plans.append({"role": role, "prompt": tmpl.format(topic=topic, scene=scene,
                                                              mood=MOODS.get(article_type, "clear")),
                          "alt": f"{title}" if role == "hero" else f"Illustration for {topic}"})
    order = [r for r, _ in ROLES]
    plans.sort(key=lambda p: order.index(p["role"]))
    for p in plans:
        p["prompt"] = sanitize(p["prompt"]) + " " + STYLE
        if not p["alt"]:
            p["alt"] = title if p["role"] == "hero" else f"Illustration for {topic}"
    return plans[:count]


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


VISION_PROMPT = """You check an image before it is published on a tech news site. The image was made
for this brief: "{prompt}"
Look carefully, then return JSON:
{{"readable_text": true/false,          // any letters, words or numbers you can read, anywhere
  "logo_or_brand": true/false,           // a company logo, brand mark or recognisable product branding
  "watermark": true/false,               // a generator mark, sparkle icon, signature or stamp
  "invented_product": true/false,        // a device that looks like a specific real product but wrong
                                         // (e.g. a phone with an impossible camera layout or fake logo)
  "deformed": true/false,                // extra or melted fingers, warped or half-cut-off/cropped device shapes, broken geometry
  "off_topic": true/false,               // true ONLY if the main subject is clearly unrelated to the
                                         // brief; small missing details are fine
  "not_a_photo": true/false,             // abstract art, patterns, tiles or shapes instead of a realistic
                                         // photo of real objects
  "problems": ["short description of each problem"]}}
The image is always one single photograph: do not report collages, panels, split images or aspect ratio.
Zoom in on device bezels, the area under a screen, lids, stands and screens: even tiny made-up letters
there count as readable_text. Keyboards: ordinary single-letter key legends are fine and never count;
only whole made-up words printed on keys count. A row of app icons (a dock or taskbar) that looks like a specific operating
system counts as logo_or_brand."""

_LAYOUT_CLAIM = re.compile(r"collage|panel|split|composite|stacked|16:9|aspect|single frame|wide frame", re.I)


def vision_check(llm, path: str, prompt: str):
    """List of problems the vision model sees; None if the check could not run."""
    if llm is None or not hasattr(llm, "vision_json"):
        return None
    try:
        data = llm.vision_json(VISION_PROMPT.format(prompt=prompt[:400]), path)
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
                    summary="", rumor=False):
    """Return [{path, role, alt, provider, checks}] for images that passed every check."""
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

    if not providers:
        return card_only("no configured image provider (zimage / cloudflare / qwen / nvidia)")
    count = max(1, min(3, count or int(cfg.images.get("per_article", 3))))
    plans = plan_prompts(llm, title=title, summary=summary, topic=topic, platform=platform,
                         article_type=article_type, count=count, rumor=rumor)
    out_dir = cfg.root / "images"
    out_dir.mkdir(exist_ok=True)
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(exist_ok=True)
    crop = float(cfg.images.get("crop_edge", 0.13))
    use_vision = cfg.images.get("vision_check", True)
    attempts = int(cfg.images.get("attempts", 2))
    hero_prov = cfg.images.get("hero_provider", "")
    results, hashes = [], []
    for plan in plans:
        prompt = plan["prompt"]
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
            vis = vision_check(llm, final, prompt) if (use_vision and not problems) else None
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
                logger.info(f"    Image '{plan['role']}' accepted: provider={prov_out} model={model_tag}")
                results.append({"path": final, "role": plan["role"], "alt": plan["alt"][:125], "provider": prov_out,
                                "model": model_tag, "checks": "python+vision" if vis is not None else "python"})
                break
            logger.info(f"    Image '{plan['role']}' rejected (attempt {attempt + 1}): {'; '.join(problems)[:200]}")
            prompt = plan["prompt"] + STRICT
            try:
                os.remove(final)
            except OSError:
                pass
    breakdown = ", ".join(
        f"{k}:{sum(1 for r in results if r['provider'] == k)}"
        for k in dict.fromkeys(r["provider"] for r in results)
    )
    logger.info(f"  Images: {len(results)}/{len(plans)} passed checks [{breakdown or 'none'}]")
    if not any(r["role"] == "hero" for r in results):
        results = card_only("no generated hero photo passed") + results
    return results
