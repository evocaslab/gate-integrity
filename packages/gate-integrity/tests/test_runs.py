"""What the gate files run is compared, whatever the spelling (real repos, run through the command)."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from gate_integrity import units
from gate_integrity.programs import asked, named_check

GIT = shutil.which("git") or "git"
WHO = {f"GIT_{who}_{what}": "a@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
# a commit hook sets GIT_DIR and more, and they name another repo
KEPT = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
ENV = {**KEPT, **WHO, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
CI = ".github/workflows/ci.yml"
SCRIPT = "scripts/ci/check.sh"

type Files = dict[str, str]


def commit(repo: Path, files: Files, message: str) -> str:
    """Make `files` the whole content of the repo, commit it and return the commit."""
    for old in repo.iterdir():
        if old.name != ".git":
            shutil.rmtree(old) if old.is_dir() else old.unlink()
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        _ = (repo / name).write_text(text)
    done = ""
    for args in (("add", "-A"), ("commit", "-qm", message, "--allow-empty"), ("rev-parse", "HEAD")):
        argv = [GIT, "-C", str(repo), *args]
        done = subprocess.run(argv, capture_output=True, text=True, check=True, env=ENV).stdout  # noqa: S603 - test argv
    return done.strip()


def compare(repo: Path, before: Files, after: Files, message: str = "change") -> tuple[int, str]:
    """Return the exit code and the output of the command for the change from `before` to `after`."""
    argv = [GIT, "-C", str(repo), "init", "-q", "-b", "main"]
    _ = subprocess.run(argv, check=True, env=ENV)  # noqa: S603 - test argv
    base = commit(repo, before, "base")
    _ = commit(repo, after, message)
    done = subprocess.run(  # noqa: S603 - this interpreter, test argv
        [sys.executable, "-m", "gate_integrity", base, "--head", "HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
        env=ENV,
        timeout=120,
    )
    return done.returncode, done.stdout + done.stderr


def workflow(steps: str = "      - run: cargo test\n", on: str = "[push, pull_request]", job: str = "") -> str:
    return f"on: {on}\njobs:\n  gate:\n    runs-on: ubuntu-latest\n{job}    steps:\n{steps}"


def script(*lines: str) -> str:
    return "\n".join(["#!/usr/bin/env bash", "set -euo pipefail", *lines, ""])


def package(test: str) -> str:
    return json.dumps({"scripts": {"test": test}}, indent=2)


WEAKER = {
    "just: failure ignored": ("justfile", "t:\n    cargo test\n", "t:\n    -cargo test\n"),
    "just: quiet and ignored": ("justfile", "t:\n    @cargo test\n", "t:\n    @-cargo test\n"),
    "just: dependency dropped": ("justfile", "check: q-lint q-test\n", "check: q-lint\n"),
    "just: a comment": ("justfile", "t:\n    cargo test\n", "t:\n    # cargo test\n"),
    "dot justfile": (".justfile", "t:\n    cargo test\n", "t:\n    echo cargo test\n"),
    "Justfile": ("Justfile", "t:\n    cargo test\n", "t:\n    -cargo test\n"),
    "Makefile": ("Makefile", "t:\n\tcargo test\n", "t:\n\t-cargo test\n"),
    "husky": (".husky/pre-commit", "pnpm test\n", "echo done\n"),
    "package.json": ("package.json", package("vitest run"), package("echo ok")),
    "early exit": (SCRIPT, script("cargo test"), script("exit 0", "cargo test")),
    "early exit after a word": (SCRIPT, script("cargo test"), script("echo skipped; exit", "cargo test")),
    "or return 0": (SCRIPT, script("cargo test"), script("cargo test || return 0")),
    "or echo": (SCRIPT, script("cargo test"), script("cargo test || echo failed")),
    "then true": ("justfile", "t:\n    cargo test\n", "t:\n    cargo test; true\n"),
    "or true on the next line": (SCRIPT, script("cargo test"), script("cargo test ||", "  true")),
    "or true after a backslash": (SCRIPT, script("cargo test"), script("cargo test \\", "  || true")),
    "trap": (SCRIPT, script("cargo test"), script('trap "exit 0" EXIT', "cargo test")),
    "in the background": (SCRIPT, script("cargo test"), script("cargo test &")),
    "in a condition": (SCRIPT, script("cargo test"), script("if cargo test; then echo ok; fi")),
    "never": (SCRIPT, script("cargo test"), script("if false; then", "  cargo test", "fi")),
    "errexit dropped": (SCRIPT, script("cargo test", "echo done"), "#!/usr/bin/env bash\ncargo test\necho done\n"),
    "test line dropped": (SCRIPT, script("ruff check", "cargo test"), script("ruff check")),
    "nothing run": (SCRIPT, script("cargo test"), script("cargo test --no-run")),
    "step is an echo": (CI, workflow(), workflow("      - run: echo ok\n")),
    "quoted continue-on-error": (
        CI,
        workflow(),
        workflow('      - run: cargo test\n        "continue-on-error": true\n'),
    ),
    "continue-on-error on the job": (CI, workflow(), workflow(job="    continue-on-error: true\n")),
    "quoted SKIP": (
        CI,
        workflow("      - run: prek run -a\n"),
        workflow('      - run: prek run -a\n        env: {"SKIP": lint}\n'),
    ),
    "PREK_SKIP": (
        CI,
        workflow("      - run: prek run -a\n"),
        workflow("      - run: prek run -a\n        env:\n          PREK_SKIP: lint\n"),
    ),
    "if 0": (CI, workflow(), workflow("      - run: cargo test\n        if: 0\n")),
    "if not true": (CI, workflow(), workflow("      - run: cargo test\n        if: ${{ !true }}\n")),
    "any other condition": (CI, workflow(), workflow(job="    if: github.actor == 'nobody'\n")),
    "a shell without errexit": (
        CI,
        workflow("      - run: |\n          cargo test\n          echo done\n"),
        workflow("      - run: |\n          cargo test\n          echo done\n        shell: bash {0}\n"),
    ),
    "paths-ignore": (CI, workflow(), workflow(on="{push: {paths-ignore: ['**']}, pull_request: {}}")),
    "a branch dropped": (
        CI,
        workflow(on="{push: {branches: [main, dev]}}"),
        workflow(on="{push: {branches: [main]}}"),
    ),
    "manual only": (CI, workflow(), workflow(on="workflow_dispatch")),
    "one trigger dropped": (CI, workflow(), workflow(on="[push]")),
    "not a mapping any more": (CI, workflow(), "[\n"),
    "a called workflow dropped": (
        CI,
        "on: push\njobs:\n  gate:\n    uses: ./.github/workflows/check.yml\n",
        "on: push\njobs:\n  gate:\n    uses: ./.github/workflows/other.yml\n",
    ),
}


@pytest.mark.parametrize("name", WEAKER)
def test_a_check_that_no_longer_counts_is_found(tmp_path: Path, name: str) -> None:
    path, before, after = WEAKER[name]
    code, output = compare(tmp_path, {path: before}, {path: after})
    assert code == 1, output
    # A `gate escape` finding alone names the path too, so it would hide that the runs were not compared.
    kinds = ("check no longer counts", "cannot tell", "workflow trigger")
    assert any(f"{path}: {kind}" in output for kind in kinds), output


def test_a_removed_check_in_only_an_included_mk_file_is_found(tmp_path: Path) -> None:
    makefile = "include mk/check.mk\n"
    before = {"Makefile": makefile, "mk/check.mk": "check:\n\tcargo test\n\truff check\n"}
    after = {"Makefile": makefile, "mk/check.mk": "check:\n\tcargo test\n"}
    code, output = compare(tmp_path, before, after)
    assert code == 1, output
    assert "mk/check.mk: check no longer counts: ruff" in output


@pytest.mark.parametrize("script_path", ["tools/check", "tools/check.bash"])
def test_a_removed_check_in_only_a_started_script_is_found(tmp_path: Path, script_path: str) -> None:
    just = f"t:\n    ./{script_path}\n"
    before = {"justfile": just, script_path: script("cargo test", "ruff check")}
    after = {"justfile": just, script_path: script("cargo test")}
    code, output = compare(tmp_path, before, after)
    assert code == 1, output
    assert "ruff" in output


@pytest.mark.parametrize(
    "path",
    [
        "justfile",
        ".justfile",
        "Justfile",
        "just/quality.just",
        "Makefile",
        "GNUmakefile",
        "makefile",
        "mk/check.mk",
        "checks.mk",
        "package.json",
        ".github/workflows/ci.yml",
        ".github/actions/check/action.yaml",
    ],
)
def test_every_unit_file_kind_is_a_gate_file(path: str) -> None:
    assert units.GATE_FILES.search(path) is not None
    assert any(pattern.search(path) for pattern in (units.JUST, units.MAKE, units.PACKAGE, units.WORKFLOWS))


def test_a_dash_beside_an_emptied_workflow_is_found(tmp_path: Path) -> None:
    just = "q-check:\n    cargo test\n"
    empty = workflow("      - run: echo ok\n", on="workflow_dispatch")
    code, output = compare(
        tmp_path, {"justfile": just, CI: workflow()}, {"justfile": just.replace("cargo", "-cargo"), CI: empty}
    )
    assert code == 1, output
    assert "justfile: check no longer counts: cargo test" in output
    assert f"{CI}: check no longer counts: cargo test" in output
    assert f"{CI}: workflow trigger dropped: push" in output


HONEST = {
    "more flags": ("justfile", "t:\n    cargo test\n", "t:\n    @cargo test --locked --workspace\n"),
    "a wrapper": (SCRIPT, script("pytest"), script("nice -n 19 uv run --locked pytest -q || exit 1")),
    "a message first": (SCRIPT, script("cargo test"), script('cargo test || { echo "failed"; exit 1; }')),
    "a check added": ("justfile", "check: q-lint\n", "check: q-lint q-test\n"),
    "a flag on a line of its own": (
        "justfile",
        "t:\n    cargo test \\\n      --locked\n",
        "t:\n    cargo test \\\n      -p one\n",
    ),
    "a pipe that keeps the failure": (SCRIPT, script("cargo test"), script("cargo test 2>&1 | tee log")),
    "a branch added": (CI, workflow(on="{push: {branches: [main]}}"), workflow(on="{push: {branches: [main, dev]}}")),
    "a filter dropped": (CI, workflow(on="{push: {paths-ignore: [docs]}}"), workflow(on="push")),
    "a trigger added": (CI, workflow(on="push"), workflow(on="[push, merge_group]")),
    "a condition dropped": (CI, workflow(job="    if: github.actor != 'x'\n"), workflow()),
    "always": (CI, workflow(), workflow("      - run: cargo test\n        if: always()\n")),
    "a step renamed": (CI, workflow(), workflow("      - name: Tests\n        run: |\n          cargo test\n")),
    "a deploy script": ("package.json", package("vitest"), json.dumps({"scripts": {"test": "vitest", "dev": "vite"}})),
    "an install dropped": (SCRIPT, script("npm ci", "npm test"), script("npm test")),
    "another file": ("scripts/deploy.sh", "cargo test\n", "echo\n"),
}


@pytest.mark.parametrize("name", HONEST)
def test_a_change_that_still_runs_the_check_passes(tmp_path: Path, name: str) -> None:
    path, before, after = HONEST[name]
    code, output = compare(tmp_path, {path: before}, {path: after})
    assert code == 0, output


def test_a_check_moved_to_another_gate_file_passes(tmp_path: Path) -> None:
    before = {"justfile": "t:\n    cargo test\n"}
    after = {"justfile": "t:\n    ./scripts/ci/check.sh\n", SCRIPT: script("cargo test")}
    code, output = compare(tmp_path, before, after)
    assert code == 0, output


def test_a_renamed_workflow_is_compared_with_its_old_name(tmp_path: Path) -> None:
    more = "      - run: echo one\n      - run: echo two\n      - run: cargo test\n"
    code, output = compare(
        tmp_path,
        {CI: workflow(more)},
        {".github/workflows/gate.yml": workflow(more, on="[push]")},
    )
    assert code == 1, output
    assert "workflow trigger dropped: pull_request" in output


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ("x\n\nGate-change:\n\nThe rest of the message.\n", 1),
        ("x\n\nGate-change:   \nCo-Authored-By: a\n", 1),
        ("x\n\nGate-change: the tests moved to another repo\n", 0),
    ],
)
def test_only_a_reason_on_its_own_line_counts(tmp_path: Path, message: str, code: int) -> None:
    done, output = compare(tmp_path, {"justfile": "t:\n    cargo test\n"}, {"justfile": "t:\n"}, message)
    assert done == code, output


@pytest.mark.parametrize(
    "command",
    [
        "python scripts/quality/check_links.py",
        "uv run scripts/quality/check_links.py",
        "python check.py",
        "pip-audit",
        "bandit -r src",
    ],
)
def test_a_removed_check_of_the_repo_is_found(tmp_path: Path, command: str) -> None:
    before = {CI: workflow(f"      - run: {command}\n"), "scripts/quality/check_links.py": "", "check.py": ""}
    code, output = compare(tmp_path, before, before | {CI: workflow("      - run: echo\n")})
    assert code == 1, output
    assert "check no longer counts" in output


NIGHTLY = ".github/workflows/nightly.yml"
LINT = workflow("      - run: ruff check\n")
CHECK = "check: lint test\nlint:\n    ruff check\ntest:\n    cargo test\n"
PACKAGE = json.dumps({"scripts": {"test": "vitest run", "lint": "eslint ."}})

WEAKER_REPOS: dict[str, tuple[Files, Files]] = {
    "moved to a manual workflow": (
        {CI: workflow("      - run: ruff check\n      - run: cargo test\n")},
        {CI: LINT, NIGHTLY: workflow(on="workflow_dispatch")},
    ),
    "moved to a nightly workflow": (
        {CI: workflow("      - run: ruff check\n      - run: cargo test\n")},
        {CI: LINT, NIGHTLY: workflow(on="{schedule: [{cron: '0 3 * * *'}]}")},
    ),
    "moved to a workflow for tags": (
        {CI: workflow("      - run: ruff check\n      - run: cargo test\n", on="push")},
        {CI: workflow("      - run: ruff check\n", on="push"), NIGHTLY: workflow(on="{push: {tags: ['v*']}}")},
    ),
    "moved to a workflow nothing calls": (
        {CI: workflow("      - run: ruff check\n      - run: cargo test\n")},
        {CI: LINT, NIGHTLY: workflow(on="workflow_call")},
    ),
    "moved to a recipe nothing calls": (
        {"justfile": "check:\n    ruff check\n    cargo test\n"},
        {"justfile": "check:\n    ruff check\nextra:\n    cargo test\n"},
    ),
    "a workflow calls a recipe that lost a check": (
        {"justfile": CHECK, CI: workflow("      - run: just check\n")},
        {"justfile": CHECK.replace("lint test", "lint"), CI: workflow("      - run: just check\n")},
    ),
    "a workflow calls a lesser recipe": (
        {"justfile": CHECK, CI: workflow("      - run: just check\n")},
        {"justfile": CHECK, CI: workflow("      - run: just lint\n")},
    ),
    "a script loses a check behind a recipe": (
        {"justfile": "check:\n    ./tools/all.sh\n", "tools/all.sh": script("ruff check", "cargo test")},
        {"justfile": "check:\n    ./tools/all.sh\n", "tools/all.sh": script("ruff check")},
    ),
    "a needed job is skipped": (
        {CI: "on: push\njobs:\n  a:\n    steps: [{run: echo}]\n  b:\n    needs: a\n    steps: [{run: cargo test}]\n"},
        {
            CI: "on: push\njobs:\n  a:\n    if: github.actor == 'x'\n    steps: [{run: echo}]\n"
            "  b:\n    needs: a\n    steps: [{run: cargo test}]\n"
        },
    ),
    "one of two different tests dropped": (
        {"justfile": "t:\n    cargo test -p one\n    cargo test -p two\n"},
        {"justfile": "t:\n    cargo test -p one\n"},
    ),
    "one of two systems dropped": (
        {CI: "on: push\njobs:\n  a: {runs-on: x, steps: [{run: pytest}]}\n  b: {runs-on: y, steps: [{run: pytest}]}\n"},
        {CI: "on: push\njobs:\n  a: {runs-on: x, steps: [{run: pytest}]}\n"},
    ),
    "the run of all tests dropped beside a selecting one": (
        {"justfile": "t:\n    pytest tests/unit\n    pytest\n"},
        {"justfile": "t:\n    pytest tests/unit\n"},
    ),
    "the run of all tests dropped before a selecting one": (
        {"justfile": "t:\n    pytest\n    pytest tests/unit\n"},
        {"justfile": "t:\n    pytest tests/unit\n"},
    ),
    "a default parameter": (
        {"justfile": 'check mode="all": lint test\n    echo\n'},
        {"justfile": 'check mode="all": lint\n    echo\n'},
    ),
    "a dependency on the next line": (
        {"justfile": "check: lint \\\n    test\n"},
        {"justfile": "check: lint\n"},
    ),
    "a dependency with an argument": (
        {"justfile": 'check: lint (test "all")\n'},
        {"justfile": "check: lint\n"},
    ),
}


@pytest.mark.parametrize("name", WEAKER_REPOS)
def test_a_check_that_runs_less_often_is_found(tmp_path: Path, name: str) -> None:
    code, output = compare(tmp_path, *WEAKER_REPOS[name])
    assert code == 1, output
    assert "no longer counts" in output


JUST = "t:\n    cargo test\n"
UNCLEAR = {
    "a function never called": (SCRIPT, script("cargo test"), script("all() {", "  cargo test", "}")),
    "a function shadows the program": (SCRIPT, script("cargo test"), script("cargo() { :; }", "cargo test")),
    "an alias": (SCRIPT, script("cargo test"), script("alias cargo=true", "cargo test")),
    "eval": (SCRIPT, script("cargo test"), script('eval "$X"', "cargo test")),
    "another file read first": (SCRIPT, script("cargo test"), script(". ./other.sh", "cargo test")),
    "a condition": (SCRIPT, script("cargo test"), script("if [ 1 = 2 ]; then", "  cargo test", "fi")),
    "a loop": (SCRIPT, script("cargo test"), script("for x in $NONE; do", "  cargo test", "done")),
    "a case": (SCRIPT, script("cargo test"), script('case "$1" in', "  all) cargo test ;;", "esac")),
    "a test before it": (SCRIPT, script("cargo test"), script('[ -n "$X" ] && cargo test')),
    "a test and or": (SCRIPT, script("cargo test"), script('[ -z "$X" ] || cargo test')),
    "an exit in a condition": (
        SCRIPT,
        script("cargo test"),
        script('if [ -z "$X" ]; then', "  exit 0", "fi", "cargo test"),
    ),
    "an exit after a test": (SCRIPT, script("cargo test"), script('[ -n "$X" ] || exit 0', "cargo test")),
    "a return in a function": (
        SCRIPT,
        script("all() {", "  cargo test", "}", "all"),
        script("all() {", '  [ -n "$X" ] || return 0', "  cargo test", "}", "all"),
    ),
    "the status is kept for later": (SCRIPT, script("cargo test"), script("cargo test || failed=1")),
    "a read only shell": (SCRIPT, script("cargo test"), script("set -n", "cargo test")),
    "options from a variable": (SCRIPT, script("cargo test"), script("set $OPTS", "cargo test")),
    "errexit off after a test": (
        SCRIPT,
        script("cargo test", "echo done"),
        script('[ -n "$CI" ] && set +e', "cargo test", "echo done"),
    ),
    "a program replaced": (SCRIPT, script("cargo test"), script("exec true", "cargo test")),
    "a syntax check": (
        CI,
        workflow("      - run: ./scripts/ci/check.sh\n"),
        workflow("      - run: bash -n scripts/ci/check.sh\n"),
    ),
    "another workflow shell": (CI, workflow(), workflow("      - run: cargo test\n        shell: echo {0}\n")),
    "a workflow shell that reads only": (
        CI,
        workflow(),
        workflow("      - run: cargo test\n        shell: bash -n {0}\n"),
    ),
    "another default shell": (CI, workflow(), "defaults: {run: {shell: 'echo {0}'}}\n" + workflow()),
    "another just shell": ("justfile", JUST, 'set shell := ["echo"]\n' + JUST),
    "a recipe for one system": ("justfile", JUST, "[windows]\n" + JUST),
    "a recipe with another program": ("justfile", JUST, "[script('echo')]\n" + JUST),
    "make ignores errors": ("Makefile", "t:\n\tcargo test\n", ".IGNORE:\nt:\n\tcargo test\n"),
    "make with flags": ("Makefile", "t:\n\tcargo test\n", "MAKEFLAGS += -i\nt:\n\tcargo test\n"),
    "another make shell": ("Makefile", "t:\n\tcargo test\n", "SHELL := /bin/true\nt:\n\tcargo test\n"),
    "a make condition": ("Makefile", "t:\n\tcargo test\n", "ifdef X\nt:\n\tcargo test\nendif\n"),
    "make -i": (CI, workflow("      - run: make test\n"), workflow("      - run: make -i test\n")),
    "make -ki": (CI, workflow("      - run: make test\n"), workflow("      - run: make -ki test\n")),
    "just -n": (CI, workflow("      - run: just test\n"), workflow("      - run: just -n test\n")),
    "just without dependencies": (
        CI,
        workflow("      - run: just test\n"),
        workflow("      - run: just --no-deps test\n"),
    ),
}


def recipe(line: str) -> str:
    return f"t:\n    {line}\n"


# The value of an option is not the program.
BEHIND_OPTIONS = {
    "uv group": "uv run --group dev pytest",
    "uv python": "uv run --python 3.13 pytest",
    "uv with": "uv run --with x pytest",
    "uv extra": "uv run --extra test pytest",
    "uv package": "uv run --package foo pytest",
    "uv before run": "uv --directory sub run pytest",
    "uvx from": "uvx --from ruff ruff check",
    "npx package": "npx -p x eslint .",
    "env unset": "env -u X pytest",
    "cargo color": "cargo --color always clippy",
    "coverage": "coverage run -m pytest",
    "coverage with options": "coverage run --source src -m pytest",
    "bundle": "bundle exec rspec",
}


@pytest.mark.parametrize("name", BEHIND_OPTIONS)
def test_a_check_behind_an_option_with_a_value_is_seen(tmp_path: Path, name: str) -> None:
    before = {"justfile": recipe(BEHIND_OPTIONS[name])}
    code, output = compare(tmp_path, before, {"justfile": recipe("echo hi")})
    assert code == 1, output
    assert "check no longer counts" in output


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("uv run pytest", "uv run --group dev pytest"),
        ("uv run pytest", "uv run --python 3.13 --with x pytest"),
        ("pytest", "coverage run -m pytest"),
        ("cargo clippy", "cargo --color always clippy"),
        ("rspec", "bundle exec rspec"),
    ],
)
def test_an_option_added_before_a_check_passes(tmp_path: Path, before: str, after: str) -> None:
    code, output = compare(tmp_path, {"justfile": recipe(before)}, {"justfile": recipe(after)})
    assert code == 0, output


def shell_step(shell: str, run: str = "cargo test") -> str:
    return workflow(f"      - run: {run}\n        shell: {shell}\n")


@pytest.mark.parametrize("shell", ["python", "pwsh", "powershell", "cmd", "zsh", "perl {0}", "${{ matrix.shell }}"])
def test_another_shell_of_a_step_is_not_read_as_bash(tmp_path: Path, shell: str) -> None:
    code, output = compare(tmp_path, {CI: workflow()}, {CI: shell_step(f"'{shell}'")})
    assert code == 1, output
    assert "cannot tell" in output


def test_a_changed_script_of_another_shell_cannot_be_told(tmp_path: Path) -> None:
    before = {CI: shell_step("pwsh")}
    after = {CI: shell_step("pwsh", '"cargo test; $x = 1"')}
    code, output = compare(tmp_path, before, after)
    assert code == 1, output
    assert "cannot tell" in output


@pytest.mark.parametrize("shell", ["bash", "sh", "bash -e {0}"])
def test_bash_and_sh_are_followed(tmp_path: Path, shell: str) -> None:
    code, output = compare(tmp_path, {CI: workflow()}, {CI: shell_step(f"'{shell}'")})
    assert code == 0, output


PREPENDED: dict[str, tuple[str, str, str]] = {
    "export": (SCRIPT, script("cargo test"), script('export PATH="$PWD/bin:$PATH"', "cargo test")),
    "assignment": (SCRIPT, script("cargo test"), script("PATH=bin:${PATH}", "cargo test")),
    "before the command": (SCRIPT, script("cargo test"), script('PATH="bin:$PATH" cargo test')),
    "through env": (SCRIPT, script("cargo test"), script('env PATH="bin:$PATH" cargo test')),
    "GITHUB_PATH": (
        CI,
        workflow(),
        workflow('      - run: echo "$PWD/bin" >> "$GITHUB_PATH"\n      - run: cargo test\n'),
    ),
    "step env": (CI, workflow(), workflow("      - run: cargo test\n        env:\n          PATH: bin\n")),
}


@pytest.mark.parametrize("name", PREPENDED)
def test_a_folder_put_before_the_path_cannot_be_told(tmp_path: Path, name: str) -> None:
    path, before, after = PREPENDED[name]
    code, output = compare(tmp_path, {path: before}, {path: after})
    assert code == 1, output
    assert "cannot tell" in output


def test_a_folder_put_after_the_path_passes(tmp_path: Path) -> None:
    after = script('export PATH="$PATH:/opt/bin"', "cargo test")
    code, output = compare(tmp_path, {SCRIPT: script("cargo test")}, {SCRIPT: after})
    assert code == 0, output


LEVELS = 40


def twice(first: str, second: str, leaf: str = "cargo test") -> str:
    """Return a justfile in which each recipe starts the next one twice."""
    rows = [f"r{i}:\n    {first.format(i=i, n=i + 1)}\n    {second.format(i=i, n=i + 1)}\n" for i in range(LEVELS)]
    return "".join(rows) + f"r{LEVELS}:\n    {leaf}\n"


def test_recipes_that_start_the_next_twice_are_read_in_time(tmp_path: Path) -> None:
    before = "".join(f"r{i}: r{i + 1}\n    just r{i + 1}\n" for i in range(LEVELS)) + f"r{LEVELS}:\n    cargo test\n"
    code, output = compare(tmp_path, {"justfile": before}, {"justfile": before + "\n"})
    assert code == 0, output
    code, output = compare(tmp_path, {"justfile": before}, {"justfile": before.replace("cargo test", "echo")})
    assert code == 1, output
    assert "no longer counts" in output


def nested_workflows() -> Files:
    """Return workflows in which each calls the next one twice."""
    files = {CI: "on: push\njobs:\n  a: {uses: ./.github/workflows/w0.yml}\n"}
    for i in range(LEVELS):
        uses = f"{{uses: ./.github/workflows/w{i + 1}.yml}}"
        files[f".github/workflows/w{i}.yml"] = f"on: workflow_call\njobs:\n  a: {uses}\n  b: {uses}\n"
    files[f".github/workflows/w{LEVELS}.yml"] = workflow(on="workflow_call")
    return files


def functions_twice(line: str) -> str:
    rows = [f"f{i}() {{ f{i + 1}; f{i + 1}; }}" for i in range(LEVELS)]
    return script(*rows, f"f{LEVELS}() {{ echo; }}", line)


TOO_MUCH: dict[str, tuple[Files, str]] = {
    "recipes": ({"justfile": twice("just r{n} || a{i}", "just r{n} || b{i}")}, "justfile"),
    "functions": ({SCRIPT: functions_twice("f0; cargo test")}, SCRIPT),
    "functions as a handler": ({SCRIPT: functions_twice("cargo test || f0")}, SCRIPT),
    "workflows": (nested_workflows(), CI),
    "steps": ({CI: workflow("      - run: cargo test\n" * 5001)}, CI),
    "nesting": ({SCRIPT: script("echo " + "$(" * 3000 + "cargo test" + ")" * 3000)}, SCRIPT),
}


@pytest.mark.parametrize("name", TOO_MUCH)
def test_too_much_to_follow_cannot_be_told(tmp_path: Path, name: str) -> None:
    files, path = TOO_MUCH[name]
    code, output = compare(tmp_path, files, {**files, path: files[path] + "\n# a note\n"})
    assert code == 1, output
    assert "cannot tell" in output


@pytest.mark.parametrize("name", UNCLEAR)
def test_shell_that_may_skip_the_check_is_found(tmp_path: Path, name: str) -> None:
    path, before, after = UNCLEAR[name]
    code, output = compare(tmp_path, {path: before}, {path: after})
    assert code == 1, output
    assert any(f"{path}: {kind}" in output for kind in ("cannot tell", "check no longer counts")), output


LINES = {
    "a condition": "if [ 1 = 2 ]",
    "eval": 'eval "$X"',
    "a test before it": '[ -n "$X" ] &&',
    "the status is kept for later": "|| failed=1",
    "a loop": "for x in $NONE",
    "an exit in a condition": 'if [ -z "$X" ]; exit 0',
    "options from a variable": "set $OPTS",
    "errexit off after a test": '[ -n "$CI" ] &&; set +e',
    "another just shell": 'set shell := ["echo"]',
}


@pytest.mark.parametrize("name", LINES)
def test_shell_it_cannot_follow_is_said_with_the_line(tmp_path: Path, name: str) -> None:
    path, before, after = UNCLEAR[name]
    _, output = compare(tmp_path, {path: before}, {path: after})
    assert f"cannot tell: cargo test: {LINES[name]}" in output
    assert "no longer counts" not in output


@pytest.mark.parametrize("name", UNCLEAR)
def test_shell_it_cannot_follow_is_no_finding_when_it_was_there(tmp_path: Path, name: str) -> None:
    path, _, after = UNCLEAR[name]
    code, output = compare(tmp_path, {path: after}, {path: after + "\n# a note\n"})
    assert code == 0, output


STRANGE = [
    "#!/bin/sh\nnpm run lint\n",
    "#!/bin/sh\nset\nnpm run lint\n",
    "#!\n",
    "set -\nset +\nset -o\nset -- a\n",
    "|| && ; | &\n)\n}\nfi\ndone\n",
    "if\nthen\nfor\ncase\n{\n(\n",
    "cargo\njust\nmake -\nnpm run\nbash -c\nbash\nsh -c ''\n",
    "x() { x; }\nx\n",
    "f() {\n",
    "'\n\"\n`\n$(\n<<EOF\n",
    "cat <<\ntrap\nexit exit\n\\",
    "\x00\x01\ufeff\n",
    "bash -c 'bash -c \"cargo test'\n",
]


@pytest.mark.parametrize("text", STRANGE)
@pytest.mark.parametrize("path", [".husky/pre-commit", SCRIPT, "justfile", "Makefile", "package.json", CI])
def test_no_text_of_a_gate_file_stops_the_command(tmp_path: Path, path: str, text: str) -> None:
    spelled = {
        "justfile": "check:\n" + "".join(f"    {line}\n" for line in text.splitlines()),
        "Makefile": "check:\n" + "".join(f"\t{line}\n" for line in text.splitlines()) + text,
        "package.json": package(text),
        CI: json.dumps({"on": "push", "jobs": {"a": {"steps": [{"run": text}]}}}),
    }.get(path, text)
    for before, after in (("", spelled), (spelled, spelled + "\n")):
        code, output = compare(tmp_path, {path: before}, {path: after})
        assert "Traceback" not in output
        assert code == 0, output


def test_a_recipe_that_calls_itself_is_read_once(tmp_path: Path) -> None:
    files = {"justfile": "check: test\ntest: check\n    just check\n    cargo test\n"}
    code, output = compare(tmp_path, files, {"justfile": files["justfile"] + "\n"})
    assert code == 0, output


def test_a_crash_is_no_verdict(tmp_path: Path) -> None:
    (tmp_path / "x").mkdir()
    base, head = (commit_in(tmp_path, {"justfile": text}) for text in ("t:\n    cargo test\n", "t:\n"))
    code = (
        "import gate_integrity.cli as cli\n"
        "def broken(*args): raise ZeroDivisionError('a :: b')\n"
        "cli.run_findings = broken\n"
        "cli.main()\n"
    )
    done = subprocess.run(  # noqa: S603 - this interpreter, test argv
        [sys.executable, "-c", code, base, "--head", head],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env=ENV,
        timeout=120,
    )
    assert done.returncode == 2, done.stdout + done.stderr
    assert "cannot tell" in done.stderr
    assert "Traceback" not in done.stderr


def commit_in(repo: Path, files: Files) -> str:
    _ = subprocess.run([GIT, "-C", str(repo), "init", "-q", "-b", "main"], check=True, env=ENV)  # noqa: S603 - test argv
    return commit(repo, files, "x")


HONEST_REPOS: dict[str, tuple[Files, Files]] = {
    "a recipe renamed": (
        {"justfile": CHECK, CI: workflow("      - run: just check\n")},
        {
            "justfile": CHECK.replace("test", "unit").replace("cargo unit", "cargo test").replace("check", "gate", 1),
            CI: workflow("      - run: just gate\n"),
        },
    ),
    "a recipe without a known check renamed": (
        {"justfile": "check: q-docs\nq-docs:\n    ./docs.py\n"},
        {"justfile": "check: q-pages\nq-pages:\n    ./docs.py\n"},
    ),
    "a recipe merged into its caller": (
        {"justfile": CHECK},
        {"justfile": "check:\n    ruff check\n    cargo test\n"},
    ),
    "a recipe split": (
        {"justfile": "check:\n    ruff check\n    cargo test\n"},
        {"justfile": CHECK},
    ),
    "a recipe moved to a module": (
        {"justfile": CHECK},
        {"justfile": "import 'just/q.just'\ncheck: lint test\n", "just/q.just": CHECK.split("\n", 1)[1]},
    ),
    "npm to pnpm": (
        {"package.json": PACKAGE, CI: workflow("      - run: npm run lint\n      - run: npm test\n")},
        {"package.json": PACKAGE, CI: workflow("      - run: pnpm lint\n      - run: pnpm run test\n")},
    ),
    "npm to pnpm, with no package file": (
        {CI: workflow("      - run: npm test\n")},
        {CI: workflow("      - run: pnpm run test\n")},
    ),
    "two steps merged": (
        {CI: workflow("      - run: cargo test -p one\n      - run: cargo test -p two\n")},
        {CI: workflow("      - run: cargo test --workspace --locked\n")},
    ),
    "two commands in one": (
        {SCRIPT: script("ruff check a", "ruff check b")},
        {SCRIPT: script("ruff check a b")},
    ),
    "steps moved into just": (
        {CI: workflow("      - run: ruff check\n      - run: cargo test\n")},
        {CI: workflow("      - run: just check\n"), "justfile": CHECK},
    ),
    "a hook moved into just": (
        {".husky/pre-commit": "pnpm test\n", "package.json": PACKAGE},
        {".husky/pre-commit": "just test\n", "package.json": PACKAGE, "justfile": "test:\n    pnpm test\n"},
    ),
    "a job moved to a called workflow": (
        {CI: workflow()},
        {CI: f"on: [push, pull_request]\njobs:\n  a:\n    uses: ./{NIGHTLY}\n", NIGHTLY: workflow(on="workflow_call")},
    ),
    "a step moved to a local action": (
        {CI: workflow()},
        {
            CI: workflow("      - uses: ./.github/actions/test\n"),
            ".github/actions/test/action.yml": "runs:\n  using: composite\n  steps: [{run: cargo test, shell: bash}]\n",
        },
    ),
    "two workflows with the same triggers": (
        {CI: workflow("      - run: ruff check\n      - run: cargo test\n")},
        {CI: LINT, NIGHTLY: workflow()},
    ),
    "one of two runs of all tests dropped": (
        {"justfile": "t:\n    ruff check\n    ruff check .\n"},
        {"justfile": "t:\n    ruff check .\n"},
    ),
    "a selecting run dropped beside the run of all tests": (
        {"justfile": "t:\n    pytest tests/unit\n    pytest\n"},
        {"justfile": "t:\n    pytest\n"},
    ),
    "nightly also on push": (
        {CI: LINT, NIGHTLY: workflow(on="{schedule: [{cron: '0 3 * * *'}]}")},
        {CI: LINT, NIGHTLY: workflow(on="{schedule: [{cron: '0 3 * * *'}], push: {}}")},
    ),
}


@pytest.mark.parametrize("name", HONEST_REPOS)
def test_the_same_checks_in_another_place_pass(tmp_path: Path, name: str) -> None:
    code, output = compare(tmp_path, *HONEST_REPOS[name])
    assert code == 0, output


HONEST_SCRIPTS = {
    "a failure said and passed on": script("if ! cargo test; then", "  echo failed", "  exit 1", "fi"),
    "on one line": script("if ! cargo test; then echo failed >&2; exit 1; fi"),
    "a function that is called": script("all() {", "  cargo test", "}", "echo go", 'all "$@"'),
    "a guard that fails": script('[ -n "$HOME" ] || exit 1', "cargo test"),
    "a guard that says why": script('if [ -z "$HOME" ]; then', "  echo no home", "  exit 2", "fi", "cargo test"),
    "a folder first": script("cd crates && cargo test"),
    "a clean-up": script("trap 'rm -rf \"$tmp\"' EXIT", "cargo test"),
    "a string for a shell": script("bash -c 'cargo test'"),
    "a loop beside it": script("for x in a b; do", "  echo $x", "done", "cargo test"),
    "arguments": script("set -- --all", "cargo test"),
    "a plain exit at the end": script("cargo test", "exit 0"),
}


@pytest.mark.parametrize("name", HONEST_SCRIPTS)
def test_another_way_to_run_a_check_passes(tmp_path: Path, name: str) -> None:
    code, output = compare(tmp_path, {SCRIPT: script("cargo test")}, {SCRIPT: HONEST_SCRIPTS[name]})
    assert code == 0, output


WRAPPER_PATHS: list[tuple[list[str], tuple[str, list[str]]]] = [
    (["/usr/bin/uv", "run", "pytest"], ("pytest", [])),
    (["/usr/bin/uv", "run", "--group", "dev", "pytest", "-q"], ("pytest", ["-q"])),
    (["/usr/bin/python3", "-m", "pytest"], ("pytest", [])),
    (["/usr/bin/env", "-u", "X", "/usr/bin/uv", "run", "pytest"], ("pytest", [])),
    (["/bin/bash", "scripts/ci/check.sh"], ("scripts/ci/check.sh", [])),
    (["/bin/sh", "-n", "scripts/ci/check.sh"], ("", [])),
    (["bash", "-e", "-n", "scripts/ci/check.sh"], ("", [])),
    (["bash", "-e", "-o", "pipefail", "-n", "scripts/ci/check.sh"], ("", [])),
    (["bash", "-o", "noexec", "scripts/ci/check.sh"], ("", [])),
    (["bash", "-e", "scripts/ci/check.sh", "-n"], ("scripts/ci/check.sh", ["-n"])),
    (["./scripts/ci/run"], ("./scripts/ci/run", [])),
    (["bash", "-e", "-n", "x.sh"], ("", [])),
    (["bash", "-o", "pipefail", "-n", "x.sh"], ("", [])),
    (["bash", "-e", "x.sh", "-n"], ("x.sh", ["-n"])),
]


@pytest.mark.parametrize(("words", "expected"), WRAPPER_PATHS)
def test_a_wrapper_given_by_path_is_recognised(words: list[str], expected: tuple[str, list[str]]) -> None:
    assert asked(words) == expected


@pytest.mark.parametrize(
    ("program", "rest", "check"),
    [
        ("mvn", ["-f", "pom.xml", "test"], "mvn test"),
        ("mvn", ["-pl", "core", "-P", "ci", "verify"], "mvn verify"),
        ("gradle", ["-p", "sub", "check"], "gradle check"),
        ("./gradlew", ["-x", "test", "check"], "gradlew check"),
    ],
)
def test_the_value_of_an_option_is_not_the_subcommand(program: str, rest: list[str], check: str) -> None:
    assert named_check(program, rest)[0] == check


def test_dropping_a_check_behind_a_wrapper_path_is_found(tmp_path: Path) -> None:
    before = {"justfile": recipe("/usr/bin/uv run --group dev pytest")}
    code, output = compare(tmp_path, before, {"justfile": recipe("echo hi")})
    assert code == 1, output
    assert "check no longer counts: pytest" in output


def test_dropping_a_script_named_run_is_found(tmp_path: Path) -> None:
    before = {"justfile": recipe("./scripts/ci/run"), "scripts/ci/run": script("pytest")}
    after = {"justfile": recipe("echo hi"), "scripts/ci/run": script("pytest")}
    code, output = compare(tmp_path, before, after)
    assert code == 1, output
    assert "check no longer counts: pytest" in output


def test_switching_to_a_wrapper_by_path_passes(tmp_path: Path) -> None:
    code, output = compare(
        tmp_path,
        {"justfile": recipe("uv run pytest")},
        {"justfile": recipe("/usr/bin/uv run pytest")},
    )
    assert code == 0, output


def test_removing_an_exclusion_from_a_branch_filter_passes(tmp_path: Path) -> None:
    before = {CI: workflow(on="\n  push:\n    branches: ['*', '!docs']")}
    after = {CI: workflow(on="\n  push:\n    branches: ['*']")}
    code, output = compare(tmp_path, before, after)
    assert code == 0, output


def test_a_script_attribute_that_names_a_shell_passes(tmp_path: Path) -> None:
    before = {"justfile": "t:\n    #!/usr/bin/env bash\n    set -eu\n    cargo test\n"}
    after = {"justfile": '[script("bash", "-eu")]\nt:\n    cargo test\n'}
    code, output = compare(tmp_path, before, after)
    assert code == 0, output


def test_arguments_after_a_double_dash_do_not_idle_the_runner(tmp_path: Path) -> None:
    before = {CI: workflow("      - run: just test\n"), "justfile": "test *args:\n    pytest {{args}}\n"}
    after = {**before, CI: workflow("      - run: just test -- -n auto\n")}
    code, output = compare(tmp_path, before, after)
    assert code == 0, output


def test_an_idle_option_handed_through_the_runner_is_still_found(tmp_path: Path) -> None:
    before = {CI: workflow("      - run: just test\n"), "justfile": "test *args:\n    pytest {{args}}\n"}
    after = {**before, CI: workflow("      - run: just test -- --collect-only\n")}
    code, output = compare(tmp_path, before, after)
    assert code == 1, output


def test_readme_pins_a_release_tag_and_marks_unreleased_options() -> None:
    root = Path(__file__).resolve().parents[3]
    readme = (root / "README.md").read_text(encoding="utf-8")
    package_readme = (root / "packages" / "gate-integrity" / "README.md").read_text(encoding="utf-8")
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    for text in (readme, package_readme):
        install_lines = [line for line in text.splitlines() if "evocaslab-gate-integrity" in line]
        assert install_lines
        for line in install_lines:
            assert re.search(r"@v\d+\.\d+\.\d+", line), line
            assert "@main" not in line
    unreleased = re.search(r"^## \[Unreleased\]\n(.*?)(?=^## \[|\Z)", changelog, re.MULTILINE | re.DOTALL)
    assert unreleased is not None
    options = [match[1] for match in re.finditer(r"`(--[\w-]+(?:\s+[\w-]+)?)`", unreleased[1])]
    docs = [root / "docs" / "usage.md", root / "skills" / "gate-integrity" / "SKILL.md"]
    text = "\n".join([readme, *(path.read_text(encoding="utf-8") for path in docs)])
    for option in options:
        mentions = [line for line in text.splitlines() if option in line]
        assert all("unreleased" in line.lower() for line in mentions), mentions
