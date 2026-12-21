"""Decorator code runs when the module is imported, so importing here
triggers the decorators and populates the registry's `_STORE`"""

# ruff: noqa: F401

from molu.tools import (
    fetch,
    shell,
    filesystem,
)
