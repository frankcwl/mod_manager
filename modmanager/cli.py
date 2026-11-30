"""Command-line interface for the Steam mod-manager prototype."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .interactive import is_interactive_terminal, run_interactive
from .rules import (
    InstallRule,
    InstallRuleError,
    install_rules_path,
    load_install_rules,
)
from .steam import (
    SteamApp,
    SteamInstallation,
    SteamNotFoundError,
    discover_steam,
    format_timestamp,
    human_size,
    select_apps,
)
from .table import render_table


def _library_label(app: SteamApp, root: Path) -> str:
    try:
        same = app.library_path.resolve(strict=False) == root.resolve(strict=False)
    except OSError:
        same = app.library_path == root
    return "default" if same else str(app.library_path)


def _counts(installation: SteamInstallation, shown: Sequence[SteamApp]) -> dict[str, int]:
    installed = [app for app in installation.apps if app.is_fully_installed]
    shown_ids = {app.appid for app in shown}
    hidden_tools = [
        app
        for app in installed
        if app.is_tool and app.appid not in shown_ids
    ]
    hidden_incomplete = [
        app
        for app in installation.apps
        if not app.is_fully_installed and app.appid not in shown_ids
    ]
    return {
        "shown": len(shown),
        "installed_total": len(installed),
        "tools_hidden": len(hidden_tools),
        "incomplete_hidden": len(hidden_incomplete),
    }


def _list_payload(
    installation: SteamInstallation,
    shown: Sequence[SteamApp],
    counts: dict[str, int],
) -> dict[str, object]:
    return {
        "steam_root": str(installation.root),
        "libraries": [library.to_dict() for library in installation.libraries],
        "apps": [app.to_dict() for app in shown],
        "counts": counts,
    }


def _print_list(
    installation: SteamInstallation,
    shown: Sequence[SteamApp],
    counts: dict[str, int],
    *,
    show_status: bool,
    include_tools: bool,
) -> None:
    print(f"Steam root: {installation.root}")
    print(f"Libraries:  {len(installation.libraries)}")
    print()

    if not shown:
        print("No matching installed games found.")
        return

    headers = ["APP ID", "NAME", "SIZE", "LAST PLAYED", "LIBRARY"]
    right_aligned = {0, 2}
    max_widths: dict[int, int] = {1: 48, 3: 10, 4: 36}
    if show_status:
        headers.append("STATUS")
        max_widths[5] = 16

    rows: list[list[str]] = []
    for app in shown:
        row = [
            str(app.appid),
            app.name,
            human_size(app.size_on_disk),
            format_timestamp(app.last_played) or "—",
            _library_label(app, installation.root),
        ]
        if show_status:
            row.append(app.status)
        rows.append(row)

    print(render_table(headers, rows, right_aligned, max_widths))
    print()

    noun = "app" if include_tools else "game"
    if counts["shown"] != 1:
        noun += "s"
    summary = f"{counts['shown']} {noun} shown"
    details: list[str] = []
    if counts["tools_hidden"]:
        count = counts["tools_hidden"]
        details.append(
            f"{count} tool{'s' if count != 1 else ''} hidden; "
            f"use --include-tools to show them"
        )
    if counts["incomplete_hidden"]:
        count = counts["incomplete_hidden"]
        details.append(
            f"{count} incomplete app{'s' if count != 1 else ''} hidden; "
            f"use --include-incomplete to show them"
        )
    if details:
        summary += " (" + "; ".join(details) + ")"
    print(summary + ".")


def _print_libraries(installation: SteamInstallation) -> None:
    print(f"Steam root: {installation.root}")
    print()
    rows = [
        [
            str(library.path),
            "yes" if library.exists else "missing",
            str(library.manifest_count),
        ]
        for library in installation.libraries
    ]
    print(
        render_table(
            ["LIBRARY PATH", "EXISTS", "MANIFESTS"],
            rows,
            right_aligned={2},
            max_widths={0: 72},
        )
    )


def _print_rules(rules_path: Path, rules: dict[int, InstallRule]) -> None:
    print(f"Rules file: {rules_path}")
    print()
    if not rules:
        print("No install rules configured.")
        return
    rows = [
        [
            str(rule.appid),
            rule.display_name,
            rule.game_domain,
            rule.relative_target,
        ]
        for rule in sorted(rules.values(), key=lambda item: item.appid)
    ]
    print(
        render_table(
            ["APP ID", "GAME", "NEXUS DOMAIN", "TARGET"],
            rows,
            right_aligned={0},
            max_widths={1: 34, 2: 32, 3: 46},
        )
    )
    print()
    print(f"{len(rules)} rule{'s' if len(rules) != 1 else ''} loaded.")


def _json_payload(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="modmanager",
        description=(
            "Inspect Steam libraries and installed games on Linux. Run without "
            "arguments in a terminal for the interactive menu."
        ),
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=("interactive", "list", "libraries", "rules"),
        default=None,
        help=(
            "interactive menu (default in a TTY), list installed games, "
            "show discovered Steam libraries, or show install rules"
        ),
    )
    parser.add_argument(
        "--steam-root",
        metavar="PATH",
        help="Steam installation directory (default: auto-detect)",
    )
    parser.add_argument(
        "--library",
        action="append",
        default=[],
        metavar="PATH",
        help="add a Steam library folder not listed in libraryfolders.vdf (repeatable)",
    )
    parser.add_argument(
        "--include-tools",
        action="store_true",
        help="include runtimes, Proton builds and redistributables",
    )
    parser.add_argument(
        "--include-incomplete",
        action="store_true",
        help="include apps that are not fully installed",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="include tools and incomplete apps (same as both include flags)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit machine-readable JSON",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    include_tools = args.include_tools or args.all
    include_incomplete = args.include_incomplete or args.all

    command = args.command
    if command is None:
        if args.json:
            command = "list"
        else:
            command = "interactive" if is_interactive_terminal() else "list"

    if command == "interactive":
        if args.json:
            parser.error("--json cannot be used with the interactive command")
        return run_interactive(
            steam_root=args.steam_root,
            extra_libraries=args.library,
            include_tools=include_tools,
            include_incomplete=include_incomplete,
        )

    if command == "rules":
        try:
            rules_path = install_rules_path()
            rules = load_install_rules()
        except InstallRuleError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if args.json:
            _json_payload(
                {
                    "path": str(rules_path),
                    "rules": [
                        rule.to_dict()
                        for rule in sorted(
                            rules.values(),
                            key=lambda item: item.appid,
                        )
                    ],
                }
            )
        else:
            _print_rules(rules_path, rules)
        return 0

    try:
        installation = discover_steam(args.steam_root, args.library)
    except SteamNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    for warning in installation.warnings:
        print(f"warning: {warning}", file=sys.stderr)

    if command == "libraries":
        if args.json:
            _json_payload(
                {
                    "steam_root": str(installation.root),
                    "libraries": [
                        library.to_dict() for library in installation.libraries
                    ],
                }
            )
        else:
            _print_libraries(installation)
        return 0

    shown = select_apps(
        installation.apps,
        include_tools=include_tools,
        include_incomplete=include_incomplete,
    )
    counts = _counts(installation, shown)
    if args.json:
        _json_payload(_list_payload(installation, shown, counts))
    else:
        _print_list(
            installation,
            shown,
            counts,
            show_status=include_incomplete,
            include_tools=include_tools,
        )
    return 0
