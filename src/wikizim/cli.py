"""Command-line interface for wikizim."""

import argparse
import dataclasses
import io
import json
import os
import re
import sys
from collections.abc import Callable, Sequence
from itertools import takewhile
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import unquote

from wikizim import __version__, discovery, remote, render
from wikizim.models import NotFoundError, UsageError, WikiError
from wikizim.wiki import DEFAULT_MAX_CHARS, ZimWiki

ARCHIVE_VARIABLE = "WIKI_ZIM_PATH"
SERVER_VARIABLE = "WIKI_SERVER"
# The value of the variable that rules out a saved server and a search for one.
NO_SERVER = "off"
# Only complete archives, so that a partial one is never a silent default: a
# subject archive lacks most articles, and a mini archive has only their leads.
DEFAULT_ARCHIVE_PATTERN = "wikipedia_en_all_*.zim"
PARTIAL_ARCHIVE_MARK = "_mini_"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(f"{message}. Run '{self.prog} --help' for usage.")


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for wiki."""
    parser = _Parser(prog="wiki", description="Search and read an offline Wikipedia archive.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    _add_common_options(parser, default=None)

    # Suppressed defaults keep a subcommand from overwriting a value that was
    # given before it.
    common = _Parser(add_help=False)
    _add_common_options(common, default=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    commands.add_parser("info", parents=[common], help="Describe the archive.")

    search = commands.add_parser("search", parents=[common], help="Find articles.")
    search.add_argument("query", help="A few keywords. Full-text matches contain every one.")
    search.add_argument("--mode", choices=["auto", "title", "fulltext"], default="auto")
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--offset", type=int, default=0)
    search.add_argument("--no-snippets", action="store_true")

    outline = commands.add_parser(
        "outline", parents=[common], help="Show an article's lead and numbered sections."
    )
    _add_article(outline)
    outline.add_argument("--no-lead", action="store_true")

    find = commands.add_parser("find", parents=[common], help="Search within one article.")
    _add_article(find)
    find.add_argument("query")
    find.add_argument("--regex", action="store_true")
    find.add_argument("--case-sensitive", action="store_true")
    find.add_argument("--context", type=int, default=1, help="Neighboring paragraphs to show.")
    find.add_argument("--limit", type=int, default=10)

    read = commands.add_parser("read", parents=[common], help="Read an article or its sections.")
    _add_article(read)
    read.add_argument(
        "--section",
        action="append",
        metavar="ID_OR_HEADING",
        help="Repeatable. Also takes 'lead' and 'infobox'.",
    )
    read.add_argument("--no-subsections", action="store_true")
    read.add_argument("--offset", type=int, default=0)
    read.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    read.add_argument("--include-links", action="store_true")
    read.add_argument("--include-refs", action="store_true")

    commands.add_parser(
        "discover", parents=[common], help="Find a server on this network, and use it from now on."
    )

    serve = commands.add_parser(
        "serve", parents=[common], help="Answer wiki commands and MCP clients over HTTP."
    )
    serve.add_argument("--host", default="127.0.0.1", help="0.0.0.0 accepts other machines.")
    serve.add_argument("--port", type=int, default=discovery.PORT)
    return parser


def parse_arguments(arguments: Sequence[str]) -> argparse.Namespace:
    """Parse the arguments of wiki, and undo the encoding that --encoded announces."""
    options = build_parser().parse_args(arguments)
    if options.encoded:
        for name, value in vars(options).items():
            if isinstance(value, str):
                setattr(options, name, unquote(value))
            elif isinstance(value, list):
                setattr(options, name, [unquote(item) for item in value])
        options.encoded = False
    return options


def main(argv: Sequence[str] | None = None) -> int:
    """Run wiki and return its exit status."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    return run_command(arguments, lambda options: _execute(options, arguments))


def run_command(arguments: Sequence[str], execute: Callable[[argparse.Namespace], int]) -> int:
    """Parse the arguments, execute the command, and report its failure."""
    _write_utf8()
    wants_json = asks_for_json(arguments)
    try:
        options = parse_arguments(arguments)
        wants_json = options.json
        return execute(options)
    except WikiError as error:
        print(render_error(error, wants_json), file=sys.stderr)
        return error.exit_code


def asks_for_json(arguments: Sequence[str]) -> bool:
    """Look for the flag directly, because a usage error ends parsing early."""
    return "--json" in takewhile(lambda argument: argument != "--", arguments)


