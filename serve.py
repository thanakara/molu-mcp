"""Entrypoint — Streamable HTTP by default, stdio with --stdio"""

import argparse
import multiprocessing

from molu import registry, permissions
from molu.logging import setup_logging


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
    multiprocessing.set_start_method(
        "spawn"
    )  # ensure subprocesses start clean on all platforms

    try:
        serve(stdio=args.stdio, allow=args.allow)
    except permissions.InvalidPermissionError as e:
        parser.error(str(e))


def serve(*, stdio: bool, allow: list[str]) -> None:
    # Imported only when needed: every isolated tool call starts a process that
    # imports this file again, and should not load a whole server with it.
    if stdio:
        from molu.transport import stdio as stdio_transport  # noqa: PLC0415

        stdio_transport.run(allow)
        return

    import uvicorn  # noqa: PLC0415

    from molu.app import app  # noqa: PLC0415

    registry.allow(allow)
    uvicorn.run(
        app,
        host="127.0.0.1",  # this machine only: the tools have no authentication
        port=8000,
        reload=False,
    )


if __name__ == "__main__":
    main()
