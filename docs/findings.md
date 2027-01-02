# What gate-integrity finds

- Hooks of `.pre-commit-config.yaml` and `prek.toml`, in the root and in subfolders: removed, made manual only, dropped
  from a stage, a narrower trigger (`files`, `exclude`, `types`, `always_run`), a changed command, another `repo` behind
  the same id, and any other changed field, unless it only changes what is shown or when the hook runs (`name`,
  `description`, `verbose`, `log_file`, `priority`, `require_serial`, `fail_fast`) or updates a dependency's version.
  Entries that share an id are compared stage by stage. The top-level settings are compared the same way.
  A strictness option added at the end of a command is no change: `--strict`, `--strict-markers`, `--strict-config`,
  `--pedantic`, `--deny-warnings`, `--error-on-warnings`, `--warnings-as-errors`, `--max-warnings=0`, `-Werror`, and
  `-- -D warnings`.
- A pattern in a changed `files` or `exclude` that pre-commit and prek may read differently, or that is not done after
  10 seconds.
- A subfolder config that becomes `orphan: true`, or that a `.gitignore` or `.ignore` newly hides from prek; and any
  changed rule of a `.prekignore`. A folder that moved is compared with its old place when at least half of its files
  came along.
- The hook flow manifest `scripts/quality/hook-flow.yaml` (or the older `scripts/quality/commit-tier.yaml`): a hook
  moved to a weaker or unknown tier, a changed effect, a manifest that can no longer be read.
- A workflow that is deleted or renamed away, and a test file renamed from a usual test name (`test_*.py`,
  `*_test.*`, `*.test.*`, `*.spec.*`, `tests/*.rs`) to another one. Your runner's own settings are not read.
- A changed `offline` setting in `dev-flow.toml`.
- Added lines in the diff: skipped, focused or expected-to-fail tests (pytest, unittest, the JavaScript runners, Rust,
  Go, JUnit), `--no-verify`, bare `noqa` and `type: ignore`, raised timeouts; and a test file that ends with fewer
  assertions or tests (also Go, JUnit, bats and `rstest`). A test whose first line and assertions are now in another test
  file has only moved. Markdown, `docs/` and `practices/` are not scanned.
- A check that a workflow, a recipe or another gate file (justfiles, makefiles and `*.mk`, `.husky/`, `package.json` scripts,
  `gate.sh`, `gate-*.sh`, `scripts/{quality,release,ci}/`) no longer runs, or whose failure no longer counts. The command follows
  recipes, scripts of this repo, called workflows and local actions, so a check may be renamed, merged or moved behind
  `just` when the same command still runs as often. A move to a manual, nightly or unused place is a finding. Known are
  the usual test runners, linters and scanners, and recipes, scripts and Python files with a name such as `test`, `lint`
  or `check`.
- `cannot tell`, with the line: new shell around a check that the command does not follow, such as a condition, a loop,
  `eval` or a status kept for later. The same for a workflow step in any shell but bash or sh (any change of its script
  then), for a folder put before `PATH` (also through `$GITHUB_PATH` or a workflow's `env`), and for gate files that
  start more than the command follows. Read it, and record a reason when it is fine.
- Some honest changes are findings and need a `Gate-change:` line: a tool swapped for another one (`cargo test` to
  `cargo nextest run`, `jest` to `vitest`), and a new clean-up line that may fail, such as `rm x || true`.
- A workflow with checks that loses a trigger, or gets a narrower one (`paths-ignore`, fewer `branches`).
- Added lines in gate files that let a failure pass: `|| true`, `|| :`, `|| exit 0`, `|| return 0`, `set +e`,
  `continue-on-error` with anything but `false`, `SKIP`, `PREK_SKIP`, `if: false` and `if: 0`.
- Added lines in test files that pass whatever the code does: an assertion that cannot fail (`assert True`,
  `assert_eq!(1, 1)`, `expect(true).toBe(true)`), an `exit(0)`, a broad `except` that only passes, an `__eq__` that
  always returns `True`.

Git runs without the filters, diff drivers, signature programs and replaced objects that `.gitattributes` or a git config
may name, and never from a program inside the checked repo. `working-tree-encoding` and `ident` cannot be switched off: a
file that newly gets one of them is a finding. Symlinks are not followed.

Left to review:

- in tests: a weaker assertion that keeps the count, a changed fixture or expected value, a deleted test file with no recognised
  assertions or test cases, a test "moved" to a new one with the same first line and assertions, a test moved to a folder the runner does not read, and a rename with so many edits that git shows a new file;
- in checks: a linter's own configuration, the script behind a local hook, a hook's new `rev` or dependency version, the
  arguments and the matrix of a check, a program the list of checks does not know, what a sourced file or a program
  outside the repo does, and gate configs of tools other than pre-commit and prek;
- a check started through another program (`docker compose run app pytest`), or behind a value of an option the command
  does not know: it reads those of `uv`, `npx`, `env`, `python`, `coverage run` and `cargo`, not those of `sudo`,
  `timeout`, `nice`, `poetry` or others, and not a command given as a string (`npx -c`, `env -S`);
- a `PATH` set by a called action, by a script that writes `$GITHUB_PATH`, by a `just` or `make` export, or by the
  default shell of a Windows runner, which is read as bash;
- a folder that moved and lost its gate config on the way, or that moved with less than half of its files;
- files git does not track yet, except gate configs;
- a hook moved from push to commit passes, though a rebase or a merge makes commits without the commit hook;
- a `.git` folder prepared to mislead, for example with files marked as unchanged or rules in `.git/info`: check
  commits of a fresh clone with `<base> --head <ref>` when you do not trust it. In a partial clone, fetch the missing
  objects first: the command fetches nothing and stops with exit code 2.

What comes next: [the design of the Rust port and the next checks](design/rust-port-and-checks.md).
