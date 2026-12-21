import gzip
import io
import json
import os
import re
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from kometa_lists.cli import main
from kometa_lists.model import Problem
from kometa_lists.tmdb import TMDB


def response(payload, status=200):
    reply = Mock(status=status)
    reply.read.return_value = gzip.compress(json.dumps(payload).encode())
    return reply


def page(ids=(1, 2), **changes):
    return {
        "id": 42,
        "item_count": len(ids),
        "total_results": len(ids),
        "page": 1,
        "total_pages": 1,
        "sort_by": "original_order.asc",
        "created_by": {"id": "mine"},
        "public": False,
        "results": [{"media_type": "movie", "id": i} for i in ids],
    } | changes


class TestTMDB(unittest.TestCase):
    def setUp(self):
        env = patch.dict(
            os.environ,
            {
                "TMDB_V4_ACCOUNT_ID": "mine",
                "TMDB_V4_ACCESS_TOKEN": "user-token",
                "TMDB_V4_READ_TOKEN": "read-token",
            },
            clear=True,
        )
        env.start()
        self.addCleanup(env.stop)
        transport = patch("kometa_lists.tmdb.http.client.HTTPSConnection")
        self.connect = transport.start()
        self.addCleanup(transport.stop)
        self.conn = self.connect.return_value
        self.api = TMDB()

    def test_paginated_read_uses_distinct_credentials(self):
        pages = [
            page([1], total_results=2, item_count=2, total_pages=2),
            page([2], total_results=2, item_count=2, total_pages=2, page=2),
        ]
        v3 = {"id": "42", "item_count": 2, "items": page()["results"]}
        self.conn.getresponse.side_effect = [response(p) for p in pages + [v3]]
        self.assertEqual(self.api.list(42).ids, (1, 2))
        self.assertEqual(self.api.list(42, v3=True).ids, (1, 2))
        calls = self.conn.request.call_args_list
        self.assertEqual(
            [
                ("GET", "/4/list/42?page=1"),
                ("GET", "/4/list/42?page=2"),
                ("GET", "/3/list/42?page=1"),
            ],
            [c.args for c in calls],
        )
        self.assertEqual(
            ["Bearer user-token", "Bearer user-token", "Bearer read-token"],
            [c.kwargs["headers"]["Authorization"] for c in calls],
        )

    def test_unknown_owner_visibility_or_incomplete_page(self):
        for invalid in [
            page(created_by={"id": "other"}),
            page(public=None),
            page(ids=[0]),
            page(item_count=3, total_results=3),
            page(ids=[1, 1]),
            page(page=2),
            page(results=[{"id": 1, "media_type": "tv"}]),
            page(results=[]),
        ]:
            self.conn.getresponse.return_value = response(invalid)
            with self.subTest(payload=invalid), self.assertRaises(Problem):
                self.api.list(42)
        self.assertEqual({"GET"}, {c.args[0] for c in self.conn.request.call_args_list})

    def test_post_delete_only_specific_movies(self):
        movie = {"media_type": "movie", "media_id": 8}
        self.conn.getresponse.return_value = response(
            {"success": True, "results": [movie | {"success": True}]}
        )
        self.api.change(42, (8,), remove=False)
        self.api.change(42, (8,), remove=True)
        calls = self.conn.request.call_args_list
        self.assertEqual(
            [("POST", "/4/list/42/items"), ("DELETE", "/4/list/42/items")], [c.args for c in calls]
        )
        for call in calls:
            self.assertEqual({"items": [movie]}, json.loads(call.kwargs["body"]))

    def test_missing_rejected_or_unknown_movie_fails(self):
        movie = {"media_type": "movie", "media_id": 8, "success": True}
        for rows in ([], [movie | {"success": False}], [movie | {"media_id": 9}]):
            self.conn.getresponse.return_value = response({"success": True, "results": rows})
            with self.assertRaises(Problem):
                self.api.change(42, (8,), remove=False)

    def test_no_retry_redirect_or_raw_error_body(self):
        for code in (302, 429, 500):
            self.conn.getresponse.return_value = response({"error": "user-token"}, code)
            with self.assertRaises(Problem) as failure:
                self.api.change(42, (8,), remove=False)
            self.assertNotIn("user-token", str(failure.exception))
        self.assertEqual(3, self.conn.request.call_count)

    def test_file_credentials_and_conflict(self):
        with TemporaryDirectory() as root:
            token = Path(root) / "token"
            token.write_text("test-only\n")
            os.environ["TMDB_V4_ACCESS_TOKEN_FILE"] = str(token)
            with self.assertRaises(Problem):
                TMDB()
            del os.environ["TMDB_V4_ACCESS_TOKEN"]
            self.assertEqual(TMDB().token, "test-only")

    @patch("kometa_lists.sync.time.sleep")
    def test_public_cli_roundtrip(self, sleep):
        members = []

        def serve():
            method, path = self.conn.request.call_args.args
            if method == "POST":
                self.assertEqual(path, "/4/list/42/items")
                rows = json.loads(self.conn.request.call_args.kwargs["body"])["items"]
                members.extend(row["media_id"] for row in rows)
                return response({"success": True, "results": [r | {"success": True} for r in rows]})
            self.assertEqual(method, "GET")
            if path == "/3/list/42?page=1":
                return response(
                    {"id": 42, "item_count": len(members), "items": page(members)["results"]}
                )
            self.assertEqual(path, "/4/list/42?page=1")
            return response(page(members, public=True))

        self.conn.getresponse.side_effect = serve
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as output:
            root = Path(tmp)
            os.environ["KOMETA_LISTS_STATE"] = str(root / "state")
            os.environ["KOMETA_LISTS_DATA"] = str(root / "data")
            config = root / "config.json"
            config.write_text(
                json.dumps(
                    {
                        "mode": "mirror",
                        "ordered": True,
                        "target": 42,
                        "sources": [{"file": "picks.json"}],
                    }
                )
            )
            (root / "picks.json").write_text('{"ids":[9,7],"count":2}')
            self.assertEqual(0, main(["plan", str(config)]))
            token = re.search(r"--confirm ([a-f0-9]+)", output.getvalue()).group(1)
            self.assertEqual(0, main(["apply", str(config), "--confirm", token, "--allow-public"]))
            self.assertEqual(0, main(["verify", str(config)]))
            self.assertEqual([9, 7], members)
            self.assertIn("tmdb_list: 42", output.getvalue())
            self.assertIn("collection_order: custom", output.getvalue())
            self.assertNotIn("user-token", output.getvalue())
            self.assertNotIn("read-token", output.getvalue())
