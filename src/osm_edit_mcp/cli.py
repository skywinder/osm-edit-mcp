"""Package entry point and local diagnostics."""

import argparse
import asyncio
import json
import sys

from ._version import __version__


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
    doctor = commands.add_parser(
        "doctor", help="report the active profile, services and next steps"
    )
    doctor.add_argument(
        "--strict",
        action="store_true",
        help="exit 1 for invalid discovery endpoints or unverified full-profile write access",
    )
    args = parser.parse_args(argv)
    if args.command == "doctor":
        from .edit_tools import get_edit_capabilities

        data = asyncio.run(get_edit_capabilities())["data"]
        print(json.dumps(data, ensure_ascii=False, indent=2))
        if args.strict and not data["checks_passed"]:
            raise SystemExit(1)


def main() -> None:
    """Keep help and version usable even when the server cannot start."""
    argv = sys.argv[1:]
    if argv in (
        ["--version"],
        ["-h"],
        ["--help"],
        ["doctor", "--help"],
        ["doctor", "-h"],
    ):
        run(argv)
        return

    from pydantic import ValidationError

    try:
        from .config import config
    except ValidationError as exc:
        # Pydantic's full errors may contain the input environment, including secrets.
        fields = {
            (
                str(error["loc"][0]).upper()
                if error["loc"]
                else "OSM API target and OSM_USE_DEV_API"
            )
            for error in exc.errors(include_input=False)
        }
        print(
            "Invalid configuration. Check " + ", ".join(sorted(fields)) + ".",
            file=sys.stderr,
        )
        raise SystemExit(2) from None
    except (OSError, ValueError) as exc:
        hint = (
            str(exc)
            if str(exc).startswith("OSM_EDIT_MCP_ENV_FILE ")
            else "Check OSM_EDIT_MCP_ENV_FILE."
        )
        print("Configuration error. " + hint, file=sys.stderr)
        raise SystemExit(2) from None

    if argv and argv[0] == "auth":
        from .oauth_cli import run as authenticate

        authenticate(argv[1:])
        return
    providers, issues = config.provider_checks()
    if issues:
        if argv in (["doctor"], ["doctor", "--strict"]):
            print(
                json.dumps(
                    {
                        "version": __version__,
                        "tool_profile": config.osm_tool_profile,
                        "checks_passed": False,
                        "providers": providers,
                        "provider_check": "configuration_only",
                        "next_steps": issues,
                    },
                    indent=2,
                )
            )
            if "--strict" in argv:
                raise SystemExit(1)
            return
        print(" ".join(issues), file=sys.stderr)
        raise SystemExit(2)
    from .server import main as serve

    serve()


if __name__ == "__main__":
    main()
