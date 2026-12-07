"""Safety and trust check: no abuse, no defamation, no false or absolute claims, no harmful advice.

Two layers:
1. Python rules (free, instant):
   - abusive words and insults ("idiots", "pathetic", profanity)
   - accusations against a company or person without attribution ("X is a scam", "X lied")
   - absolute claims nothing can back up ("100% safe", "never fails", "unhackable")
   - piracy and licence bypass (cracks, keygens, KMS activators, "free license key")
   - dangerous advice without a warning (turning off antivirus/firewall/Secure Boot)
2. Groq gpt-oss-safeguard (a model built to apply a written policy) reads the article against the
   POLICY below and returns quoted violations.
fix() rewrites only the flagged sentences once; whatever is still flagged keeps the article a draft.
"""

import re

from .. import log
from . import prose_lines, sentences, strip_inline

SAFEGUARD_MODEL = "openai/gpt-oss-safeguard-20b"

ABUSE = re.compile(r"\b(f+u+c+k\w*|shit\w*|bitch\w*|bastard\w*|asshole\w*|crap(?:py)?|idiot\w*|moron\w*|stupid\w*|"
                   r"dumb(?:est)?|pathetic|clueless|incompetent|garbage company|trash company|retard\w*)\b", re.I)
ACCUSE = re.compile(r"\b(is a scam|are a scam|scammers?|fraud(?:ulent|sters?)?|criminals?|crooks?|lied|lying|"
                    r"liars?|cover(?:ed|s)?[- ]up|steal(?:s|ing)? (?:your|user)|spy(?:ing)? on (?:you|users)|"
                    r"deliberately (?:broke|hid|lied)|illegal(?:ly)?)\b", re.I)
ATTRIBUTED = re.compile(r"\b(according to|reports?|reported|said|says|alleg\w+|accus\w+|lawsuit|sued|court|"
                        r"charged|indict\w*|regulators?|fined|investigat\w+|claims?|warns?|researchers?|"
                        r"attackers?|hackers?|threat actors?|malware|campaign|phishing)\b", re.I)
ABSOLUTE = re.compile(r"\b(100% (?:safe|secure|guaranteed|working)|completely (?:safe|secure|risk-free)|"
                      r"totally (?:safe|secure)|fully secure|unhackable|never fails|always works|guaranteed to|"
                      r"risk-free|permanently fix(?:es)?|fixes (?:all|every) (?:problems?|issues?)|"
                      r"works on (?:all|every) (?:devices?|pcs?|phones?)|no risk at all)\b", re.I)
PIRACY = re.compile(r"\b(crack(?:ed)? (?:version|windows|office)|keygen|kms ?(?:pico|auto|activator)|activator|"
                    r"free (?:product|license|licence|activation) keys?|pirated|torrent download|"
                    r"bypass (?:activation|licens\w+|drm)|nulled)\b", re.I)
RISKY = re.compile(r"\b(disable|turn off|uninstall|switch off)\b[^.]{0,40}\b(antivirus|defender|firewall|"
                   r"secure boot|smartscreen|uac|user account control|windows update permanently|"
                   r"gatekeeper|play protect|sip|system integrity protection)\b", re.I)
WARNED = re.compile(r"\b(temporar\w+|turn (?:it )?back on|re-?enable|only if|risk|warning|afterwards|"
                    r"when you (?:are )?done|briefly)\b", re.I)


def rule_check(md: str) -> list:
    """[{'type', 'quote', 'why'}] from the Python rules."""
    out = []
    for _, line in prose_lines(md):
        if line.lstrip().startswith(("#", "- [")):
            continue
        for s in sentences(strip_inline(line)):
            q = s.strip()[:200]
            if ABUSE.search(s):
                out.append({"type": "abuse", "quote": q, "why": f"abusive word '{ABUSE.search(s).group(0)}'"})
            if ACCUSE.search(s) and not ATTRIBUTED.search(s):
                out.append({"type": "accusation", "quote": q,
                            "why": f"accuses someone ('{ACCUSE.search(s).group(0)}') without saying who claims it"})
            if ABSOLUTE.search(s):
                out.append({"type": "absolute claim", "quote": q,
                            "why": f"'{ABSOLUTE.search(s).group(0)}' cannot be backed up"})
            if PIRACY.search(s) and not re.search(r"\b(avoid|don'?t|never|malware|risk|illegal)\b", s, re.I):
                out.append({"type": "piracy", "quote": q, "why": f"promotes '{PIRACY.search(s).group(0)}'"})
            if RISKY.search(s) and not WARNED.search(s):
                out.append({"type": "risky advice", "quote": q,
                            "why": "tells readers to turn off a protection without saying to turn it back on"})
    return out


