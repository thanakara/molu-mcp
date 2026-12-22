"""An example plugin. Change it, or delete it and add your own files next to it."""

import random

from molu import tool, prompt, resource


@tool
def roll_dice(sides: int, count: int = 1) -> list[int]:
    """Roll one or more dice.

    Args:
        sides: Number of sides on each die
        count: How many dice to roll, at most 100
    """

    if not 1 <= count <= 100:
        raise ValueError("count must be between 1 and 100")
    return [random.randint(1, sides) for _ in range(count)]


@resource("dice://rules")
def rules() -> str:
    """The rules of the dice game."""

    return "Each player rolls two six-sided dice. The highest total wins."


@prompt
def play(player: str) -> str:
    """Start a dice game."""

    return f"Read dice://rules, then play one round against {player}."
