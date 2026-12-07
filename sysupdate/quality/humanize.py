"""Find and fix text that reads as machine-written.

analyze() is pure Python and free: it scores every section for patterns readers (and Google's
helpful-content systems) associate with mass-produced AI text:
  - stock phrases ("delve", "game-changer", "in today's fast-paced", "whether you're ...")
  - filler transitions at the start of sentences ("Additionally,", "Moreover,", "Overall,")
  - the same opener over and over ("The ... The ... The ...")
  - flat rhythm: every sentence about the same length
  - heavy em-dash use, "not only ... but also", "it's not just X, it's Y"
  - source names stacked in brackets after sentences "(SecurityWeek, The Hacker News)"
rewrite() sends only the flagged sections to the model with a style brief, keeping facts,
headings, steps and code. The pipeline re-runs the fact and originality checks afterwards.
"""

import re
import statistics

from .. import log
from . import prose_lines, sentences, strip_inline

AI_PHRASES = [
    r"\bdelve[sd]?\b", r"\bdelving\b", r"\bdive (?:deep )?into\b", r"\bdeep dive\b", r"\bgame[- ]changer\b",
    r"\bgame[- ]changing\b", r"\bseamless(?:ly)?\b", r"\brobust\b", r"\bleverag(?:e|es|ing)\b",
    r"\bunlock(?:s|ing)? (?:the|a|new|its|your)\b", r"\bempower(?:s|ing)?\b", r"\belevate[sd]?\b",
    r"\bnavigat(?:e|ing) the\b", r"\bin today'?s (?:fast-paced|digital|ever)", r"\bever[- ]evolving\b",
    r"\blandscape\b", r"\brealm of\b", r"\btapestry\b", r"\bplethora\b", r"\bmyriad\b", r"\ba testament to\b",
    r"\bit'?s worth noting\b", r"\bit is important to note\b", r"\bimportant to remember\b",
    r"\bin conclusion\b", r"\bat the end of the day\b", r"\bbuckle up\b", r"\blook no further\b",
    r"\brest assured\b", r"\bwhether you'?re\b", r"\bfear not\b", r"\bstay tuned\b", r"\bkeep in mind that\b",
    r"\bthe bottom line\b", r"\bpeace of mind\b", r"\bin the world of\b", r"\bwhen it comes to\b",
    r"\bharness(?:es|ing)? the power\b", r"\bcutting[- ]edge\b", r"\bstate[- ]of[- ]the[- ]art\b",
    r"\bparamount\b", r"\bpivotal\b", r"\bcrucial(?:ly)?\b", r"\bnotably\b", r"\bmeticulous(?:ly)?\b",
    r"\bcomprehensive guide\b", r"\bultimate guide\b", r"\bboasts?\b", r"\bsleek\b", r"\bstreamline[sd]?\b",
    r"\bnot only\b[^.]{3,80}\bbut also\b", r"\bit'?s not just\b[^.]{3,60}, it'?s\b",
    r"\bthis (?:means|ensures) that\b", r"\bensur(?:e|es|ing) that\b", r"\bhowever, it'?s\b",
    r"\bin summary\b", r"\bto sum up\b", r"\bin short\b", r"\ball in all\b", r"\bthat being said\b",
]
AI_RE = [re.compile(p, re.I) for p in AI_PHRASES]
FILLER_OPENERS = re.compile(r"^(Additionally|Moreover|Furthermore|Overall|Ultimately|Notably|Importantly|"
                            r"Consequently|Subsequently|In addition|As a result|In essence|Essentially|"
                            r"Interestingly|Indeed|Thus|Hence),", re.I)
CITATION_RE = re.compile(r"\((?:[A-Z][\w.'&-]*(?: [A-Z0-9][\w.'&-]*){0,3})(?:\s*[;,/]\s*(?:and\s+)?"
                         r"[A-Z][\w.'&-]*(?: [A-Z0-9][\w.'&-]*){0,3}){1,4}\)")


def strip_source_citations(md: str, site_names) -> str:
    """Remove '(SecurityWeek, The Hacker News)'-style brackets that only list source sites.
    Attribution belongs in the sentence ("SecurityWeek reports ..."); the Sources list is added
    at the end anyway. Only brackets made entirely of known source names are removed."""
    names = sorted({n.strip() for n in site_names if n and len(n.strip()) > 2}, key=len, reverse=True)
    if not names:
        return md
    alt = "|".join(re.escape(n) for n in names)
    pat = re.compile(rf"\s*\((?:(?:according to|via|per|source:?)\s+)?(?:{alt})"
                     rf"(?:\s*(?:[,;/&]|and)\s*(?:and\s+)?(?:{alt}))*\)")
    out, in_code = [], False
    for line in md.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        if not in_code and not line.lstrip().startswith("- ["):    # keep the Sources list itself
            line = pat.sub("", line)
        out.append(line)
    return "\n".join(out)


def _section_blocks(md: str):
    head = re.split(r"(?mi)^##\s+(?:Sources|Related guides)\s*$", md)[0]
    return re.split(r"(?m)^(?=## )", head)


