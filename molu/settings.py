"""The settings file: what you would otherwise repeat on the command line.

    plugins = "mcp"
    allow = ["shell", "read=./notes"]

It is only read when `--settings` names it, never found by itself: a server started in
someone else's folder would otherwise run the code and grant the permissions that the
folder asks for. Relative folders in it start at the file, not where the server runs."""

import tomllib

from typing import Any, Final
from pathlib import Path
from dataclasses import dataclass

_KNOWN: Final = ("plugins", "allow")


class SettingsError(ValueError):
    """The settings can't be used. The message names the file."""


@dataclass(frozen=True, kw_only=True)
class Settings:
    """None: not in the file."""

    plugins: Path | None = None
    allow: tuple[str, ...] | None = None


def existing_folder(value: str, base: Path = Path()) -> Path:
    """An existing folder, as a full path. Raises ValueError. An empty value is refused:
    it would mean the current folder, and is more likely a variable that isn't set."""

    if not value:
        raise ValueError("names no folder")
    try:
        path = (base / Path(value).expanduser()).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise ValueError(f"no such folder: {value}") from None
    if not path.is_dir():
        raise ValueError(f"not a folder: {value}")
    return path


def read(file: Path) -> Settings:
    """Read a settings file. Raises SettingsError, also for a setting that doesn't
    exist: a typo must not leave a tool on or off without a word."""

    try:
        return _parse(_load(file), file.absolute().parent)
    except ValueError as e:
        raise SettingsError(f"{file}: {e}") from None


def _load(file: Path) -> dict[str, Any]:
    if not file.is_file():
        raise ValueError("no such file")
    try:
        text = file.read_text(encoding="utf-8-sig")  # PowerShell may add a BOM
    except UnicodeDecodeError:
        raise ValueError("not UTF-8 text") from None
    except OSError as e:
        raise ValueError(f"can't read it: {e.strerror}") from None
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        hint = "; in Windows paths, write / instead of \\" if "\\" in text else ""
        raise ValueError(f"not valid TOML: {e}{hint}") from None


def _parse(values: dict[str, Any], base: Path) -> Settings:
    if unknown := values.keys() - set(_KNOWN):
        raise ValueError(
            f"unknown setting: {', '.join(sorted(unknown))} "
            f"(the settings are: {', '.join(_KNOWN)})"
        )

    plugins = values.get("plugins")
    if plugins is not None:
        if not isinstance(plugins, str):
            raise ValueError('plugins must be a folder, such as "mcp"')
        try:
            plugins = existing_folder(plugins, base)
        except ValueError as e:
            raise ValueError(f"plugins: {e}") from None

    allow = values.get("allow")
    if allow is not None:
        if not isinstance(allow, list) or not all(isinstance(a, str) for a in allow):
            raise ValueError('allow must be a list, such as ["shell", "read=./notes"]')
        allow = tuple(_from_base(spec, base) for spec in allow)

    return Settings(plugins=plugins, allow=allow)


def _from_base(spec: str, base: Path) -> str:
    """`read=notes` with the folder's full path. `permissions` checks the rest."""

    name, _, folder = spec.partition("=")
    if not folder:
        return spec
    try:
        return f"{name}={base / Path(folder).expanduser()}"
    except RuntimeError:  # ~someone, who doesn't exist
        return spec
