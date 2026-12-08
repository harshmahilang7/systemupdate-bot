"""Write a short Markdown report for each run (reports/run-<id>.md)."""

from datetime import datetime


def write_report(pipe) -> str:
    out = pipe.cfg.root / "reports"
    out.mkdir(exist_ok=True)
    path = out / f"run-{pipe.run_id}.md"
    s = pipe.summary()
    lines = [
        f"# Run {pipe.run_id} ({pipe.mode})",
        "",
        f"Finished {datetime.now():%Y-%m-%d %H:%M}. "
        + ", ".join(f"{v} {k}" for k, v in s["counts"].items()) + f". Model calls: {s['llm_calls']}, tokens: {s.get('tokens', 0):,}.",
        "",
        "| Status | Article | Type | SEO | Words | Sources | Link / reasons |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in pipe.results:
        detail = r.url or r.preview_path or ""
        if r.reasons:
            detail = (detail + " " if detail else "") + "; ".join(r.reasons)
        lines.append(f"| {r.status} | {(r.title or r.topic).replace('|', '/')} | {r.article_type or '-'} | "
                     f"{r.seo_score or '-'} | {r.words or '-'} | {r.sources} | {detail.replace('|', '/')} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    pipe.store.record_run(pipe.run_id, pipe.mode, pipe.started, s)
    return str(path)
