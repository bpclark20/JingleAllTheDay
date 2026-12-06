"""Offline jingle cache: a JSON library snapshot plus the cached audio files
themselves, written to `config.CACHE_DIR` by the desktop app's "Offline Cache
Backup" action and read by the webapp when no agent is connected.

Also used as a write-through cache for audio streamed live from a connected
agent (see `web.get_audio`): the first guest to preview a jingle triggers a
progressive relay from the desktop app, and the bytes are saved here as they
stream so later requests can be served directly (with Range/seek support)
without touching the agent again.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

from . import config

_MANIFEST_NAME = "library_cache.json"
_CACHE_ID_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_LIVE_RELPATH_PATTERN = re.compile(r"live_([0-9a-f]{64})(\.[^/\\]*)?")


def manifest_path() -> Path:
    return config.CACHE_DIR / _MANIFEST_NAME


def read_manifest() -> dict[str, Any] | None:
    path = manifest_path()
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def write_manifest(items: list[dict[str, Any]]) -> dict[str, Any]:
    manifest = {"generated_at": int(time.time()), "items": items}
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    manifest_path().write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    _invalidate_manifest_index()
    return manifest


# (manifest path, mtime_ns, size) -> {cache_id: manifest item}. Rebuilt only when the
# manifest file changes, so resolving a cache_id doesn't re-read, re-parse and re-hash
# the whole library each time (a Continuous play resolves one id per queued jingle).
_manifest_index_key: tuple[str, int, int] | None = None
_manifest_index: dict[str, dict[str, Any]] = {}


def _invalidate_manifest_index() -> None:
    global _manifest_index_key, _manifest_index
    _manifest_index_key = None
    _manifest_index = {}


def manifest_index() -> dict[str, dict[str, Any]]:
    """Map of cache_id -> manifest item for the current manifest (empty if there is none)."""
    global _manifest_index_key, _manifest_index
    path = manifest_path()
    try:
        stat = path.stat()
    except OSError:
        _invalidate_manifest_index()
        return _manifest_index
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if key != _manifest_index_key:
        manifest = read_manifest() or {}
        index: dict[str, dict[str, Any]] = {}
        for item in manifest.get("items", []):
            item_path = item.get("path") if isinstance(item, dict) else None
            if isinstance(item_path, str):
                index.setdefault(cache_id_for_path(item_path), item)
        _manifest_index = index
        _manifest_index_key = key
    return _manifest_index


def audio_dir() -> Path:
    path = config.CACHE_DIR / "audio"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_audio_file(relpath: str, content: bytes) -> Path:
    """`relpath` must already be sanitized (no `..`, no absolute paths) by the caller."""
    dest = audio_dir() / relpath
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Write then rename, so a request never serves a half-written upload.
    temporary = dest.with_name(dest.name + ".part")
    temporary.write_bytes(content)
    temporary.replace(dest)
    replaced_audio(relpath)
    return dest


def replaced_audio(relpath: str, source_mtime_ns: int | None = None) -> None:
    """Call after a cached audio file is (re)written: drops its now-stale compressed
    preview, and records the source file's modification time when it is known."""
    preview = preview_relpath_for_live_relpath(relpath)
    if preview is not None:
        (audio_dir() / preview).unlink(missing_ok=True)
    if source_mtime_ns is None:
        # Unknown until the next backup's manifest (or a live check) records it.
        forget_source_mtime(relpath)
    else:
        record_source_mtimes({relpath: source_mtime_ns})


def preview_relpath_for_live_relpath(relpath: str) -> str | None:
    match = _LIVE_RELPATH_PATTERN.fullmatch(relpath)
    return preview_cache_relpath(match.group(1)) if match else None


# --- source modification times of cached files --------------------------------
# relpath -> the desktop file's st_mtime_ns at the time it was cached. The cached
# file's own mtime is just when it was uploaded, so the source's is kept here to
# detect a jingle whose audio changed without its size changing.

_META_NAME = "audio_meta.json"
_source_mtimes: dict[str, int] | None = None
_source_mtimes_dir: Path | None = None


def _meta_path() -> Path:
    return config.CACHE_DIR / _META_NAME


