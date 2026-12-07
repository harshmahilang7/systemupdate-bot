"""Find new fix/how-to topics from what people in the US type into Google (autocomplete, gl=us).

Each seed ("windows 11 start menu", "iphone wifi") is expanded with problem words; suggestions that
describe a problem ("... not working", "... error 0x...", "... stuck on ...") become
"How to fix <suggestion>" topics. Topics close to an existing one are skipped.
"""

import re

from .demand import suggest

SEEDS = {
    "windows": ["windows 11", "windows 10", "windows update", "windows 11 update", "file explorer",
                "microsoft store", "windows defender", "outlook", "onedrive", "microsoft teams", "excel",
                "word", "windows 11 wifi", "windows 11 bluetooth", "windows 11 audio", "printer windows 11"],
    "android": ["android", "samsung phone", "google pixel", "play store", "android auto", "whatsapp android",
                "android wifi", "android bluetooth", "gmail app", "google wallet", "wifi calling android",
                "visual voicemail android", "t-mobile esim android"],
    "apple": ["iphone", "ios 26", "ios update", "ipad", "macbook", "macos", "airpods", "icloud",
              "apple watch", "facetime", "imessage", "carplay", "apple pay", "airdrop", "wifi calling iphone",
              "visual voicemail iphone", "iphone esim", "iphone cellular data", "verizon iphone",
              "t-mobile iphone", "at&t iphone"],
    "browser": ["chrome", "google chrome", "microsoft edge", "firefox", "youtube in chrome"],
}
PROBLEM_WORDS = ["not working", "error", "keeps crashing", "stuck", "not showing", "not connecting",
                 "won't", "black screen", "battery drain"]
PROBLEM = re.compile(r"\b(not (?:working|showing|connecting|loading|opening|syncing|charging|responding|"
                     r"updating|downloading|installing|turning on|detected|sending|receiving)|error|"
                     r"crash\w*|stuck|frozen|freez\w*|won'?t|can'?t|black screen|blue screen|"
                     r"drain\w*|failed|keeps \w+ing|disconnect\w*|no sound|slow)\b", re.I)
JUNK = re.compile(r"\b(reddit|youtube video|meme|song|lyrics|download free|crack|apk|hack|jailbreak|"
                  r"today|right now|outage|down detector|is down|near me|\d{4} (?:reddit|forum)|"
                  r"meaning|in hindi|in urdu|ps[45]|xbox|fortnite|roblox|minecraft)\b", re.I)


FILLER = set("""not working error errors code showing connecting loading opening responding keeps crashing
crash crashes stuck won t can t on in at with after when properly phone mobile device data internet
group chat car screen randomly suddenly anymore today again fix how to the a my is and or
message logs log icon laptop pc computer""".split())


def _specific(s: str, seed: str) -> bool:
    """True if the suggestion names something concrete (a feature, app, code or symptom) beyond the
    seed and the problem words: 'iphone error 4013' yes, 'iphone not working properly' no."""
    if re.search(r"\b(0x[0-9a-f]{4,}|\d{2,})\b", s, re.I):
        return True
    words = set(re.findall(r"[a-z0-9]+", s.lower())) - set(re.findall(r"[a-z0-9]+", seed.lower())) - FILLER
    return len(words) >= 1


def _norm(t):
    t = re.sub(r"^(how to fix|how to|fix)\s+", "", t.lower())
    return set(re.findall(r"[a-z0-9]+", t)) - {"the", "a", "on", "in", "my", "to", "is", "how", "fix"}


def _similar(a, b) -> bool:
    x, y = _norm(a), _norm(b)
    return bool(x and y) and len(x & y) / max(1, min(len(x), len(y))) >= 0.8


def candidates(region: str = "usa", per_platform: int = 15, suggest_fn=suggest) -> list:
    """[{'topic', 'platform', 'source': 'autocomplete'}] -- not yet de-duplicated against the site."""
    out = []
    for platform, seeds in SEEDS.items():
        found = []
        for seed in seeds:
            for q in [f"how to fix {seed}"] + [f"{seed} {w}" for w in PROBLEM_WORDS[:4]]:
                for s in suggest_fn(q, region):
                    s = re.sub(r"\s+", " ", s.strip().lower())
                    s = re.sub(r"^(how to fix|how to|fix)\s+", "", s)
                    if not (3 <= len(s.split()) <= 9) or not PROBLEM.search(s) or JUNK.search(s) \
                            or not _specific(s, seed):
                        continue
                    if any(_similar(s, f) for f in found):
                        continue
                    found.append(s)
            if len(found) >= per_platform:
                break
        out += [{"topic": f"How to fix {s}", "platform": platform, "source": "autocomplete"}
                for s in found[:per_platform]]
    return out


def new_topics(existing: list, region: str = "usa", per_platform: int = 15, suggest_fn=suggest,
               is_published=lambda t: False) -> list:
    """Candidates that don't overlap the existing topic list or an article already on the site."""
    have = [t["topic"] for t in existing]
    fresh = []
    for c in candidates(region, per_platform, suggest_fn):
        if any(_similar(c["topic"], h) for h in have + [f["topic"] for f in fresh]):
            continue
        if is_published(c["topic"]):
            continue
        fresh.append(c)
    return fresh
