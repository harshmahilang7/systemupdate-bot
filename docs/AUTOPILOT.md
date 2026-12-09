# Autopilot setup (GitHub Actions + Cloudflare Flux images)

The workflow `.github/workflows/autopublish.yml` runs the bot by itself:

| When (US Eastern, winter) | What |
|---|---|
| 6:30 AM daily | `run.py errors --count 1`: one evergreen fix guide |
| 10 AM and 3 PM daily | `run.py auto --count 1`: research, write, check, publish (fix stories first) |
| Sunday 7 AM | `seo-fix --apply --limit 40`, `discover --save`, `refresh --count 2 --older-than 90`, `audit` |
| Any time | Actions tab > Autopilot > Run workflow (choose mode, count, dry run) |

Every article still goes through all checks. Anything that fails a check is saved as a
WordPress **draft** with the reasons in the run report (download it from the run page, "Artifacts").

## 1. Put the code on GitHub (private repository)

```
cd D:\SYSTEM_UPDATE
git init -b main
git add .
git commit -m "System Update bot"
git remote add origin https://github.com/<you>/systemupdate-bot.git
git push -u origin main
```

`.gitignore` keeps `.env`, `posts.db`, the WordPress backup, images and reports out of git.
Make the repository **private**.

## 2. Secrets and variables

Repository > Settings > Secrets and variables > Actions.

Secrets:
- `WP_USER` - WordPress username
- `WP_APP_PASSWORD` - WordPress application password (Users > Profile > Application Passwords)
- `GROQ_API_KEYS` - comma-separated Groq keys
- `CF_ACCOUNT_ID` and `CF_API_TOKEN` - Cloudflare Workers AI credentials; token needs Account > Workers AI > Read

Variables (optional):
- `RUNNER` = `self-hosted` to run on your PC (optional; Cloudflare images run on GitHub-hosted runners)
- `GFLOW_PROFILE` - your gflow profile name, if not the default
- `ARTICLES_PER_RUN` - default 1

## 3. Free Cloudflare image budget

Cloudflare Workers AI includes 10,000 free Neurons per account per day, resetting at 00:00 UTC.
Flux is configured for three images per article. The bot reserves a conservative amount per request
and stops at 8,000 estimated Neurons per UTC day; that ledger is persisted on `bot-state` between
scheduled runs. This leaves 2,000 Neurons of the free account quota for other use.

The 10,000-Neuron allowance is shared across the Cloudflare account. Other Workers AI usage can
consume it; if Cloudflare reports the account-wide limit is already reached, the bot stops further
image requests for that UTC day and uses a title card instead. Check Cloudflare's Workers AI usage
dashboard if this happens. A title card does not bypass the article's SEO or editorial checks;
articles that fail those checks remain drafts.

Google Flow is an optional alternative. It needs a self-hosted runner on your PC, signed in to
Flow, with `RUNNER=self-hosted`; the PC must be on at scheduled times.

## 4. Test on the local copy first

The site is restored in XAMPP at http://localhost/systemupdate (database `systemupdate`).
Point the bot at it by adding to `.env`:

```
SITE_URL=http://localhost/systemupdate
WP_USER=<your admin user>
WP_APP_PASSWORD=<an application password created on the LOCAL site>
```

Then `python run.py seo-fix --limit 10` (report) or `python run.py topic "..." --draft-only`.
Remove `SITE_URL` (or leave it empty) to go back to the live site.

On the local copy these plugins are switched off because they talk to live services:
LiteSpeed Cache, Hostinger (all), Jetpack, Site Kit, Instant Indexing, AI / AI Provider for Anthropic.
Search engines are blocked (Settings > Reading) and WP-Cron is off.
