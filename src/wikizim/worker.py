"""Run one command for the server, in a process of its own.

The server can stop a process that takes too long, such as one that a regular
expression keeps busy, and it survives one that crashes in libzim.
"""

import argparse
import json
import sys

from wikizim import render
from wikizim.cli import run_command, run_here
from wikizim.models import UsageError


def _run(options: argparse.Namespace) -> int:
    # A client must not learn which files the server has.
    if options.zim:
        raise UsageError("A server reads only its own archive, so it does not take --zim.")
    return run_here(options)


if __name__ == "__main__":
    # The client can be on Windows. What is safe there is safe everywhere.
    render.UNSAFE = render.UNSAFE_ON_WINDOWS
    raise SystemExit(run_command(json.load(sys.stdin.buffer), _run))
