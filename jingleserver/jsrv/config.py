"""Runtime configuration for jingleserver, sourced entirely from environment variables.

Kept in one place so both the FastAPI app and the CLI agree on where the
SQLite DB, offline jingle cache, and webclient static files live.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

# Root folder for persistent state (SQLite DB + default cache location).
DATA_DIR = Path(os.environ.get("JINGLESERVER_DATA_DIR", "/var/lib/jingleserver")).expanduser()

DB_PATH = Path(os.environ.get("JINGLESERVER_DB_PATH", str(DATA_DIR / "jingleserver.db"))).expanduser()

# Folder where offline-cached jingle audio files + library_cache.json are stored.
CACHE_DIR = Path(os.environ.get("JINGLESERVER_CACHE_DIR", str(DATA_DIR / "cache"))).expanduser()

# Static webclient files (index.html/app.js/styles.css) to serve at "/".
WEBCLIENT_DIR = Path(
    os.environ.get("JINGLESERVER_WEBCLIENT_DIR", str(Path(__file__).resolve().parent.parent.parent / "webclient"))
).expanduser()

HOST = os.environ.get("JINGLESERVER_HOST", "127.0.0.1")
PORT = int(os.environ.get("JINGLESERVER_PORT", "47030"))

SESSION_COOKIE_NAME = "jsid"
SESSION_TTL_HOURS = int(os.environ.get("JINGLESERVER_SESSION_TTL_HOURS", "168"))
# Set to "0" only for local testing over plain http (browsers drop Secure cookies there).
SECURE_COOKIES = os.environ.get("JINGLESERVER_SECURE_COOKIES", "1") != "0"


def _single_id(name: str) -> str:
    """One numeric Discord ID from the environment, or "" if it is unset or isn't exactly one."""
    value = os.environ.get(name, "").strip()
    if value and not (value.isascii() and value.isdigit()):
        logger.error("%s must be a single numeric Discord ID; ignoring it.", name)
        return ""
    return value


# Sign in with Discord (OAuth2). The application comes from the Discord Developer Portal; the
# redirect URI must match one listed there exactly. Keep the secret out of the systemd unit:
# it belongs in the root-only EnvironmentFile.
DISCORD_CLIENT_ID = os.environ.get("JINGLESERVER_DISCORD_CLIENT_ID", "").strip()
DISCORD_CLIENT_SECRET = os.environ.get("JINGLESERVER_DISCORD_CLIENT_SECRET", "").strip()
DISCORD_REDIRECT_URI = os.environ.get("JINGLESERVER_DISCORD_REDIRECT_URI", "").strip()
# Only members of this Discord server can sign in.
DISCORD_GUILD_ID = _single_id("JINGLESERVER_DISCORD_GUILD_ID")
# The one admin, by Discord user ID. Deliberately a single account: no server role grants admin.
DISCORD_ADMIN_USER_ID = _single_id("JINGLESERVER_DISCORD_ADMIN_USER_ID")
# Members with this server role are Poet Laureates; every other member is a read-only viewer.
DISCORD_POET_ROLE_ID = _single_id("JINGLESERVER_DISCORD_POET_ROLE_ID")


def discord_configured() -> bool:
    """Signing in needs all of these; without a server ID anyone on Discord could sign in."""
    return all((DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET, DISCORD_REDIRECT_URI, DISCORD_GUILD_ID))

# How long to wait for the connected desktop agent to answer a relayed command.
AGENT_COMMAND_TIMEOUT_SECONDS = float(os.environ.get("JINGLESERVER_AGENT_TIMEOUT", "6.0"))

# Audio transfers can legitimately pause while traversing a WAN or cellular link.
AGENT_AUDIO_TIMEOUT_SECONDS = float(os.environ.get("JINGLESERVER_AGENT_AUDIO_TIMEOUT", "20.0"))


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