def _load_source_mtimes() -> dict[str, int]:
    global _source_mtimes, _source_mtimes_dir
    if _source_mtimes is None or _source_mtimes_dir != config.CACHE_DIR:
        loaded: dict[str, int] = {}
        try:
            raw = json.loads(_meta_path().read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                loaded = {str(k): int(v) for k, v in raw.items() if isinstance(v, int)}
        except (OSError, ValueError):
            pass
        _source_mtimes = loaded
        _source_mtimes_dir = config.CACHE_DIR
    return _source_mtimes


def _save_source_mtimes() -> None:
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    temporary = _meta_path().with_name(_META_NAME + ".part")
    temporary.write_text(json.dumps(_load_source_mtimes()), encoding="utf-8")
    temporary.replace(_meta_path())


def source_mtime(relpath: str) -> int | None:
    return _load_source_mtimes().get(relpath)


def source_mtimes() -> dict[str, int]:
    return dict(_load_source_mtimes())


def record_source_mtimes(mapping: dict[str, int]) -> None:
    if not mapping:
        return
    _load_source_mtimes().update(mapping)
    _save_source_mtimes()


def forget_source_mtime(relpath: str) -> None:
    # In memory only: the next save persists it. If the server restarts first, the
    # old time survives, which only causes an extra re-fetch/re-upload, never staleness.
    _load_source_mtimes().pop(relpath, None)


def prune_cache(keep_paths: list[str]) -> int:
    """Delete cached audio and previews for jingles not in `keep_paths` (renamed or
    deleted ones). Returns how many files were removed."""
    keep: set[str] = set()
    for path in keep_paths:
        keep.add(live_cache_relpath(path))
        keep.add(preview_cache_relpath(cache_id_for_path(path)))
    removed = 0
    mtimes = _load_source_mtimes()
    for entry in audio_dir().iterdir():
        name = entry.name
        if not entry.is_file() or name.endswith(".part") or name in keep:
            continue
        if not (name.startswith("live_") or name.startswith("preview_")):
            continue
        try:
            entry.unlink()
        except OSError:
            continue
        removed += 1
        mtimes.pop(name, None)
    stale_meta = [relpath for relpath in mtimes if relpath not in keep]
    for relpath in stale_meta:
        mtimes.pop(relpath, None)
    if removed or stale_meta:
        _save_source_mtimes()
    return removed


def live_cache_relpath(path: str) -> str:
    """Stable, path-derived filename for write-through caching of live agent-streamed audio."""
    return "live_" + cache_id_for_path(path) + Path(path).suffix


def preview_cache_relpath(cache_id: str) -> str:
    """Stable M4A cache filename for a user-facing compressed preview."""
    return "preview_" + cache_id + ".m4a"


def cache_id_for_path(path: str) -> str:
    """Return the opaque, stable browser identifier for a library path."""
    return hashlib.sha256(path.encode("utf-8")).hexdigest()


def is_valid_cache_id(cache_id: str) -> bool:
    return bool(_CACHE_ID_PATTERN.fullmatch(cache_id))


def find_manifest_item(cache_id: str) -> dict[str, Any] | None:
    """Resolve a browser cache ID to its private manifest record, if present."""
    if not is_valid_cache_id(cache_id):
        return None
    return manifest_index().get(cache_id)


def is_traversal_unsafe(relpath: str) -> bool:
    """True if any path segment is exactly '..' (a real traversal attempt).

    A plain substring check for '..' is too strict - sanitized filenames can
    legitimately contain a literal '..' (e.g. 'etc.' + '.mp3' -> 'etc..mp3')
    without ever being a path-traversal attempt.
    """
    return any(part == ".." for part in relpath.replace("\\", "/").split("/"))


def resolve_cached_audio_path(relpath: str) -> Path | None:
    """Return the cached file for `relpath` if it exists and stays within the cache's audio dir."""
    if not relpath or is_traversal_unsafe(relpath) or Path(relpath).is_absolute():
        return None
    candidate = (audio_dir() / relpath).resolve()
    if audio_dir().resolve() not in candidate.parents:
        return None
    return candidate if candidate.exists() else None

