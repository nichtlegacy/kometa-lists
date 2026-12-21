"""Validate movie inputs and compute a deterministic, side-effect-free diff."""

import hashlib
import json
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path


class Problem(Exception):
    """A safe message for the CLI."""


def require(condition: object, message: str) -> None:
    if not condition:
        raise Problem(message)


def positive(value: object) -> bool:
    return type(value) is int and value > 0


def _unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON field.")
        result[key] = value
    return result


def read_object(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    except (OSError, ValueError) as error:
        raise Problem(f"Cannot read valid JSON from {path.name}.") from error
    require(isinstance(data, dict), f"Expected an object in {path.name}.")
    return data


@dataclass(frozen=True)
class Config:
    mode: str
    target: int | None
    sources: tuple[Path | int, ...]
    ordered: bool
    min_lists: int
    exclude: tuple[int, ...]
    demo: bool


def load_config(path: Path) -> Config:
    data = read_object(path)
    require(
        data.keys() <= {"mode", "target", "sources", "ordered", "min_lists", "exclude", "demo"},
        "Unknown configuration field.",
    )
    mode = data.get("mode")
    require(mode in ("merge", "mirror"), "Specify mode merge or mirror.")
    ordered = data.get("ordered", False)
    demo = data.get("demo", False)
    require(type(ordered) is bool and type(demo) is bool, "ordered and demo must be booleans.")
    require(not ordered or mode == "mirror", "Only mirrors can be ordered.")
    target = data.get("target")
    if "target" in data:
        require(positive(target), "Set target to your numeric TMDB list ID.")
    entries = data.get("sources")
    require(isinstance(entries, list) and entries, "Specify at least one source.")
    sources = []
    for entry in entries:
        require(isinstance(entry, dict) and len(entry) == 1, "Use a file or tmdb_list source.")
        if "file" in entry:
            name = entry["file"]
            require(isinstance(name, str) and name and "\0" not in name, "Invalid source path.")
            source = (path.parent / name).resolve()
        else:
            source = entry.get("tmdb_list")
            require(
                positive(source) and source != target, "Invalid or self-referencing TMDB source."
            )
            require(not demo, "Demo inputs must be local.")
        require(source not in sources, "Duplicate source.")
        sources.append(source)
    threshold = data.get("min_lists", 1)
    require(positive(threshold) and threshold <= len(sources), "Invalid min_lists.")
    require(mode == "merge" or threshold == 1, "min_lists requires merge mode.")
    exclude = data.get("exclude", [])
    require(isinstance(exclude, list) and all(positive(i) for i in exclude), "Invalid exclude IDs.")
    return Config(mode, target, tuple(sources), ordered, threshold, tuple(exclude), demo)


def read_movies(path: Path, demo: bool) -> tuple[int, ...]:
    data = read_object(path)
    ids = data.get("ids")
    require(
        data.keys() <= {"ids", "count", "demo"} and data.get("demo", False) is demo,
        "Unexpected source fields or demo data used outside demo mode.",
    )
    require(
        isinstance(ids, list)
        and positive(data.get("count"))
        and len(ids) == data["count"]
        and all(positive(i) for i in ids),
        f"Empty, incomplete or invalid source: {path.name}.",
    )
    return tuple(ids)


@dataclass(frozen=True)
class Listing:
    id: int
    owner: str
    public: bool
    sort_by: str
    ids: tuple[int, ...]


@dataclass(frozen=True)
class Plan:
    config: Config
    sources: tuple[tuple[int, ...], ...]
    target: Listing
    desired: tuple[int, ...]
    add: tuple[int, ...]
    remove: tuple[int, ...]
    replace: bool

    @property
    def fingerprint(self) -> str:
        payload = json.dumps(asdict(self), sort_keys=True, default=str)
        return hashlib.sha256(payload.encode()).hexdigest()[:24]


def select_movies(
    config: Config, sources: tuple[tuple[int, ...], ...], existing: tuple[int, ...]
) -> tuple[int, ...]:
    require(len(sources) == len(config.sources) and all(sources), "Missing or empty source.")
    votes = Counter(movie for source in sources for movie in dict.fromkeys(source))
    excluded = set(config.exclude)
    selected = [i for i, count in votes.items() if count >= config.min_lists and i not in excluded]
    require(selected, "No eligible movies. Refusing an empty selection.")
    if config.mode == "merge":
        selected = list(dict.fromkeys([i for i in existing if i not in excluded] + selected))
    return tuple(selected)


def calculate(config: Config, sources: tuple[tuple[int, ...], ...], target: Listing) -> Plan:
    require(target.id == config.target, "Wrong target list.")
    if config.ordered:
        require(
            target.sort_by == "original_order.asc", "Set the target to original order (ascending)."
        )
    selected = select_movies(config, sources, target.ids)
    have, want = set(target.ids), set(selected)
    add = tuple(i for i in selected if i not in have)
    remove = tuple(i for i in target.ids if i not in want)
    retained = tuple(i for i in target.ids if i in want)
    replace = config.ordered and retained + add != selected
    return Plan(config, sources, target, selected, add, remove, replace)
