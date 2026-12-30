"""Sign in with Discord: the OAuth2 authorization-code flow, stdlib-only (urllib).

The browser is sent to Discord to approve, comes back to /auth/discord/callback with a code,
and this module trades the code for an access token, then reads who the user is and their
membership (roles) in the configured Discord server. The access token is used only for
those two reads and is never stored.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Iterable

from . import config

AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
_API = "https://discord.com/api/v10"
# identify: id, username, display name, avatar. guilds.members.read: membership and roles in
# one server, read without a bot.
_SCOPES = "identify guilds.members.read"
# Discord's edge rejects urllib's default User-Agent (Cloudflare error 1010).
_USER_AGENT = "jingleserver/1.0"
_TIMEOUT = 10


class DiscordError(Exception):
    """Discord couldn't be reached or answered unexpectedly."""


class NotAMember(Exception):
    """The user isn't in the configured Discord server."""


@dataclass
class DiscordUser:
    discord_id: str
    username: str
    display_name: str
    avatar: str | None
    role: str


def role_for(discord_id: str, server_role_ids: Iterable[str]) -> str:
    """The webapp role for a server member: the one configured account is "admin", holders of
    the Poet Laureate server role are "poet", and everyone else is a read-only "viewer"."""
    if config.DISCORD_ADMIN_USER_ID and discord_id == config.DISCORD_ADMIN_USER_ID:
        return "admin"
    if config.DISCORD_POET_ROLE_ID and config.DISCORD_POET_ROLE_ID in set(server_role_ids):
        return "poet"
    return "viewer"


def authorize_url(state: str) -> str:
    query = urllib.parse.urlencode({
        "client_id": config.DISCORD_CLIENT_ID,
        "response_type": "code",
        "redirect_uri": config.DISCORD_REDIRECT_URI,
        "scope": _SCOPES,
        "state": state,
        # Skip the approval screen for people who have approved before.
        "prompt": "none",
    })
    return f"{AUTHORIZE_URL}?{query}"


def fetch_user(code: str) -> DiscordUser:
    """Trade the callback's code for a token, then read the user and their server membership."""
    token = _exchange_code(code)
    try:
        user = _get("/users/@me", token)
    except urllib.error.HTTPError as error:
        raise DiscordError(f"user lookup failed: HTTP {error.code}") from error
    if not isinstance(user, dict) or not user.get("id"):
        raise DiscordError("no user id in /users/@me")
    try:
        member = _get(f"/users/@me/guilds/{config.DISCORD_GUILD_ID}/member", token)
    except urllib.error.HTTPError as error:
        if error.code == 404:  # Not in the server.
            raise NotAMember() from error
        raise DiscordError(f"member lookup failed: HTTP {error.code}") from error
    if not isinstance(member, dict):
        raise DiscordError("unexpected member lookup response")
    roles = member.get("roles")
    role_ids = {str(role) for role in roles} if isinstance(roles, list) else set()
    discord_id = str(user["id"])
    username = str(user.get("username") or discord_id)
    # The name people see in the server: nickname there, else their Discord display name.
    display_name = member.get("nick") or user.get("global_name") or username
    avatar = user.get("avatar") if isinstance(user.get("avatar"), str) else None
    return DiscordUser(
        discord_id=discord_id,
        username=username,
        display_name=str(display_name),
        avatar=avatar,
        role=role_for(discord_id, role_ids),
    )


def avatar_url(discord_id: str, avatar: str | None) -> str:
    """The user's avatar (64 px), or Discord's default one for accounts without their own."""
    if avatar:
        return f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar}.png?size=64"
    try:
        index = (int(discord_id) >> 22) % 6
    except ValueError:
        index = 0
    return f"https://cdn.discordapp.com/embed/avatars/{index}.png"


def public_profile(row: Any) -> dict[str, Any]:
    """What /api/session shows about a signed-in user."""
    return {
        "username": row["username"],
        "display_name": row["display_name"],
        "avatar_url": avatar_url(row["discord_id"], row["avatar"]),
        "role": row["role"],
    }


def _exchange_code(code: str) -> str:
    body = urllib.parse.urlencode({
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": config.DISCORD_REDIRECT_URI,
    }).encode("ascii")
    credentials = base64.b64encode(f"{config.DISCORD_CLIENT_ID}:{config.DISCORD_CLIENT_SECRET}".encode()).decode()
    request = urllib.request.Request(
        f"{_API}/oauth2/token", data=body, method="POST",
        headers={
            "Authorization": f"Basic {credentials}",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": _USER_AGENT,
        },
    )
    try:
        answer = _read_json(request)
    except urllib.error.HTTPError as error:
        # 400 invalid_grant: the code was already used, expired, or the redirect URI doesn't match.
        raise DiscordError(f"token exchange failed: HTTP {error.code}") from error
    token = answer.get("access_token") if isinstance(answer, dict) else None
    if not isinstance(token, str) or not token:
        raise DiscordError("no access_token in the token response")
    return token


def _get(path: str, token: str) -> Any:
    request = urllib.request.Request(
        f"{_API}{path}", headers={"Authorization": f"Bearer {token}", "User-Agent": _USER_AGENT},
    )
    return _read_json(request)


def _read_json(request: urllib.request.Request) -> Any:
    """The response's JSON. HTTP errors are raised as HTTPError for the caller to judge."""
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError:
        raise
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise DiscordError(str(error)) from error
