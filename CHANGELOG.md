# Changelog

The format is [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- `learn/a-test-that-went-quiet.md`: a short lesson showing a skipped test `gate-integrity` catches and a looser
  `pytest.approx` assertion left to review.
- `WHY.md` compares the command with other tools and says when to pick one instead.
- `--format check-result` prints `check-result/1` records; a run that cannot check prints one `error` record and exits 2.

- `Gate-change: <path>: <reason>` covers the findings of one file; the command prints what each reason covers, and
  the JSON output has them as `reasons`.

### Changed

- `Gate-change: none`, `no`, `n/a` or `not ...` no longer counts as a reason.
- A test moved to another test file, and a strictness option added to a hook's command, are no longer findings.
- Removed test files of Go, JUnit, bats and `rstest`, removed Python check scripts, `pip-audit` and `bandit` are now
  findings.
- Faster on large changes: YAML is read through libyaml where PyYAML has it (about a quarter off a 2767 commit range).

### Fixed

- Checks started through a wrapper given by path (such as `/usr/bin/uv run pytest` or `/usr/bin/python3 -m pytest`) are
  now recognised.
- Two-line `except` and `__eq__` headers ending in a comment are now checked for swallowed failures and always-equal
  overrides.
- `bash -o noexec script.sh` is now read as a syntax check that does not run the script.
- Nested commands in `bash -ce '...'`, `bash -c -e '...'` and `bash -o pipefail -c '...'` are now read.
- `trap -- 'exit 0' EXIT` is now recognised as a trap that may hide a failure.
- A change only in an included `*.mk` file, or only in a script without an extension, is now compared against its
  previous state, so a removed check is reported.
- No false finding for a removed `!` branch pattern, a recipe marked `[script("bash", …)]`, or options handed to a
  target after `--` (`just test -- -n auto`).
- The JSON output no longer holds lone surrogates for a file name that is not UTF-8.
- Removing the run of all tests (`pytest`) is now reported when a run of only a part (`pytest tests/unit`) remains.
- A check behind an option with a value (`mvn -f pom.xml test`, `gradle -p sub check`) is counted, and a shell that
  only reads a script (`bash -e -n x.sh`) no longer counts as running it.
- Entries of one hook that swap their stages are compared by their files, not refused as "a pattern takes too long".
- A hook moved from commit to a tier weaker than landing gives one finding, not two.

## [0.4.0] - 2026-12-29

### Breaking

- An internal error now ends with exit code 2, not 1. A script that treats only 1 as a refusal must refuse 2 as well.

### Added

- The checks that gate files run are compared: one that is gone, runs less often (manual, nightly or in a place nothing
  starts) or whose failure no longer counts is a finding. Recipes, scripts of the repo, called workflows and local actions
  are followed, so a rename, a merge or a move behind `just` that runs the same command is none. A workflow with checks
  that loses or narrows a trigger is a finding too.
- `cannot tell`, with the line, for new shell around a check that the command does not follow.
- Gate files are now also `.justfile`, `Justfile`, `Makefile`, `.husky/`, `scripts/ci/` and `package.json` scripts.

### Security

- `Gate-change:` needs its reason on the same line; an empty one no longer counts.
- More ways to skip a test, and more escapes in gate files, are findings. A deliberate one needs a `Gate-change:` line.
- An internal error ends with exit code 2 and "cannot tell", never with a verdict.
- `cannot tell` for a workflow step in any shell but bash or sh, for a folder put before `PATH`, and for gate files that
  start more than is followed.
- A check behind an option that takes a value (`uv run --group dev pytest`), `coverage run` or `bundle exec` is seen.
- Here-documents are read with any delimiter, and a very long line no longer takes many seconds.

## [0.3.0] - 2026-12-26

### Added

- Findings for any changed field of a hook that is not on a short list of harmless ones, among them another `repo`,
  `language`, `env`, `pass_filenames` or a dropped dependency; and for changed top-level settings.
- `prek.toml` and gate configs in subfolders are compared, also when the folder moved; `orphan: true`, a changed
  `.prekignore` rule and an ignore file that hides such a config are findings.
- Findings for a hook dropped from a stage, a deleted workflow, and a test renamed to a name that is not a
  usual test name.
- Findings that each repo's copied script had and this command lacked: a deleted test file (its assertions and test
  cases count as removed), a removed inline Rust test (also `#[tokio::test(...)]`), an escape in a gate or release
  shell script, and a test moved out of a test folder.

### Changed

- "hook moved to a later tier" is now "hook moved to a weaker tier": it also covers T2 to T1 and an unknown tier.
- Exit code 2, with a reason, when a base or head is not a ref of the repo or starts with `-`, when there is no
  `origin/main` to compare with, or when git cannot read an object.

### Security

- An added line that looks like a diff header, or that holds an unusual line end, no longer hides the lines after it.
- Hook entries that share an id are compared stage by stage: a manual twin no longer hides a weakened commit hook.
  `always_run` no longer hides an `exclude` that leaves the hook no files, and an empty `exclude` counts as "every file".
- Filters, diff drivers, signature programs and replaced objects that a git config or `.gitattributes` names no longer
  hide a change, start a program or supply a reason. A file that newly gets `working-tree-encoding` or `ident` is a
  finding, and a `git` inside the checked repo is never started.
- Files with spaces, quotes or non-ASCII letters in their names are read, and shown on a terminal that lacks a letter.
- A `files:` or `exclude:` pattern that takes over 10 seconds, and YAML that aliases make huge, are findings instead of
  a hang.
- Symlinked config files are not followed.
- Control characters in a finding are escaped, so a file name or line cannot forge output.

## [0.2.0] - 2026-12-24

### Added

- Findings for added test lines that pass whatever the code does: an assertion that cannot fail, an `exit(0)`, a broad
  `except` that only passes, an `__eq__` that always returns `True`.
- Dual licence (MIT OR Apache-2.0), a security policy, a contributing guide and this changelog.
- An agent skill, user stories, a release workflow and the design of the Rust port.

### Changed

- The package is named `evocaslab-gate-integrity`; the command stays `gate-integrity`.

## [0.1.0] - 2026-12-10

### Added

- The `gate-integrity` command: compares two states of a git repo and reports changes that weaken its gate (hooks
  removed, made manual, moved later or narrowed; skipped tests; fewer assertions; suppressions), until a commit message
  records a `Gate-change: <reason>` line.
