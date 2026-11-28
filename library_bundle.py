"""Library bundles: move a whole jingle library (files + tag database) between machines.

A bundle is an uncompressed .zip (audio doesn't compress, and storing keeps
export/import fast):

    library/<relative path>   each jingle, keeping its folders relative to the library root
    manifest.json             written last; file list (size, mtime) and the tag database

Tag-database keys are absolute paths on the exporting machine; in the bundle
they are relative POSIX paths, and import rewrites them under the new root.
Each file's modification time is restored on import so the library cache
still matches and a rescan doesn't re-probe every file.

Only jingles and their tags travel. Settings, sample pad boards, playlists,
sequences and waveform previews do not.

Nothing in here touches Qt; long operations take a ``progress(done_bytes,
total_bytes, label)`` callback and a ``threading.Event`` to cancel.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable

BUNDLE_FORMAT = "jinglealltheday-library-bundle"
BUNDLE_FORMAT_VERSION = 1
MANIFEST_NAME = "manifest.json"
FILES_PREFIX = "library/"
_CHUNK = 1024 * 1024

ProgressFn = Callable[[int, int, str], None]


class BundleError(Exception):
    """A bundle can't be read or written; the message is shown to the user."""


class BundleCancelled(Exception):
    pass


@dataclass
class BundleSummary:
    file_count: int
    total_bytes: int
    tagged_count: int


def _relative_posix(path: Path, root: Path) -> str | None:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return None


def _safe_relative_parts(rel: str) -> tuple[str, ...]:
    """Validate a bundle path; reject anything that could escape the destination."""
    pure = PurePosixPath(rel)
    parts = pure.parts
    if (
        not rel
        or "\\" in rel
        or pure.is_absolute()
        or not parts
        or any(part in ("", ".", "..") for part in parts)
        or ":" in parts[0]
    ):
        raise BundleError(f"The bundle contains an unsafe file path: {rel!r}")
    return parts


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


def export_library_bundle(
    root: Path,
    files: list[Path],
    store_entries: Iterable[tuple[str, dict[str, Any]]],
    store_meta: dict[str, Any],
    destination: Path,
    app_version: str,
    progress: ProgressFn,
    cancel: threading.Event,
) -> BundleSummary:
    included: list[tuple[Path, str, os.stat_result]] = []
    for path in files:
        rel = _relative_posix(path, root)
        if rel is None:
            continue
        try:
            included.append((path, rel, path.stat()))
        except OSError as exc:
            raise BundleError(f"Could not read {path}:\n{exc}") from exc
    if not included:
        raise BundleError("There are no jingles in the current library to export.")

    rel_by_key = {str(path): rel for path, rel, _stat in included}
    items: dict[str, dict[str, Any]] = {}
    for key, entry in store_entries:
        rel = rel_by_key.get(key)
        if rel is not None:
            items[rel] = entry

    total_bytes = sum(int(st.st_size) for _p, _r, st in included)
    manifest = {
        "format": BUNDLE_FORMAT,
        "format_version": BUNDLE_FORMAT_VERSION,
        "app_version": app_version,
        "created_at_epoch_seconds": int(time.time()),
        "source_root_name": root.name,
        "file_count": len(included),
        "total_bytes": total_bytes,
        "files": [
            {"path": rel, "size": int(st.st_size), "mtime_ns": int(st.st_mtime_ns)}
            for _p, rel, st in included
        ],
        "tag_database": {"version": 8, "meta": dict(store_meta), "items": items},
    }

    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".partial")
    done = 0
    try:
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
            for index, (path, rel, _st) in enumerate(included, start=1):
                progress(done, total_bytes, f"Exporting {index}/{len(included)}: {rel}")
                info = zipfile.ZipInfo.from_file(path, FILES_PREFIX + rel)
                info.compress_type = zipfile.ZIP_STORED
                with open(path, "rb") as src, zf.open(info, "w", force_zip64=True) as dst:
                    while True:
                        if cancel.is_set():
                            raise BundleCancelled()
                        chunk = src.read(_CHUNK)
                        if not chunk:
                            break
                        dst.write(chunk)
                        done += len(chunk)
                        progress(done, total_bytes, f"Exporting {index}/{len(included)}: {rel}")
            zf.writestr(MANIFEST_NAME, json.dumps(manifest, indent=1))
        os.replace(partial, destination)
    except BaseException:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return BundleSummary(len(included), total_bytes, len(items))


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------


