import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kometa_lists.cli import main
from kometa_lists.model import Listing, Problem


class ExportTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.output = self.root / "lists" / "movies.txt"
        self.cfg = self.root / "collection.json"
        self.movies = self.root / "movies.json"
        self.movies.write_text('{"count": 4, "ids": [8, 2, 8, 5]}')
        self.config = {"mode": "mirror", "ordered": True, "sources": [{"file": "movies.json"}]}
        self.env = patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def cli(self, command="export"):
        self.cfg.write_text(json.dumps(self.config))
        args = [command, str(self.cfg)]
        if command == "export":
            args += ["--output", str(self.output)]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return main(args)

    def test_offline_ranked_file_and_reorder(self):
        self.config["exclude"] = [2]
        with patch("kometa_lists.cli.TMDB", side_effect=AssertionError):
            self.assertEqual(self.cli("validate"), 0)
            self.assertEqual(self.cli(), 0)
            self.assertEqual(self.output.read_bytes(), b"tmdb:8\ntmdb:5\n")
            self.config["target"] = 42
            self.movies.write_text('{"count": 3,"ids": [5,2,8]}')
            self.assertEqual(self.cli(), 0)
            self.assertEqual(self.output.read_text(), "tmdb:5\ntmdb:8\n")
            with patch("kometa_lists.sync.os.replace", side_effect=AssertionError):
                self.assertEqual(self.cli(), 0)

    def test_merge_uses_previous_export_and_counts_one_vote_per_source(self):
        self.config = {
            "mode": "merge",
            "min_lists": 2,
            "sources": [{"file": "movies.json"}, {"tmdb_list": 77}],
        }
        with patch("kometa_lists.cli.TMDB") as client:
            remote = client.return_value
            remote.list.return_value = Listing(77, "owner", False, "original_order.asc", (5, 2))
            self.assertEqual(self.cli(), 0)
            remote.list.assert_called_once_with(77)
            self.assertEqual(self.output.read_text(), "tmdb:2\ntmdb:5\n")
            self.config["exclude"] = [2]
            remote.list.return_value = Listing(77, "owner", False, "original_order.asc", (8,))
            self.assertEqual(self.cli(), 0)
            self.assertEqual(self.output.read_text(), "tmdb:5\ntmdb:8\n")
            remote.change.assert_not_called()

    def test_overlapping_merges_lock_only_the_same_output_until_retry(self):
        self.output.parent.mkdir()
        self.output.write_text("tmdb:1\n")
        self.config = {"mode": "merge", "sources": [{"tmdb_list": 77}]}
        local = self.root / "local.json"
        local.write_text('{"mode":"merge","sources":[{"file":"movies.json"}]}')

        def run_export(output):
            return subprocess.run(
                [sys.executable, "-B", "-m", "kometa_lists", "export", local, "-o", output],
                capture_output=True,
                text=True,
                timeout=10,
            )

        def fetch_while_exporting(list_id):
            busy = run_export(self.output)
            self.assertEqual(busy.returncode, 1)
            self.assertIn("Another export", busy.stderr)
            self.assertEqual(self.output.read_text(), "tmdb:1\n")
            self.assertEqual(run_export(self.output.with_name("other.txt")).returncode, 0)
            return Listing(list_id, "owner", False, "original_order.asc", (3,))

        with patch("kometa_lists.cli.TMDB") as client:
            client.return_value.list.side_effect = fetch_while_exporting
            self.assertEqual(self.cli(), 0)
        self.assertEqual(run_export(self.output).returncode, 0)
        self.assertEqual(self.output.read_text(), "tmdb:1\ntmdb:3\ntmdb:8\ntmdb:2\ntmdb:5\n")

    def test_source_and_replace_errors_leave_file_intact(self):
        self.assertEqual(self.cli(), 0)
        original = self.output.read_bytes()
        self.movies.write_text('{"count":2,"ids":[1]}')
        self.assertEqual(self.cli(), 1)
        self.config["sources"] = [{"tmdb_list": 77}]
        with patch("kometa_lists.cli.TMDB") as client:
            client.return_value.list.side_effect = Problem("incomplete page")
            self.assertEqual(self.cli(), 1)
            client.return_value.list.side_effect = None
            client.return_value.list.return_value = Listing(
                77, "owner", False, "original_order.asc", (3,)
            )
            with patch("kometa_lists.sync.os.replace", side_effect=OSError):
                self.assertEqual(self.cli(), 1)
        self.assertEqual(self.output.read_bytes(), original)
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])

    def test_unrelated_file_and_inputs_are_protected(self):
        self.output.parent.mkdir()
        self.output.write_text("Personal notes\n")
        self.assertEqual(self.cli(), 1)
        self.assertEqual(self.output.read_text(), "Personal notes\n")
        self.output.unlink()
        self.output.symlink_to(self.movies)
        self.assertEqual(self.cli(), 1)
        self.assertTrue(self.output.is_symlink())
        self.output.unlink()
        os.mkfifo(self.output)
        with patch.object(Path, "read_bytes", side_effect=AssertionError):
            self.assertEqual(self.cli(), 1)
        self.output = self.movies
        original = self.movies.read_bytes()
        self.assertEqual(self.cli(), 1)
        self.assertEqual(self.movies.read_bytes(), original)

    def test_no_remote_commands_without_target(self):
        with patch("kometa_lists.cli.TMDB", side_effect=AssertionError):
            for command in ("plan", "verify"):
                self.assertEqual(self.cli(command), 1)
            with redirect_stderr(io.StringIO()):
                self.assertEqual(main(["apply", str(self.cfg), "--confirm", "invalid"]), 1)
