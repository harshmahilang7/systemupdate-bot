"""Build a Research Brief: facts pulled from full source texts, each tied to a source and quote.

A fact is kept only if its supporting quote really appears in the source text, so the model
cannot add facts that the sources do not contain. KB and CVE numbers are checked against
official records; a fact whose identifier is not found there is dropped.

Research runs in two passes:
1. Sources from the story/topic: official pages built from identifiers (Microsoft KB page,
   CVE.org record), seed URLs, then a wide multi-engine search.
2. Gap pass: the model lists what a reader still needs that the facts don't answer (official
   acknowledgement, confirmed cause, workaround, recovery steps, ...). Each gap becomes a new
   search, and new sources are read for it. Gaps nothing answers are kept as open questions,
   so the writer says they are unconfirmed instead of guessing.

Every fact gets a confidence label:
  confirmed - stated by an official source
  reported  - stated by two or more independent sites
  single    - stated by one non-official site (the writer must attribute it, not state it as fact)
"""

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime
from urllib.parse import urlparse

from .. import log
from . import search, verify
from .demand import demand
from .extract import Source, cve_source, fetch_source

FACT_SYSTEM = """You extract facts from ONE source article for a tech help site.
Return JSON: {"facts": [{"fact": "...", "quote": "...", "kind": "..."}]}
Rules:
- fact: one short, self-contained statement in your own words (who/what/when/version/how).
- quote: an EXACT phrase copied from the article (8-30 words) that proves the fact.
- kind: one of version, date, number, step, command, cause, symptom, impact, workaround,
  availability, status, statement.
- Include concrete details: product names, versions, build/KB/CVE numbers, dates, affected
  devices, exact menu paths, commands (copied exactly), error messages, workarounds, whether the
  vendor has acknowledged the issue, and official statements.
- If the article says a cause is suspected, unconfirmed or reported by users, say so in the fact.
- Do not add anything that is not in the article. Skip ads, author bios and unrelated links.
- 6 to 18 facts, most useful first.{focus}"""

GAP_SYSTEM = """You are the research editor for a tech help site. Given a topic and the facts found so
far, list what a reader still needs to know that the facts do NOT answer yet.
Think about: has the vendor officially acknowledged it (known issue / release health)? is the cause
confirmed or only suspected? is there an official fix or workaround? newer reports or workarounds
from other sites? which versions/devices are affected? for problems where the device can't start:
how to recover without the desktop (recovery environment, safe mode, uninstall the update), and
data safety (BitLocker recovery key, backups).
Each query must contain the topic's main identifier (KB number, CVE ID, error code or product
and version), so search results stay on this exact problem.
Return JSON: {"gaps": [{"question": "...", "query": "a short web search query, max 8 words"}]}
At most {n} gaps, most important first. Return an empty list if nothing important is missing."""


@dataclass
class Fact:
    id: str
    text: str
    quote: str
    kind: str
    sources: list = field(default_factory=list)   # source URLs
    verified: dict = field(default_factory=dict)  # identifier -> True/False/None
    confidence: str = "single"                    # confirmed | reported | single


