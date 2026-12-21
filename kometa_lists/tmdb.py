"""Small, fixed-scope TMDB client. Never retry a mutation or follow redirects."""

import gzip
import http.client
import json
import os
import zlib
from pathlib import Path

from .model import Listing, Problem, positive, require


def secret(name: str) -> str:
    value, filename = os.getenv(name), os.getenv(name + "_FILE")
    require(not (value and filename), f"Set only {name} or its _FILE variant.")
    if filename:
        try:
            value = Path(filename).read_text(encoding="utf-8").strip()
        except (OSError, ValueError) as error:
            raise Problem(f"Cannot read {name}_FILE.") from error
    require(
        value and value.isascii() and value.isprintable() and not any(c.isspace() for c in value),
        f"Missing or invalid {name}.",
    )
    return value


class TMDB:
    def __init__(self):
        self.owner = secret("TMDB_V4_ACCOUNT_ID")
        self.token = secret("TMDB_V4_ACCESS_TOKEN")
        self.read_token = None

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        token = self.read_token if path.startswith("/3/") else self.token
        conn = http.client.HTTPSConnection("api.themoviedb.org", timeout=30)
        try:
            conn.request(
                method,
                path,
                body=json.dumps(body) if body else None,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "User-Agent": "kometa-lists",
                },
            )
            response = conn.getresponse()
            require(200 <= response.status < 300, f"TMDB {method} failed (HTTP {response.status}).")
            raw = response.read()
            if raw.startswith(b"\x1f\x8b"):
                raw = gzip.decompress(raw)
            data = json.loads(raw)
        except (OSError, ValueError, EOFError, zlib.error, http.client.HTTPException) as error:
            raise Problem(
                f"Cannot complete TMDB {method}. Check the remote list before retrying."
            ) from error
        finally:
            conn.close()
        require(
            isinstance(data, dict) and data.get("success", True) is True, "TMDB reported an error."
        )
        return data

    def list(self, list_id: int, *, v3: bool = False) -> Listing:
        require(positive(list_id), "Invalid list ID.")
        if v3:
            self.read_token = secret("TMDB_V4_READ_TOKEN")
        version = 3 if v3 else 4
        ids = []
        page = 1
        while True:
            data = self._request("GET", f"/{version}/list/{list_id}?page={page}")
            count = data.get("item_count")
            returned = data.get("id")
            matches = (positive(returned) and returned == list_id) or (
                v3 and returned == str(list_id)
            )
            require(
                matches and type(count) is int and count >= 0,
                "Unconfirmed list ID or item count.",
            )
            pages = data.get("total_pages", 1 if v3 else None)
            require(
                type(pages) is int
                and 0 <= pages <= max(count, 1)
                and (pages > 0 or count == 0)
                and data.get("page", page if v3 else None) == page,
                "Invalid TMDB pagination.",
            )
            if not v3:
                created = data.get("created_by")
                require(
                    isinstance(created, dict) and created.get("id") == self.owner,
                    "TMDB list owner does not match your account.",
                )
                public, sort = data.get("public"), data.get("sort_by")
                require(
                    type(public) is bool and isinstance(sort, str) and sort,
                    "Unknown list visibility or sort order.",
                )
                require(data.get("total_results") == count, "Inconsistent TMDB list size.")
            else:
                public, sort = True, "v3"
            meta = (count, pages, public, sort)
            if page == 1:
                initial = meta
            require(meta == initial, "List changed during pagination.")
            rows = data.get("items" if v3 else "results")
            require(isinstance(rows, list) and (rows or count == 0), "Missing TMDB list items.")
            for row in rows:
                require(
                    isinstance(row, dict)
                    and row.get("media_type") == "movie"
                    and positive(row.get("id")),
                    "Only movies with valid TMDB IDs are supported.",
                )
                ids.append(row["id"])
            if page >= pages:
                break
            page += 1
        require(len(ids) == len(set(ids)) == count, "Incomplete or duplicate TMDB list items.")
        return Listing(list_id, self.owner, public, sort, tuple(ids))

    def change(self, list_id: int, ids: tuple[int, ...], *, remove: bool) -> None:
        require(
            positive(list_id) and 0 < len(ids) <= 100 and all(positive(i) for i in ids),
            "Invalid movie batch.",
        )
        items = [{"media_type": "movie", "media_id": i} for i in ids]
        result = self._request(
            "DELETE" if remove else "POST", f"/4/list/{list_id}/items", {"items": items}
        )
        rows = result.get("results")
        require(
            result.get("success") is True
            and isinstance(rows, list)
            and len(rows) == len(ids)
            and all(
                isinstance(r, dict)
                and r.get("media_type") == "movie"
                and positive(r.get("media_id"))
                and r.get("success") is True
                for r in rows
            )
            and {r["media_id"] for r in rows} == set(ids),
            "TMDB did not confirm every movie. Inspect the target and plan again.",
        )
