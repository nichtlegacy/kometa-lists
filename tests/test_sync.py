import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kometa_lists.cli import main
from kometa_lists.model import Listing, Problem, calculate, load_config
from kometa_lists.sync import apply, plan, verify


class Fake:
    def __init__(self):
        self.target = Listing(42, "mine", False, "original_order.asc", ())
        self.writes = []
        self.scramble = False
        self.fail = False
        self.v3_ids = None

    def list(self, key, *, v3=False):
        if key != 42:
            raise AssertionError("Unexpected target")
        if v3:
            return replace(
                self.target,
                sort_by="v3",
                ids=self.target.ids if self.v3_ids is None else self.v3_ids,
            )
        return self.target

    def change(self, key, ids, *, remove):
        self.writes.append((key, ids, remove))
        members = self.target.ids
        members = tuple(i for i in members if i not in ids) if remove else members + ids
        if self.scramble and len(members) == 250:
            members = members[:193] + members[200:] + members[193:200]
        self.target = replace(self.target, ids=members)
        if self.fail:
            raise Problem("Lost response")


class TestSync(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / "state"
        self.data = self.root / "data"
        self.file = self.root / "movies.json"
        self.config_path = self.root / "config.json"
        self.config_path.write_text(
            json.dumps({"target": 42, "sources": [{"file": "movies.json"}], "mode": "mirror"})
        )
        self.config = load_config(self.config_path)
        self.fake = Fake()
        self.movies(1, 2, 3)

    def movies(self, *ids):
        self.file.write_text(json.dumps({"count": len(ids), "ids": ids}))

    def preview(self):
        return plan(self.config, self.fake)

    def run_apply(self, confirm=None, **flags):
        return apply(
            self.config,
            self.fake,
            self.state,
            self.data,
            confirm or self.preview().fingerprint,
            **flags,
        )

    def test_merge_counts_distinct_sources_and_retains_existing(self):
        config = replace(self.config, mode="merge", sources=(11, 12), min_lists=2, exclude=(4,))
        p = calculate(
            config, ((1, 1, 3, 4, 5), (3, 4, 5, 6)), replace(self.fake.target, ids=(7, 4))
        )
        self.assertEqual((7, 3, 5), p.desired)
        self.assertEqual((4,), p.remove)
        self.assertEqual((3, 5), p.add)

    def test_validate_rejects_ambiguous_config(self):
        original = json.loads(self.config_path.read_text())
        for changes in (
            {"sources": [{"tmdb_list": 42}]},
            {"sources": [{"file": "a"}, {"file": "./a"}]},
            {"orderd": True},
            {"target": True},
            {"min_lists": 0},
            {"mode": "merge", "ordered": True},
        ):
            with self.subTest(changes=changes), self.assertRaises(Problem):
                self.config_path.write_text(json.dumps(original | changes))
                load_config(self.config_path)

    def test_empty_partial_or_filtered_out_sources(self):
        for doc in (
            {"count": 0, "ids": []},
            {"count": 2, "ids": [1]},
            {"ids": [1], "count": True},
            {"count": 1, "ids": [None]},
            {"count": 1, "ids": [1], "demo": True},
        ):
            self.file.write_text(json.dumps(doc))
            with self.assertRaises(Problem):
                self.run_apply("stale")
        self.movies(1)
        self.config = replace(self.config, exclude=(1,))
        with self.assertRaises(Problem):
            self.run_apply()
        self.assertEqual([], self.fake.writes)

    def test_cli_preview_writes_nothing(self):
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        with (
            patch("kometa_lists.cli.TMDB", return_value=self.fake),
            patch.dict(
                os.environ,
                {"KOMETA_LISTS_DATA": str(self.data), "KOMETA_LISTS_STATE": str(self.state)},
            ),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(0, main(["plan", str(self.config_path)]))
        self.assertIn(self.preview().fingerprint, out.getvalue())
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.iterdir()})
        self.assertEqual([], self.fake.writes)

    def test_demo_cannot_connect_even_with_apply(self):
        with (
            patch("kometa_lists.cli.TMDB", side_effect=AssertionError),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(0, main(["demo"]))
            self.assertEqual(
                1, main(["apply", "kometa_lists/examples/ordered.json", "--confirm", "yes"])
            )

    def test_apply_lock_blocks_before_fetch_and_survives_a_rejected_attempt(self):
        confirm = self.preview().fingerprint
        directory = self.state / "42"
        directory.mkdir(parents=True)
        lock = directory / "apply.lock"
        lock.write_text("held")
        with (
            patch.object(self.fake, "list", side_effect=AssertionError),
            self.assertRaisesRegex(Problem, "Another apply.*apply.lock"),
        ):
            self.run_apply(confirm)
        self.assertEqual(lock.read_text(), "held")
        self.assertFalse(self.fake.writes)
        self.assertFalse(self.data.exists())

        lock.unlink()
        (directory / "lock").touch()  # Previous versions left this file after every run.
        self.run_apply(confirm)
        self.assertFalse(lock.exists())
        self.assertEqual(self.fake.writes, [(42, (1, 2, 3), False)])

    def test_stale_plan_and_unmanaged_target(self):
        old = self.preview().fingerprint
        self.movies(3, 2, 1)
        with self.assertRaisesRegex(Problem, "expired"):
            self.run_apply(old)
        new = self.preview().fingerprint
        self.fake.target = replace(self.fake.target, ids=(7,))
        with self.assertRaisesRegex(Problem, "expired"):
            self.run_apply(new, allow_remove=True)
        with self.assertRaisesRegex(Problem, "empty target"):
            self.run_apply(allow_remove=True)
        self.assertFalse(self.fake.writes)

    def test_public_opt_in_and_v3_order(self):
        self.fake.target = replace(self.fake.target, public=True)
        self.config = replace(self.config, ordered=True)
        with self.assertRaisesRegex(Problem, "public"):
            self.run_apply()
        self.assertFalse(self.fake.writes)
        with patch("kometa_lists.sync.time.sleep"):
            self.run_apply(allow_public=True)
        self.fake.v3_ids = (2, 1, 3)
        with self.assertRaisesRegex(Problem, "order"):
            verify(self.preview(), self.fake, self.state)

    def test_idempotent_then_add_before_remove_with_backup(self):
        self.run_apply()
        self.run_apply()
        self.assertEqual(1, len(self.fake.writes))
        self.movies(2, 3, 4)
        with self.assertRaisesRegex(Problem, "allow-remove"):
            self.run_apply()
        self.assertEqual(1, len(self.fake.writes))
        self.run_apply(allow_remove=True)
        self.assertEqual([(42, (4,), False), (42, (1,), True)], self.fake.writes[1:])
        backups = sorted((self.state / "42/backups").glob("*.json"))
        self.assertEqual([1, 2, 3], json.loads(backups[-1].read_text())["ids"])
        verify(self.preview(), self.fake, self.state)

    @patch("kometa_lists.sync.time.sleep")
    def test_ordered_append_drop_and_replacement(self, sleep):
        self.config = replace(self.config, ordered=True)
        self.run_apply()
        self.movies(1, 3, 4)
        self.run_apply(allow_remove=True)
        before = self.fake.writes.copy()
        for ids in ((3, 1, 4), (1, 8, 3, 4)):
            self.movies(*ids)
            with self.assertRaisesRegex(Problem, "new empty target"):
                self.run_apply(allow_remove=True)
        self.assertEqual(before, self.fake.writes)
        self.assertEqual((1, 3, 4), self.fake.target.ids)

    @patch("kometa_lists.sync.time.sleep")
    def test_interleaving_at_rank_194(self, sleep):
        self.config = replace(self.config, ordered=True)
        self.movies(*range(1, 251))
        self.fake.scramble = True
        with self.assertRaisesRegex(Problem, "order"):
            self.run_apply()
        self.assertEqual([100, 100, 50], [len(ids) for _, ids, _ in self.fake.writes])
        self.assertTrue(all(call.args == (2,) for call in sleep.call_args_list))
        self.assertGreaterEqual(sleep.call_count, 2)
        self.assertFalse((self.state / "42/verified.json").exists())
        self.assertEqual(201, self.fake.target.ids[193])
        self.assertTrue(self.preview().replace)

    def test_source_change_after_insert_prevents_removal(self):
        self.run_apply()
        self.movies(2, 3, 4)
        write = self.fake.change

        def drift(*args, **kwargs):
            write(*args, **kwargs)
            self.movies(1, 2, 3, 4)

        with (
            patch.object(self.fake, "change", side_effect=drift),
            self.assertRaisesRegex(Problem, "Sources changed"),
        ):
            self.run_apply(allow_remove=True)
        self.assertEqual(self.fake.target.ids, (1, 2, 3, 4))

    def test_live_source_uses_account_list_and_skips_stale_cache(self):
        self.config = replace(self.config, sources=(17,))
        source = replace(self.fake.target, id=17, ids=(9, 8))
        with patch.object(self.fake, "list", side_effect=[self.fake.target, source]):
            self.assertEqual(self.preview().add, (9, 8))
        with (
            patch.object(
                self.fake, "list", side_effect=[self.fake.target, replace(source, ids=())]
            ),
            self.assertRaises(Problem),
        ):
            self.preview()

    def test_resume_after_lost_reply_keeps_last_good_state(self):
        self.run_apply()
        previous = (self.state / "42/verified.json").read_bytes()
        self.fake.fail = True
        self.movies(*range(2, 151))
        with self.assertRaisesRegex(Problem, "Lost response"):
            self.run_apply(allow_remove=True)
        self.assertEqual(previous, (self.state / "42/verified.json").read_bytes())
        self.assertTrue((self.state / "42/pending.json").is_file())
        self.assertIn(1, self.fake.target.ids)
        self.fake.fail = False
        self.run_apply(allow_remove=True)
        self.assertEqual(tuple(range(2, 151)), self.fake.target.ids)
        self.assertFalse((self.state / "42/pending.json").exists())
        self.assertEqual(47, len(self.fake.writes[-2][1]))
