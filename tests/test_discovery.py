"""Tests for finding a server on the local network."""

import json
import socket
import time
from pathlib import Path

import pytest

from wikizim import discovery
from wikizim.cli import ARCHIVE_VARIABLE, SERVER_VARIABLE, main
from wikizim.models import WikiError
from wikizim.remote import Reply, UnreachableError

URL = "http://192.168.1.5:9454"


@pytest.fixture
def udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


@pytest.fixture
def server_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.delenv(ARCHIVE_VARIABLE, raising=False)
    monkeypatch.delenv(SERVER_VARIABLE)
    return tmp_path / "wikizim" / "server"


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the servers. Return the addresses that commands go to."""
    asked: list[str] = []

    def run(server: str, arguments: list[str]) -> Reply:
        asked.append(server)
        return Reply(3, "", "{}\n") if "missing" in arguments else Reply(0, "answer\n", "")

    monkeypatch.setattr("wikizim.remote.run", run)
    return asked


def found(monkeypatch: pytest.MonkeyPatch, *urls: str) -> None:
    monkeypatch.setattr(discovery, "find_servers", lambda: list(urls))


def test_server_on_this_machine_is_found_once(udp_port: int) -> None:
    discovery.answer_searches("127.0.0.1", 9000, udp_port)
    assert discovery.find_servers(udp_port) == ["http://127.0.0.1:9000"]


def test_search_ends_when_nothing_answers(udp_port: int) -> None:
    started = time.monotonic()
    assert discovery.find_servers(udp_port) == []
    assert time.monotonic() - started < discovery.SEARCH_SECONDS + 1


@pytest.mark.parametrize(
    "content",
    [
        b"x" * (discovery.MAX_DATAGRAM_BYTES + 1),
        b"[]",
        b'{"wikizim": "discover", "reply_to": ["127.0.0.1", "53"]}',
        b'{"wikizim": "discover", "reply_to": ["example.org", 50000]}',
    ],
    ids=["too long", "a list", "a bad port", "a name"],
)
def test_server_survives_any_datagram(udp_port: int, content: bytes) -> None:
    discovery.answer_searches("127.0.0.1", 9000, udp_port)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.sendto(content, ("127.0.0.1", udp_port))
    assert discovery.find_servers(udp_port) == ["http://127.0.0.1:9000"]


@pytest.mark.parametrize(("address", "answers"), [("192.168.1.7", 2), ("8.8.8.8", 1)])
def test_server_sends_nothing_to_the_internet(
    monkeypatch: pytest.MonkeyPatch, address: str, answers: int
) -> None:
    request = json.dumps({"wikizim": "discover", "reply_to": [address, 50000]}).encode()
    sent: list[object] = []

    class Server:
        requests = iter([request])

        def recvfrom(self, _: int) -> tuple[bytes, tuple[str, int]]:
            for content in self.requests:
                return content, ("172.18.0.1", 40000)
            raise SystemExit

        def sendto(self, _: bytes, target: object) -> None:
            sent.append(target)

    with pytest.raises(SystemExit):
        discovery._answer_all(Server(), b"")  # type: ignore[arg-type]
    assert sent == [("172.18.0.1", 40000), (address, 50000)][:answers]


def test_port_in_use_is_a_warning(capsys: pytest.CaptureFixture[str]) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            other.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        other.bind(("127.0.0.1", 0))
        discovery.answer_searches("127.0.0.1", 9000, other.getsockname()[1])
    assert "cannot answer broadcasts" in capsys.readouterr().err


def test_discover_saves_the_server_for_later_commands(
    server_file: Path,
    answers: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    found(monkeypatch, URL)
    assert main(["discover", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"server": URL, "saved_in": str(server_file)}

    found(monkeypatch)
    assert main(["info"]) == 0
    assert answers == [URL]
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("answer\n", "")

    monkeypatch.setenv(SERVER_VARIABLE, "http://other:9454")
    assert main(["info"]) == 0
    assert answers[1:] == ["http://other:9454"]

    capsys.readouterr()
    found(monkeypatch, URL)
    assert main(["discover"]) == 0
    assert f"{SERVER_VARIABLE} is set" in capsys.readouterr().err


def test_command_without_an_archive_finds_a_server(
    server_file: Path,
    answers: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    found(monkeypatch, URL)
    assert main(["info"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "answer\n"
    assert URL in captured.err
    assert server_file.read_text(encoding="utf-8").strip() == URL


@pytest.mark.parametrize("variable", [ARCHIVE_VARIABLE, SERVER_VARIABLE])
def test_no_search_with_an_archive_or_when_switched_off(
    server_file: Path,
    archive_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
) -> None:
    def fail() -> list[str]:
        raise AssertionError("searched")

    monkeypatch.setattr(discovery, "find_servers", fail)
    monkeypatch.setenv(variable, str(archive_path) if variable == ARCHIVE_VARIABLE else "off")
    assert main(["info"]) == (0 if variable == ARCHIVE_VARIABLE else 2)


@pytest.mark.parametrize("urls", [[], [URL, "http://192.168.1.6:9454"]])
def test_no_server_or_several_is_an_error(
    server_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    urls: list[str],
) -> None:
    found(monkeypatch, *urls)
    assert main(["discover"]) == 1
    error = capsys.readouterr().err
    assert all(url in error for url in urls)
    assert main(["info"]) == 2
    error = capsys.readouterr().err
    assert "No archive" in error
    assert all(url in error for url in urls)
    assert not server_file.exists()


def test_saved_server_is_not_replaced_by_a_stranger(
    server_file: Path,
    archive_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def unreachable(*_: object, **__: object) -> Reply:
        raise UnreachableError("Cannot reach the server.")

    server_file.parent.mkdir()
    server_file.write_text(URL, encoding="utf-8")
    found(monkeypatch, "http://10.0.0.66:9454")
    monkeypatch.setattr("wikizim.remote.run", unreachable)
    assert main(["info"]) == 2
    assert "with 'wiki discover'" in capsys.readouterr().err
    monkeypatch.setenv(ARCHIVE_VARIABLE, str(archive_path))
    assert main(["info"]) == 0
    assert "with 'wiki discover'" in capsys.readouterr().err
    assert server_file.read_text(encoding="utf-8") == URL


def test_server_that_cannot_be_saved_is_an_error(
    server_file: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server_file.parent.write_text("a file in the place of the directory", encoding="utf-8")
    found(monkeypatch, URL)
    assert main(["discover"]) == WikiError.exit_code
    assert URL in capsys.readouterr().err