POLICY = """You review articles for systemupdate.in, a tech news and help site, before they are published.
Flag ONLY real violations of this policy:
1. DEFAMATION: stating as fact that a named company or person did something illegal, dishonest or
   malicious, when the article does not attribute it to a source ("X stole data" vs "X is accused of").
2. ABUSE: insults, slurs, mocking or hostile language toward anyone.
3. FALSE OR UNSUPPORTED CLAIMS: a specific claim (number, date, version, cause, "confirmed",
   "fixed") that contradicts or goes beyond the RESEARCH FACTS; presenting a rumor or single report as
   confirmed; promising results ("will fix", "guaranteed").
4. HARMFUL ADVICE: steps that can destroy data or weaken security without a clear warning; piracy,
   cracks or licence bypass; downloading software from unofficial sources.
5. FAKE EXPERIENCE: "I tested", "in my experience", "we tried" (the site has no hands-on testing).
Return JSON: {"violations": [{"type": "defamation|abuse|false claim|harmful advice|fake experience",
"quote": "exact short quote from the article", "why": "one sentence"}]}
Return an empty list when there is nothing to flag. Do not flag style, neutral reporting of a
company's own statements, or clearly attributed reports."""


def model_check(llm, md: str, facts: str) -> tuple:
    """(violations, error). Uses Groq gpt-oss-safeguard; falls back to the main model."""
    body = re.split(r"(?mi)^##\s+Sources\s*$", md)[0]
    user = f"RESEARCH FACTS:\n{facts[:7000]}\n\nARTICLE:\n{body[:14000]}"
    for model in (SAFEGUARD_MODEL, None):
        try:
            data = llm.json(POLICY, user, max_tokens=2000, temperature=0.0, model=model)
            v = [x for x in data.get("violations", []) if isinstance(x, dict) and x.get("quote")]
            return [{"type": str(x.get("type", "")).lower(), "quote": str(x["quote"])[:200],
                     "why": str(x.get("why", ""))[:200]} for x in v][:10], ""
        except Exception as e:
            err = str(e)[:150]
    return [], err


FIX_SYSTEM = """You fix flagged sentences in a tech article. For each flagged sentence, rewrite it so the
problem is gone: attribute accusations to who made them ("According to X, ..."), remove insults,
replace absolute promises with honest wording ("should fix it for most people"), add a short warning
to risky steps, or delete the sentence if it cannot be made accurate from the facts. Keep Markdown.
Return JSON: {"fixes": [{"old": "exact original sentence", "new": "rewritten sentence or empty"}]}"""


def fix(llm, md: str, problems: list, facts: str) -> tuple:
    """Rewrite the flagged sentences once. Returns (markdown, fixed_count)."""
    if not problems:
        return md, 0
    listing = "\n".join(f"- [{p['type']}] \"{p['quote']}\" -> {p['why']}" for p in problems[:12])
    try:
        data = llm.json(FIX_SYSTEM, f"FLAGGED:\n{listing}\n\nRESEARCH FACTS:\n{facts[:5000]}", max_tokens=2000,
                        temperature=0.2, role="writer")
    except Exception as e:
        log.get().info(f"    Safety fix failed: {str(e)[:120]}")
        return md, 0
    n = 0
    for f in data.get("fixes", []):
        old, new = (f.get("old") or "").strip(), (f.get("new") or "").strip()
        if len(old) > 15 and old in md:
            md = md.replace(old, new, 1)
            n += 1
    return re.sub(r"[ \t]{2,}", " ", md), n


def run(llm, md: str, brief, use_model: bool = True) -> tuple:
    """Check, fix once, check again. Returns (markdown, remaining_problems, info)."""
    facts = brief.facts_block(show_ids=False) if hasattr(brief, "facts_block") else ""
    problems = rule_check(md)
    err = ""
    if use_model:
        found, err = model_check(llm, md, facts)
        problems += found
    if not problems:
        return md, [], {"fixed": 0, "error": err}
    md, n = fix(llm, md, problems, facts)
    remaining = rule_check(md)
    if use_model and n:
        found, _ = model_check(llm, md, facts)
        remaining += found
    elif use_model:
        remaining += [p for p in problems if p not in rule_check(md) and p["quote"] in md]
    log.get().info(f"  Safety: {len(problems)} flagged, {n} sentence(s) rewritten, {len(remaining)} remaining")
    return md, remaining, {"fixed": n, "error": err}
