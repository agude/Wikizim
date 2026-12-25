"""Command-line interface for wikizim."""

import argparse
from collections.abc import Sequence

from wikizim import __version__


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for wiki."""
    parser = argparse.ArgumentParser(
        prog="wiki",
        description="A short description of wiki.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run wiki and return its exit status."""
    build_parser().parse_args(argv)
    return 0
