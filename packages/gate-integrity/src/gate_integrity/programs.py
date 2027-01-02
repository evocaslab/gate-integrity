"""The programs that check something, and how a command line names them."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import PurePosixPath
from typing import Final

# Programs that check something, whatever their arguments; and those whose first argument says what they do.
CHECKERS: Final = frozenset(
    """actionlint ansible-lint bandit basedpyright bats biome black buf ctest cspell detekt deptry djlint eslint flake8
    gitleaks
    gate-integrity golangci-lint hadolint htmlhint isort jest karma ktlint lychee markdownlint markdownlint-cli2 mocha
    mypy needs nox ommascan oxlint phpstan phpunit pip-audit playwright pre-commit prek prettier public-ready pylint
    pyrefly pyright pytest reuse rspec rubocop ruff semgrep shellcheck shfmt sqlfluff staticcheck stylelint taplo
    tierline tox trivy trufflehog tsc ty typos unittest vitest vue-tsc vulture yamllint
    zizmor""".split()  # noqa: SIM905 - a long list
)
SUBCOMMANDS: Final[dict[str, frozenset[str]]] = {
    "cargo": frozenset(
        "audit bench check clippy deny doc fmt hack llvm-cov machete miri nextest test vet".split()  # noqa: SIM905 - long
    ),
    "go": frozenset({"test", "vet"}),
    "deno": frozenset({"check", "fmt", "lint", "test"}),
    "dotnet": frozenset({"format", "test"}),
    "mix": frozenset({"credo", "dialyzer", "format", "test"}),
    "gradle": frozenset({"check", "test"}),
    "gradlew": frozenset({"check", "test"}),
    "mvn": frozenset({"test", "verify"}),
}
# Programs that run a target by name, and the program that finds the target: all npm-like ones read `package.json`.
RUNNERS: Final = {
    "just": "just",
    "make": "make",
    "gmake": "make",
    "npm": "npm",
    "pnpm": "npm",
    "yarn": "npm",
    "bun": "npm",
    "task": "task",
}
CHECK_NAME: Final = re.compile(
    r"(^|[-_:./])(q|qa|quality|tests?|checks?|lint(er)?s?|gates?|ci|verify|validate|types?|typecheck|audit|sec|secrets?"
    r"|fmt|format|clippy|coverage|cov|e2e|units?|conformance)([-_:./]|$)",
    re.IGNORECASE,
)
SHELLS: Final = frozenset({"sh", "bash", "dash", "zsh", "ksh"})
# Programs before the check that change nothing about what it checks.
_WRAPPER_PROGRAMS: Final = frozenset(
    """time exec command nice ionice timeout sudo uv uvx npx pnpx bunx xvfb-run python python3 poetry pdm hatch hq
    env""".split()  # noqa: SIM905 - a long list
)
# Words before the program that change nothing about what it checks.
WRAPPERS: Final = SHELLS | _WRAPPER_PROGRAMS | frozenset({"run", "dlx", "tool", "--"})
# Arguments that leave nothing checked, for any program and for one.
IDLE: Final = frozenset(
    {"--no-run", "--help", "--version", "--exit-zero", "--collect-only", "--co", "--dry-run", "--passWithNoTests"}
)
IDLE_OPTIONS: Final = {
    "make": frozenset({"--ignore-errors", "--just-print", "--recon", "--touch", "--question"}),
    "just": frozenset({"--show", "--list", "--no-deps", "--summary", "--dump", "--evaluate", "--choose", "--edit"}),
}
IDLE_LETTERS: Final = {"make": "intq", "just": "nsle"}
# Options of the runners whose next word is a value, not a target.
VALUED: Final = frozenset(
    """-f --file --justfile -d --working-directory -C --directory --cwd --dir --prefix --filter -F -w --workspace -j
    --jobs --shell --dotenv-path""".split()  # noqa: SIM905 - a long list
)
_UV_VALUED: Final = frozenset(
    """--group --no-group --only-group --extra --no-extra -p --python --with --with-editable --with-requirements --from
    --package --project --directory --env-file --index --index-url --default-index --extra-index-url -f --find-links
    --cache-dir --config-file --python-preference --color --resolution --prerelease --link-mode --exclude-newer
    --reinstall-package --refresh-package -P --upgrade-package""".split()  # noqa: SIM905 - a long list
)
# Options of a program in front whose next word is their value, so that it is not taken for the program that is run.
WRAPPER_VALUED: Final = {
    "uv": _UV_VALUED,
    "uvx": _UV_VALUED,
    "npx": frozenset({"-p", "--package", "-w", "--workspace", "--prefix", "--cache"}),
    "env": frozenset({"-u", "--unset", "-C", "--chdir"}),
    "python": frozenset({"-W", "-X"}),
    "python3": frozenset({"-W", "-X"}),
    "coverage": frozenset(
        {"--source", "--omit", "--include", "--rcfile", "--data-file", "--context", "--concurrency", "--debug"}
    ),
}
# The same for the options of a tool before its subcommand.
SUBCOMMAND_VALUED: Final = {
    "cargo": frozenset({"--color", "--config", "-Z", "-C", "--manifest-path", "--target-dir"}),
    "mvn": frozenset(
        """-f --file -pl --projects -rf --resume-from -s --settings -gs --global-settings -t --toolchains -P
        --activate-profiles -D --define -T --threads -b --builder -l --log-file""".split()  # noqa: SIM905 - a long list
    ),
}
_GRADLE_VALUED: Final = frozenset(
    """-p --project-dir -b --build-file -c --settings-file -g --gradle-user-home -I --init-script -x --exclude-task
    --project-cache-dir --include-build --console --warning-mode --max-workers""".split()  # noqa: SIM905 - a long list
)
SUBCOMMAND_VALUED.update(dict.fromkeys(("gradle", "gradlew"), _GRADLE_VALUED))
# Programs that run another one after this word.
STARTERS: Final = {"coverage": "run", "bundle": "exec"}
SKIP_NAMES: Final = frozenset({"SKIP", "PREK_SKIP"})
ASSIGNMENT: Final = re.compile(r"(\w+)\+?=(.*)", re.DOTALL)
PLAIN_VALUE: Final = re.compile(r"\d+[smh]?")


def _targets(tool: str, rest: Sequence[str]) -> list[str]:
    """Return the targets a runner is asked for; none when its options run nothing."""
    # After `--` the words are the target's: only an option that idles any check counts there, not the runner's own.
    own = rest[: rest.index("--")] if "--" in rest else rest
    letters = "".join(word[1:] for word in own if re.fullmatch(r"-[a-zA-Z]+", word))
    idle_own = not IDLE_OPTIONS.get(tool, frozenset()).isdisjoint(own)
    if not IDLE.isdisjoint(rest) or idle_own or any(letter in IDLE_LETTERS.get(tool, "") for letter in letters):
        return []
    found: list[str] = []
    value = False
    for word in rest:
        if value:
            value = False
        elif word == "--":
            break
        elif word.startswith("-"):
            value = word in VALUED
        elif not ASSIGNMENT.fullmatch(word):
            found.append(word)
    if tool == "npm" and found[:1] in (["run"], ["run-script"]):
        return found[1:]
    return [] if tool == "npm" and found[:1] == ["ci"] else found  # `npm ci` is an install


def _only_reads(options: Sequence[str]) -> bool:
    """Whether a shell's leading options hold `-n` or `-o noexec`: it then reads the script and runs nothing."""
    left = iter(options)
    for word in left:
        if word == "--" or not word.startswith(("-", "+")):
            break
        if re.fullmatch(r"-[a-zA-Z]*n[a-zA-Z]*", word):
            return True
        if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", word):
            break
        # `-o` takes the name of the option that it sets
        if re.fullmatch(r"[-+][a-zA-Z]*[oO]", word) and next(left, None) == "noexec" and word[0] == "-":
            return True
    return False


