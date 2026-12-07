"""Deterministic clean-up: banned phrases, UK spellings, stray formatting."""

import re

REPLACE = {
    r"\butili[sz]e\b": "use", r"\butili[sz]es\b": "uses", r"\butili[sz]ing\b": "using",
    r"\bfacilitate\b": "help", r"\bcommence\b": "start", r"\bin order to\b": "to",
    r"\bleverage\b": "use", r"\bseamless(ly)?\b": "smooth", r"\brobust\b": "reliable",
    r"\bplethora of\b": "many", r"\bmyriad of\b": "many", r"\ba myriad\b": "many",
}
DELETE_PHRASES = [
    r"\bIt(?:'s| is) worth noting that\s*", r"\bIt is important to note that\s*",
    r"\bIn today's digital (?:age|world),?\s*", r"\bIn conclusion,?\s*", r"\bAt the end of the day,?\s*",
    r"\bRest assured,?\s*", r"\bLook no further[.!]?\s*", r"\bBuckle up[.!]?\s*",
    r"\b(?:Let's|let us) (?:dive|delve) (?:in|into it)[.!]?\s*",
]
UK_TO_US = {
    "colour": "color", "behaviour": "behavior", "favourite": "favorite", "organise": "organize",
    "optimise": "optimize", "prioritise": "prioritize", "recognise": "recognize", "licence": "license",
    "centre": "center", "analyse": "analyze", "catalogue": "catalog", "defence": "defense",
    "customise": "customize", "minimise": "minimize", "maximise": "maximize", "realise": "realize",
}


FACT_MARKERS = [
    r"\s*[\[【]\s*F\d{1,3}(?:\s*[,;–-]\s*F?\d{1,3})*\s*[\]】]",      # [F2], 【F2】, [F2, F5], [F2-F4]
    r"\s*\((?:see\s+)?F\d{1,3}(?:\s*[,;]\s*F?\d{1,3})*\)",            # (F3), (see F11)
    r"[,;]?\s*\bsee F\d{1,3}\b",                                       # see F11
]
MARKER_RE = re.compile(r"[【】]|\[\s*F\d{1,3}\b|\bsee F\d{1,3}\b|\(F\d{1,3}\)")


def strip_fact_markers(line: str) -> str:
    """Remove research-brief fact labels that a model copied into the article."""
    for pat in FACT_MARKERS:
        line = re.sub(pat, "", line, flags=re.I)
    return line.replace("【", "").replace("】", "")


def _balance_emphasis(line: str) -> str:
    """Remove a lone '*' left behind when part of an italic note was edited out."""
    body = re.sub(r"^\s*[*-]\s+", "", line)            # ignore a bullet marker
    body = re.sub(r"`[^`]*`", "", body)
    if re.sub(r"\*\*", "", body).count("*") % 2 == 0:
        return line
    lone = list(re.finditer(r"(?<!\*)\*(?!\*)", line))
    lone = [m for m in lone if not re.match(r"^\s*$", line[:m.start()]) or line[m.end():m.end() + 1] != " "]
    if not lone:
        return line
    m = lone[-1]
    return line[:m.start()] + line[m.end():]


def fix_focus_phrase(md: str, focus: str, title: str) -> str:
    """Write the focus keyword with natural casing (taken from the title) and without bold."""
    if not focus:
        return md
    m = re.search(re.escape(focus), title, re.I)
    cased = m.group(0) if m else None
    pattern = re.compile(r"\*\*(" + re.escape(focus) + r")\*\*", re.I)
    md = pattern.sub(lambda x: x.group(1), md)
    def _plain_lower(s):   # "windows 11 boot loop after KB5132061" counts as lowercase
        words = [w for w in re.findall(r"[A-Za-z][\w-]*", s) if not re.match(r"(?i)(kb\d|cve-|0x)", w)]
        return bool(words) and all(w == w.lower() for w in words)

    if cased:
        md = re.sub(r"(?<![\w/-])" + re.escape(focus) + r"(?![\w/-])",
                    lambda x: cased if _plain_lower(x.group(0)) else x.group(0), md, flags=re.I)
    return md


def polish(md: str) -> str:
    out_lines, in_code = [], False
    for line in md.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            out_lines.append(line)
            continue
        if in_code:
            out_lines.append(line)
            continue
        line = strip_fact_markers(line)
        for pat in DELETE_PHRASES:
            # delete the filler phrase and re-capitalise the word that now starts the sentence
            line = re.sub(r"((?:^|[.?]\s+)(?:\s*(?:[-*]|\d+\.)\s+)?)" + pat + r"([a-z])",
                          lambda m: m.group(1) + m.group(2).upper(), line, flags=re.I)
            line = re.sub(pat, "", line, flags=re.I)
        for pat, rep in REPLACE.items():
            line = re.sub(pat, rep, line, flags=re.I)
        for uk, us in UK_TO_US.items():
            line = re.sub(rf"\b{uk}(s|d|r|rs|ing|ation|ations)?\b",
                          lambda m: us + (m.group(1) or ""), line, flags=re.I)
        line = re.sub(r"(?<=\w)  +(?=\w)", " ", line)
        line = _balance_emphasis(line)
        out_lines.append(line.rstrip())
    text = "\n".join(out_lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"
