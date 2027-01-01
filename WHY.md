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

## In plain words

Think of automated software checks like a home inspection before a sale: the point is to catch real problems, not to
pass by taking the batteries out of the smoke detector. `gate-integrity` watches a project's checks and tests and
flags any edit that makes them easier to pass—such as deleting a check, skipping a test, or removing things a test
verifies. If someone genuinely needs to remove or relax a check, the change is blocked until they write down a clear
reason in the project's change history so everyone can see what changed and why. That way, a passing ("green") result
always means the work actually met the bar, rather than that the bar was quietly lowered.

## When not to use it

- You want static test auditing and diff-scoped mutation testing for TypeScript, JavaScript, Python, or Rust, with
  SARIF output, an interactive TUI, or AI-agent hooks: use Parrot.
- You already run Semgrep in CI and only want multi-language pattern rules blocking newly added skip directives on a
  diff: use Semgrep.
- You want programmable CI pull-request review rules and inline comments: use Danger JS (with
  `danger-plugin-no-test-shortcuts` for `.only` and `.skip`).
- You want ESLint to report disabled, focused, or assertion-free Jest tests on every run: use `eslint-plugin-jest`.
- You want `pytest` itself to fail at runtime whenever any test is skipped: use
  `pytest-error-for-skips`.
- You want to gate pull requests on changed-line test coverage or linter scores: use `diff-cover` (and `diff-quality`).
- You want mutation testing to verify whether a JavaScript or TypeScript test suite catches real faults: use StrykerJS.

## Compared with

Checked on 2026-12-31.

| Tool | What it does better | What it does not do of this job | Pick it instead when |
| --- | --- | --- | --- |
| [Parrot](https://github.com/ghassan-gaidi/parrot) | Audits the tests in a diff (no assertions, mock-only, tautologies, skipped, removed or weakened) and mutation-tests changed code in TS/JS, Python and Rust; SARIF output, TUI, agent hooks. | Its README describes no comparison of hook configs, workflows or recipes, and no `Gate-change:` line. | The question is whether your tests catch anything, not whether the gate got weaker. |
| [Semgrep](https://github.com/semgrep/semgrep) | Pattern rules for many languages; with [`--baseline-commit`](https://github.com/semgrep/semgrep/blob/develop/cli/src/semgrep/commands/scan.py) it reports only what is new since a commit. | A deleted assertion or a removed hook is not a new match of a code pattern. | You already run Semgrep and only want to block newly added skip markers. |
| [Danger JS](https://danger.systems/js/) + [danger-plugin-no-test-shortcuts](https://github.com/macklinu/danger-plugin-no-test-shortcuts) | Your own JS/TS rules on a pull request, with comments; the plugin fails on `.only` in new or changed test files and can also fail on `.skip`. | You write the rules for hooks, workflows and assertion counts yourself; no `Gate-change:` line. | You want review rules and comments on pull requests. |
| [eslint-plugin-jest](https://github.com/jest-community/eslint-plugin-jest) | Lint rules such as `jest/no-disabled-tests`, `jest/no-focused-tests` and `jest/expect-expect`, shown in the editor. | Jest only; judges the code as it is, not what a diff removed; no hooks or workflows. | You want Jest tests with these faults refused always, not only when they change. |
| [pytest-error-for-skips](https://pypi.org/project/pytest-error-for-skips/) | Turns every skipped test into a failure when run with `pytest --error-for-skips`. | pytest only; sees no deleted tests, assertions, hooks or workflows. | No test may ever be skipped. |
| [diff-cover](https://github.com/Bachmann1234/diff_cover) | Coverage (Cobertura, Clover, JaCoCo, LCov reports) and linter findings (`diff-quality`) for changed lines, with `--fail-under`. | Needs reports from a run of your tools; does not look for removed hooks or checks. | You want a minimum coverage or lint score on changed lines. |
| [StrykerJS](https://github.com/stryker-mutator/stryker-js) | Changes JS/TS source code and runs the tests to see whether they notice. | Does not compare hooks, workflows or recipes between commits. | You want to measure how strong a JS/TS test suite is. |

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
- [Semgrep](https://github.com/semgrep/semgrep) and [its `scan` options](https://github.com/semgrep/semgrep/blob/develop/cli/src/semgrep/commands/scan.py)
- [Danger JS](https://danger.systems/js/) ([repository](https://github.com/danger/danger-js))
- [danger-plugin-no-test-shortcuts](https://github.com/macklinu/danger-plugin-no-test-shortcuts)
- [eslint-plugin-jest](https://github.com/jest-community/eslint-plugin-jest)
- [pytest-error-for-skips](https://pypi.org/project/pytest-error-for-skips/)
- [diff-cover](https://github.com/Bachmann1234/diff_cover)
- [StrykerJS](https://github.com/stryker-mutator/stryker-js)