def asked(words: Sequence[str]) -> tuple[str, list[str]]:
    """Return what a simple command runs: a program and its arguments, without what is around it.

    A runner comes back as `just`, `make`, `npm` or `task` with the targets. The program is empty when the command runs
    nothing, or when only a variable names the program.
    """
    skips = value = False
    wrapper = ""  # the program in front whose options are read
    left = list(words)
    while left:
        word = left.pop(0)
        if value:
            value = False
            continue
        if (assigned := ASSIGNMENT.fullmatch(word)) is not None:
            skips = skips or (assigned[1] in SKIP_NAMES and bool(assigned[2]))
            continue
        program = PurePosixPath(word).name
        if program in SHELLS and _only_reads(left):
            return "", []  # it only reads the script
        if program in {"npm", "pnpm", "yarn", "bun"} and left[:1] in (["exec"], ["x"], ["dlx"]):
            left = left[1:]
            continue
        if (tool := RUNNERS.get(program)) is not None:
            return tool, _targets(tool, left)
        if (starter := STARTERS.get(program)) is not None and left[:1] == [starter]:
            wrapper, left = program, left[1:]
            continue
        if word.startswith("-"):
            value = word in WRAPPER_VALUED.get(wrapper, frozenset())
            continue
        if word in WRAPPERS or program in _WRAPPER_PROGRAMS or program in SHELLS or PLAIN_VALUE.fullmatch(word):
            wrapper = program if program in WRAPPER_VALUED else wrapper
            continue
        idle = not IDLE.isdisjoint(left) or (skips and program in {"prek", "pre-commit"})
        return ("", []) if idle else (word, left)
    return "", []


def named_check(program: str, rest: Sequence[str]) -> tuple[str, frozenset[str]]:
    """Return the check that a program with these arguments is, or an empty text; and the arguments that select."""
    name = PurePosixPath(program).name
    if name in SUBCOMMANDS:
        valued = SUBCOMMAND_VALUED.get(name, frozenset())
        plain = [
            word
            for before, word in zip(["", *rest], rest, strict=False)
            if before not in valued and not word.startswith(("-", "+"))
        ]
        if plain and plain[0] in SUBCOMMANDS[name]:
            return f"{name} {plain[0]}", frozenset(rest) - {plain[0]}
        return "", frozenset()
    return (name, frozenset(rest)) if name in CHECKERS else ("", frozenset())
