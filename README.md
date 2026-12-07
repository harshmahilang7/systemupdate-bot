# System Update content system

Finds today's important software-update, fix and security stories, reads the full source
articles, writes an original article in clear US English, checks it, and publishes it to
systemupdate.in. One command runs everything. There are no questions to answer and no timers.

## Setup (once)

```
pip install -r requirements.txt
copy .env.example .env      (then fill in WP_USER, WP_APP_PASSWORD, GROQ_API_KEYS)
python run.py status        (checks the setup)
```

## Everyday commands

| Command | What it does |
|---|---|
| `python run.py auto --count 3` | Find today's best stories and write 3 articles |
| `python run.py auto --count 2 --type howto` | Same, but every article is a how-to |
| `python run.py topic "How to fix iPhone update error 4000" --type howto` | One article on your topic |
| `python run.py cluster "windows update errors" --size 4` | A complete guide plus 4 linked how-tos |
| `python run.py errors --count 5` | Fix-it articles from `data/error_topics.json` |
| `python run.py refresh --count 3 --older-than 90` | Update older posts with fresh facts |
| `python run.py research --count 10` | Show ranked stories only; writes nothing |
| `python run.py seo-fix` | Check the SEO title, description and focus keyword of every live post; `--apply` saves fixed values |
| `python run.py seo-audit` | SEO check of every live post: what to delete, merge, rewrite or fix (report only) |
| `python run.py seo-audit --fix-markers --add-links` | Same, and also removes leaked [F1] markers and adds related-guide links to posts that have none |
| `python run.py status` | Database totals and the last run |

Article types for `--type`: `auto` (default), `howto`, `news`, `explainer`, `comparison`,
`roundup`, `guide`.

Useful options:
- `--dry-run` saves a preview in `output/` and touches nothing on the website.
- `--draft-only` never publishes live.
- `--no-images` and `--no-webstory` skip those steps.
- `--region india` writes for India instead of the US.

## Live or draft?

Every article goes through a quality gate. It is published **live** only if all checks pass:

- every number, KB, CVE, version and date is found in the sources
- no invented personal experience ("I tested", "my laptop")
- not copied from the sources (phrase overlap below 8%, no copied sentences)
- SEO score 70 or higher, right length for the article type, clean HTML
- at least 2 sources (or 1 official source such as Microsoft, Apple, Google or CISA)
- SEO title 40-60 characters and meta description 120-158 characters, full sentences, focus keyword in both
- does not read as machine-written (style score 35 or lower; flagged sections are rewritten first)
- reality check: no desktop advice in phone articles, no wrong ports or old OS versions, rumors labeled as rumors
- at least one image that passed the image checks (no text, logos, watermarks or invented products)

If any check fails, the article is saved as a **WordPress draft** and the reasons are listed in
the run report (`reports/run-*.md`).

## Where things are

| Path | What it is |
|---|---|
| `run.py` | The only command you run |
| `settings.json` | Site, author, categories, quality limits, image and Web Story switches |
| `.env` | Passwords and API keys (never share this file) |
| `sysupdate/write/skills/` | The writing rules ("skill files"), one per article type; edit them in plain English |
| `data/error_topics.json` | Topic list for `errors` mode |
| `reports/` | One report per run |
| `output/` | Previews from `--dry-run` |
| `posts.db` | History of every article (used to avoid duplicates) |
| `archive/` | Backup of the old system |

More detail: [docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md).
Running it automatically on GitHub: [docs/AUTOPILOT.md](docs/AUTOPILOT.md).
