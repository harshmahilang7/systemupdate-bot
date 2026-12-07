"""Pre-publish review: a second model reads the finished article like a strict technical editor.

The deterministic checks catch known patterns (numbers, markers, commands). This step catches what
they can't: invented menu text, steps that can't work in the reader's situation, claims that go
beyond the sources, a missing easy fix, a misleading order of fixes.

Each finding has a severity, like a human reviewer would label it:
  certain - verifiably wrong or unsafe (a step that cannot work, a claim the sources contradict,
            invented UI text, a cause stated as fact without confirmation)
  likely  - probably wrong or missing something important
  guess   - a judgement call
Findings that quote the article are fixed by rewriting only the affected section, then the
article is reviewed once more. Whatever "certain" findings remain keep the article as a draft.
"""

import re

from .. import log
from . import commands

REVIEW_SYSTEM = r"""You are a strict technical editor for a tech help site. Readers follow these
articles on broken devices, so a wrong step can cost them their data. Review the article below.

Check, in this order:
1. Every step and command works in the reader's actual situation. A PC that won't boot is in the
   recovery environment (WinRE): no desktop, no Settings app, no Shift + Restart, service commands
   (sc, net) don't work, DISM needs /Image:, sfc needs /offbootdir. Menu paths and button labels
   must really exist - flag any on-screen text, list or message that looks invented.
2. Safety: data-loss warnings before resets/reinstalls; BitLocker recovery key warning before
   recovery tools or BIOS changes; risky changes (deleting files, registry edits) have a backup step.
3. Claims match the research facts. A cause is stated as fact only if an official source confirms
   it; reports from one site must be attributed. Flag claims the facts don't support and facts
   mixed up between different problems (e.g. an install-failure fix presented as a boot fix).
4. Missing pieces: the easiest, lowest-risk fix the facts support; important workarounds in the
   facts that the article leaves out; fixes ordered from safest to riskiest.
5. Trust: leftover draft markers, wrong or malformed KB/CVE numbers, stale "as of" dates (today is
   {today}), overpromises ("proven", "guaranteed"), repeated content, guessed time estimates.
6. Reality: details that cannot be true for this product or platform: wrong ports or hardware,
   an old OS version for a new device, desktop tools (BitLocker, registry, Command Prompt) in a phone
   article, Windows steps in a Mac article, an unannounced or rumored product described as released,
   invented personal experience ("I tested", "I got my hands on"), invented percentages, temperatures
   or failure rates that the facts do not contain.

Return JSON:
{{"findings": [{{"severity": "certain|likely|guess", "category": "steps|safety|claims|missing|trust|reality",
  "quote": "exact short text copied from the article (empty if the problem is something missing)",
  "problem": "what is wrong, one sentence", "fix": "what to write instead, one or two sentences"}}],
  "summary": "one sentence verdict"}}
These house rules are correct; never report them as errors or suggest the opposite:
- `DISM /Image:C:\ /Cleanup-Image /RestoreHealth` is right: /Image takes the root of the offline
  Windows drive, not the Windows folder. `sfc /scannow /offbootdir=C:\ /offwindir=C:\Windows` is right.
- `wusa`, `sc`, `net`, Settings and Device Manager do not work in WinRE; do not suggest them there.
- DISM removes a package only by its full name from `/Get-Packages`, never `/PackageName:KB...`.
Report at most 12 findings, most severe first. Use "certain" only when you can say exactly why it
is wrong. Do not report style preferences. If the article is fine, return an empty list."""

