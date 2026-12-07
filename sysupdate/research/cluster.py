"""Group items that cover the same story, then rank stories."""

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

STOP = set("""a an the to of in on for with and or is are was be by at from as it its this that how why what
new now you your can will about after over into more than not just gets get adds add update updates
finally here heres says said report reportedly""".split())

LABEL_WEIGHT = {"fix": 4.0, "security": 3.0, "update": 2.0, "explainer": 1.5, "news": 0.8}  # fix/how-to first


def tokens(text: str) -> set:
    words = re.findall(r"[a-z0-9][a-z0-9.\-+]*", text.lower())
    return {w.strip(".-") for w in words if w not in STOP and len(w) > 2}


def strong_tokens(text: str) -> set:
    """Identifiers that make two headlines the same story: KB, CVE, versions, error codes."""
    return set(re.findall(r"kb\d{6,8}|cve-\d{4}-\d{4,7}|0x[0-9a-f]{6,8}|\b\d{2,3}\.\d+(?:\.\d+)*\b|"
                          r"(?:ios|android|windows|chrome|firefox|macos|ubuntu)\s?\d{1,3}(?:\.\d+)?",
                          text.lower()))


@dataclass
class Story:
    items: list = field(default_factory=list)

    @property
    def lead(self):
        # prefer an official source as lead, else the newest item
        official = [i for i in self.items if i.official]
        return official[0] if official else max(self.items, key=lambda i: i.published)

    @property
    def title(self):
        return self.lead.title

    @property
    def key_phrase(self):
        phrases = [i.key_phrase for i in self.items if i.key_phrase]
        return max(set(phrases), key=phrases.count) if phrases else self.lead.title.lower()

    @property
    def label(self):
        labels = [i.label for i in self.items if i.label]
        return max(set(labels), key=labels.count) if labels else "news"

    @property
    def platform(self):
        plats = [i.platform for i in self.items if i.platform != "general"]
        return max(set(plats), key=plats.count) if plats else "general"

    @property
    def domains(self):
        return {urlparse(i.url).netloc.replace("www.", "") for i in self.items}

    @property
    def newest_age(self):
        return min(i.age_hours for i in self.items)

    def score(self, max_age_hours: float = 72) -> float:
        recency = max(0.0, 1 - self.newest_age / max_age_hours) * 3
        sources = min(len(self.domains), 4) * 1.5
        official = 2.0 if any(i.official for i in self.items) else 0.0
        return round(LABEL_WEIGHT.get(self.label, 1.0) + recency + sources + official, 2)


def same_story(a, b) -> bool:
    sa, sb = strong_tokens(a.title + " " + a.key_phrase), strong_tokens(b.title + " " + b.key_phrase)
    if sa and sb and sa & sb:
        return True
    ta, tb = tokens(a.title) | tokens(a.key_phrase), tokens(b.title) | tokens(b.key_phrase)
    if not ta or not tb:
        return False
    overlap = len(ta & tb) / min(len(ta), len(tb))
    return overlap >= 0.6 and len(ta & tb) >= 3


def cluster(items):
    stories = []
    for it in items:
        for st in stories:
            # must match the story's first item AND most of its items: no A~B~C chaining of
            # unrelated headlines into one story
            hits = sum(1 for other in st.items if same_story(it, other))
            if same_story(it, st.items[0]) and hits * 2 >= len(st.items):
                st.items.append(it)
                break
        else:
            stories.append(Story(items=[it]))
    return stories
