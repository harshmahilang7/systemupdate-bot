"""Rank Math SEO fields: focus keyword, SEO title and meta description, written and then checked.

Problems found on the live site (Dec 2026 audit of 107 posts) that this module prevents:
- 98 posts had no focus keyword; others had broken ones made from the first words of the title
  ("samsung expands one", "snap s specs", "ifixit teardown reveals").
- Descriptions that start with a lowercase keyword ("cisa known exploited ... adds ...").
- Descriptions cut in the middle of a sentence ("...and steps to protect").
- Titles ending in "..." or "– New", and "&amp;" showing up in titles.
- First person in descriptions ("I break down ...").

Every value goes through check(); the model gets two tries with the exact problems listed, then a
rule-based fallback builds safe values from the article title.
"""

import html
import re

STOP = {"a", "an", "the", "to", "of", "in", "on", "for", "and", "or", "with", "by", "at", "from", "as",
        "is", "are", "was", "how", "what", "why", "your", "you", "its", "it", "this", "that", "after",
        "before", "into", "about", "s"}
# Headline verbs: a focus keyword that ends with one of these is a cut-off title, not a search phrase.
HEADLINE_VERBS = {"reveals", "expands", "adds", "gets", "says", "launches", "announces", "removes",
                  "confirms", "brings", "fixes", "releases", "rolls", "warns", "patches", "shows", "hits",
                  "causes", "makes", "lets", "finally", "now", "new", "could", "will", "may", "might"}
# Words that make a phrase read like a headline anywhere in it (people don't search "X adds Y").
MID_HEADLINE = {"reveals", "expands", "adds", "says", "launches", "announces", "removes", "confirms",
                "brings", "warns", "hits", "causes", "lets", "exposes", "finally"}
BRANDS = {
    "iphone": "iPhone", "ipad": "iPad", "ipados": "iPadOS", "ios": "iOS", "macos": "macOS", "mac": "Mac",
    "macbook": "MacBook", "imac": "iMac", "airpods": "AirPods", "watchos": "watchOS", "visionos": "visionOS",
    "windows": "Windows", "microsoft": "Microsoft", "android": "Android", "google": "Google",
    "pixel": "Pixel", "chrome": "Chrome", "chromeos": "ChromeOS", "samsung": "Samsung", "galaxy": "Galaxy",
    "one ui": "One UI", "apple": "Apple", "firefox": "Firefox", "edge": "Edge", "linux": "Linux",
    "ubuntu": "Ubuntu", "office": "Office", "outlook": "Outlook", "teams": "Teams", "onedrive": "OneDrive",
    "nvidia": "Nvidia", "amd": "AMD", "intel": "Intel", "wsus": "WSUS", "cisa": "CISA", "kev": "KEV",
    "bitlocker": "BitLocker", "xbox": "Xbox", "wi-fi": "Wi-Fi", "wifi": "Wi-Fi", "bluetooth": "Bluetooth",
    "usb": "USB", "rtx": "RTX", "ai": "AI", "vpn": "VPN", "1password": "1Password", "whatsapp": "WhatsApp",
    "youtube": "YouTube", "gmail": "Gmail", "copilot": "Copilot", "siri": "Siri", "tpm": "TPM",
    "ifixit": "iFixit", "ebay": "eBay", "icloud": "iCloud", "imessage": "iMessage", "esp32": "ESP32",
    "diy": "DIY", "ssd": "SSD", "cpu": "CPU", "gpu": "GPU", "ram": "RAM", "sd-wan": "SD-WAN",
}
OVERPROMISE = re.compile(r"\b(proven|guaranteed|100%|definitive|ultimate|foolproof|works every time)\b", re.I)
FIRST_PERSON = re.compile(r"\b(I|I'm|I've|I'll|my|me)\b")

TITLE_MIN, TITLE_MAX = 40, 60
DESC_MIN, DESC_MAX = 120, 158


def clean(text: str) -> str:
    """Decode entities, drop ellipses, use 'and' instead of '&', tidy spaces and trailing separators."""
    t = html.unescape(html.unescape(text or ""))
    t = re.sub(r"<[^>]+>", "", t)
    t = t.replace("‑", "-").replace(" ", " ")
    t = re.sub(r"\s*&\s*", " and ", t)
    t = re.sub(r"(\.\.\.|…)\s*$", "", t.strip())
    t = re.sub(r"\s+", " ", t).strip()
    return re.sub(r"[\s,:;\-–—|]+$", "", t).strip()


