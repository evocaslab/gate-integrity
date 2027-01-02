# Design: the Rust port and the next checks

Status: proposed, 2026-12-23. No code of the port exists yet. Amended 2026-12-26 with a proposal that is not accepted:
[where the crate lives](#proposed-amendment-where-the-crate-lives). Until it is, the sections below stand as written.

This note joins two consultation notes of 2026-12-19 (a design opinion from a large model and a live web search) with a
reading of the Python code. Claims about other tools and crates come from that search and were not checked again: check
versions and licences before adding a dependency.

## Goal

The same command, `gate-integrity`, as one native binary: no Python or uv needed where it runs, a start in a few
milliseconds, and checks that understand the files they judge instead of only their added lines.

## Why its own tool

The search found parts of this elsewhere, none of them the whole: lint plugins for AI-written code
(`eslint-plugin-ai-guard`, JavaScript), scripts that match suppressions in a diff (`codemyrules`), and static analysis
of GitHub Actions (`zizmor`, `actionlint`), which judges a workflow but not whether a change made it weaker. Missing is a
language-neutral command that compares two states, reads configuration by meaning and accepts a recorded reason.

## Shape

- A standalone crate: `lib.rs` with the rules, a thin `main.rs`. Another tool (a development-flow checker) may later
  offer it as a subcommand over the same library; the standalone command stays the product.
- Published to crates.io and to PyPI as a binary wheel (`maturin`, `bindings = "bin"`), under the name
  `evocaslab-gate-integrity`.
- Git is run as a subprocess, with `--no-ext-diff` and `--find-renames`, so the user's git settings cannot change what
  is read.
- Self-protection: a change must not be judged by rules it has just edited. In CI the binary version and the
  configuration come from the base ref, and a change of the tool's own pin or configuration is itself a finding.

## Two engines

1. **Configuration, by meaning.** Read `git show base:path` and `git show head:path`, parse both, compare the parsed
   values: the pre-commit config and hook manifest (as today), linter and compiler settings, coverage settings and
   GitHub Actions workflows. Reformatting gives no finding. A file that parsed before and does not now is a finding.
2. **Source, by diff.** `git diff -U3 --find-renames --no-ext-diff`, a small string and comment lexer per language, a
   literal prefilter (Aho-Corasick) before compiled regexes, all behind a `Detector` trait. No syntax-tree grammars at
   first; `ast-grep-core` or `tree-sitter` can come later behind the same trait.

Candidate crates named by the research: `unidiff` or `gitpatch` (diff parsing), `toml`, `serde_json`, `yaml-rust2` or
`saphyr` (YAML), `serde-sarif` (later).

## The recorded reason

The `Gate-change: <reason>` commit trailer stays the only way to accept a finding. No inline suppression comments: they
would be one more thing to weaken.

## Output contract

- Exit codes: 0 nothing weakened or a reason recorded, 1 findings without a reason, 2 the tool could not judge (today
  a failure to run is a Python traceback with exit code 1, the same code as a finding).
- `--format json` with a schema version. Today `--json` prints `base`, `head`, `findings` (`path`, `kind`, `line`) and
  `reason_recorded`; the port keeps these keys and the `--json` flag.

## Parity first

The port replaces the Python command only when it does what the command does now:

1. Turn the tests that call functions into cases run against the command line (two states in, finding kinds out), and
   run them against both implementations.
2. Port the hook-set, manifest, `offline` setting and text rules with the same finding kinds.
3. Compare both on the history of real repositories and explain every difference.
4. Only then remove the Python package. New rules come after that, so a difference is never ambiguous.

## Gaps in the Python code, to close in the port

Read from `check.py` on 2026-12-23:

- A deleted test file gives no finding: with `+++ /dev/null` the removed lines are never judged. (Closed since.)
- New files that git does not track yet are not scanned in the working-tree mode.
- The diff is taken without `--no-ext-diff`, so a configured external diff tool can change what is read.
- Lines are judged alone (`-U0`): a construct split over changed and unchanged lines is missed.
- The list of ignored paths is written into the code and fits one repository layout. It should be a default that the
  checked repo cannot widen without a finding.
- One `Gate-change:` line anywhere in the range accepts every finding in it. (Since 2027-01-02 a line may name a file.)

## New checks, after parity

| Area | Finding |
| --- | --- |
| Linter and compiler settings (`pyproject.toml`, `ruff.toml`, `Cargo.toml` lints, ESLint, `tsconfig`, `deny.toml`, `.shellcheckrc`) | a rule turned off or lowered, an ignore or exclude added, strictness reduced, a coverage floor lowered |
| Test code, hunk-aware | an assertion that cannot fail, a failure swallowed across unchanged lines |
| GitHub Actions | a job or check step removed, `continue-on-error` or a false `if:` added, a trigger or path filter narrowed, a timeout raised |

Each rule needs a case that finds the weakening and a case that lets the honest change pass.

## Ways to use it, in order

1. A composite GitHub Action: a checksum-verified binary, `::error` annotations, configuration from the base ref.
2. The versioned JSON output.
3. `.pre-commit-hooks.yaml`: a `pre-push` hook and a `--staged` mode.
4. SARIF, and a result record for score tools.

## At the switch to public

The tree keeps the runner placement of a private repo until then. The commit that goes public changes:

- `.github/workflows/dev-flow.yml` and `release.yml`: every `runs-on` expression becomes `ubuntu-latest`. A public repo
  must not name a self-hosted runner, and the readiness check's `self-hosted` line fails until this is done.
- `release.yml`: the `if:` that skips the release in a private copy can stay or go.
- `dev-flow.yml`: `--force` on the `just` install and its comment can go.
- The drafts `ci.yml` and `pages.yml` move to `.github/workflows/` (done 2026-12-29).

## Order of work

Public copy of the current tree (without its earlier history), then the port to parity, then the new checks.

## Proposed amendment: where the crate lives

Proposed 2026-12-26, not accepted. The port stays a standalone crate, library plus thin binary, as
[D-261223](../decisions/D-261223-rust-standalone-crate.md) chose. Only its place changes: `crates/gate-integrity` in the
workspace of [tierline](https://github.com/evocaslab/tierline), not a Rust workspace of its own in this repo.

It is not the option that decision refused, a subcommand of a flow checker. The program keeps its own binary and can be
used without tierline. Two programs live in that workspace this way already, `splitcheck` and `gitlanded`.

What a user keeps: the command `gate-integrity`, the `--json` flag and its keys, the exit codes of the output contract,
the `Gate-change:` trailer and the package name `evocaslab-gate-integrity`.

| | A repo of its own | A crate in tierline's workspace |
| --- | --- | --- |
| Toolchain, lints, dependency checks, CI | set up and kept a second time | already there |
| Version | its own | the workspace's: a release of one raises both, unless the crate sets its own |
| Release workflow | a new one | must learn a second program: today it publishes only the tierline packages |
| Issues and front page | its own | shared; the program needs its own README in its folder |
| Moving later | nothing to move | possible while the boundary below holds |

Rules that keep it standalone:

- The new crate and the tierline crates never depend on each other. `scripts/quality/check-boundaries.sh` there
  checks this for the two other programs and gets the same check for this one.
- Both programs read hook configuration. Under that rule the reader is written twice or becomes a small third crate.
  Start with two; share only after parity, when the common part is known.
- It stays offline: it reads git and files, nothing else.

Order of work under this proposal: the parity cases first, here, against the Python command; then the crate there until
it passes them; then the new checks. This repo keeps its tags, because existing installs pin them, and is archived only
after they have moved. The Python tree would not have to be published first, which departs from the order above.

To accept it, the maintainer decides two things: the place, which gives D-261223 a successor because its "release
process of its own" no longer holds as written, and whether the Python tree is still published before the port.
