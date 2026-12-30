"""FastAPI app: sign-in with Discord, browser-facing web/API routes, the agent
WebSocket endpoint, and static webclient hosting. Bind this to 127.0.0.1 only; Caddy terminates
TLS and reverse-proxies the public domain to this port.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import re
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from fastapi import Cookie, Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import cache, config, db, discord_auth, security
from .agent_manager import AgentAudioError, AgentCommandTimeout, AgentManager, AgentNotConnected

app = FastAPI(title="jingleserver")
agent_manager = AgentManager()
logger = logging.getLogger(__name__)

_SAFE_RELPATH = re.compile(r"^[A-Za-z0-9_.\-\/]+$")
_live_library_paths: dict[str, str] = {}
_preview_transcode_lock = asyncio.Lock()
# How long to wait for the jingle machine to report a file's size/modification time
# before serving a cached copy anyway.
_FRESHNESS_CHECK_TIMEOUT_SECONDS = 3.0
_LOSSLESS_SUFFIXES = {".aif", ".aiff", ".alac", ".flac", ".pcm", ".wav"}
# Reasons an agent may give in its `going_offline` message.
_AGENT_OFFLINE_REASONS = {"shutdown", "disconnect", "restart", "connection_test"}


def _public_library_item(item: dict[str, Any]) -> dict[str, Any]:
    """Remove private desktop paths from the browser-facing library contract."""
    path = item.get("path")
    public_item = {key: value for key, value in item.items() if key not in {"path", "folder"}}
    if isinstance(path, str):
        public_item["cache_id"] = cache.cache_id_for_path(path)
    return public_item


def _public_library_response(data: dict[str, Any]) -> dict[str, Any]:
    response = dict(data)
    items = response.get("items", [])
    response["items"] = [_public_library_item(item) for item in items if isinstance(item, dict)]
    return response


def _normalize_search_text(text: str) -> str:
    """Casefold and keep only letters/digits, so "Can't" and "cant" compare equal.

    Mirrors app_helpers.normalize_search_text in the desktop app.
    """
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def _search_matches(query: str, fields: list[str]) -> bool:
    normalized_query = _normalize_search_text(query)
    if not normalized_query:
        plain_query = query.strip().casefold()
        return any(plain_query in field.casefold() for field in fields)
    return any(normalized_query in _normalize_search_text(field) for field in fields)


def _offline_library_items(
    items: list[dict[str, Any]],
    search: str,
    scope: str,
    category: str,
    category_mode: str,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], int]:
    query = search.strip().casefold()
    selected_categories = {value.strip().casefold() for value in category.split(",") if value.strip()}
    filtered: list[dict[str, Any]] = []
    for item in items:
        name = str(item.get("name", ""))
        path = str(item.get("path", ""))
        categories = [str(value) for value in item.get("categories", [])]
        category_keys = {value.casefold() for value in categories}
        if selected_categories:
            if category_mode == "all" and not selected_categories.issubset(category_keys):
                continue
            if category_mode != "all" and selected_categories.isdisjoint(category_keys):
                continue
        if query:
            if scope == "name":
                fields = [name]
            elif scope == "tag":
                fields = categories
            elif scope == "path":
                fields = [path]
            else:
                fields = [name, *categories, path]
            if not _search_matches(query, fields):
                continue
        filtered.append(item)
    start = max(0, offset)
    return (filtered[start:] if limit <= 0 else filtered[start : start + limit], len(filtered))


def _public_status(status: dict[str, Any]) -> dict[str, Any]:
    public_status = {key: value for key, value in status.items() if key != "current_path"}
    path = status.get("current_path")
    if isinstance(path, str) and path:
        public_status["current_cache_id"] = cache.cache_id_for_path(path)
    return public_status


def _remember_live_library_items(data: dict[str, Any]) -> None:
    for item in data.get("items", []):
        if not isinstance(item, dict):
            continue
        path = item.get("path")
        if isinstance(path, str):
            _live_library_paths[cache.cache_id_for_path(path)] = path


def _manifest_path_for_cache_id(cache_id: str) -> str:
    item = cache.find_manifest_item(cache_id)
    path = item.get("path") if item is not None else None
    if not isinstance(path, str):
        path = _live_library_paths.get(cache_id)
    if not isinstance(path, str):
        raise HTTPException(status_code=404, detail="jingle_not_found")
    return path


def _transcode_preview(source: Path, destination: Path) -> bool:
    temporary = destination.with_name(destination.stem + ".part" + destination.suffix)
    try:
        subprocess.run(
            [
                "ffmpeg", "-nostdin", "-y", "-i", str(source), "-map", "0:a:0",
                "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(temporary),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        if temporary.stat().st_size == 0:
            return False
        temporary.replace(destination)
        return True
    except (FileNotFoundError, OSError, subprocess.CalledProcessError) as exc:
        logger.warning("Could not create compressed preview for %s: %s", source.name, exc)
        return False
    finally:
        temporary.unlink(missing_ok=True)


def _current_preview(cache_id: str, source: Path) -> Path | None:
    """The compressed preview for `cache_id`, unless it predates its source file (the
    source was replaced after the preview was made), in which case it is deleted."""
    preview = cache.resolve_cached_audio_path(cache.preview_cache_relpath(cache_id))
    if preview is None:
        return None
    try:
        if preview.stat().st_mtime_ns < source.stat().st_mtime_ns:
            preview.unlink(missing_ok=True)
            return None
    except OSError:
        return None
    return preview


async def _fresh_cached_audio(path: str) -> Path | None:
    """The cached copy of `path`, or None if there is none or it is out of date.

    With the jingle machine connected, its current size and modification time are
    checked first, so a jingle whose audio changed is re-fetched instead of served
    stale. Offline, or if the check fails, the cached copy is used as is.
    """
    relpath = cache.live_cache_relpath(path)
    cached = cache.resolve_cached_audio_path(relpath)
    if cached is None or not agent_manager.is_connected():
        return cached
    try:
        info = await agent_manager.send_command(
            "stat_audio", {"path": path}, timeout=_FRESHNESS_CHECK_TIMEOUT_SECONDS
        )
    except (AgentNotConnected, AgentCommandTimeout):
        return cached
    size = info.get("size") if isinstance(info, dict) else None
    mtime_ns = info.get("mtime_ns") if isinstance(info, dict) else None
    if not info.get("ok") or not isinstance(size, int) or not isinstance(mtime_ns, int):
        return cached  # older desktop app, or the source is gone: keep serving the copy
    try:
        cached_size = cached.stat().st_size
    except OSError:
        return None
    if cached_size != size:
        return None
    known_mtime = cache.source_mtime(relpath)
    if known_mtime is None:
        # Cached before modification times were tracked; the size matches, so adopt it.
        cache.record_source_mtimes({relpath: mtime_ns})
        return cached
    return cached if known_mtime == mtime_ns else None


async def _guest_preview_file(cache_id: str, source: Path) -> Path:
    if source.suffix.lower() not in _LOSSLESS_SUFFIXES:
        return source
    preview = _current_preview(cache_id, source)
    if preview is not None:
        return preview
    async with _preview_transcode_lock:
        preview = _current_preview(cache_id, source)
        if preview is not None:
            return preview
        destination = cache.audio_dir() / cache.preview_cache_relpath(cache_id)
        if await asyncio.to_thread(_transcode_preview, source, destination):
            return destination
    return source


@app.on_event("startup")
def _on_startup() -> None:
    db.init_db()
    if not config.discord_configured():
        logger.warning("Discord sign-in isn't fully configured, so nobody can sign in to the webapp.")
    if not config.DISCORD_ADMIN_USER_ID:
        logger.warning("JINGLESERVER_DISCORD_ADMIN_USER_ID isn't set, so the webapp has no admin.")
    if not config.DISCORD_POET_ROLE_ID:
        logger.warning("JINGLESERVER_DISCORD_POET_ROLE_ID isn't set, so nobody can be a Poet Laureate.")
    demoted = db.demote_other_admins(config.DISCORD_ADMIN_USER_ID)
    if demoted:
        logger.warning("Demoted %d user(s) who are no longer the configured admin.", demoted)


# --- auth --------------------------------------------------------------------
# /auth/discord/login sends the browser to Discord; Discord sends it back to the callback,
# which checks the state, looks the user up, and starts a session. Failures come back to
# the sign-in screen as /?login=<reason> so it can say what happened.
#
# Roles (see discord_auth.role_for): "admin" controls everything; "poet" (Poet Laureate) can
# drive the jingle machine only while it is in Live mode; "viewer" is read-only.

_STATE_COOKIE = "jsstate"
_STATE_PATH = "/auth/discord"
_STATE_TTL = 600  # Seconds the browser has to finish on Discord's side.


class PlaybackRefused(Exception):
    """The signed-in user's role doesn't allow this playback request."""


@app.exception_handler(PlaybackRefused)
async def _playback_refused(_: Request, refusal: PlaybackRefused) -> JSONResponse:
    return JSONResponse(status_code=403, content={"ok": False, "error": str(refusal)})


def get_current_user(jsid: str | None = Cookie(default=None)):
    if not jsid:
        raise HTTPException(status_code=401, detail="not_authenticated")
    user = db.get_session_user(jsid)
    if user is None:
        raise HTTPException(status_code=401, detail="not_authenticated")
    return user


def require_player(user=Depends(get_current_user)):
    """Admin or Poet Laureate: anyone who may affect the jingle machine at all."""
    if user["role"] not in ("admin", "poet"):
        raise PlaybackRefused("Your account is read-only, so it can't control the jingle machine.")
    return user


def _machine_is_live() -> bool:
    """Whether the connected jingle machine has reported that it's in Live mode."""
    status = agent_manager.last_status()
    return bool(status) and bool(status.get("is_live_mode", True))


