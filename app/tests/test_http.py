"""HTTP-layer regression tests (local socket only)."""

from __future__ import annotations

import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[1]
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from homelab_console import releases, util  # noqa: E402
from homelab_console.app_service import AppService  # noqa: E402
from homelab_console.config import Settings  # noqa: E402
from homelab_console.runner import RunError  # noqa: E402
from homelab_console.server import ConsoleHandler, ConsoleHTTPServer  # noqa: E402

TOKEN = "test-token"


class _StubMonitor:
    def __init__(self):
        self.refreshes = 0

    def request_refresh(self):
        self.refreshes += 1


class _StubRepos:
    def __init__(self):
        self.refreshed = 0
        self.opened: list[str] = []
        self.queued: list[list[str]] = []
        self.apps: dict[str, dict] = {}
        self.deps: dict[str, list] = {}
        self.launched: list[str] = []
        self.deps_checked = 0
        self.selection: dict[str, list[str]] = {}
        self.nested_selection: dict[str, list[str]] = {}
        self.skips: dict[str, list[str]] = {}
        self.state_data = {
            "root": "/tmp/repos",
            "root_error": "",
            "repos": [{"id": "homelab"}],
            "summary": {"total": 1},
            "generated_at": 1,
            "scanning": False,
            "gitea": {"state": "never"},
            "queue": None,
        }

    def state(self):
        return dict(self.state_data)

    def discovered(self):
        return {
            "root_configured": True,
            "roots": ["/tmp/repos"],
            "deep_roots": [],
            "repos": [
                {"root": "/tmp/repos", "rel": "homelab", "name": "homelab", "selected": True},
                {"root": "/tmp/repos", "rel": "skip-me", "name": "skip-me", "selected": False},
            ],
            "errors": [],
            "warnings": [],
            "exclusions": self.selection,
            "included": self.nested_selection,
        }

    def set_repo_exclusions(self, exclusions, included=None):
        self.selection = exclusions
        if included is not None:
            self.nested_selection = included
        return {
            "roots": ["/tmp/repos"],
            "exclusions": exclusions,
            "included": self.nested_selection,
            "discovered": [],
            "warnings": [],
            "errors": [],
        }

    def request_refresh(self):
        self.refreshed += 1

    def refresh_after_commit(self, path):
        self.refreshed += 1
        return True

    def check_gitea_async(self):
        return True

    def check_connectivity_async(self):
        return True

    def get_queue(self, queue_id):
        return {"id": queue_id, "items": []} if queue_id == "q1" else None

    def queue_push_both(self, ids):
        self.queued.append(ids)
        return {"ok": True, "run_id": "run1", "queue": {"id": "q1", "items": [], "status": "queued"}}

    def open_in_vscode(self, repo_id):
        self.opened.append(repo_id)
        return {"ok": True, "path": "/tmp/repos/homelab"}

    def app_candidates(self, repo_id):
        return {
            "repo": repo_id,
            "path": "/tmp/repos/homelab",
            "app": self.apps.get(repo_id),
            "candidates": [],
            "manifest_name": "homelab-app.json",
        }

    def set_repo_app(self, repo_id, path):
        if path:
            self.apps[repo_id] = {
                "path": path,
                "name": "Demo",
                "version": "0.1.0",
                "identifier": "local.demo",
                "manifest": True,
                "exists": True,
            }
        else:
            self.apps.pop(repo_id, None)
        return {"ok": True, "app": self.apps.get(repo_id)}

    def launch_app(self, repo_id):
        if repo_id not in self.apps:
            raise RuntimeError("no app")
        self.launched.append(repo_id)
        return {"ok": True, "path": self.apps[repo_id]["path"], "name": "Demo"}

    def set_repo_dependencies(self, repo_id, raw):
        self.deps[repo_id] = list(raw or [])
        return {"ok": True, "dependencies": self.deps[repo_id]}

    def set_repo_skips(self, repo_id, raw):
        if not isinstance(raw, list):
            raise RuntimeError("skipped must be a list")
        self.skips[repo_id] = list(raw)
        return {
            "ok": True,
            "repo": repo_id,
            "skips": {"github": "github" in raw, "gitea": "gitea" in raw},
        }

    def dependencies_configured(self):
        return bool(self.deps)

    def check_dependencies_async(self, force=False):
        self.deps_checked += 1
        return True


