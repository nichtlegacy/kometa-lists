# Using TMDB with Kometa Lists

Choose the direction before adding credentials. You can [read a private list](#export-a-private-list) without creating another one. To maintain a list on TMDB, [review a sync](#review-a-sync) before approving any changes. [Local JSON exports](../README.md#local-export) work offline.

## Connect your account

Follow [TMDB’s user authorization guide](https://developer.themoviedb.org/v4/docs/authentication-user) to request a token, approve it in a browser and exchange it for user credentials. Use the account ID and user access token returned together. Only lists owned by this account are supported.

| Variable | File under `secrets/` | Required for |
|---|---|---|
| `TMDB_V4_ACCOUNT_ID` | `account_id` | Checking ownership of each source and target |
| `TMDB_V4_ACCESS_TOKEN` | `access_token` | Reading owned lists and writing approved changes |
| `TMDB_V4_READ_TOKEN` | `read_token` | Independent v3 checks of public targets, using the application read token |

Keep each value in a separate protected file. The [Compose service](../compose.yaml) mounts this directory read-only and sets the file paths. For the installed CLI, set either the variable or its `_FILE` variant. From the project directory, use

```bash
export TMDB_V4_ACCOUNT_ID_FILE="$PWD/secrets/account_id"
export TMDB_V4_ACCESS_TOKEN_FILE="$PWD/secrets/access_token"
```

For a public target, also set

```bash
export TMDB_V4_READ_TOKEN_FILE="$PWD/secrets/read_token"
```

Keep these files, private movie IDs, backups and command output out of source control and shared logs.

## Export a private list

Save this as `config/private.json`, replacing `12345` with your own **list ID**.

```json
{
  "mode": "mirror",
  "ordered": true,
  "sources": [{"tmdb_list": 12345}]
}
```

```bash
kometa-lists export config/private.json -o exports/private.txt
```

The exporter reads each page using your account and writes movie IDs in the order TMDB returns them. It checks ownership, counts, pagination and movie types. A failed fetch leaves the last export in place. Pass the file to Kometa using [the collection example](../README.md#use-the-file-in-kometa), changing the filename to `private.txt`.

You can combine `file` and `tmdb_list` entries in one `sources` array. The export always reads the sources. To export the contents of an existing sync target, use that list as a source in a separate configuration without a `target`.

## Review a sync

1. Create an **empty movie list** in your account. Verify its visibility on TMDB before adding anything. For a ranked mirror, choose original order ascending.
2. Save this example as `config/sync.json`. Replace `12346` with the new list ID. The example uses the two files from the [local export](../README.md#local-export). A remote source and the target must have different IDs.
3. Keep the same working directory, paths and execution environment for planning and applying. Persist the state directory from the first write onward.

```json
{
  "target": 12346,
  "mode": "mirror",
  "ordered": true,
  "sources": [{"file": "friday.json"}, {"file": "sunday.json"}]
}
```

```bash
kometa-lists plan config/sync.json
```

The dry run reads the current sources and target without writing state. Check the target ID, visibility, source counts, added and removed IDs and both sequences for a ranking. Stop if anything looks wrong. The confirmation ID binds your approval to this plan. A changed input or target requires a new review.

### Apply and verify

Use the same persistent state directory for every process or container that manages a target. Before fetching the list, `apply` creates `state/<id>/apply.lock` exclusively. A second run for that target exits without contacting TMDB. Other targets can run concurrently. Separate state directories provide no protection against overlapping writes.

Let all active jobs finish before upgrading or changing the state directory.

Only after reviewing the plan, replace `PLAN_ID` with its confirmation ID. Add either or both flags to `apply` if needed.

- **`--allow-public`** approves a write to a public target. Anyone may see its contents, including picks from private sources.
- **`--allow-remove`** approves the listed removals. The tool checks additions first and rereads the sources before removals. It never clears a list.

```bash
kometa-lists apply config/sync.json --confirm PLAN_ID
kometa-lists verify config/sync.json
```

An unchanged plan needs no remote mutations. For ordered mirrors, the tool checks every rank after each batch of up to 100 movies, allowing two seconds for TMDB to settle. Public targets must also pass an independent v3 readback. A nonzero exit means the command failed or was blocked. A partial write may require [recovery](#recovery).

### When rankings change

Appending movies or dropping movies while preserving the order of the remaining entries can reuse the same target. Inserting a movie in the middle or moving existing members blocks the operation before writing.

For frequent rank changes, use a local export. To keep a TMDB destination, create a second empty list, change the target ID, then plan, apply and verify. Switch Kometa to the new ID only after verification. The original list remains available.

### Use a public list in Kometa

For a verified public target, copy the printed block to a Kometa collection file. A ranked mirror uses this format.

```yaml
collections:
  My Movies:
    tmdb_list: 12346
    sync_mode: sync
    collection_order: custom
```

Use the actual list ID. Omit `collection_order: custom` for unranked lists. Check the result in Plex after a full Kometa run. Sync mode can remove movies from the collection. Kometa’s own API key may fail to read a private list even when the owner’s v4 check succeeds.

## Recovery

The CLI uses `data/` and `state/` in the working directory. Override them with `KOMETA_LISTS_DATA` and `KOMETA_LISTS_STATE`. Compose mounts both directories persistently. Back them up together.

| Path | Contents |
|---|---|
| `data/<id>.json` | Source IDs from the latest attempted change. A failed fetch never falls back to this file. |
| `state/<id>/managed.json` | Target and owner recorded before the first change |
| `state/<id>/backups/` | Membership, order and intended result before each change |
| `state/<id>/pending.json` | An unfinished operation |
| `state/<id>/verified.json` | The last successfully applied snapshot |

A normal exit or handled error releases `apply.lock`. If a process was killed and the lock remains, check every process and container sharing that state directory. Remove only the indicated `apply.lock` once you know no writer is active. Keep `pending.json` and the backups intact.

After a timeout or interrupted batch, inspect the remote list and run `plan` again. Review the new diff before resuming. If the desired result is already present, a confirmed no-change apply completes the pending operation. Avoid editing the list elsewhere during a run. TMDB does not provide an atomic transaction across batches.

If state is lost, restore a backup or start with an empty target. To recover a previous ranking while keeping the current list available, copy a backup’s `ids` array into a new local source with its matching `count`. Use an ordered mirror and a fresh empty target.

[Back to Kometa Lists](../README.md)