def natural_case(phrase: str, title: str = "") -> str:
    """The focus phrase written the way it appears in the title, or with brand names capitalised."""
    if not phrase:
        return phrase
    m = re.search(re.escape(phrase), title or "", re.I)
    if m:
        return m.group(0)
    out = phrase.lower()
    for low, cased in sorted(BRANDS.items(), key=lambda kv: -len(kv[0])):
        out = re.sub(rf"(?<![\w-]){re.escape(low)}(?![\w-])", cased, out)
    out = re.sub(r"\b(kb|cve)(-?\d)", lambda x: x.group(1).upper() + x.group(2), out)
    return out


def special_case(text: str, source: str) -> str:
    """Copy the casing of brand-like tokens (7-Zip, RCE, iOS, SD-WAN) from source into text."""
    special = {}
    for tok in re.findall(r"[A-Za-z0-9][\w.+-]*", source or ""):
        if re.search(r"[a-z][A-Z]|^[A-Z0-9][A-Z0-9.+-]+$|\d.*[A-Za-z]|[A-Za-z].*\d", tok) and len(tok) > 1:
            special[tok.lower()] = tok
    if not special:
        return text
    return re.sub(r"[A-Za-z0-9][\w.+-]*", lambda m: special.get(m.group(0).lower(), m.group(0))
                  if m.group(0) == m.group(0).lower() else m.group(0), text)


AMBIGUOUS = {"office", "edge", "teams", "mac", "ai", "galaxy", "pixel", "ram", "diy", "apple", "chrome",
             "windows", "copilot", "linux", "usb", "cpu", "gpu", "ssd", "wifi", "vpn", "xbox", "bluetooth"}


def lowercase_brands(text: str) -> list:
    """Brand names written all-lowercase in normal text ("microsoft", "wsus", "iphone")."""
    found = []
    for low, cased in BRANDS.items():
        if low in AMBIGUOUS or " " in low or cased == low:
            continue
        if re.search(rf"(?<![\w/.-]){re.escape(low)}(?![\w-])", text):
            found.append(low)
    return found


def _key_words(phrase: str):
    return [w for w in re.findall(r"[a-z0-9]+", phrase.lower()) if w not in STOP]


def contains_focus(text: str, focus: str) -> bool:
    """Exact phrase, or every main word of the phrase in the text (Rank Math is exact; we prefer exact)."""
    if not focus:
        return False
    t = clean(text).lower()
    if focus.lower() in t:
        return True
    words = _key_words(focus)
    return bool(words) and all(re.search(rf"\b{re.escape(w)}\b", t) for w in words)


def bad_focus(focus: str, title: str = "") -> str:
    """Return why a focus keyword is unusable, or '' if it is fine."""
    f = (focus or "").strip().lower()
    words = re.findall(r"[a-z0-9][a-z0-9.+-]*", f)
    if len(words) < 2:
        return "too short"
    if len(words) > 7:
        return "too long"
    if words[-1] in STOP or len(words[-1]) == 1:
        return f"ends with '{words[-1]}'"
    if any(len(w) == 1 and not w.isdigit() for w in words):
        return "contains a stray letter"
    if words[-1] in HEADLINE_VERBS:
        return f"cut-off headline (ends with '{words[-1]}')"
    verbs = [w for w in words[1:] if w in MID_HEADLINE]
    if verbs:
        return f"reads like a headline, not a search ('{verbs[0]}')"
    if title and not contains_focus(title, f):
        return "not in the title"
    return ""


def trim_title(text: str, limit: int = TITLE_MAX, focus: str = "") -> str:
    """Shorten at a natural break (':' ' - ' '|'), never with '...', and keep the focus keyword."""
    t = clean(text)
    if len(t) <= limit:
        return t
    parts = re.split(r"\s*(?::|\s[-–—|]\s)\s*", t)
    if parts and len(parts[0]) <= limit and len(parts[0]) >= 25 and (not focus or contains_focus(parts[0], focus)):
        return parts[0]
    cut = t[:limit + 1].rsplit(" ", 1)[0]
    words = cut.split()
    while words and (words[-1].lower().strip(",:;") in STOP or words[-1] in {"-", "–", "and"}):
        words.pop()
    return clean(" ".join(words))


def tone_down(text: str) -> str:
    t = re.sub(r"\bproven (?:steps|fixes|methods|ways|work-?arounds)\b", "steps to try", text or "", flags=re.I)
    t = re.sub(r"\b(?:proven|guaranteed|definitive|ultimate|foolproof)\s+", "", t, flags=re.I)
    t = re.sub(r"\b100%\s*|,?\s*\bworks every time\b", "", t, flags=re.I)
    return re.sub(r"\s{2,}", " ", t).strip()


