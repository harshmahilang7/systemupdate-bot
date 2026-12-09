# systemupdate.in autopilot: full plan

Status on 8 December 2026: **built and tested on the local copy only.** Nothing posts to the live
site until you switch it on (section 9).

---

## 1. Goal

A bot that posts by itself every day and builds Google traffic **from US readers**. It must never
publish anything wrong, abusive or unsafe.

- **Audience: United States only.**
  - Writing: American English, dollar prices, US dates (December 8, 2026), US carriers (Verizon,
    AT&T, T-Mobile) and US models.
  - Research and keywords: from US Google (`gl=us`).
  - Screening: stories that only matter outside the US (India/UK/EU-only launches, ₹ prices,
    Jio/Airtel, UPI and so on) are skipped.
  - Posts go out on US Eastern time.

- Main content: **fix and how-to guides** ("How to fix Windows Update error 0x80070002",
  "Android 18 beta crash: what's happening and how to fix it"). People search these every day, and a
  small site can rank for them. Plain news ("Company X announced Y") goes to big sites that publish
  within minutes.
- Volume: **about 3 articles a day**: 1 evergreen fix guide plus up to 2 from fresh news, with fix
  stories ranked first. Mass posting is what Google's "scaled content abuse" policy punishes.
- Every article gets an honest SEO title, meta description and focus keyword. It also gets an FAQ
  in click-to-open accordions, 3 real-looking images with a `systemupdate.in` badge, and a sources
  list.

---

## 2. Daily schedule (GitHub Actions, `.github/workflows/autopublish.yml`)

| Time (US Eastern) | Job | What it does |
|---|---|---|
| 6:30 AM daily | `errors --count 1` | Takes the next uncovered topic from `data/error_topics.json` (113 topics: Windows, Android, iPhone/Mac, browsers, Office) and writes a step-by-step fix guide. When fewer than 3 are left, it finds new ones from US Google autocomplete by itself, including US carrier topics (Wi-Fi Calling, eSIM, visual voicemail, Verizon/AT&T/T-Mobile, CarPlay, Apple Pay) |
| 10 AM, 3 PM daily | `auto --count 1` | Reads news feeds, drops rumors, deals, opinion and DIY, ranks fix stories first and writes the best fresh one |
| Sunday 7 AM | weekly | `seo-fix --apply` (repairs missing or bad Rank Math fields on old posts), `discover --save` (new fix topics people search for), `refresh` (updates 2 posts older than 90 days), `audit` |

Times are for winter (EST). In summer (EDT) every run is one hour later on the clock, because the
workflow uses fixed UTC times.

Run any job by hand: GitHub → Actions → Autopilot → Run workflow (choose a mode, or tick **Dry run**
to publish nothing). Extra manual modes: `faq-convert` (accordion on old posts), `discover`.
Every run writes a short summary (published / draft / skipped, with reasons) on the run page.

---

## 3. How one article is made

1. **Research**
   - Collects 3 or more sources.
   - Skips junk sites (Wikipedia mirrors, sarkari/naukri, lyrics, APK sites, Blogspot, LinkedIn and
     similar).
   - Prefers official sources (Microsoft, Apple, Google, Samsung).
2. **Screen**
   - Rejects rumors and leaks about unannounced phones. This stops "phone that doesn't exist"
     articles.
   - Also rejects deals, opinion, reviews, games and hobby projects.
   - Rejects stories that only matter outside the US.
3. **Type**
   - A story about a crash, bug, error, "not working", stuck, battery drain or similar becomes a
     **how-to** guide, even when it came in as news.
4. **Outline + SEO**
   - Title of 40–60 characters.
   - Meta description of 120–158 characters, in whole sentences, never cut off with "...".
   - A natural focus keyword that appears in the title, the description and the first two
     sentences.
5. **Write**
   - Reporter voice. The first sentence names the actual problem or story.
   - No "I tested". No bracketed source lists.
