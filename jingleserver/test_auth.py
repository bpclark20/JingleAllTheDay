from __future__ import annotations

import contextlib
import os
import sqlite3
import tempfile
import unittest
import urllib.error
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from jingleserver.jsrv import cache, config, db, discord_auth, web

ADMIN_ID = "100000000000000001"
POET_ROLE = "200000000000000002"
OTHER_ID = "300000000000000003"
CACHE_ID_PATH = r"C:\Jingles\Opening Theme.mp3"


class ServerTestCase(unittest.TestCase):
    """A server with a temporary data folder and Discord sign-in configured."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data_dir = Path(temporary.name)
        settings = {
            "DATA_DIR": self.data_dir,
            "DB_PATH": self.data_dir / "test.db",
            "CACHE_DIR": self.data_dir / "cache",
            "SECURE_COOKIES": True,
            "DISCORD_CLIENT_ID": "client",
            "DISCORD_CLIENT_SECRET": "secret",
            "DISCORD_REDIRECT_URI": "https://testserver/auth/discord/callback",
            "DISCORD_GUILD_ID": "400000000000000004",
            "DISCORD_ADMIN_USER_ID": ADMIN_ID,
            "DISCORD_POET_ROLE_ID": POET_ROLE,
        }
        for name, value in settings.items():
            patcher = mock.patch.object(config, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def client(self) -> TestClient:
        return TestClient(web.app, base_url="https://testserver", follow_redirects=False)


class RoleTests(ServerTestCase):
    def test_admin_is_the_configured_user_only(self) -> None:
        self.assertEqual(discord_auth.role_for(ADMIN_ID, []), "admin")
        self.assertEqual(discord_auth.role_for(ADMIN_ID, [POET_ROLE]), "admin")
        # The admin's user ID appearing as a role ID grants nothing.
        self.assertEqual(discord_auth.role_for(OTHER_ID, [ADMIN_ID]), "viewer")

    def test_poet_comes_from_the_server_role_only(self) -> None:
        self.assertEqual(discord_auth.role_for(OTHER_ID, ["1", POET_ROLE]), "poet")
        self.assertEqual(discord_auth.role_for(POET_ROLE, []), "viewer")
        self.assertEqual(discord_auth.role_for(OTHER_ID, ["1", "2"]), "viewer")

    def test_unset_ids_grant_nothing(self) -> None:
        with mock.patch.object(config, "DISCORD_ADMIN_USER_ID", ""), mock.patch.object(
            config, "DISCORD_POET_ROLE_ID", ""
        ):
            self.assertEqual(discord_auth.role_for("", [""]), "viewer")

    def test_only_a_single_numeric_id_is_accepted(self) -> None:
        with mock.patch.dict(os.environ, {"TEST_ID": f" {ADMIN_ID} "}):
            self.assertEqual(config._single_id("TEST_ID"), ADMIN_ID)
        for bad in (f"{ADMIN_ID},{OTHER_ID}", f"{ADMIN_ID} {OTHER_ID}", "brian"):
            with self.subTest(bad), mock.patch.dict(os.environ, {"TEST_ID": bad}), self.assertLogs(
                config.logger, "ERROR"
            ):
                self.assertEqual(config._single_id("TEST_ID"), "")


class FetchUserTests(ServerTestCase):
    def fetch(self, member: Any) -> discord_auth.DiscordUser:
        def answer(path: str, _token: str) -> Any:
            if path == "/users/@me":
                return {"id": OTHER_ID, "username": "tobin", "global_name": "Tobin", "avatar": "abc"}
            self.assertEqual(path, "/users/@me/guilds/400000000000000004/member")
            if isinstance(member, Exception):
                raise member
            return member

        with mock.patch.object(discord_auth, "_exchange_code", return_value="token"), mock.patch.object(
            discord_auth, "_get", side_effect=answer
        ):
            return discord_auth.fetch_user("code")

    def test_reads_role_and_server_nickname(self) -> None:
        user = self.fetch({"nick": "The Poet", "roles": [POET_ROLE]})
        self.assertEqual((user.role, user.username, user.display_name), ("poet", "tobin", "The Poet"))
        self.assertEqual(self.fetch({"nick": None, "roles": []}).display_name, "Tobin")

    def test_lookup_failures(self) -> None:
        def http(code: int) -> urllib.error.HTTPError:
            return urllib.error.HTTPError("https://discord.com", code, "", {}, None)  # type: ignore[arg-type]

        with self.assertRaises(discord_auth.NotAMember):
            self.fetch(http(404))
        with self.assertRaises(discord_auth.DiscordError):
            self.fetch(http(500))
        with self.assertRaises(discord_auth.DiscordError):
            self.fetch(["unexpected"])


class SignInTests(ServerTestCase):
    def begin(self, client: TestClient) -> str:
        response = client.get("/auth/discord/login")
        self.assertEqual(response.status_code, 303)
        target = urlparse(response.headers["location"])
        self.assertEqual(target.netloc, "discord.com")
        return parse_qs(target.query)["state"][0]

    def finish(self, client: TestClient, state: str, result: Any) -> str:
        with mock.patch.object(discord_auth, "fetch_user", side_effect=[result]):
            response = client.get("/auth/discord/callback", params={"code": "c", "state": state})
        self.assertEqual(response.status_code, 303)
        return response.headers["location"]

    def test_success_starts_a_session_and_logout_ends_it(self) -> None:
        with self.client() as client:
            found = discord_auth.DiscordUser(ADMIN_ID, "brian", "Brian", None, "admin")
            self.assertEqual(self.finish(client, self.begin(client), found), "/")
            session = client.get("/api/session").json()
            self.assertEqual(
                (session["authenticated"], session["username"], session["display_name"], session["role"]),
                (True, "brian", "Brian", "admin"),
            )
            self.assertTrue(session["avatar_url"].startswith("https://cdn.discordapp.com/"))
            client.post("/api/logout")
            self.assertEqual(client.get("/api/session").json(), {"authenticated": False})

    def test_role_is_refreshed_at_each_sign_in(self) -> None:
        with self.client() as client:
            for role in ("poet", "viewer"):
                found = discord_auth.DiscordUser(OTHER_ID, "tobin", "Tobin", None, role)
                self.finish(client, self.begin(client), found)
                self.assertEqual(client.get("/api/session").json()["role"], role)
        self.assertEqual(len(db.list_users()), 1)

    def test_failures_return_to_the_sign_in_screen(self) -> None:
        with self.client() as client:
            self.assertEqual(self.finish(client, self.begin(client), discord_auth.NotAMember()), "/?login=not_member")
            with self.assertLogs(web.logger, "WARNING"):
                self.assertEqual(
                    self.finish(client, self.begin(client), discord_auth.DiscordError("down")), "/?login=failed"
                )
            response = client.get("/auth/discord/callback", params={"error": "access_denied"})
            self.assertEqual(response.headers["location"], "/?login=denied")
            self.assertEqual(client.get("/api/session").json(), {"authenticated": False})

    def test_state_must_match_this_browser(self) -> None:
        with self.client() as client, mock.patch.object(discord_auth, "fetch_user") as fetch:
            # No sign-in was started in this browser.
            response = client.get("/auth/discord/callback", params={"code": "c", "state": "s"})
            self.assertEqual(response.headers["location"], "/?login=retry")
            self.begin(client)
            for wrong in ("s", "é"):
                self.begin(client)
                response = client.get("/auth/discord/callback", params={"code": "c", "state": wrong})
                self.assertEqual(response.headers["location"], "/?login=retry")
            fetch.assert_not_called()

    def test_unavailable_until_configured(self) -> None:
        with mock.patch.object(config, "DISCORD_GUILD_ID", ""), self.client() as client:
            self.assertEqual(client.get("/auth/discord/login").headers["location"], "/?login=unavailable")

    def test_password_login_is_gone(self) -> None:
        with self.client() as client:
            response = client.post("/api/login", json={"username": "brian", "password": "x"})
            self.assertIn(response.status_code, (404, 405))


class DatabaseTests(ServerTestCase):
    def test_upgrade_drops_password_users_and_keeps_devices(self) -> None:
        with contextlib.closing(sqlite3.connect(config.DB_PATH)) as conn:
            conn.executescript(
                """
                CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin', 'user')),
                    created_at INTEGER NOT NULL);
                CREATE TABLE sessions (id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL);
                CREATE TABLE devices (id INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT UNIQUE NOT NULL,
                    token_hash TEXT UNIQUE NOT NULL, created_at INTEGER NOT NULL, last_seen_at INTEGER);
                INSERT INTO users VALUES (1, 'brian', 'hash', 'admin', 1);
                INSERT INTO sessions VALUES ('old', 1, 1, 9999999999);
                INSERT INTO devices VALUES (1, 'pc', 'token-hash', 1, NULL);
                """
            )
        db.init_db()
        self.assertEqual(db.list_users(), [])
        self.assertIsNone(db.get_session_user("old"))
        self.assertIsNotNone(db.get_device_by_token_hash("token-hash"))
        # Starting again keeps the new accounts.
        db.upsert_discord_user(ADMIN_ID, "brian", "Brian", None, "admin")
        db.init_db()
        self.assertEqual(len(db.list_users()), 1)

    def test_startup_leaves_only_the_configured_admin(self) -> None:
        db.init_db()
        db.upsert_discord_user(ADMIN_ID, "brian", "Brian", None, "admin")
        old = db.upsert_discord_user(OTHER_ID, "previous", "Previous", None, "admin")
        db.create_session("open", old["id"], 1)
        with self.assertLogs(web.logger, "WARNING"), self.client():
            pass
        self.assertEqual({u["username"]: u["role"] for u in db.list_users()}, {"brian": "admin", "previous": "viewer"})
        self.assertEqual(db.get_session_user("open")["role"], "viewer")

    def test_delete_user_by_name_or_id_ends_sessions(self) -> None:
        db.init_db()
        for key in ("tobin", OTHER_ID):
            user = db.upsert_discord_user(OTHER_ID, "tobin", "Tobin", None, "poet")
            db.create_session(f"s-{key}", user["id"], 1)
            self.assertTrue(db.delete_user(key))
            self.assertIsNone(db.get_session_user(f"s-{key}"))


class FakeAgent:
    """Stands in for AgentManager: records every command that would reach the jingle machine."""

    def __init__(self, status: dict[str, Any] | None, connected: bool = True) -> None:
        self.status, self.connected = status, connected
        self.commands: list[tuple[str, dict[str, Any]]] = []

    def is_connected(self) -> bool:
        return self.connected

    def last_status(self) -> dict[str, Any] | None:
        return self.status

    def offline_info(self) -> dict[str, Any]:
        return {}

    async def send_command(self, action: str, kwargs: dict[str, Any] | None = None, timeout: float = 0) -> dict[str, Any]:
        if not self.connected:
            raise web.AgentNotConnected()
        self.commands.append((action, kwargs or {}))
        return {"ok": True, "items": [], "total": 0}


class PermissionTests(ServerTestCase):
    CACHE_ID = cache.cache_id_for_path(CACHE_ID_PATH)
    ROUTES: dict[str, dict[str, Any]] = {
        "play": {"cache_id": CACHE_ID, "live": True},
        "pause": {},
        "stop": {},
        "mode": {"loop_mode": "loop"},
        "resume_queue": {},
        "cancel_queued": {"queue_id": "q1"},
        "clear_live_queue": {},
        "output": {"live": True},
    }
    NEEDS_LIVE = {"play", "pause", "stop", "mode", "resume_queue", "output"}

    def setUp(self) -> None:
        super().setUp()
        db.init_db()
        cache.write_manifest([{"name": "Opening Theme", "path": CACHE_ID_PATH, "size_bytes": 1}])
        for role in ("admin", "poet", "viewer"):
            user = db.upsert_discord_user(ADMIN_ID if role == "admin" else f"9{role}", role, role, None, role)
            db.create_session(f"session-{role}", user["id"], 1)

    def request(self, role: str | None, route: str, agent: FakeAgent, body: dict[str, Any] | None = None):
        cookies = {config.SESSION_COOKIE_NAME: f"session-{role}"} if role else None
        with mock.patch.object(web, "agent_manager", agent):
            client = TestClient(web.app, base_url="https://testserver", cookies=cookies)
            return client.post(f"/api/playback/{route}", json=body or self.ROUTES[route])

    def test_every_playback_route_is_covered(self) -> None:
        paths = {
            route.path.removeprefix("/api/playback/")
            for route in web.app.routes
            if getattr(route, "path", "").startswith("/api/playback/")
        }
        self.assertEqual(paths, set(self.ROUTES))

    def test_viewer_never_reaches_the_jingle_machine(self) -> None:
        for connected in (True, False):
            for live in (True, False):
                for route in self.ROUTES:
                    with self.subTest(route=route, live=live, connected=connected):
                        agent = FakeAgent({"is_live_mode": live}, connected)
                        response = self.request("viewer", route, agent)
                        self.assertEqual(response.status_code, 403)
                        self.assertFalse(response.json()["ok"])
                        self.assertIn("read-only", response.json()["error"])
                        self.assertEqual(agent.commands, [])

    def test_poet_controls_the_machine_only_while_it_is_live(self) -> None:
        for route in self.ROUTES:
            with self.subTest(route=route, live=True):
                agent = FakeAgent({"is_live_mode": True, "current_path": CACHE_ID_PATH})
                response = self.request("poet", route, agent)
                self.assertEqual(response.status_code, 200)
                # Output only gates the poet's own toggle; it never reaches the machine.
                self.assertEqual(len(agent.commands), 0 if route == "output" else 1)
                self.assertNotIn("current_path", response.json())
            for status in ({"is_live_mode": False}, None):
                with self.subTest(route=route, status=status):
                    agent = FakeAgent(status)
                    response = self.request("poet", route, agent)
                    refused = route in self.NEEDS_LIVE
                    self.assertEqual(response.status_code, 403 if refused else 200)
                    self.assertEqual(len(agent.commands), 0 if refused else 1)

    def test_poet_never_changes_the_machines_mode(self) -> None:
        agent = FakeAgent({"is_live_mode": True})
        self.assertEqual(self.request("poet", "output", agent, {"live": False}).status_code, 200)
        self.request("poet", "play", agent, {"cache_id": self.CACHE_ID, "live": False})
        self.assertEqual([action for action, _ in agent.commands], ["play"])
        self.assertTrue(agent.commands[0][1]["live"])
        self.assertEqual(agent.commands[0][1]["owner_label"], "poet")

    def test_admin_controls_the_machine_in_either_mode(self) -> None:
        for live in (True, False):
            for route in self.ROUTES:
                with self.subTest(route=route, live=live):
                    agent = FakeAgent({"is_live_mode": live})
                    self.assertEqual(self.request("admin", route, agent).status_code, 200)
                    self.assertEqual(len(agent.commands), 1)
        agent = FakeAgent({"is_live_mode": True})
        self.request("admin", "output", agent, {"live": False})
        self.assertEqual(agent.commands, [("set_live_mode", {"is_live_mode": False})])

    def test_disconnected_machine_is_reported_as_such(self) -> None:
        for role in ("admin", "poet"):
            for route in self.ROUTES:
                with self.subTest(role=role, route=route):
                    self.assertEqual(self.request(role, route, FakeAgent(None, False)).status_code, 409)

    def test_signed_out_requests_are_refused(self) -> None:
        for route in self.ROUTES:
            with self.subTest(route=route):
                self.assertEqual(self.request(None, route, FakeAgent({"is_live_mode": True})).status_code, 401)

    def test_everyone_can_browse_and_preview(self) -> None:
        audio = cache.audio_dir() / cache.live_cache_relpath(CACHE_ID_PATH)
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(b"audio")
        for role in ("admin", "poet", "viewer"):
            with self.subTest(role), mock.patch.object(web, "agent_manager", FakeAgent(None, False)):
                client = TestClient(
                    web.app, base_url="https://testserver", cookies={config.SESSION_COOKIE_NAME: f"session-{role}"}
                )
                self.assertEqual(client.get("/api/library").json()["total"], 1)
                self.assertEqual(client.get(f"/api/audio/{self.CACHE_ID}").content, b"audio")

    def test_only_admin_gets_uncompressed_previews(self) -> None:
        path = r"C:\Jingles\Lossless.wav"
        cache.write_manifest([{"name": "Lossless", "path": path, "size_bytes": 1}])
        cache_id = cache.cache_id_for_path(path)
        audio = cache.audio_dir() / cache.live_cache_relpath(path)
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(b"original")

        def transcode(_source: Path, destination: Path) -> bool:
            destination.write_bytes(b"small")
            return True

        for role, expected in (("admin", b"original"), ("poet", b"small"), ("viewer", b"small")):
            with self.subTest(role), mock.patch.object(web, "agent_manager", FakeAgent(None, False)), mock.patch.object(
                web, "_transcode_preview", side_effect=transcode
            ):
                client = TestClient(
                    web.app, base_url="https://testserver", cookies={config.SESSION_COOKIE_NAME: f"session-{role}"}
                )
                self.assertEqual(client.get(f"/api/audio/{cache_id}").content, expected)


if __name__ == "__main__":
    unittest.main()
