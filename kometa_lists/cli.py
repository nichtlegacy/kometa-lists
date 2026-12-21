"""CLI entry point. Previewing a collection never writes a plan file."""

import argparse
import os
import sys
from pathlib import Path

from .model import Plan, Problem, load_config, read_movies, require
from .sync import apply, export_text, plan, verify
from .tmdb import TMDB


def show(p: Plan, *, managed: bool = True) -> None:
    visibility = "PUBLIC" if p.target.public else "private"
    print(
        f"{p.config.mode}{' (ordered)' if p.config.ordered else ''} | target {p.target.id} ({visibility})"
    )
    for source, ids in zip(p.config.sources, p.sources):
        label = source.name if isinstance(source, Path) else f"TMDB {source}"
        print(f"  {label}: {len(ids)} movies, {len(set(ids))} unique")
    print(
        f"Current {len(p.target.ids)} | desired {len(p.desired)} | +{len(p.add)} -{len(p.remove)}"
    )
    if p.add:
        print("Add:", *p.add)
    if p.remove:
        print("Remove:", *p.remove)
    if p.config.ordered:
        print("Current order:", *p.target.ids)
        print("Desired order:", *p.desired)
    if p.replace:
        print("BLOCKED: use a new empty target for this ranking. Keep the existing list.")
    elif not p.config.demo and managed:
        flags = (" --allow-public" if p.target.public else "") + (
            " --allow-remove" if p.remove else ""
        )
        print(f"After review: --confirm {p.fingerprint}{flags}")


def kometa(p: Plan) -> None:
    print("Verified TMDB membership" + (" and order." if p.config.ordered else "."))
    if not p.target.public:
        print("Private list. Use export to feed a local text_file to Kometa.")
        return
    print(f"collections:\n  My Movies:\n    tmdb_list: {p.target.id}\n    sync_mode: sync")
    if p.config.ordered:
        print("    collection_order: custom")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="kometa-lists",
        description="Build movie lists for Kometa as local text files or TMDB lists.",
        epilog="This product uses the TMDB API but is not endorsed or certified by TMDB.",
        allow_abbrev=False,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="try three offline examples")
    for command, help_text in (
        ("validate", "check local inputs offline"),
        ("export", "write a local Kometa text_file from sources, without changing TMDB"),
        ("plan", "preview changes without writing"),
        ("verify", "check current membership and order"),
        ("apply", "apply a reviewed plan"),
    ):
        sub = commands.add_parser(command, help=help_text, allow_abbrev=False)
        sub.add_argument("config", type=Path)
        if command == "export":
            sub.add_argument(
                "-o", "--output", required=True, type=Path, help="destination text file"
            )
        if command == "apply":
            sub.add_argument("--confirm", required=True, metavar="PLAN_ID")
            sub.add_argument("--allow-public", action="store_true")
            sub.add_argument("--allow-remove", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "demo":
            print("Offline demo | synthetic movies | no TMDB requests")
            for name in ("mirror", "ordered", "merge"):
                show(plan(load_config(Path(__file__).parent / "examples" / f"{name}.json")))
            return 0
        config = load_config(args.config)
        if args.command == "validate":
            for source in config.sources:
                if isinstance(source, Path):
                    read_movies(source, config.demo)
            print("Local configuration and files valid. Remote lists not checked.")
            return 0
        if args.command == "export":
            api = TMDB() if any(isinstance(source, int) for source in config.sources) else None
            count = export_text(config, args.output, api)
            print(f"Exported {count} movies to {args.output}")
            return 0
        require(
            config.target is not None, "A TMDB target is required. Use export for a local file."
        )
        if config.demo:
            require(
                args.command == "plan", "Demo data is only available for validate, plan and export."
            )
            show(plan(config))
            return 0
        state = Path(os.getenv("KOMETA_LISTS_STATE", "state"))
        data = Path(os.getenv("KOMETA_LISTS_DATA", "data"))
        api = TMDB()
        if args.command == "apply":
            p = apply(
                config,
                api,
                state,
                data,
                args.confirm,
                allow_public=args.allow_public,
                allow_remove=args.allow_remove,
            )
            kometa(p)
        elif args.command == "verify":
            p = plan(config, api)
            verify(p, api, state)
            kometa(p)
        else:
            p = plan(config, api)
            managed = not p.target.ids or (state / str(p.target.id) / "managed.json").exists()
            show(p, managed=managed)
            if not managed:
                raise Problem("Unmanaged non-empty target. Restore state or select an empty list.")
            if (state / str(p.target.id) / "pending.json").exists():
                print("Interrupted run detected. Review the current target before resuming.")
            return 1 if p.replace else 0
        return 0
    except (Problem, OSError, ValueError) as error:
        print(
            f"Error: {error if isinstance(error, Problem) else 'Invalid input or inaccessible local storage.'}",
            file=sys.stderr,
        )
        return 1