6. **Checks and auto-fixes** (each failed check is rewritten once, then checked again):

   | Check | Catches |
   |---|---|
   | Facts | Every number, version and date must come from the research |
   | Originality | No copied sentences from sources |
   | AI-style score | Stock phrases, filler openers, same-length sentences, em dashes, the same source named 3+ times |
   | Reality | Desktop steps in a phone article, Windows steps in a Mac article, a Lightning port on iPhone 15+, wrong iOS versions |
   | **Safety** (new) | See section 4 |
   | Editor review | A second model reads it like an editor |
   | Content quality | Google Quality Rater signals: filler, AI patterns, repetition, information density (score < 65 → draft). Uses claude-seo's `content_quality.py` (MIT) |

7. **Images** (Cloudflare Workers AI, FLUX.2)
   - FLUX.2 generates all three images, including the featured image, on GitHub's hosted runner.
     Cloudflare credentials are stored as repository Actions secrets; the scheduler Worker is not
     needed for image generation.
   - Google Flow and Higgsfield are fallbacks when available.
   - The prompts are cleaned first: no brand names, model names, logos or UI text, so no fake
     phones.
   - Python checks the image is not blank, blurry or a duplicate.
   - A Groq vision model checks for fake logos, garbled text and impossible devices.
   - Only images that pass get the `systemupdate.in` badge in the bottom-right corner.
   - Each image also carries the IPTC "AI-generated" label (`trainedAlgorithmicMedia`) in its metadata,
     the standard Google reads. This is honest labelling, an idea from claude-seo.
   - **Dead links**: every outside link in the body is checked; 404 or unknown-host links are
     unlinked (the text stays).
   - **Trust box** (new), placed above the sources:
     "How we made this guide: drafted with AI tools from 4 sources (2 official), then checked by
     automated fact, originality and safety checks. Last checked: (date). Editorial policy ·
     Spotted a mistake? Tell us and we will correct it." It links to the existing
     /editorial-policy/ and /corrections-policy/ pages. This is the honest AI disclosure Google
     looks for.
8. **Gate**
   - If anything is still wrong, the post is saved as a **draft** with the reasons, not published.
   - If it is clean, it is published with Rank Math fields, featured image, FAQ schema and the FAQ
     accordion.

---

## 4. Safety: no wrong, abusive or false content

Two layers in `sysupdate/quality/safety.py`:

**Layer 1: Python rules** (free, every article):

| Problem | Example caught | Allowed instead |
|---|---|---|
| Abuse / insults | "these idiots", "pathetic company", profanity | neutral wording |
| Unattributed accusation | "Microsoft lied", "X is a scam" | "According to the lawsuit, ..." |
| Absolute / false promise | "100% safe", "never fails", "fixes every problem" | "should fix it for most people" |
| Piracy | "KMS activator", "free license key", "cracked Office" | warnings to avoid them |
| Risky advice | "Disable Windows Defender" with no warning | "Temporarily disable ..., then turn it back on" |

**Layer 2: Groq `gpt-oss-safeguard-20b`**, a model made to apply a written policy. It checks for:
- defamation
- abuse
- claims that go beyond the research facts
- rumors presented as confirmed
- harmful steps without a warning
- fake hands-on experience

If either layer flags a sentence, the bot rewrites that sentence once. If the problem is still there
after the rewrite, **the article stays a draft**.

Turn off layer 2 (for example, to save Groq quota): `settings.json` → `quality.safety_model_check: false`.

---

## 5. FAQ accordion

- Every article ends with "Frequently asked questions". When published, each question becomes a
  click-to-open box (`<details>`).
- Answers stay in the page HTML, so Google still reads them.
- FAQPage schema is added too.
- No plugin is needed; the styling is inline.
- **Old posts:** `python run.py faq-convert` lists the posts it would change (95 of 108 on the local
  copy; both `<h3>` and `<h4>` question styles are handled). `--apply` saves the changes. Only the FAQ
  part of each post changes. It was tested on 5 local posts. **Not run on the live site yet.**

---

## 6. Google ranking checklist

Done in code:
- Long-tail fix keywords, one per article, with no stuffing.
- Rank Math title, description and focus keyword are filled in on every post. The weekly job repairs
  old posts: 98 of 107 live posts have no focus keyword today.
- FAQ and Article schema, internal links to related posts, outbound links to official sources.
- Original images with alt text, no stock photos and no fake devices.
- About 3 posts a day, not 30.

