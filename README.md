# wikizim

Search and read an offline [Kiwix](https://library.kiwix.org/) ZIM copy of
Wikipedia from the command line or Python, on the same machine or from
[a server on your network](#run-on-a-server) that also answers MCP clients.

`wiki` reads a ZIM archive directly through its built-in title and full-text
indexes, with no import step or separate database. It outputs compact Markdown
suited to a terminal or a coding agent's context window. Page furniture such
as navigation boxes, sidebars, edit links, and thumbnails is stripped, while
structure and notation are preserved: numbered sections, infoboxes, Markdown
tables with expanded merged cells, TeX formulas, exponents and subscripts,
definition lists, and optional footnote citations.

## Install

Requires Git and [uv](https://docs.astral.sh/uv/) 0.13 or newer, which
downloads everything else, including Python if needed. The package supports
Python 3.11 and newer on Linux and macOS (x86-64 and ARM) and on Windows
(x86-64). Windows on ARM is not supported, because libzim has no build for it.

1. Install the `wiki` command:

   ```sh
   uv tool install git+https://github.com/agude/Wikizim
   ```

   If your shell cannot find `wiki` afterwards, run `uv tool update-shell` and
   open a new terminal.
2. Download a Wikipedia ZIM archive from
   [download.kiwix.org](https://download.kiwix.org/zim/wikipedia/). The
   `wikipedia_en_all_nopic` archives contain every English Wikipedia article
   without images.
3. Place the `.zim` file in `~/.local/share/wikizim/`, or in
   `$XDG_DATA_HOME/wikizim/` if `XDG_DATA_HOME` is set. On Windows, `~` is
   `C:\Users\<name>`.
4. Run `wiki info` to check that `wiki` finds the archive.

Step 1 installs the latest commit. To update later, run
`uv tool upgrade wikizim`. To stay on one
[version](https://github.com/agude/Wikizim/tags), add its tag to the address, as
in `git+https://github.com/agude/Wikizim@v0.2.0`. To remove the command, run
`uv tool uninstall wikizim`. To work on wikizim itself, install it from a
checkout instead, as [Development](#development) describes.

### Archive selection

`wiki` opens the first archive it finds in this order:

1. `--zim PATH` (accepted before or after `COMMAND`)
2. The archive of the server at `$WIKI_SERVER`, or else of the one that
   `wiki discover` saved, if it [can be reached](#use-it-from-the-wiki-command)
3. `$WIKI_ZIM_PATH`
4. The newest `wikipedia_en_all_*.zim` file in `$XDG_DATA_HOME/wikizim/` (or
   `~/.local/share/wikizim/`), ordered by the `YYYY-MM` date in its filename,
   skipping `_mini_` archives (which contain only article leads) and broken
   symlinks
5. The archive of a server that answers on the local network, if there is no
   saved one

Subject-specific and non-English Kiwix Wikipedia archives work when selected
explicitly with `--zim` or `$WIKI_ZIM_PATH`. Two features depend on English:
dropping question words from a search, and recognizing most disambiguation
pages.

## Run on a server

One machine can hold the archive and answer for the others. `wiki serve` answers
the `wiki` command and [MCP](https://modelcontextprotocol.io/) clients over
HTTP. The container image has all the software, for x86-64 and ARM, and needs no
network once it is installed. The archive stays outside it, in a folder that the
container can only read.

> [!WARNING]
> There is no login. Anybody who can reach the port can read the archive and
> use the server's processor. Keep the port on a network that you trust, and do
> not forward it from the internet.

### Start the container

1. Download an archive, as [Install](#install) describes, and put the `.zim` file in
   a folder on the server. All users must be able to read it:

   ```sh
   chmod a+rx /srv/wikipedia && chmod a+r /srv/wikipedia/*.zim
   ```

2. Download `compose.yaml` from the
   [latest release](https://github.com/agude/Wikizim/releases/latest) to a
   folder of its own on the server. Next to it, write a file named `.env` with the
   path of the archive's folder:

   ```sh
   WIKI_ARCHIVE_DIR=/srv/wikipedia
   ```

3. Run `docker compose up -d`. If the server does not answer, `docker compose logs`
   tells why.
4. If the server has a firewall, allow port 9454 from your network, for both TCP
   and UDP.

Then set up each client, with [the `wiki` command](#use-it-from-the-wiki-command)
or with [MCP](#use-it-from-an-mcp-client).

| Setting in `.env` | Meaning |
| --- | --- |
| `WIKI_ARCHIVE_DIR` | The folder with the archive. The container follows the same [rules](#archive-selection) to choose a file, so use a `wikipedia_en_all_*.zim` file. |
| `WIKI_PORT` | The port for HTTP. The default is `9454`. |
| `WIKI_ADDRESS` | The address to listen on. The default is every address. Use `127.0.0.1` to accept only the same machine. At any other single address, a Linux server does not receive the broadcast of `wiki discover`, so set `WIKI_SERVER` on the clients. |
| `WIKI_VERSION` | The version of the image. The default is `latest`. |

Clients search for the server at UDP port 9454, whatever `WIKI_PORT` is, and only
one server on a machine can answer there.

### Update the server

To update the archive, copy the new file to the folder under a name that ends in
`.part`, then rename it. The next command uses it, with no restart. Copied under
its final name, it would be used before it is complete.

To update the software, run `docker compose pull`, then `docker compose up -d`.

### Use it from the `wiki` command

On each client, install [uv](https://docs.astral.sh/uv/). Download the `.whl` file
from the [latest release](https://github.com/agude/Wikizim/releases/latest),
install it, and let `wiki` find the server:

```sh
uv tool install ./wikizim-X.Y.Z-py3-none-any.whl
wiki discover
wiki info
```

Then install the [agent skill](#agent-skill), which teaches an agent to use the
command. To update `wiki`, install the file of a newer release.

`wiki discover` saves the address, and every later command uses it. Without an
archive or a saved address, the first command searches by itself. Do this only on
a network that you trust, because a false server can put any text in front of your
agent. For the same reason, `wiki` never replaces the saved address by itself. If it
changes, run `wiki discover` again, or give the server a fixed one in your router.

The search is a UDP broadcast. It does not leave the subnet, so it does not find a
server from inside WSL or a container, and a firewall can block it. In those cases, set `WIKI_SERVER`, which overrides the saved address:

```sh
export WIKI_SERVER=http://my-server:9454                                      # sh
[Environment]::SetEnvironmentVariable("WIKI_SERVER", "http://my-server:9454", "User")  # PowerShell
```

Open a new terminal after the PowerShell command.

If the server cannot be reached, `wiki` warns on stderr and reads a local archive,
if there is one. `--zim PATH` always reads the local file, and `WIKI_SERVER=off`
switches off the server and the search.

### Use it from an MCP client

The endpoint is `/mcp`. For example, for Claude Code:

```sh
claude mcp add --transport http --scope user wikipedia http://my-server:9454/mcp
```

MCP clients cannot search for the server, so give them its address, which
`wiki discover` prints.

Use it for agents that cannot run commands. For the others, prefer the `wiki`
command with the [agent skill](#agent-skill), because an MCP client has no local
archive to fall back on.

### Run it on your own machine

The same `compose.yaml` works there, with `http://127.0.0.1:9454` as the address. On
Windows, `localhost` can add two seconds to each command.

To serve without a container, install the `server` extra and run `wiki serve`.
It accepts only the same machine unless you add `--host 0.0.0.0`.

```sh
uv tool install "wikizim[server] @ git+https://github.com/agude/Wikizim"
```

## Command-line usage

```sh
wiki info
wiki search "electron mass"
wiki outline "Electron"
wiki find "Electron" "magnetic moment"
wiki read "Electron" --section infobox
wiki read "Electron" --section 4.1 --include-refs
```

From a checkout, `uv run python -m wikizim` runs the same interface. Put options before `--` when an
article name or query starts with a hyphen (for example, `wiki read -- "-ite"`).
Git Bash on Windows changes a name that starts with a slash into a file path.
Write the slash as `%2F` there, and add `--encoded`.

### Commands

| Command | Purpose | Key options and defaults |
| --- | --- | --- |
| `wiki info` | Print archive title, snapshot date, language, entry count, indexes, and path. | — |
| `wiki search QUERY` | Find articles and print sizes, section counts, paths, and highlighted snippets. | `--mode {auto,title,fulltext}` (`auto`), `--limit N` (`10`), `--offset N` (`0`), `--no-snippets` |
| `wiki outline ARTICLE` | Show article metadata, hatnotes, lead, infobox field count, and numbered section sizes. | `--no-lead` |
| `wiki find ARTICLE QUERY` | Search paragraphs, infobox fields, and table headers within one article. | `--regex`, `--case-sensitive`, `--context N` (`1`), `--limit N` (`10`) |
| `wiki read ARTICLE` | Read the full article or selected sections in character-bounded pages. The infobox is read only with `--section infobox`. | `--section ID_OR_HEADING` (repeatable), `--no-subsections`, `--offset N` (`0`), `--max-chars N` (`10000`), `--include-links`, `--include-refs` |
| `wiki discover` | Find a [server](#run-on-a-server) on the local network, and save its address. | — |
| `wiki serve` | [Answer other machines](#run-on-a-server) and MCP clients over HTTP. Needs the `server` extra. | `--host ADDRESS` (`127.0.0.1`), `--port N` (`9454`) |

Run `wiki COMMAND --help` for full option details. Every command accepts `--json`,
and `--encoded`, which decodes `%XX` in every argument. Every command that reads an
archive also accepts `--zim PATH`. `wiki --version` prints the installed version.

### Behavior notes

- **Search modes:** `auto` returns up to 3 title matches followed by full-text
  matches, deduplicating redirects. Full-text queries require every keyword
  after stripping common question words. If an archive has no full-text index,
  `wiki search` warns on stderr and falls back to `title` mode.
- **Sections:** `--section` accepts numeric IDs (`0`, `4.1`, or bracketed
  `[4.1]`), `lead`, `infobox`, or a unique heading name or substring. Reading
  a section includes its subsections unless `--no-subsections` is passed.
- **Pagination:** When `wiki search` or `wiki read` truncates output, it
  prints a continuation command with the next `--offset` and all other options
  preserved. It works in sh, PowerShell, and cmd. If it contains a character
  that they treat differently, such as `$`, `%`, or `"`, that character is
  percent-encoded, and `--encoded` tells `wiki` to decode it.
- **Encoding:** Output is always UTF-8. If PowerShell garbles it in a pipe or a
  variable, run `[Console]::OutputEncoding = [Text.Encoding]::UTF8` first.
- **Redirects and disambiguation pages:** Article lookups follow ZIM redirects
  and Kiwix section-redirect stubs, reporting the target section ID when one
  exists. Disambiguation pages always include internal `[label](path)` links
  in `outline`, `find`, and `read`.
- **In-article matching:** `wiki find` ignores case and accents by default.
  `--case-sensitive` turns both off. `--regex` ignores case but not accents.
  If a multi-word phrase matches no paragraph, it falls back to paragraphs
  containing all query words.
- **JSON output and errors:** Passing `--json` prints structured JSON to
  stdout on success. Warnings go to stderr. On failure, stdout stays empty and
  diagnostics go to stderr (as `{"error": ..., "candidates": [...]}` when
  `--json` is set).

### Exit codes

| Exit code | Meaning |
| --- | --- |
| `0` | Success, including a `search` or `find` with no matches. |
| `1` | The archive cannot be found or read, including corruption encountered mid-read, or the server failed or was not found. |
| `2` | Invalid arguments, invalid regex, out-of-range offset/limit, or no archive configured. |
| `3` | An article or section name matched nothing or matched several sections. Stderr lists candidates. |

## Agent skill

[`skills/wikipedia/SKILL.md`](skills/wikipedia/SKILL.md) teaches coding agents
how to query Wikipedia snapshots with `wiki`: picking `read`, `outline`,
or `find` by article size, following redirects and disambiguation links,
recovering from exit code 3, and citing the article title and snapshot date.

`uv tool install` does not install the skill. Download `wikipedia-skill.zip` from
the [latest release](https://github.com/agude/Wikizim/releases/latest), and
unpack it in the skills folder of your agent. For Claude Code:

```sh
mkdir -p ~/.claude/skills && unzip -o wikipedia-skill.zip -d ~/.claude/skills  # sh
Expand-Archive -Force wikipedia-skill.zip "$HOME\.claude\skills"               # PowerShell
```

For Codex, use `.agents` in the place of `.claude`. From a checkout,
`uv run just install-tool` links the skill for both, as
[Development](#development) describes.

### Prefer it to the web

An agent chooses by itself between the skill and its web tools. To make it prefer
the skill, also when you do not mention Wikipedia, add this to the instructions
that it reads in every session. For Claude Code, that is `~/.claude/CLAUDE.md`,
and for Codex, `~/.codex/AGENTS.md`:

```markdown
For encyclopedic facts, or whenever you would consult Wikipedia, use the `wikipedia`
skill and its `wiki` command first. Do not search the web for Wikipedia articles.
Use the web only for recent events, or if the snapshot does not have the answer.
```

This is guidance, so an agent can still choose the web.

## Python API

`ZimWiki` exposes the same operations (`info`, `resolve`, `search`, `outline`,
`find`, `read`) with typed dataclass results and exceptions (`WikiError`,
`UsageError`, `NotFoundError`) in `wikizim.models`:

```python
from wikizim.wiki import ZimWiki

wiki = ZimWiki("wikipedia_en_all_nopic_2026-06.zim")
for hit in wiki.search("electron mass").hits:
    print(hit.path, hit.snippet)
print(wiki.read("Electron", sections=["infobox"]).text)
```

## Development

Requires Git and [uv](https://docs.astral.sh/uv/) 0.13 or newer. The locked
environment includes [just](https://just.systems/), which runs every task. The
first installation also downloads actionlint from GitHub.

`.python-version` selects Python 3.15, which uv 0.13 or newer downloads
automatically. `pyproject.toml` keeps a lower `required-version` for uv so
Dependabot can update `uv.lock` on Python 3.11; CI exercises that minimum.

```sh
uv sync                            # Install the locked development environment.
uv run just hooks-install          # Install the pre-commit hook (runs `just lint`).
uv run just check                  # Run lint, type-check, and tests.
uv run just test-archive PATH.zim  # Run integration checks against a real Kiwix archive.
uv run just image-check            # Build the container image and test it. Requires Docker.
```

Run `uv run just` with no arguments to list every recipe.

Two recipes install `wiki` from the checkout, for use in any directory:

```sh
uv run just install-command  # Install the command.
uv run just install-tool     # Install the command and link the agent skill.
```

Both use `uv tool install` in editable mode, with the dependency versions in
`uv.lock`. The command runs the code in the checkout, so edits take effect at
once. Run the recipe again after `uv.lock` changes or the checkout moves. After a
move, `install-tool` asks you to remove the old skill links first.
`install-tool` also links [`skills/wikipedia`](skills/wikipedia) into
`~/.claude/skills` and `~/.agents/skills`. The link is a symlink, or on Windows
a junction, which needs no special rights but requires the checkout to be on a
local drive.

`uv run just clean` removes build output, tool caches, and `.venv`. On Windows
it leaves `.venv`, because `just` runs from there and Windows cannot delete a
running program. The recipe then prints the command that removes it. `uv sync`
creates it again.

## Releasing

Release from a branch, so that CI tests the release commit before it reaches
`main`:

```sh
uv run just release patch  # Or minor or major. Runs `just check`, then commits and tags.
git push origin HEAD
```

When CI has passed, move `main` to that commit and publish the tag:

```sh
git push origin HEAD:main vX.Y.Z
```

The tag starts a workflow that publishes the container image to the GitHub
registry as `X.Y.Z` and `latest`. It then creates a GitHub release with the wheel,
`compose.yaml`, and the skill. A new package there is private: after the first
release, make it public in the package's settings, or run `docker login ghcr.io`
on the server.

## License

[CC0 1.0 Universal](LICENSE.md)
