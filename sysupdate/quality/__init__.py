"""Quality checks: facts, originality, SEO and the publish gate."""

import re


def prose_lines(md: str):
    """Yield (index, line) for lines that are prose: skips code blocks and the Sources section."""
    in_code = False
    for i, line in enumerate(md.splitlines()):
        s = line.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if re.match(r"^##\s+Sources\s*$", s, re.I):
            break
        yield i, line


def strip_inline(text: str) -> str:
    text = re.sub(r"`[^`]*`", " ", text)                # inline code
    text = re.sub(r"\]\([^)]*\)", "]", text)            # link targets
    return text


def sentences(line: str):
    return [s for s in re.split(r"(?<=[.?!])\s+(?=[A-Z0-9\"'*(])", line) if s.strip()]
