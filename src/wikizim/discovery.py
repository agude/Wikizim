"""Find a server on the local network.

This sends a UDP broadcast that only this project knows. mDNS would need multicast,
which does not reach a container on Docker's own network.

Anybody on the network can answer, so use this once and keep the result.

Docker passes a broadcast on to a container, but not the container's answer. So
the request contains the address of the client, and the server also sends its
answer there.
"""

import json
import secrets
import select
import socket
import sys
import time
from contextlib import suppress
from ipaddress import IPv4Address
from threading import Thread

# The usual port for HTTP, and the only one for broadcasts. A client has to know
# where to ask, but the answer contains the HTTP port, so only that one can change.
# It spells "WIKI" on a telephone keypad, and IANA has not assigned it.
PORT = 9454
SEARCH_SECONDS = 1.0
# A datagram can get lost, so ask again.
REPEAT_SECONDS = 0.4
MAX_DATAGRAM_BYTES = 1024


def find_servers(broadcast_port: int = PORT) -> list[str]:
    """Return the URL of each server that answers."""
    urls: dict[str, str] = {}
    sockets = _open_sockets()
    try:
        end = time.monotonic() + SEARCH_SECONDS
        next_request = 0.0
        while (now := time.monotonic()) < end:
            if now >= next_request:
                for client in sockets:
                    _ask(client, broadcast_port)
                next_request = now + REPEAT_SECONDS
            for client in select.select(sockets, [], [], min(next_request, end) - now)[0]:
                try:
                    content, (host, _) = client.recvfrom(MAX_DATAGRAM_BYTES)
                    answer = json.loads(content)
                    server_id, url = str(answer["id"]), f"http://{host}:{answer['port']:d}"
                except (OSError, ValueError, KeyError, TypeError):
                    # Windows reports here that nothing listens at the port.
                    continue
                # One server can answer at several addresses. The loopback address
                # is the one that never changes.
                if server_id not in urls or host.startswith("127."):
                    urls[server_id] = url
    finally:
        for client in sockets:
            client.close()
    return sorted(urls.values())


def answer_searches(host: str, http_port: int, broadcast_port: int = PORT) -> None:
    """Answer broadcasts in the background, for as long as the process runs."""
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        server.bind((host, broadcast_port))
    except OSError as error:
        server.close()
        print(f"wiki: warning: cannot answer broadcasts of clients: {error}", file=sys.stderr)
        return
    answer = json.dumps({"id": secrets.token_hex(8), "port": http_port}).encode()
    Thread(target=_answer_all, args=(server, answer), daemon=True).start()


def _answer_all(server: socket.socket, answer: bytes) -> None:
    while True:
        # Anything can arrive here, and none of it may end the thread.
        with suppress(Exception):
            content, sender = server.recvfrom(MAX_DATAGRAM_BYTES)
            request = json.loads(content)
            if request["wikizim"] != "discover":
                continue
            server.sendto(answer, sender)
            host, port = request["reply_to"]
            # Send nothing to the internet for somebody else.
            if IPv4Address(host).is_private:
                server.sendto(answer, (host, port))


def _open_sockets() -> list[socket.socket]:
    """Open a socket for each network, because a broadcast goes to only one."""
    sockets = []
    for address in _own_addresses():
        client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            client.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            client.bind((address, 0))
        except OSError:
            client.close()
        else:
            sockets.append(client)
    return sockets


def _own_addresses() -> set[str]:
    addresses = {_network_address()}
    # Elsewhere, the name of the machine often leads only to a loopback address, and
    # macOS can take half a minute to look it up.
    if sys.platform == "win32":
        with suppress(OSError):
            found = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
            addresses |= {str(entry[4][0]) for entry in found}
    return {address for address in addresses if address[:4] != "127."} | {"127.0.0.1"}


def _network_address() -> str:
    """Return the address of this machine on the network that leads to others."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            # This sends nothing. It only chooses the address to send from.
            probe.connect(("192.0.2.1", 9))
        except OSError:
            return "127.0.0.1"
        address: str = probe.getsockname()[0]
    return address


def _ask(client: socket.socket, port: int) -> None:
    own_address = client.getsockname()
    request = json.dumps({"wikizim": "discover", "reply_to": own_address}).encode()
    target = "127.0.0.1" if own_address[0] == "127.0.0.1" else "255.255.255.255"
    with suppress(OSError):
        client.sendto(request, (target, port))
