"""Streaming and post-update cleanup regressions.

Covers the two behaviours that keep a slow update from looking hung:

* ``util.run_streamed`` must hand output over while the child is still running
  (``docker compose pull`` redraws progress with ``\\r`` and is silent for
  minutes), emit a heartbeat when the child goes quiet, and still enforce the
  time budget.
* ``updates._cleanup_after_update`` must only remove *older tags of the same
  repository* that no container references, and never the image just deployed.

No network, no SSH, no Docker: the remote shell is mocked.
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[1]
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from homelab_console import updates, util  # noqa: E402


class RunStreamedTests(unittest.TestCase):
    def test_lines_arrive_before_exit_and_carriage_returns_split(self):
        """Output must be visible while the child runs, not buffered to the end."""
        seen: list[tuple[float, str]] = []
        start = time.monotonic()

        def on_line(text: str) -> None:
            seen.append((time.monotonic() - start, text))

        result = util.run_streamed(
            [
                sys.executable,
                "-u",
                "-c",
                "import sys,time\n"
                "print('first'); sys.stdout.flush()\n"
                "time.sleep(0.5)\n"
                "sys.stdout.write('progress 1\\rprogress 2\\n'); sys.stdout.flush()\n",
            ],
            on_line=on_line,
            timeout=10,
            heartbeat=None,
        )

        self.assertEqual(result.returncode, 0)
        texts = [text for _, text in seen]
        self.assertEqual(texts, ["first", "progress 1", "progress 2"])
        # The first line landed well before the process finished.
        self.assertLess(seen[0][0], 0.45)

    def test_heartbeat_fires_only_while_the_child_is_quiet(self):
        beats: list[float] = []
        lines: list[str] = []

        result = util.run_streamed(
            [
                sys.executable,
                "-u",
                "-c",
                "import sys,time\n"
                "print('pulling'); sys.stdout.flush()\n"
                "time.sleep(0.6)\n",
            ],
            on_line=lines.append,
            timeout=10,
            heartbeat=0.2,
            on_heartbeat=beats.append,
        )

        self.assertEqual(result.returncode, 0)
        self.assertEqual(lines, ["pulling"])
        self.assertGreaterEqual(len(beats), 2)
        self.assertTrue(all(beat > 0 for beat in beats))

    def test_time_budget_is_enforced_and_reported(self):
        result = util.run_streamed(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            on_line=lambda _text: None,
            timeout=0.5,
            heartbeat=0.2,
            on_heartbeat=lambda _seconds: None,
        )

        self.assertEqual(result.returncode, 124)
        self.assertIn("timed out after", result.stderr)


class ImageRepositoryTests(unittest.TestCase):
    def test_tag_is_stripped(self):
        self.assertEqual(updates._image_repository("docker.n8n.io/n8nio/n8n:3.4.1"), "docker.n8n.io/n8nio/n8n")

    def test_digest_is_stripped(self):
        self.assertEqual(
            updates._image_repository("n8nio/n8n@sha256:abc123"),
            "n8nio/n8n",
        )

    def test_registry_port_survives(self):
        self.assertEqual(
            updates._image_repository("registry.local:5000/team/app:1.2.3"),
            "registry.local:5000/team/app",
        )

    def test_untagged_reference_is_returned_unchanged(self):
        self.assertEqual(updates._image_repository("n8nio/n8n"), "n8nio/n8n")


class CleanupAfterUpdateTests(unittest.TestCase):
    @staticmethod
    def _remote(listing: str, referenced: set[str]):
        removed: list[str] = []

        def fake(host, command, **_kwargs):
            if "docker images" in command:
                return mock.Mock(returncode=0, stdout=listing, stderr="")
            if "docker ps -aq" in command:
                hit = next((ref for ref in referenced if ref in command), None)
                return mock.Mock(returncode=0, stdout=("abc123\n" if hit else ""), stderr="")
            if "docker image rm" in command:
                removed.append(command)
                return mock.Mock(returncode=0, stdout="Deleted", stderr="")
            if "image prune" in command:
                return mock.Mock(returncode=0, stdout="Total reclaimed space: 1.2GB", stderr="")
            return mock.Mock(returncode=0, stdout="", stderr="")

        return fake, removed

    TARGET = {"new_value": "n8nio/n8n:3.4.1", "image": "n8nio/n8n:3.4.0"}

    def test_removes_unused_superseded_tags(self):
        fake, removed = self._remote("n8nio/n8n:3.4.0\nn8nio/n8n:3.4.1\nn8nio/n8n:<none>\n", set())
        log: list[str] = []
        with mock.patch.object(updates.remote, "remote_shell", side_effect=fake):
            result = updates._cleanup_after_update(mock.Mock(), mock.Mock(), self.TARGET, log.append)

        self.assertEqual(result["removed"], ["n8nio/n8n:3.4.0"])
        self.assertEqual(len(removed), 1)
        self.assertIn("n8nio/n8n:3.4.0", removed[0])
        # The image just deployed is never a candidate, and <none> is skipped.
        self.assertNotIn("3.4.1", " ".join(removed))
        self.assertNotIn("<none>", " ".join(removed))
        self.assertIn("reclaimed", " ".join(log))

    def test_keeps_superseded_tag_referenced_by_a_container(self):
        fake, removed = self._remote("n8nio/n8n:3.4.0\nn8nio/n8n:3.4.1\n", {"n8nio/n8n:3.4.0"})
        log: list[str] = []
        with mock.patch.object(updates.remote, "remote_shell", side_effect=fake):
            result = updates._cleanup_after_update(mock.Mock(), mock.Mock(), self.TARGET, log.append)

        self.assertEqual(result["removed"], [])
        self.assertEqual(removed, [])
        self.assertTrue(any("kept n8nio/n8n:3.4.0" in line for line in log))


class CleanupSettingTests(unittest.TestCase):
    def test_prune_defaults_to_on(self):
        """A verified update should clean up after itself unless told otherwise."""
        from homelab_console.config import DEFAULTS

        self.assertIs(DEFAULTS["prune_images_after_update"], True)


if __name__ == "__main__":
    unittest.main()
