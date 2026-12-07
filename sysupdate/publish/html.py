"""Markdown -> clean HTML for WordPress (tables, code blocks, nested steps, links)."""

import re
from urllib.parse import urlparse

import markdown

LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


def _prepare(md: str) -> str:
    """Normalize model Markdown so Python-Markdown renders lists, notes and code correctly.

    - blank line before lists and tables
    - notes under a step (any indent) become an indented paragraph of that step
    - sub-bullets under a step are nested with 4 spaces
    - fenced code inside a list becomes an 8-space indented code block (fences can't nest)
    """
    lines = md.replace("\r\n", "\n").split("\n")
    out, i, in_list = [], 0, False
    while i < len(lines):
        line, s = lines[i], lines[i].strip()
        if s.startswith("```"):
            j, block = i + 1, []
            while j < len(lines) and not lines[j].strip().startswith("```"):
                block.append(lines[j].rstrip())
                j += 1
            indent = min((len(b) - len(b.lstrip()) for b in block if b.strip()), default=0)
            block = [b[indent:] for b in block]
            if out and out[-1].strip():
                out.append("")
            if in_list:
                out += [("        " + b) if b.strip() else "" for b in block]
            else:
                out += ["```"] + block + ["```"]
            out.append("")
            i = j + 1
            continue
        if LIST_ITEM.match(line):
            prev = out[-1] if out else ""
            prev_is_item = bool(LIST_ITEM.match(prev.strip())) if prev.strip() else False
            if line[:1] in (" ", "\t") and in_list:
                if prev.strip() and not prev_is_item:
                    out.append("")
                out.append("    " + s)                     # nested sub-bullet
            else:
                if prev.strip() and not (prev_is_item and not prev.startswith(" ")):
                    out.append("")
                out.append(s)
            in_list = True
        elif not s:
            out.append("")
        elif in_list and line[:1] in (" ", "\t"):
            if out and out[-1].strip():
                out.append("")
            out.append("    " + s)                         # note/continuation of the step
        elif s.startswith("|"):
            if out and out[-1].strip() and not out[-1].strip().startswith("|"):
                out.append("")
            out.append(s)
            in_list = False
        else:
            if in_list and s.startswith("#"):
                in_list = False
            elif in_list and out and out[-1] == "":
                in_list = False
            if not in_list or s.startswith("#"):
                out.append(line)
            else:
                out.append("    " + s)                     # unindented text right after a step
        i += 1
    return "\n".join(out)


def to_html(md: str, site_url: str) -> str:
    html = markdown.markdown(_prepare(md), extensions=["extra", "sane_lists"], output_format="html")
    site_host = urlparse(site_url).netloc

    def link(m):
        attrs, href = m.group(1), m.group(2)
        host = urlparse(href).netloc
        if host and host != site_host:
            return f'<a{attrs}href="{href}" target="_blank" rel="noopener">'
        return m.group(0)

    html = re.sub(r'<a(\s+)href="([^"]+)">', link, html)
    html = html.replace("<table>", '<figure class="wp-block-table"><table>').replace("</table>", "</table></figure>")
    return html.strip()


FAQ_CSS = ("<style>.su-faq{border:1px solid #e3e6ea;border-radius:10px;margin:.6rem 0;background:#fff}"
           ".su-faq summary{cursor:pointer;padding:.85rem 1rem;font-weight:600;list-style:none;position:relative;"
           "padding-right:2.4rem}.su-faq summary::-webkit-details-marker{display:none}"
           ".su-faq summary::after{content:'+';position:absolute;right:1rem;top:50%;transform:translateY(-50%);"
           "font-size:1.3rem;color:#2563eb}.su-faq[open] summary::after{content:'\\2212'}"
           ".su-faq .su-faq-a{padding:0 1rem .9rem}.su-faq .su-faq-a p:last-child{margin-bottom:0}</style>")


FAQ_H2 = re.compile(r"<h2[^>]*>\s*(?:Frequently asked questions|FAQs?)\s*:?\s*</h2>", re.I)


def faq_accordion(html: str) -> str:
    """Turn the FAQ section (h2 'Frequently asked questions'/'FAQ' + h3 or h4 questions) into
    click-to-open <details> accordions. Answers stay in the HTML, so Google still reads them; the
    FAQPage JSON-LD is added separately. Already-converted HTML is returned unchanged."""
    m = FAQ_H2.search(html)
    if not m or 'class="su-faq"' in html:
        return html
    end = re.search(r"(?:<!-- wp:heading[^>]*-->\s*)?<h2[ >]", html[m.end():])
    stop = m.end() + end.start() if end else len(html)
    section = html[m.end():stop]
    first = re.search(r"<h([34])[ >]", section)
    if not first:
        return html
    lvl = first.group(1)
    section = re.sub(r"<!-- /?wp:[^>]*-->\s*", "", section)       # block markers would split the answers
    items = re.findall(rf"<h{lvl}[^>]*>(.*?)</h{lvl}>(.*?)(?=<h{lvl}[ >]|$)", section, re.S)
    items = [(q, a) for q, a in items if q.strip() and a.strip()]
    if not items:
        return html
    acc = "".join(f'<details class="su-faq"><summary>{q.strip()}</summary>'
                  f'<div class="su-faq-a">{a.strip()}</div></details>\n' for q, a in items)
    head = html[:m.end()]
    if head.rstrip().endswith("</h2>") and "<!-- wp:heading" in head[-400:]:
        head += "\n<!-- /wp:heading -->"
    html_tail = html[stop:]
    wrap_open, wrap_close = ("<!-- wp:html -->\n", "\n<!-- /wp:html -->\n") if "<!-- wp:" in html else ("", "")
    return head + "\n" + wrap_open + FAQ_CSS + "\n" + acc + wrap_close + html_tail


def trust_box(*, checked: str, n_sources: int, n_official: int, site_url: str,
              policy_path: str = "/editorial-policy/", report_path: str = "/corrections-policy/") -> str:
    """Short 'how this was made' note: honest AI disclosure + date + how to report a mistake."""
    base = site_url.rstrip("/")
    src = f"{n_sources} source{'s' if n_sources != 1 else ''}"
    if n_official:
        src += f" ({n_official} official)"
    return ('<aside class="su-trust" style="border-left:4px solid #2563eb;background:#f5f8ff;padding:.8rem 1rem;'
            'margin:1.5rem 0;border-radius:6px;font-size:.95em">'
            f'<strong>How we made this guide:</strong> drafted with AI tools from {src}, then checked by '
            'automated fact, originality and safety checks. '
            f'Last checked: {checked}. '
            f'<a href="{base}{policy_path}">Editorial policy</a> · '
            f'Spotted a mistake? <a href="{base}{report_path}">Tell us and we will correct it</a>.</aside>')


def insert_before_sources(html: str, block: str) -> str:
    m = re.search(r"<h2[^>]*>\s*Sources\s*</h2>", html, re.I)
    return html[:m.start()] + block + "\n" + html[m.start():] if m else html + "\n" + block


def first_ordered_list(html: str):
    m = re.search(r"<ol>(.*?)</ol>", html, re.S)
    if not m:
        return []
    items = re.findall(r"<li>(.*?)</li>", m.group(1), re.S)
    return [re.sub(r"<[^>]+>", "", i).strip() for i in items if i.strip()]