FIX_SYSTEM = """You fix one section of a tech help article after an editor's review.
Rewrite the section so every listed problem is fixed. Keep everything else: the heading line,
Markdown formatting, numbered steps, code blocks, and the useful content. Use only the research
facts and well-known, correct procedures; if a detail can't be supported, remove it rather than
invent another. Never write fact labels like [F3]. Return only the Markdown of the section."""


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[*_`>#]", "", s)).strip().lower()


def _sections(md: str):
    """Split into blocks: opening, each '## ' section. Returns list of strings that join back to md."""
    return re.split(r"(?m)^(?=## )", md)


def review(llm, md: str, *, title: str, meta_description: str, brief, today: str) -> dict:
    """Return {findings: [...], summary: str, error: str}."""
    body = re.split(r"(?mi)^##\s+Sources\s*$", md)[0]
    facts = brief.facts_block(show_ids=False) if hasattr(brief, "facts_block") else ""
    open_q = brief.open_questions_block() if hasattr(brief, "open_questions_block") else ""
    user = (f"TITLE: {title}\nMETA DESCRIPTION: {meta_description}\nTOPIC: {brief.topic}\n\n"
            f"RESEARCH FACTS:\n{facts}\n\n{open_q}\n\nARTICLE (Markdown):\n{body}")
    try:
        data = llm.json(REVIEW_SYSTEM.format(today=today), user, max_tokens=3000, role="critic")
    except Exception as e:
        return {"findings": [], "summary": "", "error": str(e)[:200]}
    findings = []
    for f in data.get("findings", [])[:12]:
        sev = (f.get("severity") or "").lower().strip()
        if sev not in ("certain", "likely", "guess") or not f.get("problem"):
            continue
        findings.append({"severity": sev, "category": (f.get("category") or "").strip(),
                         "quote": (f.get("quote") or "").strip(), "problem": f["problem"].strip(),
                         "fix": (f.get("fix") or "").strip()})
    return {"findings": findings, "summary": (data.get("summary") or "").strip(), "error": ""}


def _locate(sections, quote: str):
    q = _norm(quote)
    if len(q) < 8:
        return None
    for i, s in enumerate(sections):
        if q in _norm(s):
            return i
    words = q.split()                       # partial match: any 6-word window
    for i, s in enumerate(sections):
        ns = _norm(s)
        if any(" ".join(words[j:j + 6]) in ns for j in range(0, max(1, len(words) - 5))):
            return i
    return None


def apply_fixes(llm, md: str, findings, brief, article_type: str, topic: str = "") -> tuple:
    """Rewrite only the sections the findings point at. Returns (markdown, sections_rewritten).
    A rewrite that adds a new command/step problem is thrown away (the old section is kept)."""
    from ..write import writer_system
    head, tail = _split_sources(md)
    sections = _sections(head)
    todo = {}
    for f in findings:
        if f["severity"] not in ("certain", "likely") or not f["quote"]:
            continue
        i = _locate(sections, f["quote"])
        if i is not None and not re.match(r"## (Frequently asked questions|Related guides)", sections[i]):
            todo.setdefault(i, []).append(f)
    facts = brief.facts_block(show_ids=False)
    system = FIX_SYSTEM + "\n\n" + writer_system(article_type)
    done = 0
    for i, items in todo.items():
        problems = "\n".join(f"- [{f['severity']}] \"{f['quote']}\": {f['problem']} Fix: {f['fix']}" for f in items)
        try:
            new = llm.complete(system, f"PROBLEMS:\n{problems}\n\nRESEARCH FACTS:\n{facts}\n\n"
                                       f"SECTION TO FIX:\n{sections[i]}", max_tokens=2500,
                               temperature=0.3, role="writer").strip()
        except Exception as e:
            log.get().info(f"    Review fix failed: {str(e)[:120]}")
            continue
        if not new:
            continue
        heading = sections[i].split("\n", 1)[0] if sections[i].startswith("## ") else ""
        if heading and not new.startswith("## "):
            new = heading + "\n\n" + new
        old_issues = set(_section_issues(sections[i], topic))
        added = [x for x in _section_issues(new, topic) if x not in old_issues]
        if added:
            log.get().info(f"    Review fix rejected (it added: {added[0][:90]})")
            continue
        sections[i] = new.rstrip() + "\n\n"
        done += 1
    body = "".join(sections)
    if tail:
        body = body.rstrip() + "\n\n" + tail
    return body, done


def _section_issues(section: str, topic: str) -> list:
    """Command problems inside one section (article-wide checks like BitLocker are left out)."""
    issues = commands.check(section, topic)
    return [x for x in issues if not x.startswith(("recovery guide never", "update-caused boot problem"))]


def _split_sources(md: str):
    """(article, sources section) - the review never rewrites the Sources list."""
    m = re.search(r"(?mi)^##\s+Sources\s*$", md)
    if not m:
        return md, ""
    return md[:m.start()], md[m.start():]


def run(llm, md: str, *, outline: dict, brief, article_type: str, today: str, fix_rounds: int = 1):
    """Review, fix what can be fixed, review again. Returns (markdown, findings, info)."""
    logger = log.get()
    title, meta = outline["title"], outline.get("meta_description", "")
    result = review(llm, md, title=title, meta_description=meta, brief=brief, today=today)
    if result["error"]:
        logger.info(f"  Review skipped: {result['error']}")
        return md, [], {"error": result["error"], "fixed_sections": 0, "summary": ""}
    fixed_total = 0
    for _ in range(fix_rounds):
        serious = [f for f in result["findings"] if f["severity"] in ("certain", "likely")]
        if not serious:
            break
        logger.info(f"  Review: {len(serious)} problem(s) - " + " | ".join(f["problem"][:80] for f in serious[:4]))
        md, n = apply_fixes(llm, md, serious, brief, article_type, topic=f"{title} {brief.topic}")
        fixed_total += n
        if not n:
            break
        again = review(llm, md, title=title, meta_description=meta, brief=brief, today=today)
        if again["error"]:
            break
        result = again
    remaining = result["findings"]
    logger.info(f"  Review: {fixed_total} section(s) rewritten; remaining: "
                + ", ".join(f"{sum(1 for f in remaining if f['severity'] == s)} {s}"
                            for s in ("certain", "likely", "guess")))
    return md, remaining, {"error": "", "fixed_sections": fixed_total, "summary": result["summary"]}


def deterministic(md: str, title: str, topic: str = "") -> list:
    """All rule-based checks that apply to any article text (also used by audit/review modes)."""
    from ..write.polish import MARKER_RE
    issues = list(commands.check(md, f"{title} {topic}"))
    m = MARKER_RE.search(md)
    if m:
        issues.append(f"research fact marker left in text: '{md[max(0, m.start() - 30):m.end() + 10].strip()}'")
    return issues
