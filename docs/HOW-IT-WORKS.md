# How it works

## 1. Research (`sysupdate/research/`)

1. **Collect** - reads about 45 trusted feeds (Microsoft, Windows IT Pro Blog, CISA, Google, Apple
   Newsroom, Samsung Newsroom, Microsoft Security Blog, Chrome Releases, BleepingComputer, AskWoody, 9to5Mac, Android Police...)
   and keeps items from the last 72 hours.
   Duplicate links and titles are removed. The feed list is in `feeds.py`.
2. **Screen** - removes deals, opinion pieces, reviews, rumors/leaks, DIY/hobby projects and off-topic news. The rest are labeled
   `fix`, `update`, `security`, `explainer` or `news`, with the phrase people would search for.
3. **Group and rank** - items about the same story are grouped. Stories covered by more sources,
   official sources, security and fix stories, and newer stories rank higher. Stories already on
   the site are skipped.
4. **Read sources** - the full text of 2-4 source pages is downloaded (not just the RSS snippet).
   Pages that are not in English or don't mention the topic are dropped.
5. **Search demand** - Google autocomplete gives the focus keyword and real reader questions
   (used for the FAQ).
6. **Research brief** - facts are pulled from each source together with an exact quote. A fact is
   kept only if its quote really appears in the source text. KB numbers are checked in the
   Microsoft Update Catalog and CVE IDs at CVE.org; facts with unknown identifiers are dropped.
7. **Official pages first** - a KB number in the topic adds Microsoft's own KB page
   (support.microsoft.com/help/<number>); a CVE ID adds the official CVE.org record.
8. **Wide search** - the topic is searched in several forms ("KB... known issues", "... workaround",
   `site:support.microsoft.com`...) on Microsoft Learn, Bing News, Bing and DuckDuckGo at once.
   Results are spread across sites (one page per site first), and at least two of the six slots
   go to independent sites, because workarounds and user reports usually appear there first.
