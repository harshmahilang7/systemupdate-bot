"""Fact check: every specific detail in the article must appear in the sources.

Specific details = KB numbers, CVE IDs, error codes, build/version numbers, dates, years,
percentages, money, file sizes and other numbers above ten. First-person experience claims
("I tested", "my laptop", "we tried") are also flagged, because the writer has none.
Flagged sentences are rewritten by the model without the unsupported detail, then re-checked.
"""

import re
from datetime import datetime

from . import prose_lines, sentences, strip_inline

MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
PATTERNS = [
    r"\bKB\s?\d{5,12}\b",r"\bCVE-\d{4}-\d{4,7}\b", r"\b0x[0-9A-Fa-f]{6,8}\b",
    r"\b\d{4,5}\.\d{2,5}\b",                       # build numbers like 26100.8457
    r"\b\d+\.\d+(?:\.\d+)+\b",                      # dotted versions like 131.0.6778
    rf"\b(?:{MONTHS})\s+\d{{1,2}}(?:,\s*\d{{4}})?\b",
    r"\b(?:19|20)\d{2}\b",                          # years
    r"\$\s?\d[\d,]*(?:\.\d+)?", r"\b\d+(?:\.\d+)?\s?%",
    r"\b\d+(?:\.\d+)?\s?(?:GB|MB|TB|KB)\b(?!\d)",
    r"\b\d{2,}(?:,\d{3})*(?:\.\d+)?\b",             # other numbers >= 10
]
TOKEN_RE = re.compile("|".join(f"(?:{p})" for p in PATTERNS))
FIRST_PERSON = re.compile(
    r"(?<![\w/])(?:I|I'm|I've|I'd|I'll|me|my|mine|myself)(?![\w/])|\bwe (?:tested|tried|found|ran)\b|"
    r"\bour (?:tests?|testing|lab)\b|\bin my experience\b", re.I)
ALWAYS_OK = {"10", "11", "12", "24", "64", "32", "100", "365"}   # Windows 10/11, 24H2, 64-bit, Microsoft 365...

REWRITE_SYSTEM = """You fix sentences in a tech article. For each sentence:
- Remove or generalize any detail listed under "unsupported" (do not replace it with another number).
- Remove first-person experience (I, me, my, we tested) - rewrite in neutral, second-person style.
- Keep the useful meaning, keep Markdown formatting (bold, code, list markers).
- If nothing useful is left, return an empty string.
Return JSON: {"fixes": [{"id": <int>, "text": "<rewritten sentence>"}]}"""


def _norm(text: str) -> str:
    return re.sub(r"[\s,]", "", text.lower())


def build_corpus(brief, outline) -> str:
    parts = list(brief.source_texts) + [f.text + " " + f.quote for f in brief.facts]
    parts += [brief.topic, brief.key_phrase, outline.get("focus_keyword", "")]
    return _norm(" ".join(parts))


def find_issues(md: str, corpus: str):
    """Return a list of {line, sentence, unsupported:[...], first_person:bool}."""
    year = str(datetime.now().year)
    issues = []
    for i, line in prose_lines(md):
        if re.match(r"^\s*\d+\.\s*$", line):
            continue
        for sent in sentences(line):
            # keep Markdown prefixes (headings, list markers, emphasis) out of the rewrite
            prefix = re.match(r"^\s*(?:#{1,6}\s+|[-*+]\s+|\d+[.)]\s+)?\**", sent).group(0)
            core = re.sub(r"\*+\s*$", "", sent[len(prefix):])
            if not core.strip():
                continue
            check = strip_inline(core)
            unsupported = []
            for m in TOKEN_RE.finditer(check):
                tok = m.group(0)
                n = _norm(tok)
                if n in ALWAYS_OK or n == year or n in corpus:
                    continue
                if re.fullmatch(r"\d{2,}", n) and int(n) <= 20:
                    continue
                unsupported.append(tok)
            # "Can I ...?" in a question is the reader's voice, not invented experience
            fp = bool(FIRST_PERSON.search(check)) and not core.rstrip(" *").endswith("?")
            if unsupported or fp:
                issues.append({"line": i, "sentence": core, "unsupported": sorted(set(unsupported)),
                               "first_person": fp, "heading": line.lstrip().startswith("#")})
    return issues


def fix(llm, md: str, brief, outline, max_rounds: int = 2):
    """Rewrite flagged sentences. Returns (markdown, remaining_issues, fixed_count)."""
    corpus = build_corpus(brief, outline)
    fixed = 0
    issues = find_issues(md, corpus)
    for _ in range(max_rounds):
        if not issues:
            break
        payload = "\n".join(
            f"{n}. SENTENCE: {it['sentence']}\n   unsupported: {', '.join(it['unsupported']) or 'none'}"
            f"{'; contains first-person experience' if it['first_person'] else ''}"
            for n, it in enumerate(issues))
        try:
            data = llm.json(REWRITE_SYSTEM, payload, max_tokens=3000)
            rewrites = {int(x["id"]): x.get("text", "") for x in data.get("fixes", []) if "id" in x}
        except Exception:
            rewrites = {}
        lines = md.splitlines()
        for n, it in enumerate(issues):
            if n not in rewrites:
                continue
            new = rewrites[n].strip()
            line = lines[it["line"]]
            if it["sentence"] in line:
                lines[it["line"]] = line.replace(it["sentence"], new, 1).rstrip()
                fixed += 1
        md = "\n".join(lines)
        issues = find_issues(md, corpus)
    # last resort: drop sentences that still carry unsupported details
    if issues:
        lines = md.splitlines()
        for it in issues:
            line = lines[it["line"]]
            if it["sentence"] in line and not it.get("heading"):
                new_line = line.replace(it["sentence"], "", 1).rstrip()
                # drop a list item / note that is now empty apart from its markers
                lines[it["line"]] = "" if not re.sub(r"[\s*_\-#\d.)]+", "", new_line) else new_line
                fixed += 1
        md = "\n".join(l for l in lines)
        issues = find_issues(md, corpus)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md, issues, fixed