class _StubApp:
    def __init__(self):
        self.monitor = _StubMonitor()
        self.repos = _StubRepos()


class KeepAliveTests(unittest.TestCase):
    def setUp(self):
        self.app = _StubApp()
        self.server = ConsoleHTTPServer(("127.0.0.1", 0), self.app, TOKEN)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def test_repeated_posts_drain_their_bodies(self):
        """A body must never leak into the next request on the socket.

        Regression: POST /api/refresh carries "{}"; if that body is not read,
        the next request line becomes "{}GET ..." and BaseHTTPRequestHandler
        answers 501 Unsupported method.
        """
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = {"X-HLC-Token": TOKEN, "Content-Type": "application/json"}
        try:
            for _ in range(3):
                conn.request("POST", "/api/refresh", body="{}", headers=headers)
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertIn(b'"ok"', response.read())

                conn.request("GET", "/api/health")
                health = conn.getresponse()
                self.assertEqual(health.status, 200)
                self.assertIn(b'"ok": true', health.read())
        finally:
            conn.close()
        self.assertEqual(self.app.monitor.refreshes, 3)


class RepoApiTests(unittest.TestCase):
    def setUp(self):
        self.app = _StubApp()
        self.server = ConsoleHTTPServer(("127.0.0.1", 0), self.app, TOKEN)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = {"X-HLC-Token": TOKEN, "Content-Type": "application/json"}
        try:
            conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read() or b"{}")
        finally:
            conn.close()

    def test_requires_token(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            conn.request("GET", "/api/repos")
            response = conn.getresponse()
            self.assertEqual(response.status, 401)
            response.read()
        finally:
            conn.close()

    def test_get_state_and_encoded_repo_id(self):
        status, payload = self.request("GET", "/api/repos")
        self.assertEqual(status, 200)
        self.assertEqual(payload["repos"][0]["id"], "homelab")

        status, payload = self.request("POST", "/api/repos/dsh-extensions%2Fdsh-agents-md/open")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(self.app.repos.opened, ["dsh-extensions/dsh-agents-md"])

    def test_app_and_dependency_endpoints(self):
        status, payload = self.request("GET", "/api/repos/homelab/apps")
        self.assertEqual(status, 200)
        self.assertIsNone(payload["app"])

        status, payload = self.request(
            "POST", "/api/repos/homelab/app", {"path": "/tmp/repos/homelab/dist/Demo.app"}
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["app"]["exists"])

        status, payload = self.request("POST", "/api/repos/homelab/app/open")
        self.assertEqual(status, 200)
        self.assertEqual(self.app.repos.launched, ["homelab"])

        status, payload = self.request(
            "POST",
            "/api/repos/dependencies/check",
        )
        self.assertEqual(status, 400)

        status, payload = self.request(
            "POST",
            "/api/repos/homelab/dependencies",
            {"dependencies": [{"repo": "ip7z/7zip"}]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["dependencies"], [{"repo": "ip7z/7zip"}])

        status, payload = self.request("POST", "/api/repos/dependencies/check")
        self.assertEqual(status, 202)
        self.assertEqual(self.app.repos.deps_checked, 1)

    def test_clearing_an_app_association(self):
        self.request("POST", "/api/repos/homelab/app", {"path": "/tmp/x.app"})
        status, payload = self.request("POST", "/api/repos/homelab/app", {"path": ""})
        self.assertEqual(status, 200)
        self.assertIsNone(payload["app"])

    def test_provider_skips_round_trip(self):
        status, payload = self.request(
            "POST", "/api/repos/homelab/skips", {"skipped": ["gitea"]}
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.app.repos.skips, {"homelab": ["gitea"]})
        self.assertEqual(payload["skips"], {"github": False, "gitea": True})

        status, _payload = self.request("POST", "/api/repos/homelab/skips", {})
        self.assertEqual(status, 400)

        status, payload = self.request("POST", "/api/repos/homelab/skips", {"skipped": []})
        self.assertEqual(status, 200)
        self.assertEqual(self.app.repos.skips, {"homelab": []})
        self.assertEqual(payload["skips"], {"github": False, "gitea": False})

    def test_queue_actions(self):
        status, payload = self.request("POST", "/api/repos/connectivity/check")
        self.assertEqual(status, 202)
        self.assertTrue(payload["started"])

        status, payload = self.request("POST", "/api/repos/push-both", {"repos": ["homelab"]})
        self.assertEqual(status, 202)
        self.assertEqual(payload["run_id"], "run1")
        self.assertEqual(self.app.repos.queued, [["homelab"]])

        status, payload = self.request("GET", "/api/repos/queue/q1")
        self.assertEqual(status, 200)
        self.assertEqual(payload["queue"]["id"], "q1")

    def test_discovered_and_selection_round_trip(self):
        status, payload = self.request("GET", "/api/repos/discovered")
        self.assertEqual(status, 200)
        self.assertEqual(payload["roots"], ["/tmp/repos"])
        self.assertEqual(len(payload["repos"]), 2)

        status, payload = self.request(
            "POST",
            "/api/repos/selection",
            {"exclusions": {"/tmp/repos": ["skip-me"]}, "included": {"/tmp/repos": ["nested/one"]}},
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.app.repos.selection, {"/tmp/repos": ["skip-me"]})
        self.assertEqual(self.app.repos.nested_selection, {"/tmp/repos": ["nested/one"]})
        self.assertEqual(payload["exclusions"], {"/tmp/repos": ["skip-me"]})
        self.assertEqual(payload["included"], {"/tmp/repos": ["nested/one"]})


class ServiceMetadataApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / "scripts").mkdir(parents=True)
        (root / "scripts" / "hosts.json").write_text(
            json.dumps({"location_": "scripts/hosts.json", "pi-a": {"user": "pi", "host": "192.0.2.10"}})
        )
        stack = root / "stacks" / "pi-a" / "app"
        stack.mkdir(parents=True)
        (stack / "docker-compose.yml").write_text(
            "services:\n  app:\n    image: ghcr.io/paperless-ngx/paperless-ngx:2.10.0\n"
        )
        (stack / ".env").write_text("APP_SECRET=old\n")
        (root / "scripts" / "rotation.json").write_text(
            json.dumps({"pi-a/app": [{"key": "APP_SECRET"}]})
        )
        self.settings = Settings.load(root)
        self.app = AppService(self.settings)
        self.addCleanup(self.app.store.close)
        self.app.monitor.check_releases_now = mock.MagicMock(return_value=True)
        self.server = ConsoleHTTPServer(("127.0.0.1", 0), self.app, TOKEN)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = {"X-HLC-Token": TOKEN, "Content-Type": "application/json"}
        try:
            conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read() or b"{}")
        finally:
            conn.close()

    def test_reclaim_starts_a_run_and_rejects_unsafe_selections(self):
        fake_run = mock.MagicMock()
        fake_run.id = "run-9"
        fake_run.public.return_value = {"id": "run-9", "status": "running"}
        self.app.tasks.reclaim = mock.MagicMock(return_value=fake_run)
        image = "sha256:" + "a" * 64

        status, payload = self.request(
            "POST", "/api/hosts/pi-a/reclaim",
            {"images": [image], "build_cache": True, "stopped_containers": False},
        )
        self.assertEqual(status, 202)
        self.assertEqual(payload["run_id"], "run-9")
        self.app.tasks.reclaim.assert_called_once_with(
            "pi-a", [image], build_cache=True, stopped_containers=False
        )

        # Nothing selected, a shell-shaped "id", an unknown host and an
        # oversized batch are all refused before any run starts.
        status, _ = self.request("POST", "/api/hosts/pi-a/reclaim", {})
        self.assertEqual(status, 400)
        status, _ = self.request("POST", "/api/hosts/pi-a/reclaim", {"images": ["--force"]})
        self.assertEqual(status, 400)
        status, _ = self.request("POST", "/api/hosts/nope/reclaim", {"build_cache": True})
        self.assertEqual(status, 400)
        status, _ = self.request("POST", "/api/hosts/pi-a/reclaim", {"images": [image] * 201})
        self.assertEqual(status, 400)
        self.assertEqual(self.app.tasks.reclaim.call_count, 1)

        # A host that is already busy is a conflict, not a server error.
        self.app.tasks.reclaim.side_effect = RunError("pi-a already has a run in progress")
        status, payload = self.request("POST", "/api/hosts/pi-a/reclaim", {"images": [image]})
        self.assertEqual(status, 409)
        self.assertIn("already has a run", payload["error"])

        # A string "false" must not be read as true on a destructive option.
        self.app.tasks.reclaim.side_effect = None
        self.app.tasks.reclaim.reset_mock()
        status, _ = self.request(
            "POST", "/api/hosts/pi-a/reclaim", {"images": [image], "build_cache": "false"}
        )
        self.assertEqual(status, 202)
        self.app.tasks.reclaim.assert_called_once_with(
            "pi-a", [image], build_cache=False, stopped_containers=False
        )

    def test_notice_dismissal_round_trip(self):
        status, payload = self.request("POST", "/api/notices", {"key": "id:repos-nested-pending"})
        self.assertEqual(status, 200)
        self.assertIn("id:repos-nested-pending", payload["dismissed"])
        self.assertIn("id:repos-nested-pending", self.settings.get("dismissed_notices"))

        status, payload = self.request("GET", "/api/notices")
        self.assertEqual(status, 200)
        self.assertIn("id:repos-nested-pending", payload["dismissed"])

        status, _payload = self.request("POST", "/api/notices", {"key": ""})
        self.assertEqual(status, 400)

        status, payload = self.request("POST", "/api/notices", {"restore": True})
        self.assertEqual(status, 200)
        self.assertEqual(payload["dismissed"], {})
        self.assertEqual(self.settings.get("dismissed_notices"), {})

    def test_release_source_round_trip(self):
        status, payload = self.request(
            "POST",
            "/api/release-sources",
            {"repo": "ghcr.io/paperless-ngx/paperless-ngx", "source": {"kind": "github", "github_repo": "paperless-ngx/paperless-ngx"}},
        )
        self.assertEqual(status, 200)
        key = "ghcr.io/paperless-ngx/paperless-ngx"
        self.assertEqual(payload["release_sources"][key]["kind"], "github")
        self.assertEqual(self.app.settings.get("release_sources")[key]["github_repo"], "paperless-ngx/paperless-ngx")
        status, payload = self.request("GET", "/api/release-sources")
        self.assertEqual(status, 200)
        self.assertIn(key, payload["release_sources"])
        status, _ = self.request("POST", "/api/release-sources", {"repo": key, "delete": True})
        self.assertEqual(status, 200)
        self.assertNotIn(key, self.app.settings.get("release_sources"))

    def test_rotation_plan_is_server_held_and_single_use(self):
        fake_run = mock.MagicMock()
        fake_run.id = "run-1"
        fake_run.public.return_value = {"id": "run-1", "status": "running"}
        self.app.tasks.rotate = mock.MagicMock(return_value=fake_run)

        status, plan = self.request(
            "POST", "/api/stacks/pi-a/app/secrets/plan", {"key": "APP_SECRET"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(plan["password"], plan["value"])
        self.assertRegex(plan["value"], r"^[A-Za-z0-9]{24}$")

        status, applied = self.request(
            "POST",
            "/api/stacks/pi-a/app/secrets/apply",
            {"key": "APP_SECRET", "value": plan["value"], "review_hash": plan["review_hash"]},
        )
        self.assertEqual(status, 202)
        self.assertEqual(applied["run_id"], "run-1")
        self.app.tasks.rotate.assert_called_once()

        # The reviewed plan is single-use.
        status, _ = self.request(
            "POST",
            "/api/stacks/pi-a/app/secrets/apply",
            {"key": "APP_SECRET", "value": plan["value"], "review_hash": plan["review_hash"]},
        )
        self.assertEqual(status, 428)

        # A different value cannot ride on a reviewed review hash.
        status, plan2 = self.request(
            "POST", "/api/stacks/pi-a/app/secrets/plan", {"key": "APP_SECRET"}
        )
        self.assertEqual(status, 200)
        status, _ = self.request(
            "POST",
            "/api/stacks/pi-a/app/secrets/apply",
            {"key": "APP_SECRET", "value": "forged-value-123", "review_hash": plan2["review_hash"]},
        )
        self.assertEqual(status, 409)
        self.assertEqual(self.app.tasks.rotate.call_count, 1)

        # No plan, no apply.
        status, _ = self.request(
            "POST",
            "/api/stacks/pi-a/app/secrets/apply",
            {"key": "APP_SECRET", "value": "forged-value-123", "review_hash": "no-such-plan"},
        )
        self.assertEqual(status, 428)

    def test_stack_profile_round_trip_and_validation(self):
        status, payload = self.request(
            "POST",
            "/api/stacks/pi-a/app/profile",
            {"profile": {"safety": {"level": "critical", "backup": "Dump first."}, "database": None}},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["profile"]["custom"])
        self.assertEqual(payload["profile"]["safety"]["level"], "critical")
        status, payload = self.request("GET", "/api/stacks/pi-a/app/profile")
        self.assertEqual(status, 200)
        self.assertFalse(payload["profile"]["safety"]["database_backup"])
        status, payload = self.request(
            "POST", "/api/stacks/pi-a/app/profile", {"profile": {"safety": {"level": "nope"}}}
        )
        self.assertEqual(status, 400)
        status, payload = self.request("POST", "/api/stacks/pi-a/app/profile", {"reset": True})
        self.assertEqual(status, 200)
        self.assertFalse(payload["profile"]["custom"])

    def test_create_file_route_writes_nested_text_and_refuses_overwrite(self):
        status, payload = self.request(
            "PUT",
            "/api/stacks/pi-a/app/file",
            {"path": "config/sub/settings.yml", "content": "enabled: true\n", "create": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["path"], "stacks/pi-a/app/config/sub/settings.yml")
        target = self.settings.stacks_dir / "pi-a" / "app" / "config" / "sub" / "settings.yml"
        self.assertEqual(target.read_text(), "enabled: true\n")

        status, _payload = self.request(
            "PUT",
            "/api/stacks/pi-a/app/file",
            {"path": "config/sub/settings.yml", "content": "enabled: false\n", "create": True},
        )
        self.assertEqual(status, 400)
        self.assertEqual(target.read_text(), "enabled: true\n")

        status, _payload = self.request(
            "PUT",
            "/api/stacks/pi-a/app/file",
            {"path": "config/.env.local", "content": "SECRET=1\n", "create": True},
        )
        self.assertEqual(status, 200)
        env = self.settings.stacks_dir / "pi-a" / "app" / "config" / ".env.local"
        self.assertEqual(env.stat().st_mode & 0o777, 0o600)

    def test_edit_existing_stack_file_checks_base_hash(self):
        status, detail = self.request("GET", "/api/stacks/pi-a/app")
        self.assertEqual(status, 200)
        compose = next(item for item in detail["files"] if item["path"] == "docker-compose.yml")
        updated = compose["content"].rstrip() + "\n# saved from the editor\n"
        target = self.settings.stacks_dir / "pi-a" / "app" / "docker-compose.yml"
        status, payload = self.request(
            "PUT",
            "/api/stacks/pi-a/app/file",
            {"path": "docker-compose.yml", "content": updated, "base_hash": compose["hash"]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["path"], "stacks/pi-a/app/docker-compose.yml")
        self.assertEqual(target.read_text(), updated)

        # A save based on the old content is a conflict, not a silent overwrite.
        status, _payload = self.request(
            "PUT",
            "/api/stacks/pi-a/app/file",
            {
                "path": "docker-compose.yml",
                "content": "services:\n  app:\n    image: ghcr.io/paperless-ngx/paperless-ngx:2.11.0\n",
                "base_hash": compose["hash"],
            },
        )
        self.assertEqual(status, 409)
        self.assertEqual(target.read_text(), updated)

    def test_stack_detail_uses_profile_immediately(self):
        self.request(
            "POST",
            "/api/stacks/pi-a/app/profile",
            {"profile": {"safety": {"level": "critical", "backup": "Dump first."}}},
        )
        status, payload = self.request("GET", "/api/stacks/pi-a/app")
        self.assertEqual(status, 200)
        self.assertEqual(payload["profile"]["safety"]["level"], "critical")
        self.assertEqual(payload["targets"][0]["safety"]["level"], "critical")

    def test_a_busy_host_is_a_conflict_not_a_server_error(self):
        self.app.tasks.lifecycle = mock.MagicMock(
            side_effect=RunError("a run is already active for pi-a: busy-run")
        )
        status, payload = self.request(
            "POST", "/api/stacks/pi-a/app/lifecycle", {"action": "restart"}
        )
        self.assertEqual(status, 409)
        self.assertIn("already active", payload["error"])

    def _notes_target(self):
        return {
            "host": "pi-a",
            "stack": "app",
            "service": "app",
            "latest": "2.11.0",
            "url": "https://github.com/paperless-ngx/paperless-ngx/releases/tag/v2.11.0",
            "source": {
                "kind": "github",
                "github_repo": "paperless-ngx/paperless-ngx",
                "key": "ghcr.io/paperless-ngx/paperless-ngx",
                "label": "Paperless",
            },
        }

    def test_release_notes_are_served_from_cached_github_notes(self):
        key = "ghcr.io/paperless-ngx/paperless-ngx"
        entry = releases.ReleaseEntry(
            key=key,
            kind="github",
            label="Paperless",
            latest="2.11.0",
            published_at=1797603134,
            url=self._notes_target()["url"],
            checked_at=util.now_ts(),
            extra={
                "release_notes": "# 2.11.0\n\n## Breaking changes\n\nMigrate first.",
                "release_notes_checked": True,
                "release_title": "Paperless 2.11.0",
                "breaking_changes": True,
                "published": "2026-12-18T14:12:14Z",
            },
        )
        self.app.monitor.releases.entries[key] = entry
        with mock.patch.object(ConsoleHandler, "_target", return_value=self._notes_target()):
            status, payload = self.request(
                "GET", "/api/updates/release-notes?host=pi-a&stack=app&service=app"
            )
        self.assertEqual(status, 200)
        self.assertTrue(payload["available"])
        self.assertTrue(payload["breaking"])
        self.assertEqual(payload["body"], entry.extra["release_notes"])
        self.assertEqual(payload["tag"], "2.11.0")
        self.assertEqual(payload["source"], "Paperless")

    def test_release_notes_fetch_the_exact_github_tag_without_a_cache_entry(self):
        fresh = {
            "tag": "2.11.0",
            "title": "Paperless 2.11.0",
            "body": "## Breaking changes\n\nMigrate first.",
            "url": self._notes_target()["url"],
            "published": "2026-12-18T14:12:14Z",
            "published_at": 1797603134,
            "breaking": True,
        }
        with (
            mock.patch.object(ConsoleHandler, "_target", return_value=self._notes_target()),
            mock.patch.object(releases, "github_release_notes", return_value=fresh) as fetch,
        ):
            status, payload = self.request(
                "GET", "/api/updates/release-notes?host=pi-a&stack=app&service=app"
            )
        self.assertEqual(status, 200)
        self.assertTrue(payload["available"])
        self.assertTrue(payload["breaking"])
        self.assertEqual(payload["body"], fresh["body"])
        fetch.assert_called_once_with(
            "paperless-ngx/paperless-ngx", "2.11.0", self.app.settings.github_token
        )

    def test_release_notes_explain_when_the_source_is_not_github(self):
        target = self._notes_target()
        target["source"] = {"kind": "dockerhub", "label": "Docker Hub"}
        with mock.patch.object(ConsoleHandler, "_target", return_value=target):
            status, payload = self.request(
                "GET", "/api/updates/release-notes?host=pi-a&stack=app&service=app"
            )
        self.assertEqual(status, 200)
        self.assertFalse(payload["available"])
        self.assertIn("GitHub-backed", payload["message"])
        self.assertEqual(payload["url"], target["url"])

    def test_release_notes_require_host_stack_and_service(self):
        status, _payload = self.request("GET", "/api/updates/release-notes?host=pi-a&stack=app")
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