def _execute(options: argparse.Namespace, arguments: list[str]) -> int:
    if options.command == "serve":
        _serve(options)
        return 0
    if options.command == "discover":
        server = _discover()
        saved = {"server": server, "saved_in": str(_server_file())}
        text = f"From now on, wiki uses {server}. To undo this, delete {_server_file()}."
        print(json.dumps(saved, ensure_ascii=False) if options.json else text)
        if os.environ.get(SERVER_VARIABLE):
            _warn(f"{SERVER_VARIABLE} is set, and overrides the saved address.")
        return 0
    configured = os.environ.get(SERVER_VARIABLE) or _saved_server()
    if options.zim or configured == NO_SERVER:
        return run_here(options)
    if configured:
        return _run_on_server(configured, options, arguments)
    try:
        _archive_path(None)
    except UsageError as no_archive:
        try:
            server = _discover()
        except WikiError as no_server:
            no_archive.add_note(str(no_server))
            raise no_archive from None
        _warn(
            f"There is no archive on this machine, so wiki uses {server}, which it found on "
            f"this network. To undo this, delete {_server_file()}."
        )
        return _run_on_server(server, options, arguments)
    return run_here(options)


def _run_on_server(server: str, options: argparse.Namespace, arguments: list[str]) -> int:
    """Run the command on the server, or here if the server does not answer."""
    try:
        reply = remote.run(server, arguments)
    except remote.UnreachableError as unreachable:
        problem = str(unreachable)
        if not os.environ.get(SERVER_VARIABLE):
            # Do not look for it now. On another network, anybody could answer.
            problem += (
                " If its address changed, the user can save the new one with 'wiki discover'."
            )
        try:
            status = run_here(options)
        except WikiError as error:
            error.add_note(problem)
            raise
        _warn(
            f"{problem} Used a local archive instead. Its snapshot can differ, "
            "so do not continue a page that the server started."
        )
        return status
    sys.stdout.write(reply.stdout)
    sys.stderr.write(reply.stderr)
    return reply.exit_code


def _discover() -> str:
    """Find the server on this network, and save its address."""
    servers = discovery.find_servers()
    if not servers:
        raise WikiError(
            f"No server answered on this network. If you know its address, set {SERVER_VARIABLE} "
            "to it."
        )
    if len(servers) > 1:
        raise WikiError(
            f"Several servers answered: {', '.join(servers)}. Set {SERVER_VARIABLE} to one."
        )
    [server] = servers
    path = _server_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{server}\n", encoding="utf-8")
    except OSError as error:
        raise WikiError(
            f"Found {server}, but cannot save it: {error}. Set {SERVER_VARIABLE} to it."
        ) from error
    return server


def _saved_server() -> str:
    try:
        return _server_file().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _server_file() -> Path:
    return _data_directory() / "server"


def _serve(options: argparse.Namespace) -> None:
    # Fail now if there is no archive, and not at the first request.
    info = ZimWiki(_archive_path(options.zim)).info()
    try:
        from wikizim import server
    except ModuleNotFoundError as error:
        raise UsageError(
            f"'wiki serve' needs the 'server' extra ({error.name} is missing). Use the container "
            'image, or run: uv tool install "wikizim[server] @ '
            'git+https://github.com/agude/Wikizim"'
        ) from error
    print(f"wiki: serving {info.archive_path} ({info.snapshot_date})", file=sys.stderr)
    server.serve(options.host, options.port, options.zim)


def _write_utf8() -> None:
    # Before Python 3.15, output to a pipe on Windows uses a legacy code page,
    # which cannot encode most of the characters in Wikipedia.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors=stream.errors)


def run_here(options: argparse.Namespace) -> int:
    """Answer from an archive on this machine."""
    wiki = ZimWiki(_archive_path(options.zim))
    result, text = ARCHIVE_COMMANDS[options.command](wiki, options)
    for warning in getattr(result, "warnings", []):
        _warn(warning)
    print(json.dumps(dataclasses.asdict(result), ensure_ascii=False) if options.json else text)
    return 0


def _warn(message: str) -> None:
    print(f"wiki: warning: {message}", file=sys.stderr)


def _run_info(wiki: ZimWiki, options: argparse.Namespace) -> tuple[Any, str]:
    result = wiki.info()
    return result, render.render_info(result)


def _run_search(wiki: ZimWiki, options: argparse.Namespace) -> tuple[Any, str]:
    result = wiki.search(
        options.query,
        mode=options.mode,
        limit=options.limit,
        offset=options.offset,
        snippets=not options.no_snippets,
    )
    return result, render.render_search(result, _next_command(options, result.next_offset))


def _run_outline(wiki: ZimWiki, options: argparse.Namespace) -> tuple[Any, str]:
    result = wiki.outline(options.article, include_lead=not options.no_lead)
    return result, render.render_outline(result)


