# Checks of this repo.

# Full gate: hooks on all files (run again if a fixer rewrote one), basedpyright, tests with coverage
[group('quality')]
q-check:
    uv run prek run --all-files
    uv run basedpyright
    uv run pytest --numprocesses auto --cov --cov-report term:skip-covered

# Quick edit loop: hooks on all files and ty
[group('quality')]
q-fast:
    uv run prek run --all-files
    uv run ty check

# Tests only; arguments go to pytest
[group('quality')]
q-test *args:
    uv run pytest "$@"

# Check this branch for changes that weaken the gate
[group('quality')]
q-integrity *args:
    uv run gate-integrity "$@"

# Ommascan static scan, public preset; needs `ommascan` and OMMASCAN_RULES (its rules folder)
[group('quality')]
q-ommascan:
    ommascan scan static . --rules "${OMMASCAN_RULES:?set OMMASCAN_RULES to the ommascan rules directory}" --preset public --fail-on medium

# Scan the whole git history for secrets
[group('quality')]
q-secrets:
    uv run prek run gitleaks-history --hook-stage manual --all-files
