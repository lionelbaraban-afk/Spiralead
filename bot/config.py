"""Configuration loaded from environment variables.

All secrets and deployment-specific settings come from the environment so the
code itself stays free of credentials. See .env.example for the full list.
"""

from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _ids(name: str) -> set[int]:
    raw = os.environ.get(name, "")
    out: set[int] = set()
    for chunk in raw.replace(";", ",").split(","):
        chunk = chunk.strip()
        if chunk.lstrip("-").isdigit():
            out.add(int(chunk))
    return out


# ── Anthropic / Claude ────────────────────────────────────────────────────────
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-4-7")
CLAUDE_EFFORT = os.environ.get("CLAUDE_EFFORT", "high")  # low | medium | high | max
# "adaptive" to let Claude think when useful, "off" for fastest/cheapest replies.
CLAUDE_THINKING = os.environ.get("CLAUDE_THINKING", "adaptive").strip().lower()
CLAUDE_MAX_TOKENS = int(os.environ.get("CLAUDE_MAX_TOKENS", "16000"))

# ── Telegram ──────────────────────────────────────────────────────────────────
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
ALLOWED_TELEGRAM_USER_IDS = _ids("ALLOWED_TELEGRAM_USER_IDS")

# ── GitHub / site repository ──────────────────────────────────────────────────
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
GITHUB_REPO = os.environ.get("GITHUB_REPO", "lionelbaraban-afk/Spiralead")
SITE_BRANCH = os.environ.get("SITE_BRANCH", "main")
SITE_WORKDIR = os.environ.get("SITE_WORKDIR", "/tmp/spiralead-site")
STAGING_DIR = os.environ.get("STAGING_DIR", "/tmp/spiralead-uploads")
GIT_AUTHOR_NAME = os.environ.get("GIT_AUTHOR_NAME", "Spiralead Bot")
GIT_AUTHOR_EMAIL = os.environ.get("GIT_AUTHOR_EMAIL", "bot@spiralead.com")

# ── URLs ──────────────────────────────────────────────────────────────────────
# Public URL of THIS bot service (e.g. https://spiralead-bot.up.railway.app).
# Used to build preview links and to auto-register the Telegram webhook.
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
LIVE_SITE_URL = os.environ.get("LIVE_SITE_URL", "https://spiralead.com").rstrip("/")

PORT = int(os.environ.get("PORT", "8000"))


def model_supports_thinking_effort() -> bool:
    """Effort + adaptive thinking are supported on Opus/Sonnet 4.6+, not Haiku."""
    return "haiku" not in CLAUDE_MODEL.lower()
