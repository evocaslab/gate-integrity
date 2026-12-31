# Why gate-integrity

`gate-integrity` compares two states of a git repository and flags changes that weaken its quality gate (removed or
narrowed hooks, dropped workflow or recipe checks, skipped or hollow tests, fewer assertions, bare suppressions) for
maintainers, reviewers, and landing scripts checking changes from people or coding agents.

A quality gate only means something while it stays as strict as it was. The cheapest way to make a failing check pass
is to weaken it: remove a hook, skip a test, drop an assertion, add a bare suppression. A person in a hurry or a coding
agent told to get green can do that in one line, and the line is easy to miss in a large diff.

So the check compares two states of a repo and names each such change. It does not forbid them: some are right. It asks
for one thing, a `Gate-change: <reason>` line in a commit message, so the choice is visible in the history.

Where it is going: [the design of the Rust port and the next checks](docs/design/rust-port-and-checks.md).

## When not to use it

- You want AST-level test auditing and diff-scoped mutation testing for TypeScript, JavaScript, Python, or Rust, with
  SARIF output, an interactive TUI, or AI-agent hooks: use Parrot.
- You already run Semgrep in CI and only want multi-language pattern rules blocking newly added skip directives on a
  diff: use Semgrep.
- You want programmable CI pull-request review rules and inline comments: use Danger JS (with
  `danger-plugin-no-test-shortcuts` for `.only` and `.skip`).
- You want an unconditional ESLint error on disabled, focused, or assertion-free Jest tests: use `eslint-plugin-jest`.
- You want `pytest` itself to fail at runtime whenever any test is skipped, including dynamic skips: use
  `pytest-error-for-skips`.
- You want to gate pull requests on changed-line test coverage or linter scores: use `diff-cover` (and `diff-quality`).
- You want mutation testing to verify whether a JavaScript or TypeScript test suite catches real faults: use StrykerJS.

## Compared with

| Tool | What it does better | What it does not do of this job |
| --- | --- | --- |
| [Parrot](https://github.com/ghassan-gaidi/parrot) | Diff-scoped AST linting and mutation testing for TS/JS (Vitest, Jest), Python (`pytest`), and Rust (`cargo test`); flags missing assertions, mock-only tests, tautologies, skipped tests, and surviving mutants; SARIF output, interactive TUI, and AI-agent hooks. | Does not compare pre-commit/prek configs, hook-flow manifests, CI workflows, or recipe checks; no `Gate-change:` commit-trailer override or `check-result/1` output. |
| [Semgrep](https://github.com/semgrep/semgrep) | Semantic pattern matching across many languages with [diff-aware scanning](https://semgrep.dev/docs/ci/how-to-trigger-diff-aware-scans/) for newly introduced findings. | Ships no gate-integrity ruleset; reports newly added matches rather than deleted assertions, removed hooks, or narrowed workflow/recipe checks; no `Gate-change:` trailer or `check-result/1` output. |
| [Danger JS](https://danger.systems/js/) + [danger-plugin-no-test-shortcuts](https://github.com/macklinu/danger-plugin-no-test-shortcuts) | Programmable JS/TS `dangerfile` rules in CI that inspect PR diffs and metadata and post review comments; the plugin flags `.only` and `.skip` in modified test files. | CI pull-request bot rather than a local git-range CLI; does not diff hook configs, workflows, or assertion counts out of the box; no `Gate-change:` trailer or `check-result/1` output. |
| [eslint-plugin-jest](https://github.com/jest-community/eslint-plugin-jest) | ESLint AST rules for Jest (`jest/no-disabled-tests`, `jest/no-focused-tests`, `jest/expect-expect`) in the linter and editor. | Jest/JS/TS only; not git-diff-aware; does not check hooks, workflows, dropped assertions in a diff, or `Gate-change:` trailers. |
| [pytest-error-for-skips](https://pypi.org/project/pytest-error-for-skips/) | Fails `pytest` at runtime (`--error-for-skips`) whenever any test is skipped, including dynamic or environment-driven skips. | Python/pytest only; does not inspect git diffs, deleted tests or assertions, hooks, or workflows; no `Gate-change:` trailer. |
| [diff-cover](https://github.com/Bachmann1234/diff_cover) | Checks test coverage (`diff-cover`, reading Cobertura, Clover, JaCoCo, or LCov) and linter violations (`diff-quality`) on changed git lines with `--fail-under`. | Needs coverage or linter reports from running the suite; does not detect removed hooks, skipped tests, weakened assertions, or dropped workflow checks; no `Gate-change:` trailer. |
| [StrykerJS](https://github.com/stryker-mutator/stryker-js) | Mutates JS/TS source code and runs the test suite to check whether assertions catch faults (killed vs. surviving mutants). | JS/TS only and runs tests per mutant; does not check git diffs of hooks, workflows, or recipes; no `Gate-change:` trailer or `check-result/1` output. |

Checked on 2026-12-31.

## What stays out

- **Mutation testing** (StrykerJS, Parrot): runs tests per mutant and depends on language test runners; better run as a
  separate gate alongside `gate-integrity`.
- **Diff-scoped code coverage** (`diff-cover`): needs the test suite to run and emit coverage reports; better paired in
  CI than built into a git-diff check.
- **Runtime skip failures** (`pytest-error-for-skips`) and **framework-specific lint rules** (`eslint-plugin-jest`):
  belong in the test runner and language linter, which know runtime conditions and full language syntax.
- **Pull-request review comments and workflow chores** (Danger JS): `gate-integrity` stays a standalone CLI with plain
  text, `--json`, and `check-result/1` output; CI glue can post its results if wanted.

## Sources

- [Parrot](https://github.com/ghassan-gaidi/parrot)
- [Semgrep](https://github.com/semgrep/semgrep) and [Semgrep diff-aware scanning docs](https://semgrep.dev/docs/ci/how-to-trigger-diff-aware-scans/)
- [Danger JS](https://danger.systems/js/) ([repository](https://github.com/danger/danger-js))
- [danger-plugin-no-test-shortcuts](https://github.com/macklinu/danger-plugin-no-test-shortcuts)
- [eslint-plugin-jest](https://github.com/jest-community/eslint-plugin-jest)
- [pytest-error-for-skips](https://pypi.org/project/pytest-error-for-skips/)
- [diff-cover](https://github.com/Bachmann1234/diff_cover)
- [StrykerJS](https://github.com/stryker-mutator/stryker-js)
