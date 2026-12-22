"""The `molu` command: Streamable HTTP by default, stdio with --stdio."""

import sys
import logging
import argparse

from typing import Final
from pathlib import Path
from collections.abc import Sequence

import uvicorn

from molu import loader, registry, __version__, permissions
from molu.app import app
from molu.logging import setup_logging
from molu.transport import stdio as stdio_transport
from molu.transport.http import LOCAL_HOSTS

logger = logging.getLogger(__name__)

HOST: Final = "127.0.0.1"  # this machine only: molu has no authentication
PORT: Final = 8000


def _folder(value: str) -> Path:
    """An existing folder, as a full path. An empty value is refused: it would mean the
    current folder, and is more likely a shell variable that isn't set."""

    if not value:
        raise argparse.ArgumentTypeError("names no folder")
    try:
        path = Path(value).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise argparse.ArgumentTypeError(f"no such folder: {value}") from None
    if not path.is_dir():
        raise argparse.ArgumentTypeError(f"not a folder: {value}")
    return path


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
        default=loader.PLUGINS,
        help="load your tools, resources and prompts from this folder instead of "
        "%(default)s",
    )
    parser.add_argument(
        "--allow",
        metavar="PERMISSION[=FOLDER]",
        action="append",
        default=[],
        help="turn on the tools that need this permission, e.g. shell, or "
        "read=./notes for one folder only; repeatable",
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
    try:
        if args.stdio:
            stdio_transport.run(args.plugins, args.allow)
        else:
            _serve_http(
                HOST if args.host is None else args.host,
                PORT if args.port is None else args.port,
                args.plugins,
                args.allow,
            )
    except permissions.InvalidPermissionError as e:
        parser.error(str(e))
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
