"""Load settings.json (non-secret) and .env (secrets) into one Config object."""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


class ConfigError(Exception):
    """Raised when a required setting is missing or invalid."""


@dataclass
class Config:
    root: Path
    site_url: str
    site_name: str
    logo_url: str
    author_name: str
    author_wp_id: int
    author_url: str
    region: str
    categories: dict
    research: dict
    quality: dict
    images: dict
    webstory: dict
    trust: dict = field(default_factory=dict)   # 'how we made this' box
    telegram: dict = field(default_factory=dict)
    wp_user: str = ""
    wp_app_password: str = ""
    groq_keys: list = field(default_factory=list)
    groq_model: str = "openai/gpt-oss-120b"
    groq_light_model: str = "openai/gpt-oss-20b"   # reading sources / screening (own quota)
    writer: str = "groq"
    anthropic_key: str = ""
    anthropic_base_url: str = ""
    claude_model: str = "claude-sonnet-5-5"
    critic: str = "groq"                  # groq | claude | off  (pre-publish review step)
    critic_model: str = "claude-opus-5-5"
    vision_model: str = "qwen/qwen3.8-27b"   # Groq model that can see images
    gflow_cmd: str = ""                   # path to gflow.exe (Google Flow CLI); empty = look on PATH
    gflow_profile: str = ""               # gflow profile name (empty = gflow's default profile)

    @property
    def api_url(self) -> str:
        return f"{self.site_url}/wp-json/wp/v2"

    def category(self, key: str) -> dict:
        return self.categories.get(key) or self.categories["general"]

    def require_wordpress(self):
        if not self.wp_user or not self.wp_app_password:
            raise ConfigError(
                "WordPress login is missing. Add WP_USER and WP_APP_PASSWORD to the .env file.")

    def require_llm(self):
        if self.writer == "claude" and not self.anthropic_key:
            raise ConfigError("WRITER=claude needs ANTHROPIC_API_KEY in the .env file.")
        if self.critic == "claude" and not self.anthropic_key:
            raise ConfigError("CRITIC=claude needs ANTHROPIC_API_KEY in the .env file.")
        if not self.groq_keys:
            raise ConfigError("No Groq API keys found. Add GROQ_API_KEYS=key1,key2 to the .env file.")


def load(root: Path = ROOT) -> Config:
    load_dotenv(root / ".env")
    settings_path = root / "settings.json"
    if not settings_path.exists():
        raise ConfigError(f"settings.json not found in {root}")
    s = json.loads(settings_path.read_text(encoding="utf-8"))

    for key in ("site", "author", "categories"):
        if key not in s:
            raise ConfigError(f"settings.json is missing the '{key}' section.")
    if "general" not in s["categories"]:
        raise ConfigError("settings.json categories must include a 'general' entry.")

    writer = os.getenv("WRITER", "groq").strip().lower()
    if writer not in ("groq", "claude"):
        raise ConfigError(f"WRITER must be 'groq' or 'claude', not '{writer}'.")

    images = dict(s.get("images", {}))
    if os.getenv("REQUIRE_IMAGES", "").strip():          # e.g. REQUIRE_IMAGES=false on a cloud runner
        images["require_for_live"] = os.getenv("REQUIRE_IMAGES").strip().lower() in ("1", "true", "yes")
    if os.getenv("IMAGE_PROVIDER", "").strip():
        images["provider"] = os.getenv("IMAGE_PROVIDER").strip().lower()

    critic = os.getenv("CRITIC", "groq").strip().lower()
    if critic not in ("groq", "claude", "off"):
        raise ConfigError(f"CRITIC must be 'groq', 'claude' or 'off', not '{critic}'.")

    return Config(
        critic=critic,
        critic_model=os.getenv("CRITIC_MODEL", "claude-opus-5-5").strip(),
        root=root,
        # SITE_URL in .env points the bot at another copy of the site (e.g. the local XAMPP copy)
        site_url=(os.getenv("SITE_URL", "").strip() or s["site"]["url"]).rstrip("/"),
        site_name=s["site"]["name"],
        logo_url=s["site"].get("logo_url", ""),
        author_name=s["author"]["name"],
        author_wp_id=int(s["author"].get("wp_user_id", 1)),
        author_url=s["author"].get("about_url", ""),
        region=s.get("region", "usa"),
        categories=s["categories"],
        research=s.get("research", {}),
        quality=s.get("quality", {}),
        images=images,
        webstory=s.get("webstory", {}),
        trust=s.get("trust", {}),
        telegram=s.get("telegram", {}),
        wp_user=os.getenv("WP_USER", "").strip(),
        wp_app_password=os.getenv("WP_APP_PASSWORD", "").strip(),
        groq_keys=[k.strip() for k in os.getenv("GROQ_API_KEYS", "").split(",") if k.strip()],
        groq_model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip(),
        groq_light_model=os.getenv("GROQ_LIGHT_MODEL", "openai/gpt-oss-20b").strip(),
        writer=writer,
        anthropic_key=os.getenv("ANTHROPIC_API_KEY", "").strip(),
        anthropic_base_url=os.getenv("ANTHROPIC_BASE_URL", "").strip(),
        claude_model=os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5").strip(),
        vision_model=os.getenv("GROQ_VISION_MODEL", "qwen/qwen3.8-27b").strip(),
        gflow_cmd=os.getenv("GFLOW_CMD", "").strip(),
        gflow_profile=os.getenv("GFLOW_PROFILE", "").strip(),
    )