def require_live_player(user=Depends(require_player)):
    """Admin any time; a Poet Laureate only while the jingle machine is in Live mode."""
    # With no machine connected, the route itself reports that (409).
    if user["role"] != "admin" and agent_manager.is_connected() and not _machine_is_live():
        raise PlaybackRefused("The jingle machine isn't in Live mode, so you can't control it right now.")
    return user


def _back_to_app(reason: str | None = None) -> RedirectResponse:
    target = "/" if reason is None else "/?" + urlencode({"login": reason})
    response = RedirectResponse(target, status_code=303)
    response.delete_cookie(_STATE_COOKIE, path=_STATE_PATH)
    return response


@app.get("/auth/discord/login")
def discord_login() -> RedirectResponse:
    if not config.discord_configured():
        return _back_to_app("unavailable")
    state = security.generate_token()
    response = RedirectResponse(discord_auth.authorize_url(state), status_code=303)
    # Ties the callback to this browser, so someone else's callback link can't sign it in.
    response.set_cookie(
        _STATE_COOKIE, state, httponly=True, secure=config.SECURE_COOKIES, samesite="lax",
        max_age=_STATE_TTL, path=_STATE_PATH,
    )
    return response


@app.get("/auth/discord/callback")
def discord_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    jsstate: str | None = Cookie(default=None),
) -> RedirectResponse:
    if error:  # Usually access_denied: they pressed Cancel on Discord.
        return _back_to_app("denied")
    # A missing cookie usually means the sign-in started in another browser (e.g. Discord's
    # in-app browser handed off to Safari), or took longer than _STATE_TTL.
    if not (code and state and jsstate and hmac.compare_digest(state.encode(), jsstate.encode())):
        return _back_to_app("retry")
    if not config.discord_configured():
        return _back_to_app("unavailable")
    try:
        found = discord_auth.fetch_user(code)
    except discord_auth.NotAMember:
        return _back_to_app("not_member")
    except discord_auth.DiscordError as failure:
        logger.warning("Discord sign-in failed: %s", failure)
        return _back_to_app("failed")
    user = db.upsert_discord_user(found.discord_id, found.username, found.display_name, found.avatar, found.role)
    session_id = security.generate_token()
    db.create_session(session_id, user["id"], config.SESSION_TTL_HOURS)
    response = _back_to_app()
    response.set_cookie(
        config.SESSION_COOKIE_NAME,
        session_id,
        httponly=True,
        secure=config.SECURE_COOKIES,
        samesite="lax",
        max_age=config.SESSION_TTL_HOURS * 3600,
    )
    return response


