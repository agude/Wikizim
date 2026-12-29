"""Tests for the wiki command as a client of a server."""

import json
import re
import socket
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import uvicorn

from wikizim.cli import ARCHIVE_VARIABLE, SERVER_VARIABLE, main
from wikizim.server import HTTP_OPTIONS, Workers, build_server


@pytest.fixture(scope="module")
def server_url(archive_path: Path) -> Iterator[str]:
    app = build_server(Workers(str(archive_path))).streamable_http_app(**HTTP_OPTIONS)
    with socket.create_server(("127.0.0.1", 0)) as listener:
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(target=server.run, args=([listener],))
        thread.start()
        while not server.started:
            assert thread.is_alive()
            time.sleep(0.01)
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        server.should_exit = True
        thread.join()


@pytest.fixture
def unreachable_url() -> str:
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
    return f"http://127.0.0.1:{port}"


@pytest.mark.parametrize(
    "arguments",
    [
        ["info"],
        ["info", "--json"],
        ["search", "granite", "--limit", "1"],
        ["search", "--encoded", "--limit=1", "granite%21"],
        ["read", "Languages"],
        ["read", "Granite", "--max-chars", "12"],
        ["find", "Granite", "(", "--regex"],
        ["read", "Granite ban"],
        ["read", "Granite ban", "--json"],
        ["read", "大東"],
    ],
)
def test_server_answers_like_a_local_archive(
    server_url: str,
    archive_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
) -> None:
    monkeypatch.setenv(ARCHIVE_VARIABLE, str(archive_path))
    expected = main(arguments), capsys.readouterr()

    monkeypatch.setenv(ARCHIVE_VARIABLE, "/no/such.zim")
    monkeypatch.setenv(SERVER_VARIABLE, f"{server_url}/")
    assert (main(arguments), capsys.readouterr()) == expected


def test_printed_continuation_goes_to_the_server(
    server_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(SERVER_VARIABLE, server_url)
    assert main(["read", "Granite", "--max-chars", "30"]) == 0
    match = re.search(r"Continue: wiki (.*)\]$", capsys.readouterr().out)
    assert match
    assert main([*match.group(1).split(), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["offset"] > 0


def test_usage_error_and_help_need_no_server(
    unreachable_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(SERVER_VARIABLE, unreachable_url)
    assert main(["read"]) == 2
    assert "Cannot reach" not in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["--help"])


def test_archive_flag_overrides_the_server(
    archive_path: Path,
    unreachable_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv(SERVER_VARIABLE, unreachable_url)
    assert main(["info", "--zim", str(archive_path)]) == 0
    assert capsys.readouterr().err == ""


def test_unreachable_server_falls_back_with_a_warning(
    archive_path: Path,
    unreachable_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv(SERVER_VARIABLE, unreachable_url)
    monkeypatch.setenv(ARCHIVE_VARIABLE, str(archive_path))
    assert main(["read", "Granite", "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["article"]["path"] == "Granite"
    assert captured.err.startswith(f"wiki: warning: Cannot reach the server {unreachable_url}")


def test_error_after_a_fallback_names_both_problems(
    unreachable_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv(SERVER_VARIABLE, unreachable_url)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.delenv(ARCHIVE_VARIABLE, raising=False)
    assert main(["info", "--json"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    error = json.loads(captured.err)["error"]
    assert "No archive" in error
    assert unreachable_url in error


@pytest.mark.parametrize(
    "answer",
    [
        b"HTTP/1.0 404 Not Found\r\n\r\n",
        b"HTTP/1.0 200 OK\r\n\r\n<html>",
        b"HTTP/1.0 200 OK\r\n\r\n[]",
        b"SSH-2.0-Example\r\n",
    ],
)
def test_another_service_is_an_error_and_not_a_fallback(
    archive_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: bytes,
) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            self.wfile.write(answer)

    monkeypatch.setenv(ARCHIVE_VARIABLE, str(archive_path))
    with HTTPServer(("127.0.0.1", 0), Handler) as other:
        threading.Thread(target=other.handle_request).start()
        monkeypatch.setenv(SERVER_VARIABLE, f"http://127.0.0.1:{other.server_port}")
        assert main(["info"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "wikizim server" in captured.err


@pytest.mark.parametrize("server", ["server:9454", "server", "ftp://server", "http://s:port"])
def test_server_must_be_a_url(
    server: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(SERVER_VARIABLE, server)
    assert main(["info"]) == 2
    assert repr(server) in capsys.readouterr().err
