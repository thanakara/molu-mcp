"""Entrypoint — Streamable HTTP by default, stdio with --stdio"""

import argparse
import multiprocessing

from molu.logging import setup_logging


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve molu.")
    parser.add_argument(
        "--stdio",
        action="store_true",
        help="talk to one client over stdin/stdout instead of serving HTTP",
    )
    args = parser.parse_args()

    setup_logging()
    multiprocessing.set_start_method(
        "spawn"
    )  # ensure subprocesses start clean on all platforms

    # Imported only when needed: every isolated tool call starts a process that
    # imports this file again, and should not load a whole server with it.
    if args.stdio:
        from molu.transport import stdio  # noqa: PLC0415

        stdio.run()
        return

    import uvicorn  # noqa: PLC0415

    uvicorn.run(
        "molu.app:app",
        host="127.0.0.1",  # this machine only: the tools have no authentication
        port=8000,
        reload=False,
    )


if __name__ == "__main__":
    main()
