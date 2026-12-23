"""The settings file. How it combines with the options is covered in test_cli.py."""

import sys
import subprocess

from pathlib import Path

import pytest

from molu import settings, permissions

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def project(tmp_path):
    folder = tmp_path.resolve() / "project"
    for name in ("mcp", "notes"):
        (folder / name).mkdir(parents=True)
    return folder


def read(project, text, **options):
    file = project / "molu.toml"
    file.write_text(text, **{"encoding": "utf-8"} | options)
    return settings.read(file)


def test_relative_folders_start_at_the_file(project, monkeypatch):
    monkeypatch.chdir(project / "notes")
    (project / "molu.toml").write_text(
        'plugins = "mcp"\nallow = ["shell", "read=notes"]'
    )

    for file in (project / "molu.toml", Path("../molu.toml")):
        found = settings.read(file)
        assert found.plugins == project / "mcp"
        assert permissions.parse(found.allow) == {
            "shell": None,
            "read": (project / "notes",),
        }


def test_full_and_home_folders(project, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    full = (project / "notes").as_posix()

    found = read(project, f'plugins = "{full}"\nallow = ["read={full}"]')
    assert found.plugins == project / "notes"
    assert permissions.parse(found.allow) == {"read": (project / "notes",)}

    found = read(project, 'plugins = "~/project/mcp"\nallow = ["read=~/project/notes"]')
    assert found.plugins == project / "mcp"
    assert permissions.parse(found.allow) == {"read": (project / "notes",)}


def test_settings_that_are_left_out(project):
    assert read(project, "") == settings.Settings(plugins=None, allow=None)
    assert read(project, "allow = []") == settings.Settings(allow=())


def test_a_file_written_by_powershell(project):
    found = read(project, 'allow = ["shell"]\n', encoding="utf-8-sig", newline="\r\n")
    assert found.allow == ("shell",)


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("alow = []\nport = 1", "unknown setting: alow, port (the settings are: "),
        ("[molu]\nallow = []", "unknown setting: molu "),
        ("plugins = 5", "plugins must be a folder"),
        ('plugins = ""', "plugins: names no folder"),
        ('plugins = "missing"', "plugins: no such folder: missing"),
        ('plugins = "molu.toml"', "plugins: not a folder: molu.toml"),
        ('allow = "shell"', "allow must be a list"),
        ('allow = ["shell", 5]', "allow must be a list"),
        ("allow = [shell]", "not valid TOML: Invalid value (at line 1"),
        (r'plugins = "C:\Users\me"', "write / instead of \\"),
    ],
)
def test_mistakes_name_the_file(project, text, error):
    with pytest.raises(settings.SettingsError) as raised:
        read(project, text)
    assert str(raised.value).startswith(f"{project / 'molu.toml'}: ")
    assert error in str(raised.value)


def test_files_that_cannot_be_read(project):
    with pytest.raises(settings.SettingsError, match="not UTF-8 text"):
        read(project, "allow = []", encoding="utf-16")
    for missing in (project / "missing.toml", project, Path("")):
        with pytest.raises(settings.SettingsError, match="no such file"):
            settings.read(missing)


@pytest.mark.parametrize("spec", ["read=", "read=missing", "shell,read"])
def test_wrong_permissions_are_left_to_permissions(project, spec):
    with pytest.raises(permissions.InvalidPermissionError):
        permissions.parse(read(project, f'allow = ["{spec}"]').allow)


### The real process
def serve(project, *argv):
    return subprocess.run(
        [sys.executable, "-m", "molu", "--stdio", "--settings", project / "molu.toml"]
        + [*argv],
        cwd=ROOT,
        input=b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n',
        capture_output=True,
        timeout=20,
        check=False,
    )


@pytest.mark.slow
def test_settings_end_to_end(project):
    (project / "mcp" / "a.py").write_text(
        "from molu import tool\n@tool(needs='mine')\ndef a() -> str: return ''\n"
    )
    (project / "molu.toml").write_text(
        'plugins = "mcp"\nallow = ["mine", "read=notes"]'
    )

    done = serve(project)
    assert done.returncode == 0
    assert b'"name":"a"' in done.stdout
    log = done.stderr.decode("utf-8")
    assert f"settings: {project / 'molu.toml'}" in log
    assert f"readfile (needs read, only in {project / 'notes'})" in log

    done = serve(project, "--allow", "read")
    assert b'"name":"a"' not in done.stdout
    assert b"readfile (needs read)" in done.stderr


@pytest.mark.slow
def test_a_wrong_permission_in_the_file_names_the_file(project):
    (project / "molu.toml").write_text('allow = ["shel"]')
    done = serve(project)
    assert done.returncode == 2
    assert done.stdout == b""
    error = f"{project / 'molu.toml'}: allow: unknown permission: shel"
    assert error in done.stderr.decode("utf-8")

    done = serve(project, "--allow", "shel")  # not the file's mistake
    assert b"error: unknown permission: shel" in done.stderr
