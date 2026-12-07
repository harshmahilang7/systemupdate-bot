"""Writing: skill files, type choice, outline, section-by-section drafting, polish."""

import re
from pathlib import Path

SKILLS_DIR = Path(__file__).parent / "skills"
TYPES = ("howto", "news", "explainer", "comparison", "roundup", "guide")


def skill(name: str) -> str:
    return (SKILLS_DIR / f"{name}.md").read_text(encoding="utf-8")


def writer_system(article_type: str) -> str:
    return "\n\n".join([skill("_voice"), skill("_rules"), skill(article_type)])


def length_range(article_type: str) -> tuple:
    m = re.search(r"Length:\s*([\d,]+)\s*-\s*([\d,]+)", skill(article_type))
    if not m:
        return (900, 1800)
    return tuple(int(x.replace(",", "")) for x in m.groups())
