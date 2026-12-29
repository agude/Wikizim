"""Tests for the MCP tools and the HTTP routes of the server."""

import asyncio
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.types import CallToolResult, TextContent
from starlette.testclient import TestClient

from wikizim import server
from wikizim.cli import main
from wikizim.remote import RUN_PATH
from wikizim.server import HTTP_OPTIONS, Workers, build_server


@pytest.fixture
def workers(archive_path: Path) -> Workers:
    return Workers(str(archive_path))


@pytest.fixture
def http(workers: Workers) -> TestClient:
    app = build_server(workers).streamable_http_app(**HTTP_OPTIONS)
    return TestClient(app, base_url="http://any-name-on-the-lan:9454")


def call(workers: Workers, tool: str, **arguments: Any) -> tuple[bool, str]:
    async def run() -> CallToolResult:
        async with Client(build_server(workers), raise_exceptions=True) as client:
            return await client.call_tool(tool, arguments)

    result = asyncio.run(run())
    [content] = result.content
    assert isinstance(content, TextContent)
    return bool(result.is_error), content.text


@pytest.mark.parametrize(
    ("tool", "arguments", "command"),
    [
        ("search", {"query": "granite"}, ["search", "granite"]),
        ("search", {"query": "granite", "mode": "title"}, ["search", "granite", "--mode=title"]),
        ("outline", {"article": "Granite"}, ["outline", "Granite"]),
        ("find", {"article": "Granite", "query": "rock"}, ["find", "Granite", "rock"]),
        (
            "find",
            {"article": "Granite", "query": "R.ck", "regex": True, "context": 0},
            ["find", "Granite", "R.ck", "--regex", "--context=0"],
        ),
        ("read", {"article": "-ite"}, ["read", "--", "-ite"]),
        (
            "read",
            {
                "article": "Granite",
                "sections": ["infobox", "Formation"],
                "include_subsections": False,
                "include_refs": True,
            },
            [
                *["read", "Granite", "--section=infobox", "--section=Formation"],
                *["--no-subsections", "--include-refs"],
            ],
        ),
    ],
)
def test_tool_answers_like_its_command(
    workers: Workers,
    archive_path: Path,
    capsys: pytest.CaptureFixture[str],
    tool: str,
    arguments: dict[str, Any],
    command: list[str],
) -> None:
    assert main(["--zim", str(archive_path), *command]) == 0
    assert call(workers, tool, **arguments) == (False, capsys.readouterr().out.strip())


def test_truncated_result_tells_how_to_call_again(workers: Workers) -> None:
    _, text = call(workers, "read", article="Granite", max_chars=30)
    match = re.search(r"Continue: wiki read .*--offset (\d+)", text)
    assert match
    _, rest = call(workers, "read", article="Granite", offset=int(match.group(1)))
    assert "Slow cooling" in rest


def test_tool_error_lists_the_candidates(workers: Workers) -> None:
    is_error, text = call(workers, "read", article="Granite ban")
    assert is_error
    assert "Granite_(band)" in text


def test_tool_passes_a_warning_on(unindexed_archive_path: Path) -> None:
    is_error, text = call(Workers(str(unindexed_archive_path)), "search", query="granite")
    assert not is_error
    assert "no full-text index" in text


def test_tools_are_read_only_and_described(workers: Workers) -> None:
    async def run() -> None:
        async with Client(build_server(workers)) as client:
            tools = (await client.list_tools()).tools
            assert [tool.name for tool in tools] == ["search", "outline", "find", "read"]
            for tool in tools:
                assert tool.description
                assert tool.annotations
                assert tool.annotations.read_only_hint
            assert client.instructions

    asyncio.run(run())


def test_client_cannot_choose_a_file(workers: Workers) -> None:
    reply = workers.run(["info", "--zim", "/etc/passwd"])
    assert reply.exit_code == 2
    assert reply.stdout == ""
    assert "server" in reply.stderr


def test_continuation_is_safe_in_every_shell(workers: Workers) -> None:
    reply = workers.run(["read", "--max-chars=12", "/dev/null"])
    assert '--encoded "%2Fdev/null"' in reply.stdout


def test_command_that_takes_too_long_is_stopped(
    workers: Workers, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "RUN_SECONDS", 0.01)
    reply = workers.run(["info", "--json"])
    assert reply.exit_code == 1
    assert "took more than" in json.loads(reply.stderr)["error"]


def test_busy_server_says_so(workers: Workers, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "MAX_WORKERS", 0)
    monkeypatch.setattr(server, "WAIT_SECONDS", 0.01)
    assert "busy" in Workers().run(["info"]).stderr


def test_crash_becomes_an_error(workers: Workers, monkeypatch: pytest.MonkeyPatch) -> None:
    def crash(*_: Any, **__: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], -11, "", "")

    monkeypatch.setattr(subprocess, "run", crash)
    reply = workers.run(["info"])
    assert reply.exit_code == 1
    assert "crashed" in reply.stderr


@pytest.mark.parametrize("path", [RUN_PATH, "/mcp"])
def test_web_pages_are_refused(http: TestClient, path: str) -> None:
    with http:
        response = http.post(path, json={"arguments": ["info"]}, headers={"Origin": "http://x"})
    assert response.status_code == 403


def test_mcp_accepts_any_host_name(http: TestClient) -> None:
    request = {"jsonrpc": "2.0", "id": 1, "method": "initialize"}
    parameters = {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    }
    with http:
        response = http.post(
            "/mcp",
            json=request | {"params": parameters},
            headers={"Accept": "application/json, text/event-stream"},
        )
    assert response.json()["result"]["serverInfo"]["name"] == "wikipedia"


@pytest.mark.parametrize("content", [b"{", b"\xff", b"[]", b'{"arguments": [1]}'])
def test_malformed_request_is_refused(http: TestClient, content: bytes) -> None:
    assert http.post(RUN_PATH, content=content).status_code == 400


def test_serve_checks_the_archive_before_it_starts(
    archive_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    started: list[tuple[str, int, str | None]] = []
    monkeypatch.setattr(server, "serve", lambda *arguments: started.append(arguments))
    assert main(["serve", "--zim", "/no/such.zim"]) == 1
    assert not started
    assert main(["serve", "--port", "9000", "--zim", str(archive_path)]) == 0
    assert started == [("127.0.0.1", 9000, str(archive_path))]
    assert str(archive_path) in capsys.readouterr().err


def test_serve_without_the_extra_tells_what_to_install(
    archive_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delitem(sys.modules, "wikizim.server")
    monkeypatch.delattr("wikizim.server")
    monkeypatch.setitem(sys.modules, "mcp.server", None)
    assert main(["serve", "--zim", str(archive_path)]) == 2
    assert "wikizim[server]" in capsys.readouterr().err
