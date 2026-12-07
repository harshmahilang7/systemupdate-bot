"""Search-demand signals from Google autocomplete (free, no key).

Gives: a focus keyword people actually type, related queries, and real questions for the FAQ.
"""

import re

import requests

from .collect import UA

QUESTION_PREFIXES = ("how to", "why is", "what is", "can i", "does", "is", "how do i")


def suggest(query: str, region: str = "usa"):
    gl = "in" if region == "india" else "us"
    try:
        r = requests.get("https://suggestqueries.google.com/complete/search",
                         params={"client": "firefox", "hl": "en", "gl": gl, "q": query},
                         headers=UA, timeout=10)
        data = r.json()
        return [s for s in data[1] if isinstance(s, str)]
    except Exception:
        return []


def _words(text):
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def demand(key_phrase: str, region: str = "usa") -> dict:
    """Return {focus_keyword, related, questions, has_demand}."""
    phrase = re.sub(r"\s+", " ", key_phrase.lower()).strip()[:80]
    base = suggest(phrase, region)
    words = _words(phrase)
    questions = []
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=6) as pool:
        lists = list(pool.map(lambda p: (p, suggest(f"{p} {phrase}", region)), QUESTION_PREFIXES))
    for prefix, sugg in lists:
        questions += [s for s in sugg if s.startswith(prefix)]
    # A suggestion that keeps most of the phrase's words is a good focus keyword.
    focus = phrase
    for s in base:
        if len(_words(s) & words) >= max(2, int(len(words) * 0.6)) and len(s.split()) <= 8:
            focus = s
            break
    related = [s for s in base if s != focus][:6]
    seen, uniq_q = set(), []
    for q in questions:
        if q not in seen and len(q.split()) >= 4:
            seen.add(q)
            uniq_q.append(q)
    return {"focus_keyword": focus, "related": related, "questions": uniq_q[:6],
            "has_demand": bool(base)}