def _section_flags(text: str) -> list:
    """Reasons a single section reads as machine-written."""
    lines = [strip_inline(l) for _, l in prose_lines(text) if l.strip() and not l.lstrip().startswith("#")]
    prose = " ".join(re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", l) for l in lines)
    if len(prose.split()) < 40:
        return []
    flags = []
    hits = [m.group(0) for r in AI_RE for m in r.finditer(prose)]
    if hits:
        flags.append("stock phrases: " + ", ".join(sorted(set(h.lower() for h in hits))[:6]))
    sents = [s for l in lines for s in sentences(re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", l))
             if len(s.split()) >= 3]
    fillers = [s.split(",")[0] for s in sents if FILLER_OPENERS.match(s)]
    if len(fillers) >= 2:
        flags.append("filler transitions: " + ", ".join(fillers[:4]))
    if len(sents) >= 6:
        firsts = [s.split()[0].lower().strip("*\"'") for s in sents]
        top = max(set(firsts), key=firsts.count)
        if firsts.count(top) / len(firsts) > 0.34 and firsts.count(top) >= 4:
            flags.append(f"{firsts.count(top)} of {len(firsts)} sentences start with '{top}'")
    if len(sents) >= 8:
        lengths = [len(s.split()) for s in sents]
        mean = statistics.mean(lengths)
        if mean and statistics.pstdev(lengths) / mean < 0.28:
            flags.append("every sentence is about the same length")
    dashes = prose.count("—") + prose.count(" – ") + prose.count(" -- ")
    if dashes and dashes / max(1, len(prose.split())) > 1 / 90:
        flags.append(f"{dashes} em dashes")
    cites = CITATION_RE.findall(prose)
    if len(cites) >= 2:
        flags.append(f"{len(cites)} bracketed source lists like {cites[0]}")
    named = re.findall(r"\b(?i:according to|reports?|reported by|notes?|said|says|per)\s+([A-Z][\w.]+(?:\s[A-Z][\w.]+)?)"
                       r"|\b([A-Z][\w.]+(?:\s[A-Z][\w.]+)?)\s+(?:reports?|reported|notes?|noted|says|said|writes?)\b", prose)
    names = [a or b for a, b in named]
    if names:
        top = max(set(names), key=names.count)
        if names.count(top) >= 3:
            flags.append(f"names the source '{top}' {names.count(top)} times; once per section is enough")
    return flags


def analyze(md: str) -> dict:
    """{'score': 0-100 (higher = more machine-like), 'sections': {index: [flags]}, 'summary': [...]}"""
    blocks = _section_blocks(md)
    sections = {}
    points = 0
    for i, b in enumerate(blocks):
        f = _section_flags(b)
        if f:
            sections[i] = f
            points += sum(3 if x.startswith("stock") else 2 for x in f)
    total_words = len(" ".join(strip_inline(l) for _, l in prose_lines(md)).split()) or 1
    score = min(100, round(points * 1000 / total_words * 2))
    summary = [f"section {i}: {'; '.join(f)}" for i, f in sections.items()]
    return {"score": score, "sections": sections, "summary": summary}


SYSTEM = """You are the copy chief of systemupdate.in. Rewrite ONE section of an article so it reads
like an experienced human tech reporter wrote it, not a machine.

How good tech reporting reads:
- Starts with the most concrete detail (a product, a version, a number, what changed), not a setup line.
- Mixes short sentences with longer ones. Some paragraphs are a single sentence.
- Uses plain, specific verbs. Says who did what. Explains why it matters in one line, then moves on.
- Attributes in the sentence ("Microsoft's release notes say...", "BleepingComputer found..."),
  never with source names in brackets at the end of sentences. Name a source at most once per
  paragraph; do not open sentence after sentence with "X reports" or "X notes".
- No filler transitions (Additionally, Moreover, Furthermore, Overall, Notably).
- No stock phrases: delve, landscape, game-changer, seamless, robust, leverage, unlock, empower,
  crucial, pivotal, "whether you're", "when it comes to", "it's worth noting", "in short".
- No first person (I, my, we tried). No invented experience, numbers or details.
- No closing summary sentence that repeats the section.

Keep exactly: the heading line, every fact, number, version, name, command, code block, link and
numbered step (you may reword the step text). Keep Markdown formatting. Similar length.
Return only the Markdown of the rewritten section."""


def rewrite(llm, md: str, analysis: dict, brief, article_type: str, max_sections: int = 4):
    """Rewrite the worst flagged sections. Returns (markdown, number_rewritten)."""
    from ..write import writer_system
    if not analysis["sections"]:
        return md, 0
    tail_m = re.search(r"(?mi)^##\s+(?:Sources|Related guides)\s*$", md)
    head, tail = (md[:tail_m.start()], md[tail_m.start():]) if tail_m else (md, "")
    blocks = re.split(r"(?m)^(?=## )", head)
    worst = sorted(analysis["sections"].items(), key=lambda kv: -len(kv[1]))[:max_sections]
    facts = brief.facts_block(show_ids=False) if hasattr(brief, "facts_block") else ""
    done = 0
    for i, flags in worst:
        if i >= len(blocks) or re.match(r"## Frequently asked questions", blocks[i]):
            continue
        try:
            new = llm.complete(SYSTEM + "\n\n" + writer_system(article_type),
                               f"PROBLEMS FOUND IN THIS SECTION:\n- " + "\n- ".join(flags)
                               + f"\n\nRESEARCH FACTS (the only facts you may use):\n{facts[:6000]}"
                               + f"\n\nSECTION TO REWRITE:\n{blocks[i]}",
                               max_tokens=2500, temperature=0.6, role="writer").strip()
        except Exception as e:
            log.get().info(f"    Style rewrite failed: {str(e)[:120]}")
            continue
        if not new or len(new.split()) < 0.6 * len(blocks[i].split()):
            continue
        heading = blocks[i].split("\n", 1)[0] if blocks[i].startswith("## ") else ""
        if heading and not new.startswith("## "):
            new = heading + "\n\n" + new
        if not heading:
            new = re.sub(r"^#+\s.*\n+", "", new)
        if len(_section_flags(new)) > len(flags):     # the rewrite made it worse: keep the original
            continue
        blocks[i] = new.rstrip() + "\n\n"
        done += 1
    body = "".join(blocks)
    return (body.rstrip() + "\n\n" + tail if tail else body), done
