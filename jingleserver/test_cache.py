from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jingleserver.jsrv import cache, config, web


class CacheIdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_dir = tempfile.TemporaryDirectory()
        self._original_cache_dir = config.CACHE_DIR
        config.CACHE_DIR = Path(self._temporary_dir.name)

    def tearDown(self) -> None:
        config.CACHE_DIR = self._original_cache_dir
        self._temporary_dir.cleanup()

    def test_cache_id_is_opaque_and_matches_live_cache_filename(self) -> None:
        path = r"C:\Jingles\Opening Theme.mp3"

        cache_id = cache.cache_id_for_path(path)

        self.assertTrue(cache.is_valid_cache_id(cache_id))
        self.assertEqual(cache.live_cache_relpath(path), f"live_{cache_id}.mp3")
        self.assertEqual(cache.preview_cache_relpath(cache_id), f"preview_{cache_id}.m4a")

    def test_manifest_lookup_resolves_only_known_cache_ids(self) -> None:
        path = r"C:\Jingles\Opening Theme.mp3"
        item = {"name": "Opening Theme", "path": path, "size_bytes": 1234}
        cache.write_manifest([item])

        self.assertEqual(cache.find_manifest_item(cache.cache_id_for_path(path)), item)
        self.assertIsNone(cache.find_manifest_item("not-a-cache-id"))
        self.assertIsNone(cache.find_manifest_item("0" * 64))

    def test_manifest_index_rebuilds_when_manifest_is_rewritten(self) -> None:
        first = {"name": "First", "path": r"C:\Jingles\First.mp3"}
        second = {"name": "Second", "path": r"C:\Jingles\Second.mp3"}
        cache.write_manifest([first])
        first_id = cache.cache_id_for_path(first["path"])
        second_id = cache.cache_id_for_path(second["path"])

        self.assertEqual(cache.find_manifest_item(first_id), first)
        self.assertIsNone(cache.find_manifest_item(second_id))

        cache.write_manifest([second])

        self.assertIsNone(cache.find_manifest_item(first_id))
        self.assertEqual(cache.find_manifest_item(second_id), second)

    def test_manifest_index_is_empty_without_a_manifest(self) -> None:
        self.assertEqual(cache.manifest_index(), {})
        self.assertIsNone(cache.find_manifest_item("0" * 64))

    def test_offline_library_filtering_matches_search_scope_and_paging(self) -> None:
        items = [
            {"name": "Morning News", "path": r"C:\Jingles\News.wav", "categories": ["News"]},
            {"name": "Crowd Cheer", "path": r"D:\Effects\Cheer.wav", "categories": ["Sports"]},
            {"name": "Evening News", "path": r"C:\Jingles\Evening.wav", "categories": ["News"]},
        ]

        filtered, total = web._offline_library_items(items, "news", "name", "", "any", 1, 1)

        self.assertEqual(total, 2)
        self.assertEqual(filtered, [items[2]])
        filtered, total = web._offline_library_items(items, "sports", "tag", "", "any", 0, 0)
        self.assertEqual(total, 1)
        self.assertEqual(filtered, [items[1]])
        filtered, total = web._offline_library_items(items, "effects", "path", "", "any", 0, 0)
        self.assertEqual(total, 1)
        self.assertEqual(filtered, [items[1]])

    def test_offline_search_ignores_case_and_punctuation(self) -> None:
        items = [
            {"name": "Can't Stop", "path": r"C:\Jingles\Can't Stop.wav", "categories": ["Drop-In"]},
            {"name": "Didnt Know", "path": r"C:\Jingles\Didnt Know.wav", "categories": []},
            {"name": "Hello!", "path": r"C:\Jingles\Hello.wav", "categories": []},
        ]

        def names(query: str, scope: str = "all") -> list[str]:
            filtered, _ = web._offline_library_items(items, query, scope, "", "any", 0, 0)
            return [item["name"] for item in filtered]

        self.assertEqual(names("cant"), ["Can't Stop"])
        self.assertEqual(names("CAN'T"), ["Can't Stop"])
        self.assertEqual(names("can\u2019t stop", "name"), ["Can't Stop"])
        self.assertEqual(names("didn't"), ["Didnt Know"])
        self.assertEqual(names("dropin", "tag"), ["Can't Stop"])
        self.assertEqual(names("!"), ["Hello!"])