def read_bundle_manifest(bundle_path: Path) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(bundle_path, "r") as zf:
            try:
                raw = zf.read(MANIFEST_NAME)
            except KeyError as exc:
                raise BundleError(
                    "This file isn't a JingleAllTheDay library bundle (no manifest), "
                    "or its export didn't finish."
                ) from exc
            names = set(zf.namelist())
    except zipfile.BadZipFile as exc:
        raise BundleError(f"This file isn't a valid zip file:\n{exc}") from exc
    except OSError as exc:
        raise BundleError(f"Could not open the bundle:\n{exc}") from exc

    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BundleError(f"The bundle manifest is damaged:\n{exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != BUNDLE_FORMAT:
        raise BundleError("This file isn't a JingleAllTheDay library bundle.")
    if int(manifest.get("format_version", 0)) > BUNDLE_FORMAT_VERSION:
        raise BundleError("This bundle was made by a newer version of JingleAllTheDay. Update the app first.")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise BundleError("The bundle contains no jingles.")
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise BundleError("The bundle manifest is damaged (bad file entry).")
        _safe_relative_parts(item["path"])
        if FILES_PREFIX + item["path"] not in names:
            raise BundleError(f"The bundle is missing a file listed in its manifest:\n{item['path']}")
    tag_db = manifest.get("tag_database")
    if not isinstance(tag_db, dict) or not isinstance(tag_db.get("items", {}), dict):
        raise BundleError("The bundle's tag database is damaged.")
    return manifest


def bundle_total_bytes(manifest: dict[str, Any]) -> int:
    return sum(max(0, int(item.get("size", 0) or 0)) for item in manifest["files"])


def is_folder_empty(folder: Path) -> bool:
    try:
        next(folder.iterdir())
    except StopIteration:
        return True
    return False


def _clear_folder_contents(folder: Path) -> None:
    for child in folder.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            try:
                child.unlink()
            except OSError:
                pass


def extract_library_bundle(
    bundle_path: Path,
    manifest: dict[str, Any],
    destination_root: Path,
    progress: ProgressFn,
    cancel: threading.Event,
) -> dict[str, Any]:
    """Copy the bundle's jingles into the empty *destination_root*.

    Returns the tag-database payload with keys rewritten to the new absolute
    paths, ready for ``LibraryStore.replace_with_payload``. On failure or
    cancel, everything written into *destination_root* is removed again.
    """
    if not destination_root.is_dir() or not is_folder_empty(destination_root):
        raise BundleError("The destination folder must exist and be empty.")

    files = manifest["files"]
    total_bytes = bundle_total_bytes(manifest)
    new_key_by_rel: dict[str, str] = {}
    done = 0
    try:
        with zipfile.ZipFile(bundle_path, "r") as zf:
            for index, item in enumerate(files, start=1):
                rel = item["path"]
                target = destination_root.joinpath(*_safe_relative_parts(rel))
                target.parent.mkdir(parents=True, exist_ok=True)
                label = f"Importing {index}/{len(files)}: {rel}"
                progress(done, total_bytes, label)
                with zf.open(FILES_PREFIX + rel, "r") as src, open(target, "wb") as dst:
                    while True:
                        if cancel.is_set():
                            raise BundleCancelled()
                        chunk = src.read(_CHUNK)
                        if not chunk:
                            break
                        dst.write(chunk)
                        done += len(chunk)
                        progress(done, total_bytes, label)
                mtime_ns = int(item.get("mtime_ns", 0) or 0)
                if mtime_ns > 0:
                    os.utime(target, ns=(mtime_ns, mtime_ns))
                new_key_by_rel[rel] = str(target)
    except zipfile.BadZipFile as exc:
        _clear_folder_contents(destination_root)
        raise BundleError(f"The bundle is damaged:\n{exc}") from exc
    except BaseException:
        _clear_folder_contents(destination_root)
        raise

    tag_db = manifest["tag_database"]
    items = {
        new_key_by_rel[rel]: entry
        for rel, entry in tag_db.get("items", {}).items()
        if rel in new_key_by_rel and isinstance(entry, dict)
    }
    meta = tag_db.get("meta", {})
    return {"version": tag_db.get("version", 8), "meta": meta if isinstance(meta, dict) else {}, "items": items}


# ---------------------------------------------------------------------------
# Removing the previous library
# ---------------------------------------------------------------------------


def delete_library_files(
    root: Path,
    files: list[Path],
    progress: ProgressFn,
    cancel: threading.Event,
) -> list[str]:
    """Delete *files* (jingles under *root*), then any folders left empty.

    Only the given jingle files are deleted; other files in the folder are
    left alone, and so are folders that still contain them. *root* itself is
    never removed. Returns a list of failures (empty on full success).
    """
    failures: list[str] = []
    parents: set[Path] = set()
    total = len(files)
    for index, path in enumerate(files, start=1):
        if cancel.is_set():
            failures.append("Cancelled before all previous jingles were removed.")
            break
        if _relative_posix(path, root) is None:
            failures.append(f"Skipped (outside the library folder): {path}")
            continue
        progress(index, total, f"Removing previous jingle {index}/{total}: {path.name}")
        try:
            path.unlink(missing_ok=True)
            parents.add(path.parent)
        except OSError as exc:
            failures.append(f"{path}: {exc}")

    # Deepest folders first, so a parent becomes empty after its children go.
    candidates: set[Path] = set()
    for folder in parents:
        while folder != root and _relative_posix(folder, root) is not None:
            candidates.add(folder)
            folder = folder.parent
    for folder in sorted(candidates, key=lambda p: len(p.parts), reverse=True):
        try:
            folder.rmdir()  # only succeeds when empty
        except OSError:
            pass
    return failures