**You must do** (the bot cannot):
1. **Honest AI disclosure.** The About page says "researched and rewritten by our editorial team".
   Change it to something true, for example: "Articles are drafted with AI tools from official
   sources, checked by automated fact and safety checks, and corrected when readers report errors."
   Google does not penalise AI content; it penalises misleading content.
2. Add a real author or editor name, and a contact or corrections email, on the About page.
3. Submit the sitemap in Google Search Console and check the "Pages" report weekly.
4. Answer reader comments that report a wrong fix, and correct the post.

---

## 7. Settings you may change (`settings.json`)

| Setting | Now | Meaning |
|---|---|---|
| `research.allow_rumors` | false | Keep false: no leak or rumor articles |
| `quality.max_ai_style_score` | 35 | Lower = stricter "sounds human" check |
| `quality.safety_model_check` | true | Groq safeguard second layer |
| `images.per_article` | 3 | Images per post |
| `images.require_for_live` | true | No passing image → post stays a draft |
| GitHub variable `ARTICLES_PER_RUN` | 1 | Articles per news run |

| `trust.enabled` | true | "How we made this guide" box on each article |
| `quality.drop_dead_links` | true | Unlink dead outside links before publishing |

Fix topics are added automatically (`discover`). To add one by hand, append to `data/error_topics.json`:
`{"topic": "How to fix ...", "platform": "windows"}`.

---

## 8. What's next (ideas, not built yet)

1. **Run `faq-convert --apply` on the live site** (built and tested locally; needs your OK, because
   it edits live posts).
2. **Search Console feedback.** Read which queries bring clicks and write more fix guides for those.
3. **Reader error reports.** The trust box already links to the corrections page. Next step: a form
   that sends the post straight to `refresh`.
4. **Topic clusters.** `cluster "windows update errors"` builds a pillar guide plus linked fix pages.
5. **More Groq keys.** The free tier rate-limits often, so 3–4 keys make the runs faster.

---

## 8b. claude-seo (github.com/AgriciDaniel/claude-seo)

A free Claude Code plugin with 29 SEO skills. Two ways it is used:

1. **Inside the bot (automatic):**
   - its content-quality scorer is a publish gate
   - the IPTC AI label on images comes from its idea
2. **By you, inside Claude Code (manual audits).** It needs Claude Code, so it cannot run in GitHub
   Actions. Install it once, in Claude Code:

       /plugin marketplace add AgriciDaniel/claude-seo
       /plugin install claude-seo@agricidaniel-claude-seo
       /seo setup

   Then run once a month:

   | Command | What you get |
   |---|---|
   | `/seo audit https://systemupdate.in` | Full audit with a prioritised fix list |
   | `/seo technical https://systemupdate.in` | Speed, indexing and robots problems |
   | `/seo content <article url>` | E-E-A-T score of one article |
   | `/seo geo https://systemupdate.in` | Chance of being cited by Google AI Overviews and ChatGPT |
   | `/seo google` | Search Console data (needs a Google login) |

Indexing: turn on **Rank Math → General Settings → Instant Indexing (IndexNow)** on the live site,
so Bing and Yandex learn about each new post within minutes. Google ignores IndexNow; for Google,
keep the sitemap submitted in Search Console.

---

## 9. Going live (only when you say so)

1. Push this folder to a **private** GitHub repo (`.env`, `posts.db` and the backup are already in
   `.gitignore`).
2. Repo → Settings → Secrets → Actions: add `WP_USER`, `WP_APP_PASSWORD` (a live-site application
   password) and `GROQ_API_KEYS`.
3. Cloudflare Workers AI generates the default FLUX.2 images on GitHub's hosted runner. To use
   Google Flow as a fallback, the run must happen on **this PC**:
   - Add a self-hosted runner, and set the variable `RUNNER=self-hosted`.
   - Google's servers don't have your signed-in Flow account.
4. First run: Actions → Autopilot → Run workflow → mode `errors`, **Dry run ticked**. Read the report.
5. Then run once without dry run, check the post on the site, and leave the schedule on.
6. Only one scheduler may run: if GitHub runs it, don't also run it from Windows Task Scheduler.
