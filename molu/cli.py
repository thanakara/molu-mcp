"""The `molu` command: Streamable HTTP by default, stdio with --stdio."""

import os
import sys
import logging
import argparse

from typing import Final
from pathlib import Path
from collections.abc import Sequence

import uvicorn

from molu import loader, registry, settings, __version__, permissions
from molu.app import app
from molu.logging import setup_logging
from molu.transport import stdio as stdio_transport
from molu.transport.http import LOCAL_HOSTS

logger = logging.getLogger(__name__)

HOST: Final = "127.0.0.1"  # this machine only: molu has no authentication
PORT: Final = 8000


def _folder(value: str) -> Path:
    try:
        return settings.existing_folder(value)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def _file(value: str) -> Path:
    """`~` is expanded here: MCP clients start molu without a shell."""

    return Path(os.path.expanduser(value))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="molu",
        description="Serve your tools, resources and prompts over MCP.",
    )
    parser.add_argument(
        "--stdio",
        action="store_true",
        help="talk to one client over stdin/stdout instead of serving HTTP",
    )
    parser.add_argument(
        "--plugins",
        metavar="FOLDER",
        type=_folder,
        help="load your tools, resources and prompts from this folder instead of "
        + str(loader.PLUGINS).replace("%", "%%"),
    )
    parser.add_argument(
        "--allow",
        metavar="PERMISSION[=FOLDER]",
        action="append",
        help="turn on the tools that need this permission, e.g. shell, or "
        "read=./notes for one folder only; repeatable",
    )
    parser.add_argument(
        "--settings",
        metavar="FILE",
        type=_file,
        help="read `plugins` and `allow` from this TOML file; --plugins and --allow "
        "replace what it says",
    )
    parser.add_argument("--port", type=int, help=f"HTTP port, {PORT} by default")
    parser.add_argument(
        "--host",
        help=f"HTTP address to listen on, {HOST} by default; any other lets other "
        "machines use your tools, without a password",
    )
    parser.add_argument("--version", action="version", version=f"molu {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.stdio and (args.host is not None or args.port is not None):
        parser.error("--host and --port are for HTTP, not for --stdio")

    setup_logging()
    from_file = settings.Settings()
    if args.settings is not None:
        try:
            from_file = settings.read(args.settings)
        except settings.SettingsError as e:
            parser.error(str(e))
        logger.info("settings: %s", args.settings.absolute())
    plugins = args.plugins or from_file.plugins or loader.PLUGINS
    # replaced, not added to: what the command line allows is then all there is
    allow = from_file.allow or () if args.allow is None else args.allow

    try:
        if args.stdio:
            stdio_transport.run(plugins, allow)
        else:
            _serve_http(
                HOST if args.host is None else args.host,
                PORT if args.port is None else args.port,
                plugins,
                allow,
            )
    except permissions.InvalidPermissionError as e:
        in_file = args.allow is None and args.settings is not None
        parser.error(f"{args.settings}: allow: {e}" if in_file else str(e))
    except loader.PluginError as e:
        sys.exit(str(e))


def _serve_http(host: str, port: int, plugins: Path, allow: Sequence[str]) -> None:
    loader.load(plugins)
    registry.allow(allow)
    if host not in LOCAL_HOSTS:
        logger.warning(
            "listening on %s: anyone who can reach it can use your tools", host
        )
    uvicorn.run(app, host=host, port=port)