9. **Gap pass** - the model lists what is still missing (has the vendor acknowledged it? is the
   cause confirmed? is there a workaround? how to recover a PC that won't start?), searches for
   each gap and reads up to 3 more sources. Gaps nothing answers become "open questions", and the
   writer must call them unconfirmed.
10. **Confidence** - every fact is `confirmed` (an official source), `reported` (2+ sites) or
   `single` (one site, so the writer must attribute it). The writer sees facts without [F1] labels.

Settings (`settings.json` > `research`): `max_sources_per_story` (6), `gap_rounds` (1),
`gap_max_sources` (3), `max_single_source_share` (0.5 - the gate fails if over half the facts
rely only on one unofficial site). Sites that block bots (e.g. Neowin) are skipped, not bypassed.

## 2. Writing (`sysupdate/write/`)

- The article type comes from `--type`, or is chosen from the research label.
- The writer gets three skill files: `_voice.md` (tone), `_rules.md` (fact and format rules) and
  the type file (for example `howto.md`). Edit these files to change how articles are written.
- An outline is planned first (title, meta tags, tags, category, sections, FAQ questions).
  Then each section is written separately with its own word target.
- A "Sources" list with the real source links is added automatically.

## 3. Checks (`sysupdate/quality/`)

- **Facts** - every KB, CVE, error code, version, build, date, year, price, percentage and number
  above 10 must appear in the sources. Sentences that break this, or that claim personal
  experience, are rewritten by the model; anything still unsupported is removed.
- **Originality** - sentences that share 12 words in a row with a source are paraphrased.
  The article fails if more than 8% of its phrasing matches a source.
- **SEO** - focus keyword in title, meta tags, first 100 words and a subheading; natural keyword
  use; length; sections; FAQ; internal links.
- **Commands** (`quality/commands.py`) - catches steps that can't work where the reader is:
  `DISM /Online`, plain `sfc /scannow` or `sc`/`net` service commands in a won't-boot/WinRE guide,
  `/PackageName:KB...`, Shift + Restart at the boot logo, malformed KB numbers, and recovery guides
  missing the BitLocker key or Uninstall Updates.
- **Markers** - leftover research labels like [F2], 【F2】 or "see F11" are removed; any left fail the gate.
- **Review** (`quality/critic.py`) - a second model reads the finished article like a strict
  technical editor: do the steps work in the reader's situation (WinRE has no desktop), is any menu
  text invented, are causes overstated, is the easy fix or the BitLocker/data-loss warning missing?
  Each finding is `certain`, `likely` or `guess`. Sections with certain/likely findings are
  rewritten once, re-checked and reviewed again. Remaining `certain` findings keep the article as a
  draft (`review_block_on` in settings). Findings are saved next to dry-run previews (`.review.json`).
  `CRITIC=groq` (default, free) or `CRITIC=claude` (Claude Opus 5.5, stronger; needs
  `pip install anthropic`) or `CRITIC=off`. If the review can't run, the article is not blocked
  and the report says so.
- **SEO fields** (`write/seo_meta.py`) - focus keyword must be a real search phrase (not a cut-off
  headline like "samsung expands one"); SEO title 40-60 characters without "..." or "&amp;";
  description 120-158 characters, whole sentences, starts with a capital, no first person, brand
  names cased properly. The model gets 3 tries with the exact problems listed; then a rule-based
  fallback. `run.py seo-fix` applies the same checks to posts already on the site.
- **Style** (`quality/humanize.py`) - flags machine-sounding text per section (stock phrases,
  filler transitions, repeated openers, flat rhythm, source names in brackets). Flagged sections
  are rewritten once and re-checked for facts and copying. Score above 35 keeps it a draft.
- **Reality** (`quality/reality.py`) - desktop tools in phone articles, Lightning on USB-C iPhones,
  old iOS versions for new iPhones, Windows steps in Mac articles. Stories whose sources talk in
  leak/rumor terms with no official source are skipped in `auto` mode (`research.allow_rumors`).
- **Gate** - all checks must pass to publish live; otherwise the article becomes a draft.
- Posts deleted from WordPress no longer block their topic as duplicates.

## 4. Publishing (`sysupdate/publish/`)

- Markdown becomes clean HTML (tables, code blocks inside steps, nested lists).
- FAQ (and HowTo for how-tos) JSON-LD is added. Rank Math adds the Article schema itself.
- Rank Math SEO title, description and focus keyword are saved through Rank Math's REST route.
  If this stops working, turn on **Rank Math > General Settings > Others > Headless CMS Support**.
- Category comes from the fixed map in `settings.json` (no new categories are created).
- A "Related guides" section links to related posts and to the category page.
- Images (`publish/images.py`): the model plans up to three images (hero, concept, context) from the
  article. Brand and model names are removed from every prompt, because image models invent fake
  products when asked for an "iPhone 18 Pro". Images are made with Cloudflare Workers AI (Flux 2).
  A persisted 8,000-neuron daily bot budget leaves 2,000 of Cloudflare's free 10,000-neuron account
  allowance unused. Each image is cut to 1600x900, then checked: Python (size,
  blank, blurry, duplicate) and the Groq vision model (`GROQ_VISION_MODEL`, default
  qwen/qwen3.8-27b: no readable text, logos, watermarks, invented products or deformed hands).
  Failed images can be regenerated with a stricter prompt; if the daily budget or Cloudflare's
  shared account limit is reached, the bot stops image requests and uses a title card instead.
  Passing photos get the "systemupdate.in" badge bottom-right. Article publication still depends
  on all editorial and SEO checks.
- Web Story: for live articles with images, a 7-slide Web Story is published using the article's
  images (no extra image cost).
- Search engines: Rank Math's Instant Indexing module can notify Bing (IndexNow) on publish.

## Checking live articles

- `python run.py review <url>` - fresh research on the article's topic, the rule checks and the
  review model; writes `reports/review-....md` with Certain/Likely/Guess findings. Changes nothing.
- `python run.py audit` - rule checks on every published post (markers, recovery commands, KB
  numbers). No model calls, takes about a minute. Writes `reports/audit-....md`.

## Rate limits

Groq's free tier has a per-minute token limit. When every key is busy, the system waits exactly
as long as Groq asks (usually a few seconds) and continues. More keys in `GROQ_API_KEYS` means
faster runs. A typical article takes 1.5-3 minutes.

## Tests

```
python -m pytest tests -q
```
