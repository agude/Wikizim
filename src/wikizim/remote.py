"""Send wiki commands to a server that `wiki serve` runs."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from urllib.parse import urlsplit

from wikizim.models import UsageError, WikiError

RUN_PATH = "/v1/run"
# Short, because a command away from the server's network waits this long
# before it uses a local archive.
CONNECT_SECONDS = 3
# Longer than the server lets a command wait and run.
ANSWER_SECONDS = 60


@dataclass(frozen=True)
class Reply:
    """What a command printed, and its exit status."""

    exit_code: int
    stdout: str
    stderr: str


class UnreachableError(Exception):
    """No server answered, so a local archive can answer instead."""


def run(server: str, arguments: Sequence[str]) -> Reply:
    """Run a command on the server."""
    connection, path = _connection(server)
    body = json.dumps({"arguments": list(arguments)})
    try:
        connection.connect()
        connection.sock.settimeout(ANSWER_SECONDS)
        connection.request("POST", path, body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        content = response.read()
    except OSError as error:
        reason = str(error) or type(error).__name__
        raise UnreachableError(f"Cannot reach the server {server} ({reason}).") from error
    except HTTPException as error:
        raise WikiError(f"{server} did not answer like a wikizim server.") from error
    finally:
        connection.close()

    # Something answered, so this is a wrong address and not a missing network.
    if response.status != 200:
        raise WikiError(
            f"{server} answered with HTTP status {response.status}. Is it a wikizim server?"
        )
    try:
        reply = json.loads(content)
        return Reply(int(reply["exit_code"]), str(reply["stdout"]), str(reply["stderr"]))
    except (ValueError, KeyError, TypeError) as error:
        raise WikiError(f"{server} did not answer like a wikizim server.") from error


def _connection(server: str) -> tuple[HTTPConnection, str]:
    try:
        url = urlsplit(server)
        host, port = url.hostname, url.port
    except ValueError:
        host = None
    if not host or url.scheme not in ("http", "https"):
        raise UsageError(f"The server must be a URL such as http://server:9454, not {server!r}.")
    kind = HTTPSConnection if url.scheme == "https" else HTTPConnection
    return kind(host, port, timeout=CONNECT_SECONDS), url.path.rstrip("/") + RUN_PATH
