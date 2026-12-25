# wikizim

Search and read an offline [Kiwix](https://library.kiwix.org/) ZIM copy of
Wikipedia from the command line or Python.

`wiki` reads a ZIM archive directly through its built-in title and full-text
indexes, with no import step or separate database. It outputs compact Markdown
suited to a terminal or a coding agent's context window. Page furniture such
as navigation boxes, sidebars, edit links, and thumbnails is stripped, while
structure and notation are preserved: numbered sections, infoboxes, Markdown
tables with expanded merged cells, TeX formulas, exponents and subscripts,
definition lists, and optional footnote citations.

## Install

Requires [uv](https://docs.astral.sh/uv/) 0.13 or newer and
[just](https://just.systems/). (The package supports Python 3.11 and newer;
`uv` downloads the interpreter automatically.)

1. Download a Wikipedia ZIM archive from
   [download.kiwix.org](https://download.kiwix.org/zim/wikipedia/). The
   `wikipedia_en_all_nopic` archives contain every English Wikipedia article
   without images.
2. Place the `.zim` file in `~/.local/share/wikizim/`, or in
   `$XDG_DATA_HOME/wikizim/` if `XDG_DATA_HOME` is set.
3. From this repository, run:

   ```sh
   just install-tool
   ```

   This installs the `wiki` command in editable mode via `uv tool install` and
   symlinks the bundled [`wikipedia` skill](skills/wikipedia/SKILL.md) into
   `~/.claude/skills/wikipedia` and `~/.agents/skills/wikipedia`.

### Archive selection

`wiki` opens the first archive it finds in this order:

1. `--zim PATH` (accepted before or after `COMMAND`)
2. `$WIKI_ZIM_PATH`
3. The newest `wikipedia_en_all_*.zim` file in `$XDG_DATA_HOME/wikizim/` (or
   `~/.local/share/wikizim/`), ordered by the `YYYY-MM` date in its filename,
   skipping `_mini_` archives (which contain only article leads) and broken
   symlinks

Subject-specific and non-English Kiwix Wikipedia archives work when selected
explicitly with `--zim` or `$WIKI_ZIM_PATH`. Two features depend on English:
dropping question words from a search, and recognizing most disambiguation
pages.

## Command-line usage

```sh
wiki info
wiki search 'electron mass'
wiki outline 'Electron'
wiki find 'Electron' 'magnetic moment'
wiki read 'Electron' --section infobox
wiki read 'Electron' --section 4.1 --include-refs
```

From a checkout, `uv run python -m wikizim` runs the same interface. Put options before `--` when an
article name or query starts with a hyphen (for example, `wiki read -- '-ite'`).

### Commands

| Command | Purpose | Key options and defaults |
| --- | --- | --- |
| `wiki info` | Print archive title, snapshot date, language, entry count, indexes, and path. | — |
| `wiki search QUERY` | Find articles and print sizes, section counts, paths, and highlighted snippets. | `--mode {auto,title,fulltext}` (`auto`), `--limit N` (`10`), `--offset N` (`0`), `--no-snippets` |
| `wiki outline ARTICLE` | Show article metadata, hatnotes, lead, infobox field count, and numbered section sizes. | `--no-lead` |
| `wiki find ARTICLE QUERY` | Search paragraphs, infobox fields, and table headers within one article. | `--regex`, `--case-sensitive`, `--context N` (`1`), `--limit N` (`10`) |
| `wiki read ARTICLE` | Read the full article or selected sections in character-bounded pages. The infobox is read only with `--section infobox`. | `--section ID_OR_HEADING` (repeatable), `--no-subsections`, `--offset N` (`0`), `--max-chars N` (`10000`), `--include-links`, `--include-refs` |

Run `wiki COMMAND --help` for full option details. Common flags accepted by
every command are `--zim PATH` and `--json`; `wiki --version` prints the
installed version.

### Behavior notes

- **Search modes:** `auto` returns up to 3 title matches followed by full-text
  matches, deduplicating redirects. Full-text queries require every keyword
  after stripping common question words. If an archive has no full-text index,
  `wiki search` warns on stderr and falls back to `title` mode.
- **Sections:** `--section` accepts numeric IDs (`0`, `4.1`, or bracketed
  `[4.1]`), `lead`, `infobox`, or a unique heading name or substring. Reading
  a section includes its subsections unless `--no-subsections` is passed.
- **Pagination:** When `wiki search` or `wiki read` truncates output, it
  prints a shell-quoted continuation command with the next `--offset` and all
  other options preserved.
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
| `1` | The archive cannot be found or read, including corruption encountered mid-read. |
| `2` | Invalid arguments, invalid regex, out-of-range offset/limit, or no archive configured. |
| `3` | An article or section name matched nothing or matched several sections. Stderr lists candidates. |

## Agent skill

[`skills/wikipedia/SKILL.md`](skills/wikipedia/SKILL.md) teaches coding agents
how to query local Wikipedia snapshots with `wiki`: picking `read`, `outline`,
or `find` by article size, following redirects and disambiguation links,
recovering from exit code 3, and citing the article title and snapshot date.
`just install-tool` links it for Claude Code and Codex.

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

Requires [uv](https://docs.astral.sh/uv/) 0.13 or newer and
[just](https://just.systems/).

`.python-version` selects Python 3.15, which uv 0.13 or newer downloads
automatically. `pyproject.toml` keeps a lower `required-version` for uv so
Dependabot can update `uv.lock` on Python 3.11; CI exercises that minimum.

```sh
just sync                   # Install the locked development environment.
just hooks-install          # Install the pre-commit hook (runs `just lint`).
just check                  # Run lint, type-check, and tests.
just test-archive PATH.zim  # Run integration checks against a real Kiwix archive.
```

Run `just` with no arguments to list every recipe.

## Releasing

```sh
just release patch  # Or minor or major. Runs `just check`, then commits and tags.
git push origin HEAD vX.Y.Z
```

## License

[CC0 1.0 Universal](LICENSE.md)
