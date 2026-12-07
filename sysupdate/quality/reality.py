"""Reality checks: catch details that cannot be true for the product the article is about.

The September 2026 iPhone 18 Pro article showed the pattern: an iPhone 18 with a "Lightning port",
"enable BitLocker and Intune" advice for a phone, iOS 18 release notes for a 2026 iPhone. Fact
checks only compare numbers with the sources; these rules catch platform mix-ups, and
rumor_status() stops leaks and renders from being written up (or illustrated) as real products.
"""

import re

PHONE = re.compile(r"\b(iphone|ipad|galaxy [sazm]|galaxy (?:tab|watch|buds)|pixel \d|android phone|"
                   r"smartphone|one ui|ios \d|ipados)\b", re.I)
MAC = re.compile(r"\b(macos|macbook|imac|mac mini|mac studio)\b", re.I)
WINDOWS = re.compile(r"\b(windows (?:1[01]|server)|kb\d{6,8}|winre)\b", re.I)
DESKTOP_ONLY = re.compile(r"\b(BitLocker|Intune|Group Policy|gpedit|regedit|Registry Editor|Device Manager|"
                          r"Command Prompt|PowerShell|sfc /scannow|DISM|Control Panel|BIOS|UEFI)\b")
WINDOWS_ONLY = re.compile(r"\b(sfc /scannow|DISM|regedit|Registry Editor|Device Manager|Control Panel|"
                          r"Windows Update|WinRE|BitLocker)\b")
RUMOR_WORDS = re.compile(r"\b(rumou?r(?:ed|s)?|leak(?:ed|s|er)?|reportedly|tipster|purported(?:ly)?|"
                         r"alleged(?:ly)?|could (?:launch|arrive|debut)|expected to (?:launch|arrive|debut)|"
                         r"concept (?:render|design|video)|renders?\b|dummy units?|supply chain sources|"
                         r"analyst (?:says|claims|predicts)|according to (?:a )?(?:leak|rumor))\b", re.I)


def check(md: str, title: str, topic: str = "") -> list:
    """Platform/product contradictions in the article text. Each item is one plain sentence."""
    head = f"{title} {topic}"
    body = re.split(r"(?mi)^##\s+(?:Sources|Related guides)\s*$", md)[0]
    body_nocode = re.sub(r"```.*?```", " ", body, flags=re.S)
    issues = []
    about_phone = bool(PHONE.search(head)) and not WINDOWS.search(head) and not MAC.search(head)
    if about_phone:
        found = sorted({m.group(0) for m in DESKTOP_ONLY.finditer(body_nocode)})
        if found:
            issues.append(f"phone/tablet article gives desktop-only advice ({', '.join(found[:4])})")
    m = re.search(r"\biphone (1[5-9]|2\d)\b", head, re.I)
    if m and re.search(r"\blightning (?:port|cable|connector)\b", body_nocode, re.I):
        issues.append(f"iPhone {m.group(1)} has USB-C, but the article mentions a Lightning port")
    if MAC.search(head) and not WINDOWS.search(head):
        found = sorted({x.group(0) for x in WINDOWS_ONLY.finditer(body_nocode)})
        if found:
            issues.append(f"Mac article gives Windows-only steps ({', '.join(found[:4])})")
    if re.search(r"\b(iphone 1[7-9]|iphone 2\d)\b", head, re.I):
        old = re.findall(r"\biOS 1[0-9](?:\.\d+)?\b", body_nocode)
        if old:
            issues.append(f"article about a 2025+ iPhone mentions an old iOS version ({old[0]}); "
                          "Apple moved to iOS 26 in 2025")
    # Recovery environment: there is no running Windows to service, so DISM needs /Image:, not /Online
    for sec in re.split(r"(?m)^##+\s", body):
        if re.search(r"\b(WinRE|recovery environment|installation (?:media|USB|drive)|Repair your computer|"
                     r"boot from (?:the )?(?:USB|installation))\b", sec, re.I) \
                and re.search(r"DISM(?:\.exe)?\s+/Online", sec, re.I) and not re.search(r"/Image:", sec, re.I):
            issues.append("recovery-environment steps use DISM /Online; offline repair needs DISM /Image:C:\\ "
                          "(or move the DISM step to the 'Windows still starts' part)")
            break
    return issues


def rumor_status(brief) -> dict:
    """{'rumor': bool, 'why': str}. A story is a rumor when its sources talk in leak/rumor terms
    and no official source confirms it."""
    if getattr(brief, "official_count", 0) >= 1:
        return {"rumor": False, "why": ""}
    titles = " ".join([brief.topic] + [s.get("title", "") for s in brief.sources])
    texts = " ".join(t[:4000] for t in getattr(brief, "source_texts", [])[:6])
    t_hits = RUMOR_WORDS.findall(titles)
    b_hits = RUMOR_WORDS.findall(texts)
    if t_hits or len(b_hits) >= 4:
        words = sorted({h.lower() for h in t_hits + b_hits})[:4]
        return {"rumor": True, "why": "no official source and the sources use " + ", ".join(words)}
    return {"rumor": False, "why": ""}


def hedged(title: str) -> bool:
    """Does a headline say the story is unconfirmed?"""
    return bool(re.search(r"\b(rumou?r|leak|reportedly|report|could|may|might|tipped|alleged|claims?)\b",
                          title, re.I))
