# AGENTS.md

Guidance for coding agents that work in this repository.

## Project

wikizim searches and reads a Kiwix ZIM copy of Wikipedia. It is a Python
package with a `src/` layout, and supports Python 3.11 and newer.

| Path | Role |
| --- | --- |
| `src/wikizim/archive.py` | Finds and fetches pages. The only module that imports libzim. |
| `src/wikizim/article.py`, `inline.py` | Turn article HTML into numbered sections of Markdown blocks. |
| `src/wikizim/wiki.py` | `ZimWiki`: the library interface. |
| `src/wikizim/render.py`, `cli.py` | The `wiki` command. |
| `skills/wikipedia/` | The agent skill. Update it when the command changes. |

Facts about Kiwix archives that the code depends on:

- A redirect to a section is not a ZIM redirect. It is a small HTML page with
  a `refresh` tag, and about a third of all HTML entries are such pages.
- Kiwix removes the disambiguation box, but keeps the page's categories in a
  script as `wgCategories`. The lead's wording is only a fallback, because
  articles use the same phrases.
- The TeX in a formula's `annotation` element is sometimes cut short. The
  `alttext` attribute is complete.
- libzim's own snippets drop superscripts, which turns 10^{−31} into 10−31.

## Commands

Use the `just` recipes. CI calls the same recipes, so a local pass predicts a
CI pass.

| Recipe | Effect |
| --- | --- |
| `just sync` | Installs the locked environment. |
| `just lint` | Runs ruff, ruff format in check mode, actionlint, and zizmor. Read-only. |
| `just format` | Applies ruff format and the safe ruff fixes. |
| `just type-check` | Runs mypy in strict mode. |
| `just test` | Runs pytest with a 90% branch-coverage floor. |
| `just test-archive <path>` | Tests against a real archive. Run it after changing the parser. |
| `just check` | Runs lint, type-check, and test. Run it before every commit. |
| `just build package-check` | Builds the package, installs the wheel in a clean environment, and smoke-tests it. |
| `just install-tool` | Installs the `wiki` command and links the skill into the home directory. |
| `just lock` | Updates `uv.lock` after a dependency change. |
| `just release <bump>` | Bumps the version, commits, and tags. Does not push. |

## Rules

- Do not commit text copied from Wikipedia. It is CC BY-SA, and this
  repository is CC0. Write synthetic fixtures that imitate the markup.
- Use uv for every Python operation. Add dependencies with `uv add` or
  `uv add --dev`, and commit `uv.lock`.
- `exclude-newer = "7 days"` in `pyproject.toml` hides releases younger than
  a week. Do not remove it to get a newer release; wait for the release to
  age.
- The version exists only in `pyproject.toml`. Change it with
  `just release`. Code reads it with `importlib.metadata.version()`.
- Workflows call `just` recipes and nothing else, apart from setup steps. To
  change what CI does, change a recipe.
- Actions are pinned to a full commit SHA with a `# vX.Y.Z` comment, every
  checkout sets `persist-credentials: false`, and each workflow starts from
  `permissions: {}`. zizmor enforces this in `just lint`.
- Dependabot does not update these pins, so bump them by hand:
  - `just-version` in every workflow.
  - The uv `version` in the CI lint job. It matches the uv in Dependabot's
    updater, so the lint job proves that Dependabot can update `uv.lock`.
    Raise it, and `required-version` in `pyproject.toml`, only after a
    Dependabot job log shows a newer uv.
- Each test-matrix leg sets `UV_PYTHON`. Without it, uv follows
  `.python-version` and every leg tests the same interpreter.
- A Python version in the test matrix is a support claim. Keep the matrix,
  the classifiers, `requires-python`, ruff's `target-version`, and mypy's
  `python_version` consistent.
- The pre-commit hook runs `just lint` and changes nothing. If it fails, run
  `just format`, then commit again.
