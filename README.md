# wikizim

Search and read an offline copy of Wikipedia from Python. `ZimWiki` reads a
[Kiwix](https://library.kiwix.org/) ZIM archive directly.

## Usage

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
