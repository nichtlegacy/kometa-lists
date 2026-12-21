# Changelog

## 0.1.0rc2 (2026-12-21)

- Verify the AMD64 and ARM64 images by their individual platform digests. The first candidate hit a Docker cache conflict when pulling both platforms by the same index digest. The CLI behavior is unchanged.

## 0.1.0rc1 (2026-12-21)

- Export a local Kometa `text_file` from JSON or private TMDB sources without writing to TMDB.
- Reject overlapping exports to the same file and overlapping TMDB writes to the same target when writers share a state directory.
- Preview and apply movie mirrors, ranked mirrors and vote-based merges from local files and owned TMDB lists.
- Require explicit approvals for public writes and removals. Preserve the current list when a ranking needs rebuilding.
- Include an offline demo, a Docker Compose setup and per-target recovery snapshots.
