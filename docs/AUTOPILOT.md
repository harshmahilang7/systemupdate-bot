# Autopilot setup (GitHub Actions + Google Flow images)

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

Variables (optional):
- `RUNNER` = `self-hosted` to run on your PC (needed for Flow images, see step 3)
- `GFLOW_PROFILE` - your gflow profile name, if not the default
- `ARTICLES_PER_RUN` - default 2
- `REQUIRE_IMAGES` = `false` to allow live posts without images (only for cloud runs)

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

## 3. Images need your PC (self-hosted runner)

gflow-cli makes images with your own Google Flow account, through your signed-in Chrome profile.
GitHub's cloud machines don't have that login, and Google blocks sign-ins from data centers.
So the job that makes images must run on your PC:

1. Sign in to Flow once (opens Chrome):
   `C:\Users\harsh\.local\bin\gflow.exe auth login --browser chrome`
   Check: `gflow auth status` must say you are signed in to Flow.
2. Repository > Settings > Actions > Runners > New self-hosted runner > Windows. Follow the
   commands GitHub shows (download, `config.cmd`). Run it with `run.cmd` under your own Windows
   account (not as a service under another account), so it sees your gflow profile.
3. Set the variable `RUNNER` = `self-hosted`.

The PC must be on at the scheduled times. If it is off, the run waits in the queue and starts when
the runner comes back online.

Without a self-hosted runner the workflow runs on GitHub's servers: articles are written and
checked as usual, but no images are made, so they stay drafts unless `REQUIRE_IMAGES=false`.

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
