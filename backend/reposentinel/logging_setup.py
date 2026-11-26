"""Logging configuration, kept separate from the agent's event trace."""

import logging


def configure_logging(level: str = "INFO") -> None:
    """Install one consistent log format.

    The trace records what the agent decided. Logs are for operators debugging the process,
    so they go to stderr and never mix with a transcript on stdout.
    """
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    # Only our own loggers follow the setting. HTTP libraries log every request at INFO.
    logging.getLogger("reposentinel").setLevel(level.upper())
