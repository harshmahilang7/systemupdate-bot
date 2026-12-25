// Cloudflare Worker (free plan): a reliable clock for the Autopilot workflow.
// GitHub's own cron is best-effort and may never fire; this starts each slot on time.
// The workflow's gate job records every slot in slots.txt, so a slot runs at most once a day
// even when both this Worker and GitHub's cron start it.
//
// Secrets (wrangler secret put / dashboard): GH_TOKEN = fine-grained token, this repo only,
// permission "Actions: Read and write". Var: GH_REPO = "owner/repo".

const SLOTS = {             // cron (UTC) -> slot name; must match wrangler.toml [triggers]
  "19 5 * * *": "errors",   // 10:49 AM IST
  "23 9 * * *": "news1",    // 02:53 PM IST
  "31 17 * * *": "news2",   // 11:01 PM IST
  "17 21 * * *": "news3",   // 02:47 AM IST
  "17 3 * * SUN": "weekly", // Sunday 08:47 AM IST
};

async function dispatch(env, slot) {
  const r = await fetch(`https://api.github.com/repos/${env.GH_REPO}/actions/workflows/autopublish.yml/dispatches`, {
    method: "POST",
    headers: {
      "Authorization": `Bearer ${env.GH_TOKEN}`,
      "Accept": "application/vnd.github+json",
      "User-Agent": "autopilot-clock",
    },
    body: JSON.stringify({ ref: "main", inputs: { slot } }),
  });
  return `${slot}: HTTP ${r.status}`;
}

export default {
  async scheduled(event, env, ctx) {
    const slot = SLOTS[event.cron];
    if (slot) ctx.waitUntil(dispatch(env, slot).then(console.log));
  },
};
