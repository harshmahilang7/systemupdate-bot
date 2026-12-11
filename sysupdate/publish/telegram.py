"""Auto-share newly published articles to a Telegram channel."""

import html
import os
from pathlib import Path

import requests

from .. import log


def _format_caption(title: str, url: str, summary: str = "", limit: int = 1024) -> str:
    """Build an HTML Telegram caption/message within the character limit."""
    t = html.escape(title.strip())
    u = html.escape(url.strip())
    s = html.escape(summary.strip()) if summary else ""
    head = f"<b>{t}</b>"
    tail = f'<a href="{u}">Read Full Guide</a>'
    if not s:
        return f"{head}\n\n{tail}"[:limit]
    budget = limit - len(head) - len(tail) - 4
    if budget <= 20:
        return f"{head}\n\n{tail}"[:limit]
    if len(s) > budget:
        s = s[: budget - 3].rstrip() + "..."
    return f"{head}\n\n{s}\n\n{tail}"


def share_post(cfg, *, title: str, url: str, summary: str = "", image_path: str = "", logger=None) -> bool:
    """Send a newly published article to the configured Telegram channel. Never raises."""
    logger = logger or log.get()
    tg_cfg = getattr(cfg, "telegram", None) or {}
    if not tg_cfg.get("enabled", True):
        return False
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = (os.getenv("TELEGRAM_CHAT_ID", "").strip() or str(tg_cfg.get("chat_id", "")).strip())
    if not token or not chat_id:
        return False
    if not url:
        return False

    base = f"https://api.telegram.org/bot{token}"
    if image_path and Path(image_path).is_file():
        caption = _format_caption(title, url, summary, limit=1024)
        try:
            with open(image_path, "rb") as fh:
                r = requests.post(
                    f"{base}/sendPhoto",
                    data={"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"},
                    files={"photo": fh},
                    timeout=30,
                )
            if r.ok:
                logger.info(f"  Telegram: shared to {chat_id}")
                return True
            logger.info(f"  Telegram photo share failed ({r.status_code}); trying text")
        except requests.RequestException as e:
            logger.info(f"  Telegram photo share failed: {type(e).__name__}")

    text = _format_caption(title, url, summary, limit=4096)
    try:
        r = requests.post(
            f"{base}/sendMessage",
            json={"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": False},
            timeout=30,
        )
        if r.ok:
            logger.info(f"  Telegram: shared to {chat_id}")
            return True
        logger.info(f"  Telegram share failed ({r.status_code}): {r.text[:120]}")
    except requests.RequestException as e:
        logger.info(f"  Telegram share failed: {type(e).__name__}")
    return False
