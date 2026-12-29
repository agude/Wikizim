"""Checks of the container image. Run them with `just image-check`."""

import asyncio
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from mcp import Client

from wikizim import __version__, discovery, remote
from wikizim.cli import SERVER_VARIABLE, main

IMAGE = os.environ.get("TEST_WIKI_IMAGE")
START_SECONDS = 30

pytestmark = pytest.mark.skipif(not IMAGE, reason="TEST_WIKI_IMAGE is not set")


@pytest.fixture(scope="module")
def run_options(archive_path: Path, tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    """Return the options that compose.yaml sets, with a test archive."""
    directory = tmp_path_factory.mktemp("archives")
    shutil.copy(archive_path, directory / "wikipedia_en_all_nopic_2026-01.zim")
    options = ["--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges:true"]
    options.append(f"--mount=type=bind,source={directory},target=/data/wikizim,readonly")
    if sys.platform != "win32":
        # Only the current user can read pytest's directories.
        options.append(f"--user={os.getuid()}")
    return options


@pytest.fixture(scope="module")
def container(run_options: list[str]) -> Iterator[str]:
    ports = [f"--publish=127.0.0.1::9454/{protocol}" for protocol in ("tcp", "udp")]
    container = docker("run", "--detach", *ports, *run_options, str(IMAGE))
    try:
        url = f"http://{docker('port', container, '9454/tcp')}"
        deadline = time.monotonic() + START_SECONDS
        while not answers(url):
            assert time.monotonic() < deadline, docker("logs", container)
            time.sleep(0.2)
        yield container
    finally:
        docker("rm", "--force", container)


@pytest.fixture(scope="module")
def container_url(container: str) -> str:
    return f"http://{docker('port', container, '9454/tcp')}"


def docker(*arguments: str) -> str:
    finished = subprocess.run(
        ["docker", *arguments], check=True, stdout=subprocess.PIPE, encoding="utf-8"
    )
    return finished.stdout.strip()


def answers(url: str) -> bool:
    try:
        return remote.run(url, ["info"]).exit_code == 0
    except remote.UnreachableError:
        return False


def test_one_command_runs_without_a_network(run_options: list[str]) -> None:
    run = ["run", "--rm", "--network=none", *run_options, str(IMAGE)]
    assert docker(*run, "--version") == f"wiki {__version__}"
    assert "path: Granite" in docker(*run, "search", "granite")


def test_wiki_command_uses_the_container(
    container_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(SERVER_VARIABLE, container_url)
    assert main(["info"]) == 0
    captured = capsys.readouterr()
    assert "Archive: /data/wikizim/wikipedia_en_all_nopic_2026-01.zim" in captured.out
    assert captured.err == ""
    assert main(["read", "Granite ban"]) == 3


def test_search_finds_the_container(container: str) -> None:
    port = int(docker("port", container, "9454/udp").rpartition(":")[2])
    # The container cannot know at which port Docker publishes it, so it gives its own.
    assert discovery.find_servers(port) == ["http://127.0.0.1:9454"]


def test_mcp_client_uses_the_container(container_url: str) -> None:
    async def run() -> str:
        async with Client(f"{container_url}/mcp") as client:
            result = await client.call_tool("read", {"article": "Granite"})
            return str(result.content)

    assert "coarse rock" in asyncio.run(run())
