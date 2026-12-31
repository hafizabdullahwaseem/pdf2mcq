"""Errors the user can act on (bad file, blocked address, unreadable page...)."""


class SourceError(Exception):
    """Base class for every problem with an input source. The message is safe to show to the user."""
