"""Errors raised by every Repository implementation (the in-memory stub and the database).

Kept in their own module so the stub, the database repository and api/deps.py
can all import them without importing each other.
"""


class UnknownProject(LookupError):
    """No project with this id."""


class UnknownOption(LookupError):
    """No option with this id. Inputs and runs can only be saved to an existing option."""


class UnknownDocument(LookupError):
    """No document with this id."""


class OptionNameTaken(ValueError):
    """A project already has an option with this name."""