@dataclass
class Brief:
    topic: str
    key_phrase: str
    platform: str
    label: str
    region: str
    facts: list = field(default_factory=list)
    sources: list = field(default_factory=list)   # dicts: url, title, site, official, published, pass
    source_texts: list = field(default_factory=list)
    demand: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    open_questions: list = field(default_factory=list)
    researched_at: str = ""

    @property
    def official_count(self):
        return sum(1 for s in self.sources if s["official"])

    def _site(self, url):
        return _site_of(self, url)

    def facts_block(self, ids=None, show_ids=True) -> str:
        """Facts for a prompt. show_ids=False for writers, so no [F3] labels leak into the article."""
        lines = []
        for f in self.facts:
            if ids and f.id not in ids:
                continue
            sites = ", ".join(sorted({self._site(u) for u in f.sources}))
            tag = {"confirmed": f"confirmed by {sites}", "reported": f"reported by {sites}",
                   "single": f"single source: {sites} - attribute it, do not state it as confirmed"}[f.confidence]
            lines.append(f"[{f.id}] {f.text} ({tag})" if show_ids else f"- {f.text} ({tag})")
        return "\n".join(lines)

    def open_questions_block(self) -> str:
        if not self.open_questions:
            return ""
        return ("NOT CONFIRMED BY ANY SOURCE (if you mention these, say plainly they are not confirmed):\n"
                + "\n".join(f"- {q}" for q in self.open_questions))

    def dominant_source(self):
        """(site, share) of the non-official site that is the only source for the most facts."""
        counts = {}
        for f in self.facts:
            if f.confidence == "single" and len(f.sources) == 1:
                counts[f.sources[0]] = counts.get(f.sources[0], 0) + 1
        if not counts or not self.facts:
            return "", 0.0
        url, n = max(counts.items(), key=lambda kv: kv[1])
        return self._site(url), n / len(self.facts)

    def to_dict(self):
        d = asdict(self)
        d.pop("source_texts", None)
        return d


def _site_of(brief, url):
    for s in brief.sources:
        if s["url"] == url:
            return s["site"]
    return url


def _norm(text: str) -> str:
    text = text.lower().replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"[^a-z0-9%$.:/\\\-' ]+", " ", re.sub(r"\s+", " ", text)).strip()


def quote_in_source(quote: str, text_norm: str) -> bool:
    q = _norm(quote)
    if len(q.split()) < 4:
        return False
    if q in text_norm:
        return True
    words = q.split()                 # tolerate small edits: any 6-word window must match
    return any(" ".join(words[i:i + 6]) in text_norm for i in range(0, max(1, len(words) - 5)))


def distinctive_terms(phrase: str) -> set:
    ids = set(re.findall(r"kb\d{6,8}|cve-\d{4}-\d{4,7}|0x[0-9a-f]{6,8}|\b\d{2,3}\.\d+\b", phrase.lower()))
    if ids:
        return ids
    stop = {"how", "to", "fix", "the", "a", "an", "in", "on", "for", "and", "what", "is", "why", "new",
            "update", "windows", "error", "not", "working", "with", "your", "of"}
    return {w for w in re.findall(r"[a-z0-9]+", phrase.lower()) if w not in stop and len(w) > 2}


def relevant(source: Source, phrase: str) -> bool:
    terms = distinctive_terms(phrase)
    if not terms:
        return True
    text = source.text.lower() + " " + source.title.lower()
    hits = sum(1 for t in terms if t in text)
    return hits >= max(1, round(len(terms) * 0.6))


def source_key(src_or_url) -> str:
    """One source per site, but Microsoft Q&A (community) is kept apart from Microsoft Learn docs."""
    url = src_or_url if isinstance(src_or_url, str) else src_or_url.url
    p = urlparse(url)
    host = p.netloc.lower().replace("www.", "")
    if host == "learn.microsoft.com" and "/answers/" in p.path:
        return host + "/answers"
    return host


def gather_sources(urls, phrase, max_sources, max_chars, have_keys=(), max_official=None):
    """Read pages in order; keep relevant ones, one per site. max_official leaves room for
    independent sites (they carry the workarounds and user reports official pages don't)."""
    picked, seen = [], set(have_keys)
    if max_sources <= 0:
        return picked
    urls = [u for u in urls if source_key(u) not in seen]
    with ThreadPoolExecutor(max_workers=8) as pool:
        fetched = list(pool.map(lambda u: fetch_source(u, max_chars), urls))
    n_official = 0
    for src in fetched:
        if not src or not relevant(src, phrase):
            continue
        key = source_key(src)
        if key in seen:
            continue
        if src.official and max_official is not None:
            if n_official >= max_official:
                continue
            n_official += 1
        seen.add(key)
        picked.append(src)
        if len(picked) >= max_sources:
            break
    return picked


