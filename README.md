# wikizim

Search and read an offline copy of Wikipedia from the command line or Python.
`wiki` reads a [Kiwix](https://library.kiwix.org/) ZIM archive directly, and
prints compact Markdown that suits a coding agent's context window.

## Install

1. Download an English Wikipedia archive from
   [download.kiwix.org](https://download.kiwix.org/zim/wikipedia/). The
   `wikipedia_en_all_nopic` archives have every article and no images.
2. Put it in `~/.local/share/wikizim/`, or in `$XDG_DATA_HOME/wikizim/` if you
   set that variable.
3. Run `just install-tool`. It installs the `wiki` command and links the
   [`wikipedia` skill](skills/wikipedia/SKILL.md) for Claude Code and Codex.

`wiki` uses the first archive that it finds in this order:

1. `--zim PATH`
2. `$WIKI_ZIM_PATH`
3. The newest `wikipedia_en_all_*.zim` in that directory, except `mini`
   archives, which have only the lead of each article

## Usage

```sh
wiki info
wiki search 'electron mass'
wiki outline 'Electron'
wiki find 'Electron' 'magnetic moment'
wiki read 'Electron' --section infobox
wiki read 'Electron' --section 4.1 --include-refs
```

Every command takes `--json`. `wiki COMMAND --help` lists the options.

| Exit code | Meaning |
| --- | --- |
| 0 | Success, including a search with no matches. |
| 1 | The archive cannot be read. |
| 2 | The arguments are invalid, or no archive is configured. |
| 3 | An article or section name did not resolve. The error lists candidates. |

The same operations are methods of `ZimWiki`:

```python
from wikizim.wiki import ZimWiki

wiki = ZimWiki("wikipedia_en_all_nopic_2026-06.zim")
for hit in wiki.search("electron mass").hits:
    print(hit.path, hit.snippet)
print(wiki.read("Electron", sections=["infobox"]).text)
```

## Development

Requires [uv](https://docs.astral.sh/uv/) 0.13 or newer and [just](https://just.systems/).

The `.python-version` file selects Python 3.15. uv 0.13 or newer can
download its final release. The lower uv minimum in `pyproject.toml` lets
Dependabot update the lock on Python 3.11; CI tests that minimum.

```sh
just sync           # Install the locked development environment.
just hooks-install  # Install the pre-commit hook, which runs `just lint`.
just check          # Run lint, type-check, and test.
```

Run `just` to list every recipe.

## Releasing

```sh
just release patch  # Or minor or major. Runs `just check`, then commits and tags.
git push origin HEAD vX.Y.Z
```

## License

[CC0 1.0 Universal](LICENSE.md)
