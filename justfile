# Task runner for wikizim. Run `uv run just` to list the recipes.

set shell := ["bash", "-euo", "pipefail", "-c"]
# Windows has no bash of its own, so keep recipes to commands that both shells
# read alike, and put anything longer in scripts/.
set windows-shell := ["powershell.exe", "-NoLogo", "-NoProfile", "-Command"]

# List the recipes.
default:
    @just --list

# Install the locked development environment.
sync:
    uv sync --locked

# Regenerate uv.lock after changing dependencies in pyproject.toml.
lock:
    uv lock

# Run every read-only static check.
lint:
    uv run --locked ruff check .
    uv run --locked ruff format --check .
    uv run --locked actionlint
    uv run --locked zizmor --pedantic --quiet .

# Apply the formatter and the safe lint fixes.
format:
    uv run --locked ruff format .
    uv run --locked ruff check --fix .

# Type-check the package and the tests.
type-check:
    uv run --locked mypy src tests scripts

# Run the test suite. Extra arguments go to pytest.
test *args:
    uv run --locked pytest {{ args }}

# Test against a real Kiwix archive.
test-archive $TEST_WIKI_ZIM_PATH:
    uv run --locked pytest --no-cov tests/test_real_archive.py

# Build the container image for this machine, and test it. Requires Docker.
image-check $TEST_WIKI_IMAGE="wikizim:check":
    docker build --load --tag {{ quote(TEST_WIKI_IMAGE) }} .
    uv run --locked pytest --no-cov tests/test_image.py

# CI runs this for a version tag. It needs a login to the registry. Git stops it if
# the tag is not the version.
# Test the image, build it for every platform, and push it to the GitHub registry.
image-publish: image-check
    git describe --tags --exact-match --match v{{ `uv version --short` }}
    docker buildx build --push "--platform=linux/amd64,linux/arm64" --tag ghcr.io/agude/wikizim:{{ `uv version --short` }} --tag ghcr.io/agude/wikizim:latest .

# Run every check that CI runs on the source tree.
check: lint type-check test

# Install the pre-commit hook, which runs `just lint`.
hooks-install:
    uv run --locked python scripts/install_hook.py

# Build the sdist and the wheel into dist/.
build:
    uv build --clear --out-dir dist

# `uv run` and `uvx` fall back to a wiki on PATH if the wheel has none, so
# install it as a tool in build/, and run that file.
# Install the built wheel into a clean environment and smoke-test it.
[env("UV_TOOL_DIR", "build/tools")]
[env("UV_TOOL_BIN_DIR", "build/bin")]
package-check: build
    uv tool install --force --reinstall dist/wikizim-{{ `uv version --short` }}-py3-none-any.whl
    build/bin/wiki --version

# Bump the version, then commit and tag it. Does not push.
release bump:
    uv run --locked python scripts/release.py {{ quote(bump) }}

# CI runs this for a version tag, after image-publish, and sets GH_REPO, because in
# a fork gh can choose the original repository.
# Create a GitHub release with the wheel, compose.yaml, and the skill.
release-publish: build
    git archive --format=zip --prefix=wikipedia/ --output=dist/wikipedia-skill.zip HEAD:skills/wikipedia
    gh release create v{{ `uv version --short` }} --verify-tag --generate-notes --notes "[How to set it up](https://github.com/agude/Wikizim#run-on-a-server)" dist/wikizim-{{ `uv version --short` }}-py3-none-any.whl compose.yaml dist/wikipedia-skill.zip

# `uv tool install` ignores uv.lock and .python-version, so pass both on.
# Install the wiki command with the locked dependencies.
install-command:
    uv export --quiet --locked --no-dev --no-emit-project --no-hashes --output-file build/constraints.txt
    uv tool install --force --editable --no-build --python {{ trim(read(".python-version")) }} --constraints build/constraints.txt .

# The script stops if a link would replace something, so run it first.
# Install the wiki command, and link its skill for Claude Code and Codex.
install-tool: && install-command
    uv run --locked python scripts/install_tool.py

# Remove build output, tool caches, and the virtual environment.
[unix]
clean:
    git clean -dffqX -- .coverage .mypy_cache .pytest_cache .ruff_cache .venv build dist htmlcov

# Remove build output and tool caches, but not .venv, because just runs from it.
[windows]
clean:
    git clean -dffqX -- .coverage .mypy_cache .pytest_cache .ruff_cache build dist htmlcov
    @echo "Kept .venv, because Windows cannot delete it while just runs from it. To delete it too, run: git clean -dffX .venv"