def _run_find(wiki: ZimWiki, options: argparse.Namespace) -> tuple[Any, str]:
    result = wiki.find(
        options.article,
        options.query,
        regex=options.regex,
        case_sensitive=options.case_sensitive,
        context=options.context,
        limit=options.limit,
    )
    return result, render.render_find(result)


def _run_read(wiki: ZimWiki, options: argparse.Namespace) -> tuple[Any, str]:
    result = wiki.read(
        options.article,
        sections=options.section,
        include_subsections=not options.no_subsections,
        offset=options.offset,
        max_chars=options.max_chars,
        include_links=options.include_links,
        include_refs=options.include_refs,
    )
    return result, render.render_read(result, _next_command(options, result.next_offset))


# The commands that need an archive.
ARCHIVE_COMMANDS = {
    "info": _run_info,
    "search": _run_search,
    "outline": _run_outline,
    "find": _run_find,
    "read": _run_read,
}


def _add_common_options(parser: argparse.ArgumentParser, default: str | None) -> None:
    parser.add_argument(
        "--zim",
        metavar="PATH",
        default=default,
        help="Archive to read, instead of a server. If there is neither: "
        f"${ARCHIVE_VARIABLE}, then the newest "
        f"{DEFAULT_ARCHIVE_PATTERN} in the data directory.",
    )
    parser.add_argument("--json", action="store_true", default=default or False, help="Print JSON.")
    parser.add_argument(
        "--encoded",
        action="store_true",
        default=default or False,
        help="Decode %%XX in every argument, for characters that a shell would change.",
    )


def _add_article(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("article", help="A path from search results, or a title.")


def _data_directory() -> Path:
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return data_home / "wikizim"


def _archive_path(requested: str | None) -> Path:
    configured = requested or os.environ.get(ARCHIVE_VARIABLE)
    if configured:
        return Path(configured).expanduser()
    directory = _data_directory()
    archives = sorted(
        (
            path
            for path in directory.glob(DEFAULT_ARCHIVE_PATTERN)
            if PARTIAL_ARCHIVE_MARK not in path.name and path.is_file()
        ),
        key=lambda path: (_archive_month(path), path.name),
    )
    if not archives:
        raise UsageError(
            f"No archive. Pass --zim, set {ARCHIVE_VARIABLE}, or put "
            f"{DEFAULT_ARCHIVE_PATTERN} in {directory}."
        )
    return archives[-1]


def _archive_month(path: Path) -> str:
    # A browser can add to the end of a name, as in "..._2026-06 (1).zim".
    months = re.findall(r"\d{4}-\d{2}", path.name)
    return months[-1] if months else ""


def _next_command(options: argparse.Namespace, next_offset: int | None) -> str:
    """Repeat the command with a new offset and every other option unchanged.

    An offset counts characters of the text that the other options produce,
    so dropping one of them would resume in the wrong place.
    """
    arguments: list[str] = []
    positional: list[str] = []
    for name, value in vars(options).items():
        flag = f"--{name.replace('_', '-')}"
        if name == "command" or value is None or value is False:
            continue
        if name in ("article", "query"):
            positional.append(value)
        elif name == "offset":
            continue
        elif value is True:
            arguments.append(flag)
        elif isinstance(value, list):
            arguments += [part for item in value for part in _option(flag, item)]
        elif value != _DEFAULTS.get(name):
            arguments += _option(flag, str(value))
    arguments += ["--offset", str(next_offset)]
    if any(value.startswith("-") for value in positional):
        return render.render_command([options.command, *arguments, "--", *positional])
    return render.render_command([options.command, *positional, *arguments])


def _option(flag: str, value: str) -> list[str]:
    # A separate value that starts with a hyphen would read as another option.
    return [f"{flag}={value}"] if value.startswith("-") else [flag, value]


_DEFAULTS: dict[str, object] = {"mode": "auto", "limit": 10, "max_chars": DEFAULT_MAX_CHARS}


def render_error(error: WikiError, wants_json: bool) -> str:
    """Describe a failure, with the notes and the candidates that it carries."""
    message = " ".join([str(error), *getattr(error, "__notes__", [])])
    candidates = error.candidates if isinstance(error, NotFoundError) else []
    if wants_json:
        report = {
            "error": message,
            "candidates": [dataclasses.asdict(candidate) for candidate in candidates],
        }
        return json.dumps(report, ensure_ascii=False)
    lines = [f"wiki: {message}"]
    if candidates:
        lines.append("Candidates:")
    lines += [f"  {candidate.id}  ({candidate.title})" for candidate in candidates]
    return "\n".join(lines)
