"""Editorial screen: drop deals, opinion/review pieces and off-niche items, then label the rest.

Step 1 (rules, free): obvious deals, first-person opinion, listicles of "tricks", entertainment.
Step 2 (one LLM call per batch): label each remaining item and give a short search phrase.
"""

import re

from .. import log

DEAL = re.compile(
    r"(\$\d|\d+\s?% off|\bdeal(s)?\b|\bsale\b|\bdiscount|\bcoupon|\bprice (drop|cut)|lowest price|"
    r"\bsave \$|\bsave \d+%|black friday|cyber monday|prime day|gift guide|\bgiveaway|\bbest .* to buy\b|"
    r"\bunder \$\d|\bbundle\b|\bpre-?order)", re.I)
OPINION = re.compile(
    r"(\bI\b|\bI'm\b|\bI've\b|\bmy\b|\bwe tried\b|\breview\b|hands-on|\bpodcast\b|this week in|"
    r"weekly (roundup|recap)|\bopinion\b|\beditorial\b|you('re| are) probably missing|"
    r"never tell you|\bfavorite\b|\bfavourite\b|\bquiz\b|\bpoll\b|\bsweet spot\b|\bcan'?t match\b|"
    r"\byou should\b|\bshould (buy|switch|stop|ditch)\b|\bhere'?s why\b|\bis (overrated|underrated|better)\b|"
    r"\bi (switched|ditched|tried|use|love|hate)\b|\bthings i\b|\breasons (why|to)\b|\bbest .* (for|of) 20\d\d\b)",
    re.I)
OFF_NICHE = re.compile(
    r"(\bmovie\b|\bfilm\b|\btrailer\b|\bseason \d|\bnetflix\b|\bhbo\b|\bdisney\+|\bshrek\b|\bnails\b|"
    r"\bfashion\b|\bcelebrity\b|\bsports?\b|\bnfl\b|\bnba\b|\bcrypto(currency)?\b|\bbitcoin\b|"
    r"\bgame review\b|\bstock\b|\bearnings\b|\blayoffs?\b|\blawsuit\b|\b3d print)", re.I)

RUMOR = re.compile(
    r"(\brumou?r|(?<!data )(?<!memory )(?<!credential )(?<!password )\bleak(s|ed)?\b(?!\s+(of|exposes|hits)\b)|"
    r"\breportedly\b|\btipster|\brenders?\b|\bconcept\b|\bdummy units?|"
    r"\bcould (launch|arrive|debut|get|feature)|\bexpected to (launch|arrive|debut|feature)|\bspotted in\b|"
    r"\bclaims? (a )?report)", re.I)
HOBBY = re.compile(
    r"(\bDIY\b|\bESP32\b|\bArduino\b|\bRaspberry Pi (project|build)|\bbuild your own\b|\bmaker\b|"
    r"\bhomebrew\b|\bretro (build|mod)|\benthusiast (tries|builds|runs)|"
    r"\bon (DDR1|ancient|old)[- ]\w*\s*hardware\b|\bnixie\b)", re.I)

LABELS = ("fix", "update", "security", "explainer", "news", "offtopic")

SYSTEM = """You are the news editor of a US tech help site about software updates, fixes and security
(Windows, Android, iPhone/Mac, Chrome/Firefox/Edge, Linux, Microsoft 365, drivers).
Readers want: what changed, whether it affects them, and how to fix or update.
Label each headline:
- fix: a bug, error, crash or problem users need to solve
- update: a software update, release, rollout or new version/feature
- security: a vulnerability, patch, exploit, breach or advisory that affects users
- explainer: a useful how-it-works or how-to topic (not news of the day)
- news: other relevant software news for these platforms
- offtopic: deals, shopping, opinion, reviews, hardware launches without a software angle, company
  business, patents and lawsuits, stock and earnings, entertainment, video games and game launchers,
  AI chatbot plans/pricing/usage limits, sports, rumors and leaks about unannounced products,
  hobby/DIY/maker projects, one person's experiment, sponsored posts, stories that only matter outside
  the United States (India/UK/EU-only launches, prices or carriers, local payment or ID apps)
A story is only "fix" if readers can do something to solve a problem on their own device.
Also give key_phrase: the 2-6 word phrase a reader would type into Google for this story
(example: "windows 11 recovery tool", "chrome 131 update", "cve-2026-1234 exploit").
Return JSON: {"items": [{"id": <int>, "label": "<label>", "key_phrase": "<phrase>"}]}"""


# Stories only readers outside the US care about (the site writes for a US audience).
NON_US = re.compile(r"(\bin India\b|\bIndia (?:launch|price|sale|availability|variant)|\bIndian (?:users|market|"
                    r"version)|₹|\bRs\.?\s?\d|\brupees?\b|\blakh\b|\bcrore\b|\bJio\b|\bAirtel\b|\bVodafone Idea\b|"
                    r"\bBSNL\b|\bUPI\b|\bAadhaar\b|\bFlipkart\b|\bDigiLocker\b|\bIRCTC\b|\bPaytm\b|\bPhonePe\b|"
                    r"\bin (?:the )?(?:UK|EU|Europe|China|Japan|Pakistan|Bangladesh)\b only|\bChina[- ]only\b)", re.I)


def rule_reject(title: str, allow_rumors: bool = False, region: str = "usa"):
    if region == "usa" and NON_US.search(title):
        return "non-us"
    if DEAL.search(title):
        return "deal"
    if RUMOR.search(title) and not allow_rumors:
        return "rumor"
    if HOBBY.search(title):
        return "off-niche"
    if OPINION.search(title):
        return "opinion"
    if OFF_NICHE.search(title):
        return "off-niche"
    return None


def screen(items, llm, batch_size: int = 60, allow_rumors: bool = False, region: str = "usa"):
    """Return kept items (with .label and .key_phrase set) and a dict of rejection counts."""
    logger = log.get()
    rejected = {"deal": 0, "opinion": 0, "off-niche": 0, "offtopic": 0, "rumor": 0, "non-us": 0}
    kept = []
    for it in items:
        reason = rule_reject(it.title, allow_rumors, region)
        if reason and not it.official:
            rejected[reason] += 1
        else:
            kept.append(it)

    labelled = []
    for start in range(0, len(kept), batch_size):
        batch = kept[start:start + batch_size]
        lines = "\n".join(f"{n}. [{it.site}] {it.title} | {it.summary[:140]}" for n, it in enumerate(batch))
        try:
            data = llm.json(SYSTEM, lines, max_tokens=4000, role="light")
            labels = {int(d["id"]): d for d in data.get("items", []) if "id" in d}
        except Exception as e:
            logger.info(f"  Screening model call failed ({e}); keeping official sources only for this batch")
            labels = {n: {"label": "news" if it.official else "offtopic", "key_phrase": ""}
                      for n, it in enumerate(batch)}
        for n, it in enumerate(batch):
            d = labels.get(n, {})
            label = d.get("label", "offtopic") if d.get("label") in LABELS else "offtopic"
            if label == "offtopic" and not it.official:
                rejected["offtopic"] += 1
                continue
            it.label = label if label != "offtopic" else "news"
            it.key_phrase = (d.get("key_phrase") or "").strip().lower()
            labelled.append(it)

    logger.info(f"  Screen: kept {len(labelled)} of {len(items)} items "
                f"(dropped {rejected['deal']} deals, {rejected['rumor']} rumors/leaks, {rejected['opinion']} opinion/reviews, "
                f"{rejected['off-niche'] + rejected['offtopic']} off-topic)")
    return labelled, rejected
