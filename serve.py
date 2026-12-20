"""Entrypoint — uvicorn"""

import multiprocessing

import uvicorn

from molu.logging import setup_logging

if __name__ == "__main__":
    setup_logging()
    multiprocessing.set_start_method(
        "spawn"
    )  # ensure subprocesses start clean on all platforms
    uvicorn.run(
        "molu.app:app",
        host="0.0.0.0",
        port=8000,
        reload=False,
    )
