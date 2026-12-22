"""Markdown notes in the `notes/` folder: search them, read them, write new ones.

    mkdir notes
    cp examples/plugins/notes.py plugins/
    uv run python serve.py --allow read=./notes --allow write=./notes

Shows permissions limited to a folder, a resource template and a prompt with several
messages. `read` and `write` also turn on the built-in file tools, for that folder."""

from pathlib import Path

from molu import Message, tool, prompt, resource

NOTES = Path("notes")


def _notes() -> dict[str, Path]:
    return {file.stem: file for file in sorted(NOTES.glob("*.md"))}


# molu checks every `Path` parameter against the allowed folders, also its default
@tool(needs="read", annotations={"readOnlyHint": True})
def search_notes(text: str, folder: Path = NOTES) -> list[str]:
    """Find the notes that contain a text, ignoring case.

    Args:
        text: The text to look for
        folder: The folder to search
    """

    return [
        file.stem
        for file in sorted(folder.glob("*.md"))
        if text.lower() in file.read_text(encoding="utf-8").lower()
    ]


@tool(needs="write", annotations={"destructiveHint": True, "idempotentHint": True})
def save_note(file: Path, text: str) -> str:
    """Create a note, or replace it if it exists.

    Args:
        file: Where to save it, for example notes/groceries.md
        text: The whole note, in Markdown
    """

    if file.suffix != ".md":
        raise ValueError("a note must be an .md file")
    file.write_text(text, encoding="utf-8")
    return f"Saved {file.stem}"


# Resources have no `needs`: these two are on as soon as this file is in plugins/
@resource("notes://")
def note_names() -> list[str]:
    """The names of all notes."""

    return list(_notes())


# Looking the name up, instead of building a path from it, keeps it inside the folder
@resource("notes://{name}", mime_type="text/markdown")
def note(name: str) -> str:
    """A note by name."""

    notes = _notes()
    if name not in notes:
        raise FileNotFoundError(f"no note called {name}")
    return notes[name].read_text(encoding="utf-8")


@prompt
def improve_note(name: str, goal: str = "shorter and clearer") -> list[Message]:
    """Rewrite one of the notes.

    Args:
        name: The note to rewrite
        goal: What the new version should be
    """

    return [
        Message("user", f"This is my note {name!r}:\n\n{note(name)}"),
        Message("assistant", "Got it. What should I change?"),
        Message("user", f"Make it {goal}. Keep every fact."),
    ]