@app.post("/api/logout")
def logout(response: Response, jsid: str | None = Cookie(default=None)) -> dict[str, Any]:
    if jsid:
        db.delete_session(jsid)
    response.delete_cookie(config.SESSION_COOKIE_NAME)
    return {"ok": True}


@app.get("/api/session")
def session_info(jsid: str | None = Cookie(default=None)) -> dict[str, Any]:
    user = db.get_session_user(jsid) if jsid else None
    if user is None:
        return {"authenticated": False}
    return {"authenticated": True, **discord_auth.public_profile(user)}


# --- status / library (browser-facing) ---------------------------------------

@app.get("/api/status")
async def get_status(user=Depends(get_current_user)) -> dict[str, Any]:
    if not agent_manager.is_connected():
        return {"agent_connected": False, **agent_manager.offline_info()}
    status = agent_manager.last_status() or {}
    return {"agent_connected": True, **_public_status(status)}


@app.get("/api/library")
async def get_library(
    user=Depends(get_current_user),
    search: str = "",
    scope: str = "all",
    category: str = "",
    category_mode: str = "any",
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    if agent_manager.is_connected():
        try:
            data = await agent_manager.send_command(
                "get_library",
                {
                    "search": search,
                    "scope": scope,
                    "category": category,
                    "category_mode": category_mode,
                    "limit": limit,
                    "offset": offset,
                },
            )
            _remember_live_library_items(data)
            return {"agent_connected": True, **_public_library_response(data)}
        except (AgentNotConnected, AgentCommandTimeout):
            pass
    manifest = cache.read_manifest()
    if manifest is None:
        return {"agent_connected": False, "offline": True, "items": [], "message": "no jingle machine currently connected"}
    manifest_items = [item for item in manifest.get("items", []) if isinstance(item, dict)]
    items, total = _offline_library_items(manifest_items, search, scope, category, category_mode, limit, offset)
    return {
        "agent_connected": False,
        "offline": True,
        "offline_filter_applied": True,
        "generated_at": manifest.get("generated_at"),
        "items": [_public_library_item(item) for item in items],
        "total": total,
    }


@app.get("/api/audio/{cache_id}")
async def get_audio(cache_id: str, user=Depends(get_current_user)):
    """Serve jingle audio for browser preview, streaming progressively instead of buffering the whole file.

    A cached copy (from a manual Offline Cache Backup, or a previous live preview that got
    written through to disk) is served straight from disk regardless of agent connection -
    this is what lets preview keep working even while the desktop app isn't running.
    Cache misses are pulled from the connected agent chunk-by-chunk and written to disk as
    they arrive, so only the first preview of a given file ever pays the agent round-trip.
    """
    import mimetypes

    path = _manifest_path_for_cache_id(cache_id)

    live_relpath = cache.live_cache_relpath(path)
    already_cached = await _fresh_cached_audio(path)
    if already_cached is not None:
        served_file = already_cached
        if user["role"] != "admin":
            served_file = await _guest_preview_file(cache_id, already_cached)
        media_type = mimetypes.guess_type(str(served_file))[0] or "application/octet-stream"
        return FileResponse(
            str(served_file),
            media_type=media_type,
            headers={
                "X-Jingle-Cache": "hit",
                "X-Jingle-Cache-Bytes": str(served_file.stat().st_size),
                "X-Jingle-Preview-Encoding": "aac" if served_file != already_cached else "original",
            },
        )

    if not agent_manager.is_connected():
        raise HTTPException(status_code=409, detail="agent_not_connected")
    try:
        stream = await agent_manager.request_audio(path)
    except AgentNotConnected:
        raise HTTPException(status_code=409, detail="agent_not_connected")
    except AgentCommandTimeout:
        raise HTTPException(status_code=504, detail="agent_audio_timeout")
    except AgentAudioError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    async def _tee_to_cache_and_client():
        dest = cache.audio_dir() / live_relpath
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dest.with_name(dest.name + ".part")
        bytes_written = 0
        wrote_ok = False
        try:
            with open(tmp_path, "wb") as tmp_file:
                async for chunk in stream.chunks:
                    tmp_file.write(chunk)
                    bytes_written += len(chunk)
                    yield chunk
            # Only trust this as a complete, servable cache entry if the agent actually
            # delivered as many bytes as it told us to expect up front - a partial/corrupted
            # transfer that still ends without raising (rather than erroring out) must not be
            # silently promoted into the cache, or every future preview would be truncated too.
            wrote_ok = stream.size > 0 and bytes_written == stream.size
        finally:
            if wrote_ok:
                tmp_path.replace(dest)
                cache.replaced_audio(live_relpath, stream.mtime_ns)
            else:
                tmp_path.unlink(missing_ok=True)
                logger.warning(
                    "Incomplete live audio transfer for cache ID %s: received %d of %d bytes",
                    cache_id,
                    bytes_written,
                    stream.size,
                )

    # A known Content-Length (rather than chunked transfer-encoding) is what lets browsers -
    # Safari/iOS in particular - treat this as a normal progressive download instead of
    # buffering the whole response before starting playback.
    headers = {"Content-Length": str(stream.size)} if stream.size else None
    return StreamingResponse(_tee_to_cache_and_client(), media_type=stream.content_type, headers=headers)


@app.head("/api/audio/{cache_id}")
async def get_audio_info(cache_id: str, user=Depends(get_current_user)) -> Response:
    """Report whether browser-local preview can start without streaming the file."""
    path = _manifest_path_for_cache_id(cache_id)
    cached_file = await _fresh_cached_audio(path)
    if cached_file is not None:
        return Response(
            headers={"X-Jingle-Cache": "hit", "X-Jingle-Cache-Bytes": str(cached_file.stat().st_size)},
        )
    if not agent_manager.is_connected():
        raise HTTPException(status_code=409, detail="agent_not_connected")
    return Response(headers={"X-Jingle-Cache": "miss"})


# --- playback control (browser-facing, relayed to the connected agent) -------

class LibraryFilterBody(BaseModel):
    search: str = ""
    scope: str = "all"
    category: str = ""
    category_mode: str = "any"


class PlayBody(BaseModel):
    cache_id: str
    loop_mode: str = "off"
    live: bool = True
    queue: list[str] | None = None
    # The browser's whole library filter (not just its visible page), so Continuous
    # playback covers every matching jingle; the agent rebuilds the full list itself.
    library_filter: LibraryFilterBody | None = None


class CancelQueuedBody(BaseModel):
    queue_id: str


class ModeBody(BaseModel):
    loop_mode: str


class OutputBody(BaseModel):
    live: bool


def _agent_error_response(exc: Exception) -> JSONResponse:
    if isinstance(exc, AgentNotConnected):
        return JSONResponse(status_code=409, content={"ok": False, "error": "agent_not_connected"})
    return JSONResponse(status_code=504, content={"ok": False, "error": "agent_timeout"})


@app.post("/api/playback/play")
async def playback_play(body: PlayBody, user=Depends(require_live_player)):
    kwargs = body.model_dump()
    kwargs["path"] = _manifest_path_for_cache_id(body.cache_id)
    del kwargs["cache_id"]
    if body.queue:
        # Resolve the browser's current filtered/sorted view to desktop paths so
        # continuous playback advances through what the remote user sees, not
        # whatever the desktop app's own library table happens to be filtered to.
        resolved_queue: list[str] = []
        for queued_cache_id in body.queue:
            try:
                resolved_queue.append(_manifest_path_for_cache_id(queued_cache_id))
            except HTTPException:
                continue
        kwargs["queue"] = resolved_queue
    else:
        kwargs["queue"] = None
    kwargs["library_filter"] = body.library_filter.model_dump() if body.library_filter is not None else None
    if user["role"] != "admin":
        # Only the admin can change the host's real Live/Preview routing - always defer to
        # whatever the host is actually doing right now.
        kwargs["live"] = _machine_is_live()
    kwargs["owner_label"] = user["username"]
    try:
        return await agent_manager.send_command("play", kwargs)
    except (AgentNotConnected, AgentCommandTimeout) as exc:
        return _agent_error_response(exc)


@app.post("/api/playback/cancel_queued")
async def playback_cancel_queued(body: CancelQueuedBody, user=Depends(require_player)):
    try:
        return await agent_manager.send_command(
            "cancel_queued",
            {"queue_id": body.queue_id, "owner_label": user["username"], "is_admin": user["role"] == "admin"},
        )
    except (AgentNotConnected, AgentCommandTimeout) as exc:
        return _agent_error_response(exc)


@app.post("/api/playback/clear_live_queue")
async def playback_clear_live_queue(user=Depends(require_player)):
    # Only the user who started the live queue, or an admin, may abandon it;
    # the jingle machine enforces this against the queue's recorded owner.
    try:
        result = await agent_manager.send_command(
            "clear_live_queue",
            {"owner_label": user["username"], "is_admin": user["role"] == "admin"},
        )
    except (AgentNotConnected, AgentCommandTimeout) as exc:
        return _agent_error_response(exc)
    if isinstance(result, dict) and result.get("error") == "not_owner":
        return JSONResponse(
            status_code=403,
            content={**result, "error": "Only the user who started the live queue (or an admin) can clear it."},
        )
    return result


@app.post("/api/playback/resume_queue")
async def playback_resume_queue(user=Depends(require_live_player)):
    try:
        return await agent_manager.send_command("resume_queue", {"owner_label": user["username"]})
    except (AgentNotConnected, AgentCommandTimeout) as exc:
        return _agent_error_response(exc)


@app.post("/api/playback/pause")
async def playback_pause(user=Depends(require_live_player)):
    try:
        return await agent_manager.send_command("toggle_pause", {})
    except (AgentNotConnected, AgentCommandTimeout) as exc:
        return _agent_error_response(exc)


@app.post("/api/playback/stop")
async def playback_stop(user=Depends(require_live_player)):
    try:
        return await agent_manager.send_command("stop", {})
    except (AgentNotConnected, AgentCommandTimeout) as exc:
        return _agent_error_response(exc)


@app.post("/api/playback/mode")
async def playback_mode(body: ModeBody, user=Depends(require_live_player)):
    try:
        return await agent_manager.send_command("set_loop_mode", {"loop_mode": body.loop_mode})
    except (AgentNotConnected, AgentCommandTimeout) as exc:
        return _agent_error_response(exc)


@app.post("/api/playback/output")
async def playback_output(body: OutputBody, user=Depends(require_player)):
    if user["role"] != "admin":
        # A Poet Laureate never touches the host's real device routing - this only gates
        # their own browser's toggle.
        if not agent_manager.is_connected():
            return _agent_error_response(AgentNotConnected())
        snapshot = _public_status(agent_manager.last_status() or {})
        if body.live and not _machine_is_live():
            return JSONResponse(
                status_code=403,
                content={"ok": False, "error": "Cannot switch to Live - the Host hasn't engaged Live mode yet.", **snapshot},
            )
        return {"ok": True, **snapshot}
    try:
        return await agent_manager.send_command("set_live_mode", {"is_live_mode": body.live})
    except (AgentNotConnected, AgentCommandTimeout) as exc:
        return _agent_error_response(exc)


# --- status websocket (browser-facing) ---------------------------------------

@app.websocket("/ws/status")
async def ws_status(websocket: WebSocket) -> None:
    jsid = websocket.cookies.get(config.SESSION_COOKIE_NAME)
    if not jsid or db.get_session_user(jsid) is None:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    try:
        import asyncio

        while True:
            if agent_manager.is_connected():
                payload = {"agent_connected": True, **_public_status(agent_manager.last_status() or {})}
            else:
                payload = {"agent_connected": False, **agent_manager.offline_info()}
            await websocket.send_json(payload)
            await asyncio.sleep(0.5)
    except WebSocketDisconnect:
        return


# --- agent (desktop app) connection ------------------------------------------

@app.websocket("/agent/connect")
async def agent_connect(websocket: WebSocket) -> None:
    await websocket.accept()
    try:
        hello = await websocket.receive_json()
    except Exception:
        await websocket.close(code=4400)
        return
    token = hello.get("token", "")
    label = hello.get("label", "jingle-machine")
    device = db.get_device_by_token_hash(security.hash_token(token)) if token else None
    if device is None:
        await websocket.close(code=4401)
        return
    db.touch_device(device["id"])
    await agent_manager.attach(websocket, label=device["label"] or label)
    # Explicit ack so the desktop app's "Test Connection" button can confirm
    # acceptance without guessing from silence.
    await websocket.send_json({"type": "ack", "ok": True})
    try:
        while True:
            # Audio chunks arrive as binary frames; everything else (status pushes,
            # command replies, audio_start/end/error control messages) is JSON text.
            raw = await websocket.receive()
            if raw.get("type") == "websocket.disconnect":
                # A clean close arrives as a message, not WebSocketDisconnect;
                # receiving again after it raises RuntimeError.
                break
            if raw.get("bytes") is not None:
                agent_manager.handle_incoming_bytes(raw["bytes"])
            elif raw.get("text") is not None:
                message = json.loads(raw["text"])
                if message.get("type") == "going_offline":
                    # Intentional disconnect: remember why, then acknowledge so the
                    # agent knows it can close (it performs the close handshake next).
                    reason = str(message.get("reason", ""))
                    agent_manager.mark_going_offline(
                        websocket, reason if reason in _AGENT_OFFLINE_REASONS else "disconnect"
                    )
                    await websocket.send_json({"type": "going_offline_ack"})
                    continue
                agent_manager.handle_incoming(message)
    except WebSocketDisconnect:
        pass
    finally:
        await agent_manager.detach(websocket)


# --- offline cache upload (desktop app pushes files/manifest here) -----------

def _require_device_token(request: Request) -> None:
    token = request.headers.get("x-device-token", "")
    if not token or db.get_device_by_token_hash(security.hash_token(token)) is None:
        raise HTTPException(status_code=401, detail="invalid_device_token")


@app.post("/agent/cache/manifest")
async def upload_cache_manifest(request: Request) -> dict[str, Any]:
    _require_device_token(request)
    body = await request.json()
    items = body.get("items", [])
    missing_or_incomplete = []
    for item in items:
        path = item.get("path") if isinstance(item, dict) else None
        expected_size = item.get("size_bytes") if isinstance(item, dict) else None
        if not isinstance(path, str) or not isinstance(expected_size, int):
            raise HTTPException(status_code=400, detail="invalid_manifest_item")
        cached_file = cache.resolve_cached_audio_path(cache.live_cache_relpath(path))
        if cached_file is None or cached_file.stat().st_size != expected_size:
            missing_or_incomplete.append(item.get("name", path))
    if missing_or_incomplete:
        raise HTTPException(
            status_code=409,
            detail={"error": "cache_incomplete", "items": missing_or_incomplete[:10], "count": len(missing_or_incomplete)},
        )
    # Every file is verified, so record each source's modification time (older desktop
    # apps don't send one) and drop cached files for jingles no longer in the library.
    cache.record_source_mtimes(
        {
            cache.live_cache_relpath(item["path"]): item["mtime_ns"]
            for item in items
            if isinstance(item.get("mtime_ns"), int)
        }
    )
    cache.write_manifest(items)
    pruned = cache.prune_cache([item["path"] for item in items])
    return {"ok": True, "count": len(items), "pruned": pruned}


@app.post("/agent/cache/file")
async def upload_cache_file(request: Request, relpath: str) -> dict[str, Any]:
    _require_device_token(request)
    if cache.is_traversal_unsafe(relpath) or Path(relpath).is_absolute() or not _SAFE_RELPATH.match(relpath):
        raise HTTPException(status_code=400, detail="invalid_relpath")
    content = await request.body()
    cache.save_audio_file(relpath, content)
    return {"ok": True, "bytes": len(content)}


@app.get("/agent/cache/status")
async def cache_status(request: Request) -> dict[str, Any]:
    """Existing cached-file sizes, keyed by relpath, so the desktop app's Offline Cache Backup
    can skip re-uploading files that are already present and unchanged."""
    _require_device_token(request)
    files = {
        str(entry.relative_to(cache.audio_dir())): entry.stat().st_size
        for entry in cache.audio_dir().rglob("*")
        if entry.is_file() and not entry.name.endswith(".part")
    }
    # Source modification times, where known, so a jingle edited without changing
    # size is still re-uploaded. Absent for files cached before this was tracked.
    mtimes = {relpath: mtime for relpath, mtime in cache.source_mtimes().items() if relpath in files}
    # The current offline library, so a backup run while a drive or share is unavailable
    # can carry those jingles over instead of dropping (and pruning) them.
    manifest = cache.read_manifest() or {}
    manifest_items = [item for item in manifest.get("items", []) if isinstance(item, dict)]
    return {"ok": True, "files": files, "source_mtimes": mtimes, "manifest_items": manifest_items}


# --- static webclient (mounted last so it never shadows /api or /agent) -----

if config.WEBCLIENT_DIR.exists():
    app.mount("/", StaticFiles(directory=str(config.WEBCLIENT_DIR), html=True), name="webclient")
