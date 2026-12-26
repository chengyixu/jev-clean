#!/bin/sh
set -eu
export PYTHONDONTWRITEBYTECODE=1
cd "$(dirname "$0")/.."
python -m ruff check src tests scripts install.py
python -m ruff format --check src tests scripts install.py
python -m mypy src
python scripts/run_formal_checks.py
python -m pytest --cov=jev_clean --cov-report=term-missing --cov-fail-under=75
bash scripts/repo-guards.sh
