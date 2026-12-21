"""One plan per target. Only apply may change TMDB membership or sync state."""

import json
import os
import re
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path

from .model import (
    Config,
    Listing,
    Plan,
    Problem,
    calculate,
    read_movies,
    read_object,
    require,
    select_movies,
)
from .tmdb import TMDB


def plan(config: Config, api: TMDB | None = None) -> Plan:
    if config.target is None:
        raise Problem("Planning a TMDB sync requires a target.")
    if api is None:
        require(config.demo, "Only demo configurations work offline.")
        target = Listing(config.target, "demo", False, "original_order.asc", (900000001, 900000006))
    else:
        require(not config.demo, "Demo data cannot be used with TMDB.")
        target = api.list(config.target)
    return calculate(config, _sources(config, api), target)


def _sources(config: Config, api: TMDB | None) -> tuple[tuple[int, ...], ...]:
    inputs = []
    for source in config.sources:
        if isinstance(source, Path):
            inputs.append(read_movies(source, config.demo))
        else:
            if api is None:
                raise Problem("Demo inputs must be local.")
            inputs.append(api.list(source).ids)
    return tuple(inputs)


@contextmanager
def _exclusive_lock(path: Path, operation: str) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation works across Docker Desktop bind mounts where flock can be ignored.
    try:
        path.touch(mode=0o600, exist_ok=False)
    except FileExistsError as error:
        raise Problem(f"Another {operation} may be running. Check the lock at {path}.") from error
    try:
        yield
    finally:
        path.unlink()


def export_text(config: Config, output: Path, api: TMDB | None) -> int:
    """Use the last text export as the merge baseline, independently of any TMDB target."""
    require(
        not output.is_symlink() and output.resolve() not in config.sources,
        "Choose a separate output file, not a source or symlink.",
    )
    require(not output.name.lower().endswith(".kometa-lists.lock"), "Reserved lock file name.")
    lock_path = output.with_name(f".{output.name}.kometa-lists.lock")
    with _exclusive_lock(lock_path, "export"):
        return _write_export(config, output, api)


def _write_export(config: Config, output: Path, api: TMDB | None) -> int:
    previous = b""
    if output.exists():
        require(output.is_file(), "Choose a regular file for the export.")
        previous = output.read_bytes()
    lines = previous.splitlines()
    require(
        all(re.fullmatch(rb"tmdb:[1-9][0-9]*", line) for line in lines),
        "Refusing to overwrite a file that is not a TMDB movie export.",
    )
    existing = tuple(int(line[5:]) for line in lines)
    ids = select_movies(config, _sources(config, api), existing)
    content = "".join(f"tmdb:{movie}\n" for movie in ids).encode("ascii")
    if previous != content:
        _atomic_write(output, content)
    return len(ids)


def _save(path: Path, value: dict) -> None:
    _atomic_write(path, json.dumps(value, indent=2).encode())


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    out = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(out.name)
    try:
        with out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _check(actual: Listing, target: Listing, expected: tuple[int, ...], ordered: bool) -> None:
    require(replace(actual, ids=()) == replace(target, ids=()), "Target metadata changed.")
    require(set(actual.ids) == set(expected), "TMDB membership differs. Inspect and plan again.")
    if ordered:
        require(actual.ids == expected, "TMDB order differs. Inspect and plan again.")


def _public_check(api: TMDB, target: Listing, expected: tuple[int, ...], ordered: bool):
    if target.public:
        actual = api.list(target.id, v3=True)
        _check(actual, replace(target, sort_by="v3"), expected, ordered)


def verify(p: Plan, api: TMDB, state: Path) -> None:
    _check(p.target, p.target, p.desired, p.config.ordered)
    _public_check(api, p.target, p.desired, p.config.ordered)
    last = state / str(p.target.id) / "verified.json"
    if last.exists():
        saved = read_object(last)
        require(
            saved.get("owner") == p.target.owner
            and isinstance(saved.get("ids"), list)
            and all(type(i) is int for i in saved["ids"])
            and set(saved["ids"]) == set(p.target.ids)
            and (not p.config.ordered or tuple(saved["ids"]) == p.target.ids),
            "Target differs from the last verified snapshot. Review a new plan.",
        )


def apply(
    config: Config,
    api: TMDB,
    state: Path,
    data: Path,
    confirm: str,
    *,
    allow_public: bool = False,
    allow_remove: bool = False,
) -> Plan:
    require(config.target is not None, "Applying a TMDB sync requires a target.")
    require(not config.demo, "Demo inputs cannot be applied.")
    directory = state / str(config.target)
    with _exclusive_lock(directory / "apply.lock", "apply"):
        p = plan(config, api)
        target = p.target
        require(confirm == p.fingerprint, "Plan expired or incorrect. Run plan again.")
        require(not p.replace, "Reordering requires a new empty target. Original left intact.")
        require(not target.public or allow_public, "Public target requires --allow-public.")
        require(not p.remove or allow_remove, "Removing movies requires --allow-remove.")
        binding = directory / "managed.json"
        identity = {"owner": target.owner, "id": target.id}
        if binding.exists():
            require(read_object(binding) == identity, "Target binding mismatch.")
        else:
            require(not target.ids, "First use requires an empty target. Restore state if lost.")
        _public_check(api, target, target.ids, config.ordered)
        if p.add or p.remove:
            _save(
                directory / "backups" / f"{time.time_ns()}.json",
                {**asdict(target), "plan": confirm, "desired": p.desired},
            )
            _save(data / f"{target.id}.json", {"plan": confirm, "sources": p.sources})
            if not binding.exists():
                _save(binding, identity)
            _save(directory / "pending.json", {"plan": confirm, "desired": p.desired})
        expected = target.ids
        for remove, items in ((False, p.add), (True, p.remove)):
            if remove and items:
                require(_sources(config, api) == p.sources, "Sources changed. Refusing removals.")
            for offset in range(0, len(items), 100):
                batch = items[offset : offset + 100]
                _check(api.list(target.id), target, expected, config.ordered)
                api.change(target.id, batch, remove=remove)
                if remove:
                    removed = set(batch)
                    expected = tuple(i for i in expected if i not in removed)
                else:
                    expected += batch
                if config.ordered:
                    time.sleep(2)
                _check(api.list(target.id), target, expected, config.ordered)
        current = api.list(target.id)
        _check(current, target, p.desired, config.ordered)
        _public_check(api, target, p.desired, config.ordered)
        snapshot = {**asdict(current), "ids": list(current.ids)}
        last = directory / "verified.json"
        if not last.exists() or read_object(last) != snapshot:
            _save(last, snapshot)
        (directory / "pending.json").unlink(missing_ok=True)
        return p
