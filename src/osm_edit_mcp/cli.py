"""Local diagnostics for the installed MCP package."""

import argparse
import asyncio
import json

from ._version import __version__
from .edit_tools import get_edit_capabilities


def run(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(
        prog="osm-edit-mcp",
        description="Run with no arguments for MCP stdio. Use auth for OSM OAuth.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(
        dest="command", required=True, metavar="{auth,doctor}"
    )
    commands.add_parser("auth", help="authorize an OSM account in the OS keyring")
    commands.add_parser(
        "doctor", help="check the configured OSM API, OAuth and Valhalla"
    )
    args = parser.parse_args(argv)
    if args.command == "doctor":
        data = asyncio.run(get_edit_capabilities())["data"]
        print(json.dumps(data, ensure_ascii=False, indent=2))