def extract_facts(llm, src: Source, topic: str, questions=None):
    focus = ""
    if questions:
        focus = ("\n- Pay special attention to anything that answers these questions:\n"
                 + "\n".join(f"  * {q}" for q in questions))
    user = f"Topic: {topic}\nSource: {src.site} ({src.url})\n\nARTICLE TEXT:\n{src.text}"
    try:
        data = llm.json(FACT_SYSTEM.replace("{focus}", focus), user, max_tokens=2500, role="light")
    except Exception as e:
        log.get().info(f"    Fact extraction failed for {src.site}: {e}")
        return []
    text_norm = _norm(src.text)
    out = []
    for f in data.get("facts", []):
        fact, quote = (f.get("fact") or "").strip(), (f.get("quote") or "").strip()
        if fact and quote and quote_in_source(quote, text_norm):
            out.append((fact, quote, (f.get("kind") or "statement").strip(), src.url))
    return out


def _similar(a: str, b: str) -> bool:
    wa, wb = set(_norm(a).split()), set(_norm(b).split())
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= 0.6


def find_gaps(llm, topic: str, facts_text: str, n: int = 4):
    try:
        data = llm.json(GAP_SYSTEM.replace("{n}", str(n)),
                        f"TOPIC: {topic}\n\nFACTS FOUND SO FAR:\n{facts_text or '(none)'}", max_tokens=900)
    except Exception as e:
        log.get().info(f"    Gap check failed: {e}")
        return []
    gaps = []
    for g in data.get("gaps", [])[:n]:
        q, query = (g.get("question") or "").strip(), (g.get("query") or "").strip()
        if q and query:
            gaps.append({"question": q, "query": query[:100]})
    return gaps


def merge_facts(raw):
    merged = []
    for fact, quote, kind, url in raw:
        for m in merged:
            if _similar(m.text, fact):
                if url not in m.sources:
                    m.sources.append(url)
                break
        else:
            merged.append(Fact(id="", text=fact, quote=quote, kind=kind, sources=[url]))
    return merged


def confidence_of(fact: Fact, official_urls: set) -> str:
    if any(u in official_urls for u in fact.sources):
        return "confirmed"
    if len({source_key(u) for u in fact.sources}) >= 2:
        return "reported"
    return "single"


