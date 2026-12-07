"""Originality check against the source texts.

- overlap: share of the article's 8-word shingles that also appear in a source (max over sources)
- copied runs: sentences sharing a 12-word sequence with a source
Copied sentences are paraphrased by the model and re-checked.
"""

import re

from . import prose_lines, sentences, strip_inline

PARAPHRASE_SYSTEM = """Rewrite each sentence completely in your own words for a US tech help article.
Keep the meaning and every technical detail (names, numbers, commands). Use a different sentence
structure and vocabulary from the original. Keep Markdown formatting.
Return JSON: {"fixes": [{"id": <int>, "text": "<rewritten sentence>"}]}"""


def words(text: str):
    return re.findall(r"[a-z0-9']+", text.lower())


def ngrams(ws, n):
    return {" ".join(ws[i:i + n]) for i in range(len(ws) - n + 1)}


def _article_words(md: str):
    return words(" ".join(strip_inline(l) for _, l in prose_lines(md)))


def measure(md: str, source_texts, shingle: int = 8, run: int = 12):
    art = _article_words(md)
    art_sh = ngrams(art, shingle)
    overlap = 0.0
    src_runs = set()
    for t in source_texts:
        ws = words(t)
        if art_sh:
            overlap = max(overlap, len(art_sh & ngrams(ws, shingle)) / len(art_sh))
        src_runs |= ngrams(ws, run)
    copied = []
    for i, line in prose_lines(md):
        for sent in sentences(line):
            sw = words(strip_inline(sent))
            if len(sw) >= run and ngrams(sw, run) & src_runs:
                copied.append({"line": i, "sentence": sent})
    return round(overlap, 4), copied


def fix(llm, md: str, source_texts, cfg_quality: dict, max_rounds: int = 2):
    """Paraphrase copied sentences. Returns (markdown, overlap, remaining_copied, fixed)."""
    run = int(cfg_quality.get("max_copied_run_words", 12))
    overlap, copied = measure(md, source_texts, run=run)
    fixed = 0
    for _ in range(max_rounds):
        if not copied:
            break
        payload = "\n".join(f"{n}. {c['sentence']}" for n, c in enumerate(copied))
        try:
            data = llm.json(PARAPHRASE_SYSTEM, payload, max_tokens=3000, role="writer")
            rewrites = {int(x["id"]): x.get("text", "") for x in data.get("fixes", []) if "id" in x}
        except Exception:
            rewrites = {}
        lines = md.splitlines()
        for n, c in enumerate(copied):
            new = (rewrites.get(n) or "").strip()
            if new and c["sentence"] in lines[c["line"]]:
                lines[c["line"]] = lines[c["line"]].replace(c["sentence"], new, 1)
                fixed += 1
        md = "\n".join(lines)
        overlap, copied = measure(md, source_texts, run=run)
    return md, overlap, copied, fixed
