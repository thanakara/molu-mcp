"""Entrypoint — Streamable HTTP by default, stdio with --stdio"""

import sys
import argparse

import uvicorn

from molu import loader, registry, permissions
from molu.app import app
from molu.logging import setup_logging
from molu.transport import stdio as stdio_transport


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve molu.")
    parser.add_argument(
        "--stdio",
        action="store_true",
        help="talk to one client over stdin/stdout instead of serving HTTP",
    )
    parser.add_argument(
        "--allow",
        metavar="PERMISSION[=FOLDER]",
        action="append",
        default=[],
        help="turn on the tools that need this permission, e.g. shell, or "
        "read=./notes for one folder only; repeatable",
    )
    args = parser.parse_args()

    setup_logging()
    try:
        serve(stdio=args.stdio, allow=args.allow)
    except permissions.InvalidPermissionError as e:
        parser.error(str(e))
    except loader.PluginError as e:
        sys.exit(str(e))


def serve(*, stdio: bool, allow: list[str]) -> None:
    if stdio:
        stdio_transport.run(allow)
        return

    loader.load()
    registry.allow(allow)
    uvicorn.run(
        app,
        host="127.0.0.1",  # this machine only: the tools have no authentication
        port=8000,
        reload=False,
    )


if __name__ == "__main__":
    main()
