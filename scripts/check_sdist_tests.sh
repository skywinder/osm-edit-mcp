#!/usr/bin/env bash
# Run the bundled tests from a trusted, locally built sdist with locked dependencies.
set -euo pipefail

if [[ $# != 1 || ! -f "$1" ]]; then
    echo "Usage: bash scripts/check_sdist_tests.sh dist/*.tar.gz" >&2
    exit 2
fi

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
unset PYTHONPATH VIRTUAL_ENV
export UV_PROJECT_ENVIRONMENT="$work/venv"
uv sync --locked --extra dev --no-install-project --python 3.11
python="$UV_PROJECT_ENVIRONMENT/bin/python"
uv pip install --python "$python" --no-build-isolation --no-deps "$1"

mkdir "$work/source"
tar -xzf "$1" -C "$work/source" --strip-components=1
(
    cd "$work/source"
    "$python" -m pytest -q tests
)
