"""Check identifiers against official records.

- KB numbers: Microsoft Update Catalog search page lists real updates.
- CVE IDs: CVE.org record API (published CVEs), with NVD as a fallback.
Results are cached for the run.
"""

import re
from functools import lru_cache

import requests

from .collect import UA

KB_RE = re.compile(r"\bKB\s?(\d{5,12})\b", re.I)   # wide on purpose: malformed numbers get caught too
CVE_RE = re.compile(r"\bCVE-(\d{4})-(\d{4,7})\b", re.I)


@lru_cache(maxsize=256)
def kb_exists(kb: str) -> bool | None:
    """True/False, or None if the catalog could not be reached."""
    number = re.sub(r"\D", "", kb)
    if len(number) not in (6, 7):          # Microsoft KB numbers are 6 or 7 digits
        return False
    try:
        r = requests.get("https://www.catalog.update.microsoft.com/Search.aspx",
                         params={"q": f"KB{number}"}, headers=UA, timeout=20)
        if r.status_code != 200:
            return None
        if "noResultText" in r.text or "We did not find any results" in r.text:
            return False
        m = re.search(r"searchDuration[^>]*>\s*\d+\s*-\s*\d+\s+of\s+(\d+)", r.text)
        if m:
            return int(m.group(1)) > 0
        return None
    except Exception:
        return None


@lru_cache(maxsize=256)
def cve_exists(cve: str) -> bool | None:
    cve = cve.upper()
    try:
        r = requests.get(f"https://cveawg.mitre.org/api/cve/{cve}", headers=UA, timeout=15)
        if r.status_code == 200:
            return True
        if r.status_code == 404:
            r2 = requests.get("https://services.nvd.nist.gov/rest/json/cves/2.0",
                              params={"cveId": cve}, headers=UA, timeout=20)
            if r2.status_code == 200:
                return r2.json().get("totalResults", 0) > 0
            return False
    except Exception:
        return None
    return None


def identifiers(text: str) -> dict:
    return {
        "kb": sorted({f"KB{m}" for m in KB_RE.findall(text)}),
        "cve": sorted({f"CVE-{a}-{b}".upper() for a, b in CVE_RE.findall(text)}),
    }


def verify_identifiers(text: str) -> dict:
    """Return {identifier: True|False|None} for every KB and CVE in `text`."""
    ids = identifiers(text)
    out = {}
    for kb in ids["kb"]:
        out[kb] = kb_exists(kb)
    for cve in ids["cve"]:
        out[cve] = cve_exists(cve)
    return out
