# Releasing: a local tag; pushing it is a separate, manual step.

# Tag v<version> locally: the version matches the package, main is clean and the gate passes
[group('release')]
release-tag version:
    #!/usr/bin/env bash
    set -euo pipefail
    tag="v$1"
    declared="$(sed -n 's/^version = "\(.*\)"$/\1/p' packages/gate-integrity/pyproject.toml)"
    [[ "$1" == "${declared}" ]] || { echo "release: the package version is ${declared}, not $1" >&2; exit 1; }
    [[ "$(git rev-parse --abbrev-ref HEAD)" == main ]] || { echo "release: not on main" >&2; exit 1; }
    [[ -z "$(git status --porcelain)" ]] || { echo "release: the tree is not clean" >&2; exit 1; }
    just q-check
    [[ -z "$(git status --porcelain)" ]] || { echo "release: the gate changed files" >&2; exit 1; }
    git tag -a "${tag}" -m "Release ${tag}"
    echo "release: created ${tag}"
