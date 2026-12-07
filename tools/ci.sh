#!/usr/bin/env bash
# Replay .github/workflows/validate.yml locally, before pushing.
#
#   tools/ci.sh            lint (ruff, format, mypy), unit tests, real-HA tests, tables
#   tools/ci.sh --fast     skip the real-Home-Assistant tests
#
# CI runs on Python 3.13, and the Home Assistant that pip resolves depends on the
# Python version: a newer interpreter picks a newer Home Assistant whose types differ
# (mypy then reports errors CI never sees). So the environments are built on 3.13,
# with uv, under .venv-ci/. The first run installs everything; later ones reuse it.
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON_VERSION=3.13
ENVS=.venv-ci

fast=0
[[ "${1:-}" == "--fast" ]] && fast=1

command -v uv >/dev/null || { echo "uv is required: https://docs.astral.sh/uv/" >&2; exit 2; }

make_env() { # name, requirements...
  local name=$1; shift
  if [[ ! -x "$ENVS/$name/bin/python" ]]; then
    uv venv --quiet --python "$PYTHON_VERSION" "$ENVS/$name"
    uv pip install --quiet --python "$ENVS/$name/bin/python" "$@"
  fi
}

step() { printf '\n== %s\n' "$1"; }

make_env lint ruff mypy homeassistant tinytuya voluptuous-serialize
make_env test -r requirements-test.txt

step "ruff check"
"$ENVS/lint/bin/ruff" check .
step "ruff format --check"
"$ENVS/lint/bin/ruff" format --check .
step "mypy"
"$ENVS/lint/bin/mypy"
step "pytest"
"$ENVS/test/bin/python" -m pytest -q
step "compatibility tables"
python3 tools/compat_table.py --check

if [[ $fast -eq 0 ]]; then
  make_env ha -r tests_ha/requirements.txt
  step "pytest (real Home Assistant)"
  "$ENVS/ha/bin/python" -m pytest -c tests_ha/pytest.ini tests_ha -q
fi

printf '\nAll checks passed.\n'