def trim_description(text: str, high: int = DESC_MAX, hard: bool = False) -> str:
    """Keep whole sentences only. A description that is still too long is returned as is (check()
    reports it and the model rewrites it) unless hard=True, the last resort for fallbacks."""
    t = tone_down(clean(text))
    if t and t[-1] not in ".!?":
        t += "."
    if len(t) <= high:
        return t
    out = ""
    for s in re.split(r"(?<=[.!?])\s+", t):
        if len((out + " " + s).strip()) <= high:
            out = (out + " " + s).strip()
        else:
            break
    if len(out) >= DESC_MIN or (out and not hard):
        return out if len(out) >= DESC_MIN else t
    if not hard:
        return t
    words = t[:high].rsplit(" ", 1)[0].split()
    while words and words[-1].lower().strip(",:;") in STOP:
        words.pop()
    return clean(" ".join(words)) + "."


def check(meta_title: str, meta_desc: str, focus: str) -> list:
    """Problems with the SEO fields, in plain words (empty list = good)."""
    p = []
    if not meta_title:
        p.append("SEO title is empty")
    else:
        if not TITLE_MIN <= len(meta_title) <= TITLE_MAX:
            p.append(f"SEO title is {len(meta_title)} characters (need {TITLE_MIN}-{TITLE_MAX})")
        if not contains_focus(meta_title, focus):
            p.append("SEO title does not contain the focus keyword")
        if re.search(r"(\.\.\.|…|&amp;|&#\d+;)", meta_title):
            p.append("SEO title has '...' or an HTML entity")
        if meta_title[:1].islower() and not re.match(r"^[a-z]+[A-Z]", meta_title):
            p.append("SEO title starts with a lowercase letter")
    if not meta_desc:
        p.append("meta description is empty")
    else:
        if not DESC_MIN <= len(meta_desc) <= DESC_MAX + 2:
            p.append(f"meta description is {len(meta_desc)} characters (need {DESC_MIN}-{DESC_MAX})")
        if not contains_focus(meta_desc, focus):
            p.append("meta description does not contain the focus keyword")
        if meta_desc[:1].islower() and not re.match(r"^[a-z]+[A-Z]", meta_desc):
            p.append("meta description starts with a lowercase letter")
        if meta_desc.rstrip()[-1:] not in ".!?":
            p.append("meta description does not end with a full sentence")
        if re.search(r"(\.\.\.|…|&amp;)", meta_desc):
            p.append("meta description has '...' or an HTML entity")
        if FIRST_PERSON.search(meta_desc):
            p.append("meta description uses first person (I/my)")
        low_brands = lowercase_brands(meta_desc)
        if low_brands:
            p.append("meta description writes names in lowercase (" + ", ".join(low_brands[:3])
                     + "); the keyword was pasted in instead of written into a natural sentence")
        dw = re.findall(r"[a-z0-9]+", meta_desc.lower())
        grams = [" ".join(dw[i:i + 4]) for i in range(len(dw) - 3)]
        if len(grams) != len(set(grams)):
            p.append("meta description repeats itself")
    if OVERPROMISE.search(f"{meta_title} {meta_desc}"):
        p.append("overpromise word (proven/guaranteed/ultimate)")
    if re.search(r"\b(tested|hands-on|we tried|our test)\b", f"{meta_title} {meta_desc}", re.I):
        p.append("claims testing the site did not do (tested/hands-on)")
    why = bad_focus(focus)
    if why:
        p.append(f"focus keyword is unusable: {why}")
    return p


SYSTEM = """You write the Rank Math SEO fields for one article on systemupdate.in, a US tech news and
help site. Readers search Google for software updates, fixes and security news.

Return JSON: {"focus_keyword": "...", "meta_title": "...", "meta_description": "..."}
- focus_keyword: the 2-5 word phrase a reader would type into Google for this exact story, all
  lowercase, a complete phrase (never cut off mid-thought, never ending in a verb like "reveals" or
  "expands"). All its words must appear in the article title. Prefer one of the SEARCH SUGGESTIONS
  when it fits the story.
- meta_title: 45-60 characters. Contains the focus keyword with normal capitalization (iPhone,
  iOS, Windows 11, KB5051987), close to the start. Says what the reader gets. No site name, no
  "...", no "&", no clickbait, no year unless the title has it.
- meta_description: 130-155 characters, one or two complete sentences ending with a period.
  Starts with a capital letter. Contains the focus keyword once, worked into a natural sentence with
  normal capitalization (never pasted in lowercase, never "...announced that microsoft removes
  wsus..."). You may change word order slightly as long as all keyword words appear. Tells the reader what
  they will learn or be able to do. No first person (I, my), no hype words, no "Learn how" opener.
Only use facts from the article information given."""


