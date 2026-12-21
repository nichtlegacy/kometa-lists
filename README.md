<div align="center">

# Kometa Lists

**Turn several movie lists into one collection for Kometa.**
<br>
Keep a ranking in order, collect picks that appear on multiple lists, or bring a private TMDB list into Plex through a local file.

[![CI](https://github.com/nichtlegacy/kometa-lists/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/nichtlegacy/kometa-lists/actions/workflows/ci.yml)
[![Python 3.12 or newer](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)](compose.yaml)
[![Offline examples](https://img.shields.io/badge/Examples-offline-168765)](kometa_lists/examples/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[Overview](#overview) • [Quick start](#quick-start) • [Local export](#local-export) • [Kometa](#use-the-file-in-kometa) • [Docker](#docker) • [TMDB](docs/tmdb.md)

<img src=".github/images/two-votes.svg" width="800" alt="Two movie lists share IDs 11 and 13. The command exports both picks to a local Kometa file.">

</div>

## Overview

Two friends send you their movie picks. You want a Plex collection of films they both chose, and you want to keep those films even after their lists change. Set `min_lists` to two and run a **merge**. Each source gets one vote per movie.

For a weekly top list, use a **mirror**. It follows the latest selection and can put a new number one at the top of a local file on the next run. Kometa reads that file and updates your Plex collection.

Kometa Lists runs once per command. You can work entirely offline with JSON files, read your own private TMDB lists, or [review changes before writing to TMDB](docs/tmdb.md#review-a-sync).

> Independent hobby project. See the [disclaimer](#disclaimer) for attribution and usage rights.

## Quick start

From a checkout on Linux or macOS with Python 3.12 or newer, try an offline export. No installation or account is required.

```bash
python3 -B -m kometa_lists export kometa_lists/examples/ordered.json -o exports/demo.txt
cat exports/demo.txt
```

You should see five unique movie IDs in this order.

```text
tmdb:900000003
tmdb:900000001
tmdb:900000002
tmdb:900000004
tmdb:900000005
```

These [examples](kometa_lists/examples/) use synthetic IDs. Keep them out of your library. Run `python3 -B -m kometa_lists demo` to preview all three examples, including a ranked TMDB update that would be blocked.

### Install the CLI

Use a virtual environment for the remaining commands, or follow the [Docker instructions](#docker). The CLI uses only the Python standard library at runtime.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

## Local export

Create two small lists and a configuration in a fresh working directory. Replace the sample IDs with your own TMDB **movie IDs** before using the result in Plex.

```bash
mkdir -p config
echo '{"count": 3, "ids": [11, 12, 13]}' > config/friday.json
echo '{"count": 3, "ids": [13, 11, 14]}' > config/sunday.json
```

Save the following as `config/picks.json`.

```json
{
  "mode": "merge",
  "min_lists": 2,
  "sources": [{"file": "friday.json"}, {"file": "sunday.json"}]
}
```

```bash
kometa-lists validate config/picks.json
kometa-lists export config/picks.json -o exports/demo-picks.txt
cat exports/demo-picks.txt
```

On the first run, the file contains `tmdb:11` and `tmdb:13`, one per line. The first list sets their order. To try each variation, keep the same sources, replace the mode settings and use a **new output filename** for each row. Reusing an earlier merge also retains its order.

| Goal | Settings | First export | When the sources change |
|---|---|---|---|
| Keep shared picks | `"mode": "merge", "min_lists": 2` | 11, 13 | Keep previous picks and append new movies with two votes. |
| Keep every pick | `"mode": "merge"` | 11, 12, 13, 14 | Keep previous picks and append any new movie. |
| Follow the current ranking | `"mode": "mirror", "ordered": true` | 11, 12, 13, 14 | Follow the first occurrence of each movie and drop missing titles. |

Use a separate output file per collection. A merge reads its previous export as the starting list, so back up that file. A mirror replaces the selection on each successful run.

### Configuration

- **Sources.** Each entry is a local `file` or [a TMDB list you own](docs/tmdb.md#export-a-private-list). File paths are relative to the configuration. The output path is relative to the working directory.
- **Counts.** Set `count` to the number of rows before deduplication. Use positive integer IDs. Repeated rows inside a source still count as one vote. For a merge, choose a `min_lists` value from one to the number of sources.
- **Exclusions.** Add `"exclude": [13]` to omit a movie, including a previous merge pick. An empty selection stops the export.
- **Targets.** Only TMDB sync commands need a `target`. Export reads the configured sources and never changes a TMDB list.

## Use the file in Kometa

Replace the example IDs and adjust both counts. Use a **new** output file for the real collection. Reusing the demo file would keep its earlier picks in a merge.

```bash
kometa-lists export config/picks.json -o exports/picks.txt
cat exports/picks.txt
```

Make the export directory available to Kometa. In Docker, mount the **directory** read-only, for example `./exports:/lists:ro` if both services share the same project directory. Binding a single file can leave Kometa reading the previous version after an atomic replacement.

Add this block to a Kometa collection file. Adjust the path to the one visible inside Kometa.

```yaml
collections:
  Shared Picks:
    text_file: /lists/picks.txt
    sync_mode: sync
    collection_order: custom
```

Run Kometa only after a successful export. Review the file first, as `sync_mode: sync` can remove movies from the Plex collection. Omit `collection_order: custom` if order is unimportant. Check membership and order in Plex after a full run.

## Related projects

[Kometa Config & Images](https://github.com/nichtlegacy/kometa-config-images) contains collection definitions and artwork examples. For the export above, keep the same collection title in Kometa and in the poster folder. [PosterOrbit](https://github.com/nichtlegacy/posterorbit) can stage an optional `Shared Picks/poster.jpg`. The exporter works independently of both projects.

## Docker

Build locally. The demo needs no network at runtime.

```bash
docker build -t kometa-lists:local .
docker run --rm --network none --read-only --cap-drop ALL kometa-lists:local demo
```

For the [two-list example](#local-export), put the three JSON files in `config/` beside [compose.yaml](compose.yaml). Run from that directory as a non-root user who can read the inputs and write to `exports/`.

```bash
mkdir -p config secrets data state exports
docker compose build
docker compose run --rm --user "$(id -u):$(id -g)" kometa-lists export /config/picks.json -o /exports/demo-picks.txt
```

New exports are owner-only (`0600`). Run the exporter and Kometa reader with the same UID. The image defaults to UID/GID 10001. Compose mounts configuration and secrets read-only. For TMDB sync, also grant the chosen user write access to `data/` and `state/`.

## Limits and recovery

- **Movies only.** Empty sources, invalid IDs, TV entries, missing pages and inconsistent counts stop the export. A shortened file with a matching count can still look valid.
- **File safety.** The previous export stays intact on failed reads or writes. Use a dedicated file. The exporter rejects symlinks and unrelated text, but a file containing only valid `tmdb:` movie lines looks like an export.
- **Overlapping runs.** A second export to the same file exits with an error. [TMDB writes](docs/tmdb.md#apply-and-verify) have a separate lock per target in the shared state directory. Retry when the first run finishes. After a forced stop, confirm that no writer is active before removing the lock named in the error.
- **Privacy.** Keep exports, credentials, backups and logs private. Kometa may be unable to read a private TMDB list directly. [Export it locally](docs/tmdb.md#export-a-private-list) to keep it private.

## Documentation

| Task | Guide |
|---|---|
| Connect your account or read a private list | [TMDB credentials](docs/tmdb.md#connect-your-account) |
| Preview changes and approve a write | [Review a sync](docs/tmdb.md#review-a-sync) |
| Handle rank changes and interrupted writes | [Rankings](docs/tmdb.md#when-rankings-change) • [Recovery](docs/tmdb.md#recovery) |
| Check a build | [Offline tests](tests/) • [Release checklist](RELEASING.md) |

Run `python3 -B -m unittest discover -s tests -v` from the checkout. The tests simulate TMDB and use temporary local files. They require no account or Plex server.

## License

[MIT](LICENSE) covers the project code. Third-party marks and source data retain their respective rights. The social preview uses rasterized League Spartan lettering by The League Spartan Project Authors under the SIL Open Font License 1.1.

## Disclaimer

Kometa Lists is an independent hobby project with no affiliation to Kometa, Plex or TMDB. Use only material you have permission to reproduce. Review [TMDB’s API terms](https://www.themoviedb.org/api-terms-of-use) before sharing lists.

<img src="https://www.themoviedb.org/assets/v4/logos/v2/blue_short-8e7b30f73a4020692ccca9c88bafe5dcb6f8a62a4c6bc55cd9ba82bb2cd95f6c.svg" alt="The Movie Database logo." width="72">

This product uses the TMDB API but is not endorsed or certified by TMDB.
