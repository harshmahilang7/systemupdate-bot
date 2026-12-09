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
- `CF_ACCOUNT_ID` and `CF_API_TOKEN` - Cloudflare Workers AI credentials for Flux images

Variables (optional):
- `RUNNER` = `self-hosted` to run on your PC (optional; enables Google Flow as a fallback)
- `GFLOW_PROFILE` - your gflow profile name, if not the default
- `ARTICLES_PER_RUN` - default 2
- `REQUIRE_IMAGES` = keep enabled so a post without a passing image stays a draft

## 2a. Optional Cloudflare timer

GitHub's scheduled workflow works without a personal access token. The Cloudflare Worker is an
independent backup clock; it needs a GitHub token so it can dispatch the workflow.

To enable the Worker:

1. Create a fine-grained personal access token for **only** `harshmahilang7/systemupdate-bot`,
   with the repository **Actions: Read and write** permission.
2. Deploy `cloudflare/trigger-worker.js` with `cloudflare/wrangler.toml` to your Cloudflare account.
3. In the Worker settings, add `GH_TOKEN` as a secret. The `GH_REPO` variable is already set in
   `wrangler.toml`.

Never paste the token into chat or commit it to the repository. The Worker currently expects a
fine-grained token; it does not use GitHub App credentials.

## 3. Images use Cloudflare Flux (no PC needed)

The default image provider is Cloudflare Workers AI (Flux.2), including the featured image.
The workflow uses the `CF_ACCOUNT_ID` and `CF_API_TOKEN` repository secrets, so image generation
runs on GitHub's hosted runner without your PC or a Google Flow login. If no generated image passes
the quality checks, the article remains a draft.

Google Flow is only an optional fallback. To use it:

1. Sign in to Flow once (opens Chrome):
   `C:\Users\harsh\.local\bin\gflow.exe auth login --browser chrome`
   Check: `gflow auth status` must say you are signed in to Flow.
2. Repository > Settings > Actions > Runners > New self-hosted runner > Windows. Follow the
   commands GitHub shows (download, `config.cmd`). Run it with `run.cmd` under your own Windows
   account (not as a service under another account), so it sees your gflow profile.
3. Set the variable `RUNNER` = `self-hosted`.

The PC must be on at scheduled times when using the self-hosted runner. Cloudflare Flux remains the
primary image provider.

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