class CacheFreshnessTests(unittest.TestCase):
    """Pruning, preview invalidation and source-modification-time tracking."""

    KEEP = r"C:\Jingles\Keep.mp3"
    GONE = r"C:\Jingles\Renamed Away.wav"

    def setUp(self) -> None:
        self._temporary_dir = tempfile.TemporaryDirectory()
        self._original_cache_dir = config.CACHE_DIR
        config.CACHE_DIR = Path(self._temporary_dir.name)

    def tearDown(self) -> None:
        config.CACHE_DIR = self._original_cache_dir
        self._temporary_dir.cleanup()

    def _preview_path(self, path: str) -> Path:
        return cache.audio_dir() / cache.preview_cache_relpath(cache.cache_id_for_path(path))

    def test_saving_audio_drops_its_preview_and_forgets_its_source_time(self) -> None:
        relpath = cache.live_cache_relpath(self.KEEP)
        cache.save_audio_file(relpath, b"old")
        cache.record_source_mtimes({relpath: 111})
        self._preview_path(self.KEEP).write_bytes(b"preview")

        cache.save_audio_file(relpath, b"new audio")

        self.assertFalse(self._preview_path(self.KEEP).exists())
        self.assertIsNone(cache.source_mtime(relpath))
        self.assertEqual((cache.audio_dir() / relpath).read_bytes(), b"new audio")

    def test_replaced_audio_records_a_known_source_time(self) -> None:
        relpath = cache.live_cache_relpath(self.KEEP)
        cache.replaced_audio(relpath, 222)
        self.assertEqual(cache.source_mtime(relpath), 222)

    def test_source_times_persist_across_reloads(self) -> None:
        relpath = cache.live_cache_relpath(self.KEEP)
        cache.record_source_mtimes({relpath: 333})
        cache._source_mtimes = None  # simulate a server restart

        self.assertEqual(cache.source_mtime(relpath), 333)

    def test_prune_removes_only_files_for_jingles_no_longer_in_the_library(self) -> None:
        keep_live = cache.live_cache_relpath(self.KEEP)
        gone_live = cache.live_cache_relpath(self.GONE)
        cache.save_audio_file(keep_live, b"keep")
        cache.save_audio_file(gone_live, b"gone")
        self._preview_path(self.KEEP).write_bytes(b"p1")
        self._preview_path(self.GONE).write_bytes(b"p2")
        (cache.audio_dir() / "live_inprogress.mp3.part").write_bytes(b"partial")
        (cache.audio_dir() / "unrelated.txt").write_bytes(b"x")
        cache.record_source_mtimes({keep_live: 1, gone_live: 2})

        removed = cache.prune_cache([self.KEEP])

        self.assertEqual(removed, 2)
        self.assertTrue((cache.audio_dir() / keep_live).exists())
        self.assertTrue(self._preview_path(self.KEEP).exists())
        self.assertFalse((cache.audio_dir() / gone_live).exists())
        self.assertFalse(self._preview_path(self.GONE).exists())
        self.assertTrue((cache.audio_dir() / "live_inprogress.mp3.part").exists())
        self.assertTrue((cache.audio_dir() / "unrelated.txt").exists())
        self.assertEqual(cache.source_mtimes(), {keep_live: 1})

    def test_preview_older_than_its_source_is_discarded(self) -> None:
        import os

        cache_id = cache.cache_id_for_path(self.KEEP)
        source = cache.save_audio_file(cache.live_cache_relpath(self.KEEP), b"audio")
        preview = self._preview_path(self.KEEP)
        preview.write_bytes(b"preview")
        os.utime(preview, ns=(source.stat().st_mtime_ns + 10**9,) * 2)
        self.assertEqual(web._current_preview(cache_id, source), preview)

        os.utime(preview, ns=(source.stat().st_mtime_ns - 10**9,) * 2)
        self.assertIsNone(web._current_preview(cache_id, source))
        self.assertFalse(preview.exists())


class FreshCachedAudioTests(unittest.TestCase):
    """`_fresh_cached_audio` decides whether a cached copy may be served."""

    PATH = r"C:\Jingles\Edited.mp3"

    def setUp(self) -> None:
        self._temporary_dir = tempfile.TemporaryDirectory()
        self._original_cache_dir = config.CACHE_DIR
        config.CACHE_DIR = Path(self._temporary_dir.name)
        self._original_manager = web.agent_manager
        self.relpath = cache.live_cache_relpath(self.PATH)
        cache.save_audio_file(self.relpath, b"12345")

    def tearDown(self) -> None:
        web.agent_manager = self._original_manager
        config.CACHE_DIR = self._original_cache_dir
        self._temporary_dir.cleanup()

    def _check(self, connected: bool, reply: object) -> Path | None:
        import asyncio

        class FakeAgent:
            def is_connected(self) -> bool:
                return connected

            async def send_command(self, action, kwargs, timeout=0):
                if isinstance(reply, BaseException):
                    raise reply
                return reply

        web.agent_manager = FakeAgent()
        return asyncio.run(web._fresh_cached_audio(self.PATH))

    def test_offline_serves_the_cached_copy(self) -> None:
        self.assertIsNotNone(self._check(False, None))

    def test_unchanged_source_serves_the_cached_copy(self) -> None:
        cache.record_source_mtimes({self.relpath: 10})
        self.assertIsNotNone(self._check(True, {"ok": True, "size": 5, "mtime_ns": 10}))

    def test_changed_modification_time_is_stale(self) -> None:
        cache.record_source_mtimes({self.relpath: 10})
        self.assertIsNone(self._check(True, {"ok": True, "size": 5, "mtime_ns": 11}))

    def test_changed_size_is_stale(self) -> None:
        cache.record_source_mtimes({self.relpath: 10})
        self.assertIsNone(self._check(True, {"ok": True, "size": 6, "mtime_ns": 10}))

    def test_untracked_copy_with_matching_size_is_adopted(self) -> None:
        self.assertIsNotNone(self._check(True, {"ok": True, "size": 5, "mtime_ns": 42}))
        self.assertEqual(cache.source_mtime(self.relpath), 42)

    def test_failed_or_unsupported_check_serves_the_cached_copy(self) -> None:
        self.assertIsNotNone(self._check(True, web.AgentCommandTimeout()))
        self.assertIsNotNone(self._check(True, {"ok": False, "error": "unknown action: stat_audio"}))


if __name__ == "__main__":
    unittest.main()