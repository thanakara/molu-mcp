"""What `--allow`, or `allow` in the settings file, grants: a permission, optionally
limited to folders.

    shell            the permission, without limits
    read=./notes     the permission, for files in this folder only; repeatable

The limit is checked on the arguments the model picks, before the tool runs. It is
not a sandbox: a tool that opens other files by itself is not stopped."""

from typing import Any
from pathlib import Path
from collections.abc import Iterable

# None: no limit
type Folders = tuple[Path, ...] | None


class InvalidPermissionError(ValueError):
    """An `--allow` value that can't be granted. The server must not start."""


def _parse_folder(spec: str, folder: str) -> Path:
    if not folder:
        raise InvalidPermissionError(f"{spec} names no folder")
    try:
        path = Path(folder).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        # not refused earlier: a folder's name may contain a comma
        hint = "; give each folder or permission separately" if "," in folder else ""
        raise InvalidPermissionError(f"{spec}: no such folder{hint}") from None
    if not path.is_dir():
        raise InvalidPermissionError(f"{spec}: not a folder")
    return path


def parse(specs: Iterable[str]) -> dict[str, Folders]:
    """Turn `--allow` values into {permission: folders}."""

    unlimited: set[str] = set()
    limited: dict[str, list[Path]] = {}
    for spec in specs:
        name, has_limit, folder = spec.partition("=")
        if "," in name:
            raise InvalidPermissionError(
                f"{spec}: name one permission at a time, as in --allow shell "
                '--allow read, or allow = ["shell", "read"] in a settings file'
            )
        if has_limit:
            limited.setdefault(name, []).append(_parse_folder(spec, folder))
        else:
            unlimited.add(name)

    if both := unlimited & limited.keys():
        name = min(both)
        raise InvalidPermissionError(
            f"{name} is allowed both with and without a folder; keep only one"
        )
    grants: dict[str, Folders] = dict.fromkeys(unlimited)
    return grants | {name: tuple(folders) for name, folders in limited.items()}


def check_path(value: Any, folders: Folders) -> Path:
    """`value` as a Path. With a limit, the path comes back resolved, so the tool
    opens the file that was checked. Raises PermissionError outside `folders`."""

    if not isinstance(value, str | Path):
        raise TypeError(f"a path must be a string, not {type(value).__name__}")
    path = Path(value)
    if folders is None:
        return path

    refused = PermissionError(
        f"{value} is outside the allowed folders: {', '.join(map(str, folders))}"
    )
    # Windows network paths: resolving one already contacts the other machine and
    # can send it the user's credentials
    drive = path.drive.lower()
    if drive.startswith("\\\\") and drive not in {f.drive.lower() for f in folders}:
        raise refused

    # resolve() follows symlinks and `..`, also if the file doesn't exist yet;
    # is_relative_to() compares whole folder names, not text
    resolved = path.resolve()
    if not any(resolved.is_relative_to(folder) for folder in folders):
        raise refused
    return resolved
