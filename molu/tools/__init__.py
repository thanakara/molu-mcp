"""Decorator code runs when the module is imported, so importing here
triggers the decorators and populates _TOOL_REGISTTRY state"""

# ruff: noqa: F401

from molu.tools import (
    fetch,
    shell,
    filesystem,
)