def _answered(question: str, facts) -> bool:
    """Rough check: do any facts share most of the question's content words?"""
    stop = {"the", "a", "an", "is", "are", "does", "do", "has", "have", "what", "which", "how", "when",
            "why", "it", "of", "to", "for", "or", "and", "in", "on", "be", "can", "any", "there", "this"}
    words = {w for w in re.findall(r"[a-z0-9]+", question.lower()) if w not in stop and len(w) > 2}
    if not words:
        return True
    return any(len(words & set(re.findall(r"[a-z0-9]+", f.text.lower()))) >= max(2, len(words) // 2)
               for f in facts)


def build_brief(llm, cfg, *, topic, key_phrase, platform="general", label="news", region="usa",
                seed_urls=None, news=True, store=None) -> Brief:
    logger = log.get()
    rs = cfg.research
    max_sources = rs.get("max_sources_per_story", 6)
    max_chars = rs.get("source_text_chars", 9000)
    gap_rounds = rs.get("gap_rounds", 1)
    gap_sources = rs.get("gap_max_sources", 3)

    # pass 1: official pages from identifiers, seed URLs, then a wide search
    ident_text = f"{topic} {key_phrase}"
    sources = []
    cves = sorted({f"CVE-{a}-{b}" for a, b in verify.CVE_RE.findall(ident_text)})[:2]
    for cve in cves:
        src = cve_source(cve)
        if src:
            sources.append(src)
    urls = list(dict.fromkeys(search.official_seeds(ident_text) + list(seed_urls or [])))
    if urls:
        sources += gather_sources(urls, key_phrase, max_sources - len(sources), max_chars,
                                  have_keys={source_key(s) for s in sources})
    if len(sources) < max_sources:
        extra = [u for u in search.find_sources(key_phrase, platform, news=news) if u not in urls]
        room_official = max(0, max(2, max_sources - 2) - sum(s.official for s in sources))
        sources += gather_sources(extra, key_phrase, max_sources - len(sources), max_chars,
                                  have_keys={source_key(s) for s in sources}, max_official=room_official)
    logger.info(f"  Sources read: {len(sources)} ({sum(s.official for s in sources)} official) - "
                + ", ".join(s.site for s in sources))

    raw = []
    for src in sources:
        raw += extract_facts(llm, src, topic)

    # pass 2: find what's missing and search for it
    gaps = []
    for _ in range(gap_rounds if sources else 0):
        found = find_gaps(llm, topic, "\n".join(f"- {f[0]}" for f in raw[:40]))
        if not found:
            break
        gaps += found
        logger.info("  Research gaps: " + " | ".join(g["question"] for g in found))
        have = {source_key(s) for s in sources}
        with ThreadPoolExecutor(max_workers=4) as pool:
            hits = list(pool.map(lambda g: search.find_sources(g["query"], platform, news=news, limit=20), found))
        cand = list(dict.fromkeys(u for h in hits for u in h if source_key(u) not in have))
        new = gather_sources(cand, key_phrase, gap_sources, max_chars, have_keys=have)
        if new:
            logger.info(f"  Gap pass read {len(new)} more source(s): " + ", ".join(s.site for s in new))
        questions = [g["question"] for g in found]
        for src in new:
            raw += extract_facts(llm, src, topic, questions)
        for s in new:
            s.extra_pass = True
        sources += new

    sources.sort(key=lambda s: 0 if s.official else 1)
    brief = Brief(topic=topic, key_phrase=key_phrase, platform=platform, label=label, region=region,
                  sources=[{"url": s.url, "title": s.title, "site": s.site, "official": s.official,
                            "published": s.published,
                            "pass": "gap" if getattr(s, "extra_pass", False) else "main"} for s in sources],
                  source_texts=[s.text for s in sources],
                  researched_at=datetime.now().strftime("%B %d, %Y"))

    official_urls = {s.url for s in sources if s.official}
    kept = []
    for f in merge_facts(raw):
        checks = verify.verify_identifiers(f.text + " " + f.quote)
        if any(v is False for v in checks.values()):
            brief.notes.append(f"Dropped fact with unknown identifier: {f.text}")
            continue
        f.verified = checks
        f.confidence = confidence_of(f, official_urls)
        kept.append(f)
    rank = {"confirmed": 0, "reported": 1, "single": 2}
    kept.sort(key=lambda f: (rank[f.confidence], -len(f.sources)))
    for n, f in enumerate(kept, 1):
        f.id = f"F{n}"
    brief.facts = kept
    brief.open_questions = [g["question"] for g in gaps if not _answered(g["question"], kept)]
    site, share = brief.dominant_source()
    if share > rs.get("max_single_source_share", 0.5):
        brief.notes.append(f"{share:.0%} of facts rely only on {site}")
    brief.demand = demand(key_phrase, region)
    by_conf = {c: sum(1 for f in kept if f.confidence == c) for c in rank}
    logger.info(f"  Facts kept: {len(kept)} (from {len(raw)} extracted; {by_conf['confirmed']} confirmed, "
                f"{by_conf['reported']} reported, {by_conf['single']} single-source); "
                f"open questions: {len(brief.open_questions)}; focus keyword: '{brief.demand['focus_keyword']}'")
    return brief


def is_sufficient(brief: Brief, cfg):
    min_sources = cfg.research.get("min_sources", 2)
    if len(brief.sources) < min_sources and brief.official_count < 1:
        return False, f"only {len(brief.sources)} readable source(s); need {min_sources} or 1 official"
    if len(brief.facts) < 5:
        return False, f"only {len(brief.facts)} verified facts; need at least 5"
    return True, ""
