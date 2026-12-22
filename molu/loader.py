"""Load the code that registers tools, resources and prompts.

The decorators run when a module is imported, so loading means importing: first the
built-in tools, then every `.py` file in the plugins folder, by name. Files that start
with `_` are left for the others to import (`from plugins._helpers import ...`, whatever
the folder itself is called).

A plugin that fails to load stops the server. Skipping it would leave the client with
tools missing and nobody told why."""

import sys
import logging
import importlib
import traceback

from types import ModuleType, TracebackType
from typing import Final
from pathlib import Path

logger = logging.getLogger(__name__)

# The default: next to the `molu` package, wherever the server is started from
PLUGINS: Final = Path(__file__).resolve().parent.parent / "plugins"


class PluginError(Exception):
    """A plugin can't be loaded. The message names the file and shows the error."""


def load(folder: Path = PLUGINS) -> None:
    """Import the built-in tools and the plugins in `folder`. Call it once, before
    `registry.allow()`. Raises PluginError."""

    importlib.import_module("molu.tools")

    # Made by hand, so that `plugins` is always this folder: an installed package of
    # the same name would otherwise win
    package = ModuleType("plugins")
    package.__path__ = [str(folder)]
    sys.modules["plugins"] = package

    logger.info("plugins:  %s", folder)
    for path in sorted(folder.glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            importlib.import_module(f"plugins.{path.stem}")
        except (Exception, SystemExit) as e:
            raise PluginError(f"can't load {path}\n{_describe(e, folder)}") from e
        logger.info("plugin:   %s", path.name)


def _describe(e: BaseException, folder: Path) -> str:
    """The traceback, from the plugin's own code on."""

    def is_plugin(tb: TracebackType) -> bool:
        return Path(tb.tb_frame.f_code.co_filename).is_relative_to(folder)

    tb = e.__traceback__
    while tb is not None and not is_plugin(tb):
        tb = tb.tb_next
    return "".join(traceback.format_exception(type(e), e, tb)).rstrip()