def _fallback(title: str, focus: str, summary: str) -> dict:
    """Rule-based values: title trimmed at a natural break; description = the article's first
    complete sentences. The focus keyword becomes the longest phrase that both share."""
    mt = trim_title(title, TITLE_MAX, focus)
    sents = [s for s in re.split(r"(?<=[.!?])\s+", clean(summary)) if len(s.split()) >= 5
             and s[:1].isupper() and not FIRST_PERSON.search(s)]
    desc = ""
    for s in sents:
        if len((desc + " " + s).strip()) > DESC_MAX:
            break
        desc = (desc + " " + s).strip()
    if len(desc) < DESC_MIN:
        desc = trim_description((desc or title).rstrip(".") + ". See what changed, who is affected and "
                                "what to do next.", hard=True)
    desc = trim_description(desc, hard=True)
    if not focus or not (contains_focus(mt, focus) and contains_focus(desc, focus)):
        focus = shared_phrase(mt, desc) or focus
    return {"meta_title": mt, "meta_description": desc, "focus_keyword": focus}


def shared_phrase(a: str, b: str, min_words: int = 2, max_words: int = 5) -> str:
    """Longest run of 2-5 words found in both texts, not starting/ending with a stop word."""
    aw = re.findall(r"[a-z0-9][a-z0-9.+-]*", clean(a).lower())
    bt = " " + " ".join(re.findall(r"[a-z0-9][a-z0-9.+-]*", clean(b).lower())) + " "
    for n in range(min(max_words, len(aw)), min_words - 1, -1):
        for i in range(len(aw) - n + 1):
            words = aw[i:i + n]
            if words[0] in STOP or words[-1] in STOP or any(w in MID_HEADLINE for w in words):
                continue
            if f" {' '.join(words)} " in bt:
                return " ".join(words)
    return ""


def build(llm, *, title: str, focus: str, summary: str, suggestions=(), tries: int = 3) -> dict:
    """Return {focus_keyword, meta_title, meta_description, problems}. Never raises."""
    focus = (focus or "").strip().lower()
    feedback = ""
    best = None
    for _ in range(max(1, tries)):
        user = (f"ARTICLE TITLE: {title}\nCURRENT FOCUS KEYWORD: {focus or '(none)'}\n"
                f"SEARCH SUGGESTIONS: {', '.join(suggestions) or '(none)'}\n"
                f"ARTICLE SUMMARY: {summary[:900]}\n{feedback}")
        try:
            data = llm.json(SYSTEM, user, max_tokens=500, temperature=0.3)
        except Exception:
            break
        fk = clean(str(data.get("focus_keyword") or focus)).lower()
        mt = trim_title(str(data.get("meta_title") or ""), TITLE_MAX, fk)
        # Rank Math looks for the keyword in the SEO title, so that is where it must appear.
        if bad_focus(fk, mt) and focus and not bad_focus(focus, mt):
            fk = focus
        out = {"focus_keyword": fk, "meta_title": tone_down(mt),
               "meta_description": trim_description(str(data.get("meta_description") or ""))}
        out["meta_title"] = _fix_case(out["meta_title"], fk, title)
        out["meta_description"] = special_case(_fix_case(out["meta_description"], fk, ""), title)
        out["problems"] = check(out["meta_title"], out["meta_description"], fk)
        if best is None or len(out["problems"]) < len(best["problems"]):
            best = out
        if not out["problems"]:
            return out
        feedback = "PROBLEMS WITH YOUR LAST ANSWER (fix all):\n- " + "\n- ".join(out["problems"])
    fk = best["focus_keyword"] if best else focus
    if bad_focus(fk, title):
        fk = _focus_from_title(title) or fk
    fb_out = _fallback(title, fk, summary)
    fb_out["problems"] = check(fb_out["meta_title"], fb_out["meta_description"], fb_out["focus_keyword"])
    if best and len(best["problems"]) <= len(fb_out["problems"]):
        return best
    return fb_out


def _fix_case(text: str, focus: str, title: str) -> str:
    """Write the focus phrase with natural capitalisation and capitalise the first letter."""
    if focus:
        cased = natural_case(focus, title)
        text = re.sub(re.escape(focus), lambda m: cased if m.group(0) == m.group(0).lower() else m.group(0),
                      text, flags=re.I)
    if text and re.match(r"^[a-z]+[A-Z]", text):        # iPhone, iFixit, macOS, eBay: keep as is
        return text
    return text[:1].upper() + text[1:] if text else text


def _focus_from_title(title: str) -> str:
    """Last resort: product/identifier words from the title, without headline verbs or stop words."""
    words = [w for w in re.findall(r"[A-Za-z0-9][\w.+-]*", clean(title).lower())
             if w not in STOP and w not in HEADLINE_VERBS]
    return " ".join(words[:4])
