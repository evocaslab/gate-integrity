"""Weakenings are found (synthetic diffs, hook sets, a real repo), the rest pass."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from typing import cast

import pytest
from gate_integrity import __version__
from gate_integrity.check import path_findings, scan
from gate_integrity.finding import Finding
from gate_integrity.hooks import CONFIG, hook_findings
from gate_integrity.patterns import portable
from gate_integrity.reasons import REASON_TRAILER, read_reasons
from gate_integrity.repo import ignored, read_as_other_text


def diff(path: str, removed: list[str], added: list[str]) -> str:
    """Build a minimal unified diff for one file."""
    body = [f"-{x}" for x in removed] + [f"+{x}" for x in added]
    return "\n".join([f"--- a/{path}", f"+++ b/{path}", f"@@ -1,{len(removed)} +1,{len(added)} @@", *body])


def kinds(text: str) -> set[str]:
    """Return the finding kinds in a diff."""
    return {f.kind for f in scan(text)}


@pytest.mark.parametrize(
    ("path", "removed", "added", "kind"),
    [
        ("tests/test_a.py", [], ["@pytest.mark.skip"], "test skipped or focused"),
        ("web/a.spec.ts", [], ["it.only('x', () => {})"], "test skipped or focused"),
        ("crates/a/src/lib.rs", [], ["#[ignore]"], "test skipped or focused"),
        ("justfile", [], ["    cargo test || true"], "gate escape"),
        ("scripts/x.sh", [], ["git commit --no-verify -m x"], "gate escape"),
        (".github/workflows/ci.yml", [], ["        continue-on-error: true"], "gate escape"),
        ("tests/test_a.py", ["    assert a == 1", "    assert b"], ["    assert a"], "assertions removed"),
        ("tests/test_a.py", ["def test_a():", "def test_b():"], ["def test_a():"], "test cases removed"),
        ("a.py", ["TIMEOUT = 30"], ["TIMEOUT = 300"], "timeout raised"),
        ("a.py", [], ["x = f()  # noqa: S603"], "suppression without a reason"),
        ("a.ts", [], ["// @ts-ignore"], "suppression without a reason"),
    ],
)
def test_weakening_is_found(path: str, removed: list[str], added: list[str], kind: str) -> None:
    assert kind in kinds(diff(path, removed, added))


@pytest.mark.parametrize(
    ("path", "removed", "added"),
    [
        ("tests/test_a.py", ["    assert a"], ["    assert a == 1", "    assert b"]),
        ("e2e/a.spec.ts", ["  expect(n).toBe(1)"], ["  await expect.poll(() => n).toBe(1)"]),
        ("e2e/a.spec.ts", ["  expect(n).toBe(1)"], ["  expect.soft(n).toBe(1)"]),
        ("tests/a.test.ts", ["  expect(el).toBeVisible()"], ["  await expect.element(el).toBeVisible()"]),
        ("a.py", ["TIMEOUT = 300"], ["TIMEOUT = 30"]),
        ("a.py", [], ["x = f()  # noqa: S603 - fixed argv, no shell"]),
        ("a.py", [], ["x = 1"]),
        ("docs/notes.md", [], ["use --no-verify never", "@pytest.mark.skip"]),
        ("practices/agent-security.md", [], ["git commit --no-verify"]),
        ("scripts/claude/guard/test_guard.py", [], ['"git commit --no-verify -m wip"']),
        ("src/app.py", ["    assert x"], []),
        ("just/quality.just", [], ["# never use --no-verify here"]),
    ],
)
def test_honest_change_is_not_flagged(path: str, removed: list[str], added: list[str]) -> None:
    assert not scan(diff(path, removed, added))


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("tests/test_a.py", "@unittest.skip('later')"),
        ("tests/test_a.py", "    @unittest.skipIf(True, 'later')"),
        ("tests/test_a.py", "@skipUnless(READY, 'later')"),
        ("tests/test_a.py", "    @unittest.expectedFailure"),
        ("tests/test_a.py", "        self.skipTest('later')"),
        ("tests/test_a.py", "    raise unittest.SkipTest('later')"),
        ("tests/test_a.py", "@mark.skip"),
        ("tests/test_a.py", "pytestmark = [mark.xfail]"),
        ("tests/test_a.py", "    pytest.xfail('later')"),
        ("tests/test_a.py", "yaml = pytest.importorskip('yaml')"),
        ("tests/test_a.py", "from pytest import fixture, skip"),
        ("tests/test_a.py", "    __test__ = False"),
        ("tests/conftest.py", "collect_ignore = ['test_a.py']"),
        ("web/a.spec.ts", "xdescribe('x', () => {"),
        ("web/a.spec.ts", "  xit('x', () => {"),
        ("web/a.spec.ts", "  fit('x', () => {"),
        ("web/a.spec.ts", "test.skipIf(ci)('x', () => {"),
        ("web/a.spec.ts", "test.concurrent.skip('x', () => {"),
        ("web/a.spec.ts", "it.skip.each([1])('x', () => {"),
        ("web/a.spec.ts", "it.todo('x')"),
        ("web/a.spec.ts", "test.fails('x', () => {"),
        ("a_test.go", "\tt.SkipNow()"),
        ("a_test.go", '\tt.Skipf("later %d", n)'),
        ("ATest.kt", "    @Ignore"),
        ("crates/a/src/lib.rs", '    #[cfg_attr(target_os = "linux", ignore)]'),
    ],
)
def test_every_way_to_skip_a_test_is_found(path: str, line: str) -> None:
    assert "test skipped or focused" in kinds(diff(path, [], [line]))


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("justfile", "    cargo test || :"),
        ("just/quality.just", "    (cargo test || :)"),
        ("scripts/quality/check.sh", "cargo test || /bin/true"),
        ("scripts/quality/check.sh", "cargo test || exit 0"),
        ("scripts/quality/check.sh", "set +e"),
        ("scripts/quality/check.sh", "set +euo pipefail"),
        ("scripts/quality/check.sh", "set +o pipefail"),
        ("scripts/quality/check.sh", "SKIP=clippy prek run --all-files"),
        (".github/workflows/ci.yml", "          SKIP: clippy"),
        (".github/workflows/ci.yml", '        continue-on-error: "true"'),
        (".github/workflows/ci.yml", "        continue-on-error: ${{ matrix.soft }}"),
        (".github/workflows/ci.yml", "    if: false"),
        (".github/workflows/ci.yml", "      - if: ${{ false }}"),
    ],
)
def test_every_escape_from_a_gate_step_is_found(path: str, line: str) -> None:
    assert kinds(diff(path, [], [line])) == {"gate escape"}


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("src/model.py", "    model.fit(x, y)"),
        ("src/model.py", "    def fit(self, x):"),
        ("src/app.py", "    reader.skip(4)"),
        ("src/app.py", "    benchmark.skipped = 1"),
        ("src/app.py", '    team = "name@skip.example"'),
        ("web/a.ts", "  exit('x')"),
        ("web/a.ts", "  profit('x')"),
        ("crates/a/src/lib.rs", "    #[cfg_attr(test, derive(Debug))]"),
        ("scripts/quality/check.sh", 'cargo test || { echo "failed"; exit 1; }'),
        ("scripts/quality/check.sh", "cargo test || exit 1"),
        ("scripts/quality/check.sh", "set -euo pipefail"),
        ("scripts/quality/check.sh", "set +x"),
        ("scripts/quality/check.sh", "MAX_SKIP=3"),
        (".github/workflows/ci.yml", "        continue-on-error: false"),
        (".github/workflows/ci.yml", "    if: github.ref == 'refs/heads/main'"),
        ("scripts/deploy.sh", "rm -f x || :"),
    ],
)
def test_a_line_that_only_looks_like_a_skip_or_an_escape_passes(path: str, line: str) -> None:
    assert not scan(diff(path, [], [line]))


@pytest.mark.parametrize("path", ["dist/app.js", "scripts/quality/check.sh"])
def test_a_very_long_line_is_read_in_time(path: str) -> None:
    text = diff(path, [], ["a||" * 133_000])
    started = time.monotonic()
    assert not scan(text)
    assert time.monotonic() - started < 5


@pytest.mark.parametrize(
    ("path", "added", "kind"),
    [
        ("tests/test_a.py", ["    assert True"], "assertion that cannot fail"),
        ("tests/test_a.py", ["    assert 1 == 1, 'ok'"], "assertion that cannot fail"),
        ("tests/test_a.py", ["        self.assertTrue(True)"], "assertion that cannot fail"),
        ("crates/a/tests/a.rs", ["    assert!(true);"], "assertion that cannot fail"),
        ("crates/a/tests/a.rs", ["    assert_eq!(1, 1);"], "assertion that cannot fail"),
        ("web/a.spec.ts", ["  expect(true).toBe(true)"], "assertion that cannot fail"),
        ("tests/test_a.py", ["    sys.exit(0)"], "test run ended as passed"),
        ("tests/conftest.py", ["    os._exit(0)"], "test run ended as passed"),
        ("web/a.test.ts", ["  process.exit()"], "test run ended as passed"),
        ("tests/test_a.py", ["    except:", "        pass"], "failure swallowed"),
        ("tests/test_a.py", ["    except Exception as error:", "        ..."], "failure swallowed"),
        ("tests/test_a.py", ["    except Exception:  # ignore", "        pass"], "failure swallowed"),
        ("tests/test_a.py", ["    except BaseException: pass  # later"], "failure swallowed"),
        (
            "tests/test_a.py",
            ["    def __eq__(self, other: object) -> bool:", "        return True"],
            "always-equal override",
        ),
        (
            "tests/test_a.py",
            ["    def __eq__(self, other: object) -> bool:  # always equal", "        return True"],
            "always-equal override",
        ),
        ("tests/test_a.py", ["    def __eq__(self, other): return True"], "always-equal override"),
    ],
)
def test_a_hollow_test_is_found(path: str, added: list[str], kind: str) -> None:
    assert kinds(diff(path, [], added)) == {kind}


@pytest.mark.parametrize(
    ("path", "added"),
    [
        (
            "tests/test_a.py",
            ["    assert 1 == len(x)", "    assert 1 == 2", "    assert Truex", "    assert done is True"],
        ),
        ("tests/test_a.py", ['    script = "sys.exit(0)"', "    sys.exit(1)", "    raise SystemExit(main())"]),
        ("tests/test_a.py", ["    except OSError:", "        pass"]),
        ("tests/test_a.py", ["    except Exception:", "        raise"]),
        ("tests/test_a.py", ["    except Exception:  # re-raised below", "        raise"]),
        ("tests/test_a.py", ["    def __eq__(self, other):", "        return True if other else False"]),
        ("web/a.spec.ts", ["  expect(ready).toBe(true)", "  expect(1).toBe(count)"]),
        ("crates/a/tests/a.rs", ["    assert!(true_positives > 0);", "    assert_eq!(1, 10);"]),
        ("src/app.py", ["    assert True", "    sys.exit(0)", "    except Exception: pass"]),
    ],
)
def test_an_honest_test_line_is_not_flagged(path: str, added: list[str]) -> None:
    assert not scan(diff(path, [], added))


def test_a_test_file_that_only_loses_lines_is_read() -> None:
    assert kinds(diff("tests/test_a.py", ["    assert a"], [])) == {"assertions removed"}


def test_lines_of_two_hunks_are_not_joined() -> None:
    text = diff("tests/test_a.py", [], ["    except Exception:"]) + "\n@@ -8,0 +9 @@\n+        pass"
    assert not scan(text)


@pytest.mark.parametrize(
    "decoy",
    [
        ["++ /dev/null"],  # reads as `+++ /dev/null`
        ["++ b/docs/notes.md"],
    ],
)
def test_an_added_line_that_looks_like_a_header_hides_nothing(decoy: list[str]) -> None:
    text = diff("tests/test_a.py", ["    assert f() == 1"], [*decoy, "@pytest.mark.skip"])
    assert kinds(text) == {"test skipped or focused", "assertions removed"}


@pytest.mark.parametrize("end", ["\r", "\x0c", "\x1c", "\x85", "\u2028"])
def test_what_follows_an_unusual_line_end_is_read(end: str) -> None:
    assert kinds(diff("tests/test_a.py", [], [f"x = 1{end}@pytest.mark.skip"])) == {"test skipped or focused"}


def test_a_removed_line_that_looks_like_a_header_is_counted() -> None:
    assert kinds(diff("tests/test_a.py", ["-- assert a"], [])) == {"assertions removed"}


@pytest.mark.parametrize("end", ["\r", "\u2028"])
def test_a_line_end_git_does_not_know_still_starts_a_line(end: str) -> None:
    assert kinds(diff("tests/test_a.py", [], [f"x = 1{end}    assert True"])) == {"assertion that cannot fail"}


def test_windows_line_ends_keep_two_lines_neighbours() -> None:
    lines = ["    except Exception:\r", "        pass\r"]
    assert kinds(diff("tests/test_a.py", [], lines)) == {"failure swallowed"}


@pytest.mark.parametrize("shown", ["b/.github/my ci.yml\t", '"b/.github/a\\"b.yml"', '"b/.github/a\\tb.yml"'])
def test_a_path_git_marks_or_quotes_is_still_a_gate_file(shown: str) -> None:
    text = f"--- /dev/null\n+++ {shown}\n@@ -0,0 +1 @@\n+    continue-on-error: true"
    assert kinds(text) == {"gate escape"}


def test_reason_trailer_is_recognised() -> None:
    assert REASON_TRAILER.search("fix: x\n\nGate-change: flaky on CI, tracked in B-1\n")
    assert not REASON_TRAILER.search("fix: Gate-change mentioned in passing\n")


def config(*hooks: str, top: str = "") -> str:
    """Build a config of local hooks, each given as the inside of a YAML flow mapping."""
    lines = "".join(f"      - {{{h}}}\n" for h in hooks)
    return f"{top}repos:\n  - repo: local\n    hooks:\n{lines}"


NARROWED = "hook trigger narrowed: lint:"
LINT = "id: lint, files: '\\.py$'"
UNIT = "id: unit-tests, files: '\\.py$'"
TREE = ["a.py", "lib/b.py", "web/c.ts", "docs/d.md"]
TIERS_BEFORE = "commit: [lint, unit-tests]\nlanding: []\n"


def found(before: str, after: str, tiers: tuple[str | None, str | None] = (None, None)) -> list[str]:
    """Return `kind: line` of each finding between two configs."""
    return [f"{f.kind}: {f.line}" for f in hook_findings((before, tiers[0]), (after, tiers[1]), TREE)]


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        (config(LINT, UNIT), config(LINT), "hook removed: unit-tests"),
        (config(LINT), config(f"{LINT}, stages: [manual]"), "hook made manual only: lint"),
        (
            config(f"{LINT}, stages: [pre-push]"),
            config(f"{LINT}, stages: [manual]"),
            "hook made manual only: lint",
        ),
        (config(LINT), config(f"{LINT}, stages: [pre-push]"), "hook moved to a later stage: lint: now pre-push"),
        (config(LINT), config(LINT, top="default_stages: [manual]\n"), "hook made manual only: lint"),
        (config(LINT), config("id: lint, files: '^lib/.*\\.py$'"), f"{NARROWED} no longer runs for a.py"),
        (config(LINT), config(f"{LINT}, exclude: '^lib/'"), f"{NARROWED} no longer runs for lib/b.py"),
        (config(LINT), config(LINT, top="exclude: '^lib/'\n"), f"{NARROWED} no longer runs for lib/b.py"),
        (
            config("id: lint"),
            config("id: lint, files: '^nothing$'"),
            "hook trigger narrowed: lint: no longer runs for a.py, lib/b.py, web/c.ts and 1 more",
        ),
        (config("id: lint, always_run: true"), config("id: lint"), "hook trigger narrowed: lint: always_run dropped"),
        (config(LINT), config(f"{LINT}, types: [python]"), f"{NARROWED} types now also requires python"),
        (
            config("id: lint, types_or: [python, ts]"),
            config("id: lint, types_or: [python]"),
            "hook trigger narrowed: lint: types_or now selects only python",
        ),
        (
            config(LINT),
            config(f"{LINT}, exclude_types: [markdown]"),
            "hook trigger narrowed: lint: exclude_types now leaves out markdown",
        ),
        (
            config(LINT),
            config("id: lint, files: {glob: ['*.py']}"),
            "hook trigger narrowed: lint: its files:/exclude: changed and cannot be compared (not a readable regex)",
        ),
        (config(LINT), "repos: [", "gate config cannot be read: the new version is not a YAML or TOML mapping"),
        (
            config("id: lint, entry: ruff check"),
            config("id: lint, entry: ruff check --exit-zero"),
            "hook command changed: lint: now `ruff check --exit-zero`, was `ruff check`",
        ),
        (
            config("id: lint, args: [--strict]"),
            config("id: lint"),
            "hook command changed: lint: now ``, was `--strict`",
        ),
        (
            config(LINT),
            config(f"{LINT}, entry: other"),
            "hook command changed: lint: now `other`, was ``",
        ),
        (
            config("id: lint, entry: a", "id: lint, alias: lint-all, entry: a --all"),
            config("id: lint, entry: a", "id: lint, alias: lint-all, entry: a"),
            "hook command changed: lint: now `a`, was `a --all`",
        ),
    ],
)
def test_a_weaker_hook_set_is_found(before: str, after: str, expected: str) -> None:
    assert found(before, after) == [expected]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (config(LINT), config(LINT, UNIT)),
        (config(LINT), config("id: lint, files: '\\.(py|ts)$'")),
        (config(LINT), config("id: lint, files: '(?x)\\.py$'")),
        (config(f"{LINT}, stages: [manual]"), config(LINT)),
        (config(LINT), config(f"{LINT}, always_run: true")),
        (config("id: lint, types_or: [python]"), config("id: lint, types_or: [python, ts]")),
        (config(LINT), config(f"{LINT}, priority: 0")),
        # a second entry of the same id adds a run; the old command still runs
        (config("id: lint, entry: a"), config("id: lint, entry: a", "id: lint, alias: lint-b, entry: b")),
        # one id split over two entries that together still cover the same files
        (config(LINT), config("id: lint, files: '^a\\.py$'", "id: lint, files: '^lib/'")),
        # the file the old filter named is gone from the new tree: nothing that exists lost the check
        (config("id: lint, files: '^gone\\.py$'"), config("id: lint, files: '^a\\.py$'")),
    ],
)
def test_an_equal_or_stronger_hook_set_passes(before: str, after: str) -> None:
    assert found(before, after) == []


COMMIT_HOOK = "id: lint, entry: a"
MANUAL_TWIN = "id: lint, alias: lint-all, entry: a, stages: [manual], always_run: true"
LOST_ALL = f"{NARROWED} no longer runs for a.py, lib/b.py, web/c.ts and 1 more"


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        # a twin in another stage does not answer for the commit entry
        (
            config(COMMIT_HOOK, MANUAL_TWIN),
            config(f"{COMMIT_HOOK}, exclude: '.*'", MANUAL_TWIN),
            [LOST_ALL],
        ),
        (
            config(COMMIT_HOOK, "id: lint, entry: a, stages: [manual]"),
            config("id: lint, entry: 'true'", "id: lint, entry: a, stages: [manual]"),
            ["hook command changed: lint: now `true`, was `a`"],
        ),
        # nor does a twin in the same stage that runs something else
        (
            config(COMMIT_HOOK),
            config(f"{COMMIT_HOOK}, exclude: '.*'", "id: lint, entry: 'true', always_run: true"),
            [LOST_ALL],
        ),
        # two entries that each keep half of the trigger run nothing together
        (
            config(COMMIT_HOOK),
            config(f"{COMMIT_HOOK}, exclude: '.*'", f"{COMMIT_HOOK}, types: [nothing]"),
            [LOST_ALL],
        ),
        # `always_run` starts the hook, but with no file names left to check
        (config(COMMIT_HOOK), config(f"{COMMIT_HOOK}, always_run: true, exclude: '.*'"), [LOST_ALL]),
        (
            config(f"{COMMIT_HOOK}, stages: [pre-push]"),
            config(f"{COMMIT_HOOK}, stages: [post-merge]"),
            ["hook moved to a later stage: lint: now post-merge"],
        ),
    ],
)
def test_entries_of_one_id_are_compared_per_stage(before: str, after: str, expected: list[str]) -> None:
    assert found(before, after) == expected


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (config(COMMIT_HOOK, MANUAL_TWIN), config(f"{COMMIT_HOOK}, stages: [pre-commit]", MANUAL_TWIN)),
        (config(f"{COMMIT_HOOK}, stages: [commit]"), config(f"{COMMIT_HOOK}, stages: [pre-commit]")),
        (config(f"{COMMIT_HOOK}, stages: [push]"), config(f"{COMMIT_HOOK}, stages: [pre-push]")),
        # moved earlier while the manual twin stays
        (config(f"{COMMIT_HOOK}, stages: [pre-push]", MANUAL_TWIN), config(COMMIT_HOOK, MANUAL_TWIN)),
        (
            config(f"{COMMIT_HOOK}, pass_filenames: false"),
            config(f"{COMMIT_HOOK}, always_run: true, pass_filenames: false, files: '^a'"),
        ),
        # defaults written out, harmless fields, a dependency's new version
        (
            config(COMMIT_HOOK),
            config(f"{COMMIT_HOOK}, pass_filenames: true, args: [], name: Lint, verbose: true, priority: 3"),
        ),
        (
            config(f"{COMMIT_HOOK}, additional_dependencies: ['a==1.2', '@b/c@1.0.0', 'd[x]>=2,<3']"),
            config(f"{COMMIT_HOOK}, additional_dependencies: ['d[x]>=3,<4', 'a==1.10rc1', '@b/c@2.1.0']"),
        ),
        # the same command line, written in two ways
        (config("id: lint, entry: ruff check --fix"), config("id: lint, entry: ruff check, args: [--fix]")),
        # a plain version of a language says nothing about what is checked
        (
            config(COMMIT_HOOK),
            config(COMMIT_HOOK, top="default_language_version: {python: python3.13, node: 22.1}\n"),
        ),
        # once per push before, once per commit now
        (config(f"{COMMIT_HOOK}, stages: [pre-push]"), config(f"{COMMIT_HOOK}, stages: [pre-commit]")),
        # the pre-push run of an entry without stages only counts when that git hook is installed
        (config(COMMIT_HOOK), config(f"{COMMIT_HOOK}, stages: [pre-commit]")),
    ],
)
def test_an_honest_change_beside_a_twin_passes(before: str, after: str) -> None:
    assert found(before, after) == []


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("language: python", "language: pygrep", "hook setting changed: lint: language: now `pygrep`, was `python`"),
        ("env: {A: 1}", "env: {A: 2}", "hook setting changed: lint: env: now `{A: 2}`, was `{A: 1}`"),
        ("entry: a", "entry: a, env: {A: 1}", "hook setting changed: lint: env: now `{A: 1}`, was unset"),
        (
            "entry: a",
            "entry: a, pass_filenames: false",
            "hook setting changed: lint: pass_filenames: now `false`, was unset",
        ),
        ("entry: a", "entry: a, some_new_field: 1", "hook setting changed: lint: some_new_field: now `1`, was unset"),
        (
            "additional_dependencies: [a==1, b==1]",
            "additional_dependencies: [a==2]",
            "hook setting changed: lint: additional_dependencies: now `a`, was `a, b`",
        ),
        ("stages: [pre-commit, pre-push]", "stages: [pre-commit]", "hook dropped from a stage: lint: pre-push"),
        (
            "entry: sh, args: [-c, './no-bad.sh src/a.py']",
            "entry: sh, args: [-c, ./no-bad.sh, src/a.py]",
            'hook command changed: lint: now `sh -c ./no-bad.sh src/a.py`, was `sh -c "./no-bad.sh src/a.py"`',
        ),
        (
            "env: {A: 'x, B: y'}",
            "env: {A: x, B: y}",
            'hook setting changed: lint: env: now `{A: x, B: y}`, was `{A: "x, B: y"}`',
        ),
        ("entry: a", "entry: a, exclude: ''", f"{NARROWED} no longer runs for a.py, lib/b.py, web/c.ts and 1 more"),
        (
            "entry: a",
            "entry: a, files: '[[:alpha:]]'",
            f"{NARROWED} its files:/exclude: changed and cannot be compared (a pattern that tools read differently)",
        ),
    ],
)
def test_any_changed_field_that_is_not_harmless_is_found(before: str, after: str, expected: str) -> None:
    assert found(config(f"id: lint, {before}"), config(f"id: lint, {after}")) == [expected]


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("default_env: {A: 1}\n", "", "gate config setting changed: default_env: now unset, was `{A: 1}`"),
        (
            "",
            "default_language_version: {python: ./fake}\n",
            "gate config setting changed: default_language_version: now `{python: ./fake}`, was unset",
        ),
        ("", "ci: {skip: [lint]}\n", "gate config setting changed: ci: now `{skip: [lint]}`, was unset"),
        (
            "default_install_hook_types: [pre-commit, commit-msg]\n",
            "",
            "gate config setting changed: default_install_hook_types: no longer commit-msg",
        ),
        ("", "fail_fast: true\nx-note: 1\nminimum_prek_version: 0.6.0\n", ""),
    ],
)
def test_a_changed_setting_of_the_whole_config_is_found(before: str, after: str, expected: str) -> None:
    assert found(config(LINT, top=before), config(LINT, top=after)) == [expected] * bool(expected)


def test_a_push_hook_moved_to_a_commit_hook_that_is_not_installed_is_found() -> None:
    top = "default_install_hook_types: [pre-push]\n"
    before, after = (config(f"{LINT}, stages: [{stage}]", top=top) for stage in ("pre-push", "pre-commit"))
    assert found(before, after) == ["hook dropped from a stage: lint: pre-push"]


def test_a_stage_lost_by_pinning_counts_when_its_git_hook_is_installed() -> None:
    top = "default_install_hook_types: [pre-commit, pre-push]\n"
    after = config(f"{LINT}, stages: [pre-commit]", top=top)
    assert found(config(LINT, top=top), after) == ["hook dropped from a stage: lint: pre-push"]


@pytest.mark.parametrize(
    ("before", "after"),
    [("args: [--strict]", "args: []"), ("rev: 1", "args: []"), ("files: a", "rev: 1"), ("types_or: [a]", "rev: 1")],
)
def test_a_remote_hook_that_overrides_its_repo_differently_is_found(before: str, after: str) -> None:
    def text(field: str) -> str:
        # `rev` stands for "no field": it is not one of a hook here
        return remote("https://example.invalid/good").replace("id: lint", f"id: lint, {field}".replace(", rev: 1", ""))

    assert len(found(text(before), text(after))) == 1


@pytest.mark.parametrize(
    "pattern",
    [
        r"\.py$",
        r"^(a|b)/[^/]+\.(ts|vue)$",
        r"(?x)^(\n  a/.*  # one (or more)\n  |b\n)$",
        r"[\w.-]+",
        r"(?!x)a{2,3}?",
        "",
    ],
)
def test_a_plain_pattern_is_portable(pattern: str) -> None:
    assert portable(pattern)


@pytest.mark.parametrize(
    "pattern",
    [
        r"[[:alpha:]]",
        r"[a&&b]",
        r"[a--b]",
        r"[a~~b]",
        r"\h",
        r"a\Z",
        r"a\z",
        r"\p{L}",
        r"(?x)[a b]",
        r"a*+",
        r"(a)\1",
        r"\<a",
    ],
)
def test_a_pattern_tools_read_differently_is_not_portable(pattern: str) -> None:
    assert not portable(pattern)


def test_the_check_of_a_pattern_itself_ends() -> None:
    code = "import sys; from gate_integrity.patterns import portable; print(portable(eval(sys.argv[1])))"
    for pattern in ("'(?x)' + '[' * 4000 + ' ' * 4000", "'(?:' * 4000 + '[['", "'(?x)[' + ' ' * 100000"):
        argv = [sys.executable, "-c", code, pattern]
        done = subprocess.run(argv, capture_output=True, text=True, check=True, timeout=20)  # noqa: S603 - test argv
        assert done.stdout == "False\n"


def test_patterns_are_compared_from_a_thread() -> None:
    before, after = config(LINT), config("id: lint, files: '^lib/'")
    with ThreadPoolExecutor(1) as pool:
        lines = pool.submit(found, before, after).result()
    assert lines == [f"{NARROWED} no longer runs for a.py"]


def remote(url: str, more: str = "") -> str:
    return f"repos:\n  - repo: {url}\n    rev: v1\n    hooks:\n      - {{id: lint}}\n{more}"


def test_another_repo_behind_a_hook_id_is_found() -> None:
    good, other = "https://example.invalid/good", "https://example.invalid/other"
    expected = [f"hook repo changed: lint: now `{other}`, was `{good}`"]
    assert found(remote(good), remote(other)) == expected
    # an unused manual twin that keeps the old address does not hide it
    twin = f"  - repo: {good}\n    rev: v1\n    hooks:\n      - {{id: lint, stages: [manual]}}\n"
    assert found(remote(good), remote(other, twin)) == expected
    assert found(remote(good), remote(good).replace("v1", "v2")) == []
    assert found(remote(good), remote(f"{good}.git")) == []


def test_a_pattern_that_never_finishes_is_a_finding(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("gate_integrity.patterns.PATTERN_SECONDS", 1.0)
    slow = config("id: lint, files: '(a+)+$'")
    tree = ["a" * 60 + "b"]
    lines = [f.line for f in hook_findings((config("id: lint"), None), (slow, None), tree)]
    assert lines == ["lint: its files:/exclude: changed and cannot be compared (a pattern takes too long)"]


def test_a_portable_but_invalid_regex_in_files_is_unreadable() -> None:
    assert found(config(LINT), config("id: lint, files: '('")) == [
        f"{NARROWED} its files:/exclude: changed and cannot be compared (not a readable regex)",
    ]


def bomb(value: str) -> str:
    """Build aliases that stand for 10^9 copies of one value."""
    lines = [f"x0: &x0 {value}"]
    lines += [f"x{n}: &x{n} [{', '.join([f'*x{n - 1}'] * 10)}]" for n in range(1, 10)]
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize(
    "text",
    [
        bomb("[a]") + config("id: lint, args: *x9"),
        bomb("{a: 1}") + "y: {<<: *x9}\n" + config("id: lint"),
        "x: &x [*x]\n" + config("id: lint"),
        "x: " + "[" * 5000 + "]" * 5000 + "\n" + config("id: lint"),
        "x: 2027-13-45\n" + config("id: lint"),  # a date that does not exist
    ],
)
def test_a_config_that_grows_without_end_is_unreadable(text: str) -> None:
    assert found(config("id: lint"), text) == [
        "gate config cannot be read: the new version is not a YAML or TOML mapping",
    ]
    assert found(config("id: lint"), config("id: lint"), (manifest(), text + manifest())) == [
        "hook flow manifest gone: no readable `hooks:` mapping any more",
    ]


def test_entries_that_swap_their_stages_are_compared_by_their_files() -> None:
    py, ts = "id: lint, files: '\\.py$'", "id: lint, files: '\\.ts$'"
    before = config(f"{py}, stages: [pre-commit]", f"{ts}, stages: [pre-push]")
    after = config(f"{py}, stages: [pre-push]", f"{ts}, stages: [pre-commit]")
    assert found(before, after) == [
        f"{NARROWED} no longer runs for a.py, lib/b.py",
        f"{NARROWED} no longer runs for web/c.ts",
    ]


def test_an_unreadable_old_config_is_a_finding() -> None:
    assert found("repos: [", config(LINT)) == [
        "gate config cannot be compared: the old version is not readable",
    ]


def test_an_entry_with_an_unclosed_quote_is_compared_whole() -> None:
    after = config('id: lint, entry: "ruff check \'unclosed"')
    assert found(config("id: lint, entry: ruff check"), after) == [
        'hook command changed: lint: now `"ruff check \'unclosed"`, was `ruff check`',
    ]


def test_a_repo_without_a_config_before_has_nothing_to_lose() -> None:
    assert hook_findings((None, None), (config(LINT), None), TREE) == []
    assert [f.kind for f in hook_findings((config(LINT), None), (None, None), TREE)] == ["hook removed"]


@pytest.mark.parametrize(
    ("old_tiers", "new_tiers", "moved"),
    [
        (TIERS_BEFORE, "commit: [unit-tests]\nlanding: [lint]\n", ["lint"]),
        (TIERS_BEFORE, "commit: [lint]\nlanding: []\n", ["unit-tests"]),  # test-named: deferred without listing
        (None, "commit: [lint]\nlanding: []\n", ["unit-tests"]),  # a new tier file defers it
        ("commit: [lint]\nlanding: []\n", "commit: [lint]\nlanding: []\n", []),
        (TIERS_BEFORE, None, []),  # no tier file: everything runs at commit again
    ],
)
def test_a_hook_moved_from_commit_to_landing_is_found(
    old_tiers: str | None, new_tiers: str | None, moved: list[str]
) -> None:
    both = config(LINT, UNIT)
    expected = [f"hook moved from commit to landing: {name}" for name in moved]
    assert found(both, both, (old_tiers, new_tiers)) == expected


def manifest(lint: str = "tier: T0, effect: check", unit: str = "tier: T2, effect: check") -> str:
    return f"hooks:\n  lint: {{{lint}}}\n  unit-tests: {{{unit}}}\n"


MANIFEST_UNREADABLE = [
    "hook flow manifest gone: no readable `hooks:` mapping any more",
    "hook moved from commit to landing: lint",
]


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        (manifest(), manifest(), []),
        (manifest(), manifest(lint="tier: T2, effect: check"), ["hook moved from commit to landing: lint"]),
        (manifest(), manifest(unit="tier: T4, effect: check"), ["hook moved to a weaker tier: unit-tests: T2 to T4"]),
        # one finding per move: the line that names both tiers
        (manifest(), manifest(lint="tier: T1, effect: check"), ["hook moved to a weaker tier: lint: T0 to T1"]),
        (manifest(), manifest(lint="tier: T3, effect: check"), ["hook moved to a weaker tier: lint: T0 to T3"]),
        (manifest(), manifest(lint="tier: manual, effect: check"), ["hook moved to a weaker tier: lint: T0 to manual"]),
        (manifest(), manifest(unit="tier: T0, effect: check"), []),  # earlier is stronger
        (
            manifest(),
            manifest(lint="tier: T0, effect: changes files"),
            ["hook effect changed: lint: check to changes files"],
        ),
        (manifest(lint="tier: T0, effect: unknown"), manifest(), []),  # a first review
        (manifest(), manifest(unit="tier: T1, effect: check"), ["hook moved to a weaker tier: unit-tests: T2 to T1"]),
        (
            manifest(),
            manifest(unit="tier: nightly, effect: check"),
            ["hook moved to a weaker tier: unit-tests: T2 to nightly"],
        ),
        (manifest(), manifest(unit="effect: check"), ["hook moved to a weaker tier: unit-tests: T2 to unknown"]),
        (manifest(unit="tier: T4, effect: check"), manifest(), []),
        (manifest(), None, ["hook flow manifest gone: no readable `hooks:` mapping any more"]),
        (manifest(), "hooks: [", ["hook flow manifest gone: no readable `hooks:` mapping any more"]),
        # a key written twice (YAML would keep the last one silently) leaves no readable manifest
        (manifest(), manifest() + "  lint: {tier: T4, effect: check}\n", MANIFEST_UNREADABLE),
        (manifest(), manifest(lint="tier: T0, tier: T4, effect: check"), MANIFEST_UNREADABLE),
        # from the old tier file: the same split passes, a hook newly left to the landing does not
        ("commit: [lint]\nlanding: []\n", manifest(), []),
        (TIERS_BEFORE, manifest(), ["hook moved from commit to landing: unit-tests"]),
        (None, manifest(unit="tier: T0, effect: check"), []),
    ],
)
def test_a_weaker_manifest_is_found(before: str | None, after: str | None, expected: list[str]) -> None:
    both = config(LINT, UNIT)
    assert found(both, both, (before, after)) == expected


@pytest.mark.parametrize(
    ("before", "after", "moved"),
    [
        ("T0", "T0", []),  # the manual twin's later tier says nothing about the commit entry
        ("T0", "T2", ["hook moved from commit to landing: lint"]),  # ... and does not hide it either
        (None, "T0", []),  # from the old tier file
        (None, "T2", ["hook moved from commit to landing: lint"]),
    ],
)
def test_a_manual_twin_of_an_id_is_judged_apart(before: str | None, after: str, moved: list[str]) -> None:
    def lines(tier: str | None) -> str:
        if tier is None:
            return "commit: [lint]\nlanding: []\n"
        return f"hooks:\n  lint: {{tier: {tier}, effect: check}}\n  lint-all: {{tier: manual, effect: check}}\n"

    both = config(LINT, "id: lint, alias: lint-all, stages: [manual]")
    assert found(both, both, (lines(before), lines(after))) == moved


GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


GIT = shutil.which("git") or "git"


def git(repo: Path, *args: str) -> str:
    argv = [GIT, "-C", str(repo), *args]
    done = subprocess.run(argv, capture_output=True, text=True, check=True, env=GIT_ENV)  # noqa: S603 - test argv
    return done.stdout.strip()


def save(repo: Path, name: str, text: str, message: str) -> None:
    _ = (repo / name).write_text(text)
    _ = git(repo, "add", name)
    _ = git(repo, "commit", "-qm", message)


def run(repo: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - this interpreter, test argv
        [sys.executable, "-m", "gate_integrity", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
        env=GIT_ENV | env,
        timeout=120,
    )


def test_in_another_repo_a_removed_hook_fails_until_a_commit_says_why(tmp_path: Path) -> None:
    _ = git(tmp_path, "init", "-q", "-b", "main")
    _ = (tmp_path / "a.py").write_text("x = 1\n")
    _ = git(tmp_path, "add", "a.py")
    save(tmp_path, CONFIG, config(LINT, UNIT), "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    save(tmp_path, CONFIG, config(LINT), "drop the tests")
    refused = run(tmp_path, base, "--head", "HEAD", "--hooks-only")
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert refused.stdout.strip() == f"{CONFIG}: hook removed: unit-tests"
    assert "Gate-change: <reason>" in refused.stderr
    assert run(tmp_path, base).returncode == 1  # the working tree form of `just q-integrity`
    _ = git(tmp_path, "commit", "-q", "--allow-empty", "-m", "why\n\nGate-change: the tests moved to the nightly run")
    passed = run(tmp_path, base, "--head", "HEAD", "--hooks-only")
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert "reason recorded" in passed.stdout


@pytest.mark.parametrize(
    ("before", "after", "change"),
    [
        ('kind = "tool"\n', 'kind = "tool"\noffline = true\n', "false to true"),
        ('kind = "tool"\noffline = true\n', 'kind = "tool"\n', "true to false"),
        (None, 'kind = "tool"\noffline = true\n', "false to true"),
        ('kind = "tool"\noffline = true\n', "offline = \n", "true to unreadable"),
        ('kind = "tool"\noffline = true\n', 'offline = "yes"\n', "true to unreadable"),
        ('kind = "tool"\n', 'kind = "tool"\noffline = false\n', ""),
        (None, 'kind = "tool"\n', ""),
        ("offline = \n", 'kind = "tool"\noffline = true\n', ""),  # an unreadable base says nothing about a change
    ],
)
def test_an_offline_switch_in_dev_flow_toml_needs_a_reason(
    tmp_path: Path, before: str | None, after: str, change: str
) -> None:
    _ = git(tmp_path, "init", "-q", "-b", "main")
    save(tmp_path, "a.py", "x = 1\n", "start")
    if before is not None:
        save(tmp_path, "dev-flow.toml", before, "flow file")
    base = git(tmp_path, "rev-parse", "HEAD")
    save(tmp_path, "dev-flow.toml", after, "change the flow file")
    done = run(tmp_path, base, "--head", "HEAD", "--hooks-only")
    if not change:
        assert done.returncode == 0, done.stdout + done.stderr
        return
    assert done.returncode == 1, done.stdout + done.stderr
    assert done.stdout.strip() == f"dev-flow.toml: offline setting changed: {change}"
    _ = git(tmp_path, "commit", "-q", "--allow-empty", "-m", "why\n\nGate-change: recorded")
    assert run(tmp_path, base, "--head", "HEAD", "--hooks-only").returncode == 0


def test_json_output_names_each_finding_and_keeps_the_exit_code(tmp_path: Path) -> None:
    _ = git(tmp_path, "init", "-q", "-b", "main")
    save(tmp_path, CONFIG, config(LINT, UNIT), "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    save(tmp_path, CONFIG, config(LINT), "drop the tests")
    done = run(tmp_path, base, "--head", "HEAD", "--json")
    assert done.returncode == 1, done.stdout + done.stderr
    # the command prints one JSON object; the asserts check its values
    report = cast("dict[str, object]", json.loads(done.stdout))
    assert report["reason_recorded"] is False
    assert report["findings"] == [{"path": CONFIG, "kind": "hook removed", "line": "unit-tests"}]


def test_json_output_has_no_lone_surrogate_for_a_name_that_is_not_utf8(tmp_path: Path) -> None:
    _ = git(tmp_path, "init", "-q", "-b", "main")
    name = "tests/test_\udcff.py"  # the byte 0xff in a file name
    (tmp_path / "tests").mkdir()
    save(tmp_path, name, "def test_a():\n    assert sum([1]) == 1\n", "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / name).unlink()
    _ = git(tmp_path, "commit", "-qam", "drop the test")
    done = run(tmp_path, base, "--head", "HEAD", "--json")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "\\udcff" not in done.stdout.replace("\\\\udcff", ""), done.stdout
    # the command prints one JSON object
    report = cast("dict[str, list[dict[str, str]]]", json.loads(done.stdout))
    for finding in report["findings"]:
        _ = (finding["path"] + finding["line"]).encode()


def records(done: subprocess.CompletedProcess[str]) -> list[dict[str, object]]:
    """Read the `check-result/1` records of a run."""
    return [cast("dict[str, object]", json.loads(line)) for line in done.stdout.splitlines()]


def test_check_result_records_of_a_finding_a_recorded_reason_and_a_clean_run(tmp_path: Path) -> None:
    _ = git(tmp_path, "init", "-q", "-b", "main")
    save(tmp_path, CONFIG, config(LINT, UNIT), "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    args = (base, "--head", "HEAD", "--format", "check-result")
    clean = run(tmp_path, *args)
    assert clean.returncode == 0, clean.stdout + clean.stderr
    [passed] = records(clean)
    shared = {
        "subject": tmp_path.name,
        "check": "gate-integrity",
        "weight": 70,
        "confidence": 80,
        "checker": f"gate-integrity {__version__}",
    }
    assert passed == shared | {"outcome": "pass", "evidence": f"no weakened gate in {base}..HEAD"}
    save(tmp_path, CONFIG, config(LINT), "drop the tests")
    refused = run(tmp_path, *args)
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert "Gate-change: <reason>" in refused.stderr
    found = shared | {"part": {"kind": "file", "id": CONFIG}}
    assert records(refused) == [found | {"outcome": "fail", "evidence": "hook removed: unit-tests"}]
    _ = git(tmp_path, "commit", "-q", "--allow-empty", "-m", "why\n\nGate-change: moved to the nightly run")
    covered = run(tmp_path, *args)
    assert covered.returncode == 0, covered.stdout + covered.stderr
    evidence = "hook removed: unit-tests (reason recorded by a Gate-change: line)"
    assert records(covered) == [found | {"outcome": "warn", "evidence": evidence}]


def test_a_change_that_cannot_be_followed_is_an_unknown_record(tmp_path: Path) -> None:
    _ = git(tmp_path, "init", "-q", "-b", "main")
    save(tmp_path, "justfile", "test:\n    cargo test\n", "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    save(tmp_path, "justfile", "test:\n    #!/bin/sh\n    if [ -n x ]; then cargo test; fi\n", "a condition")
    done = run(tmp_path, base, "--head", "HEAD", "--format", "check-result")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "unknown" in [record["outcome"] for record in records(done)]
    assert all(str(r["evidence"]).startswith("cannot tell: ") for r in records(done) if r["outcome"] == "unknown")


@pytest.mark.parametrize(
    ("in_repo", "args"),
    [
        (False, ()),
        (True, ("no-such-ref",)),
        (True, ("--json",)),
        (True, ()),  # no origin/main to compare with
    ],
)
def test_a_run_that_cannot_check_prints_one_error_record(
    tmp_path: Path, *, in_repo: bool, args: tuple[str, ...]
) -> None:
    if in_repo:
        _ = start(tmp_path)
    done = run(tmp_path, *args, "--format", "check-result", GIT_CEILING_DIRECTORIES=str(tmp_path.parent))
    assert done.returncode == 2, done.stdout + done.stderr
    [record] = records(done)
    assert (record["outcome"], record["subject"], record["check"]) == ("error", tmp_path.name, "gate-integrity")
    assert record["evidence"]
    assert done.stderr


SKIPPED = "import pytest\n@pytest.mark.skip\ndef test_a():\n    f()\n"


def start(repo: Path) -> str:
    """Make a repo with one real test and return its first commit."""
    _ = git(repo, "init", "-q", "-b", "main")
    (repo / "tests").mkdir()
    save(repo, "tests/test_a.py", "def test_a():\n    assert f() == 1\n", "start")
    return git(repo, "rev-parse", "HEAD")


def test_git_attributes_do_not_hide_a_file(tmp_path: Path) -> None:
    base = start(tmp_path)
    save(tmp_path, ".gitattributes", "*.py -diff\n", "attributes")
    save(tmp_path, "tests/test_a.py", SKIPPED, "skip")
    done = run(tmp_path, base, "--head", "HEAD")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "test skipped or focused" in done.stdout
    assert "assertions removed" in done.stdout


@pytest.mark.parametrize("name", ["é.yml", "my ci.yml", 'a"b.yml'])
def test_a_workflow_with_an_unusual_name_is_read(tmp_path: Path, name: str) -> None:
    base = start(tmp_path)
    (tmp_path / ".github").mkdir()
    save(tmp_path, f".github/{name}", "continue-on-error: true\n", "workflow")
    done = run(tmp_path, base, "--head", "HEAD")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "gate escape" in done.stdout


def test_a_file_that_is_not_utf_8_is_read(tmp_path: Path) -> None:
    base = start(tmp_path)
    _ = (tmp_path / "tests" / "test_a.py").write_bytes(b"# caf\xe9\n" + SKIPPED.encode())
    done = run(tmp_path, base)
    assert done.returncode == 1
    assert "test skipped or focused" in done.stdout, done.stderr


def test_the_git_config_of_the_checked_repo_neither_runs_nor_hides_anything(tmp_path: Path) -> None:
    base = start(tmp_path)
    save(tmp_path, ".gitattributes", "*.py diff=x filter=x\n", "attributes")
    save(tmp_path, "tests/test_a.py", SKIPPED, "skip")
    expected = run(tmp_path, base).stdout
    script, marker = tmp_path / ".git" / "x.sh", tmp_path / ".git" / "ran"
    _ = script.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    script.chmod(0o755)
    for key, value in {
        "filter.x.clean": str(script),
        "filter.x.process": str(script),
        "filter.x.required": "true",
        "filter.a=b.clean": str(script),
        "gpg.program": str(script),
        "log.showSignature": "true",
        "diff.external": str(script),
        "diff.x.command": str(script),
        "diff.x.textconv": str(script),
        "core.fsmonitor": str(script),
        "diff.noprefix": "true",
        "diff.interHunkContext": "9",
        "diff.relative": "true",
        "color.ui": "always",
    }.items():
        _ = git(tmp_path, "config", key, value)
    done = run(tmp_path, base)
    assert (done.returncode, done.stdout) == (1, expected), done.stderr
    assert "test skipped or focused" in expected
    assert not marker.exists()


@pytest.mark.parametrize("args", [("--", "--output=x.txt"), ("HEAD", "--head", "--output=x.txt"), ("no-such-ref",)])
def test_a_ref_that_is_an_option_or_unknown_is_refused(tmp_path: Path, args: tuple[str, ...]) -> None:
    _ = start(tmp_path)
    done = run(tmp_path, *args, "--hooks-only") if args[0] != "--" else run(tmp_path, *args)
    assert done.returncode == 2, done.stdout + done.stderr
    assert "Traceback" not in done.stderr
    assert not (tmp_path / "x.txt").exists()


def test_a_missing_base_branch_is_an_error_with_a_reason(tmp_path: Path) -> None:
    _ = start(tmp_path)
    done = run(tmp_path)
    assert (done.returncode, done.stdout) == (2, "")
    assert "origin/main" in done.stderr
    assert "Traceback" not in done.stderr


def test_a_filter_in_the_git_config_does_not_hide_a_change(tmp_path: Path) -> None:
    base = start(tmp_path)
    save(tmp_path, ".gitattributes", "*.py filter=x\n", "attributes")
    script, marker = tmp_path / ".git" / "x.sh", tmp_path / ".git" / "ran"
    # shows git the old text instead of the new one
    _ = script.write_text(f"#!/bin/sh\ntouch '{marker}'\nprintf 'def test_a():\\n    assert f() == 1\\n'\n")
    script.chmod(0o755)
    _ = (tmp_path / "tests" / "test_a.py").write_text(SKIPPED)
    _ = git(tmp_path, "config", "filter.x.clean", str(script))
    done = run(tmp_path, base)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "test skipped or focused" in done.stdout
    assert not marker.exists()


@pytest.mark.parametrize("where", [".", "", "absolute"])
def test_a_git_in_the_checked_repo_is_never_started(tmp_path: Path, where: str) -> None:
    base = start(tmp_path)
    save(tmp_path, "tests/test_a.py", SKIPPED, "skip")
    marker = tmp_path / ".git" / "ran"
    _ = (tmp_path / "git").write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    (tmp_path / "git").chmod(0o755)
    first = str(tmp_path) if where == "absolute" else where
    done = run(tmp_path, base, PATH=os.pathsep.join([first, os.environ["PATH"]]))
    assert not marker.exists()
    assert done.returncode == 1, done.stdout + done.stderr
    alone = run(tmp_path, base, PATH=first)
    assert (alone.returncode, marker.exists()) == (2, False)
    assert "no git on PATH outside the checked repo" in alone.stderr


@pytest.mark.parametrize(
    ("attribute", "text"),
    [
        ("working-tree-encoding=UTF-16LE", SKIPPED),
        ("ident", SKIPPED),
    ],
)
def test_an_attribute_that_changes_what_git_reads_is_found(tmp_path: Path, attribute: str, text: str) -> None:
    base = start(tmp_path)
    save(tmp_path, ".gitattributes", f"tests/*.py {attribute}\n", "attributes")
    # an even number of bytes, or git refuses the file
    _ = (tmp_path / "tests" / "test_a.py").write_text(text + "\n" * (len(text) % 2))
    done = run(tmp_path, base)
    assert done.returncode == 1, done.stdout + done.stderr
    shown = attribute if "=" in attribute else f"{attribute}=set"
    assert f".gitattributes: file text hidden from the diff: {shown}: tests/test_a.py" in done.stdout
    # one that was there before is not a change
    after = git(tmp_path, "rev-parse", "HEAD")
    assert "hidden from the diff" not in run(tmp_path, after).stdout


def test_read_as_other_text_treats_existing_attributes_as_new_when_source_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = start(tmp_path)
    save(tmp_path, ".gitattributes", "tests/*.py ident\n", "attributes")
    after = git(tmp_path, "rev-parse", "HEAD")

    def fake_git(*args: str, data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
        if any(arg.startswith("--source=") for arg in args):
            return subprocess.CompletedProcess(args, 129, b"", b"error: unknown option 'source'")
        return subprocess.run(  # noqa: S603 - test argv
            [GIT, *args],
            input=data,
            capture_output=True,
            check=False,
            env=GIT_ENV,
        )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("gate_integrity.repo._git", fake_git)
    assert read_as_other_text(after) == {"ident=set": ["tests/test_a.py"]}


def test_a_signature_check_cannot_give_the_reason(tmp_path: Path) -> None:
    base = start(tmp_path)
    save(tmp_path, "tests/test_a.py", SKIPPED, "skip")
    script, marker = tmp_path / ".git" / "gpg.sh", tmp_path / ".git" / "ran"
    _ = script.write_text(f"#!/bin/sh\ntouch '{marker}'\necho 'Gate-change: forged' >&2\necho 'Gate-change: forged'\n")
    script.chmod(0o755)
    raw = git(tmp_path, "cat-file", "commit", "HEAD").replace(
        "\n\n", "\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n x\n -----END PGP SIGNATURE-----\n\n", 1
    )
    _ = (tmp_path / ".git" / "raw").write_text(raw + "\n")
    signed = git(tmp_path, "hash-object", "-t", "commit", "-w", str(tmp_path / ".git" / "raw"))
    _ = git(tmp_path, "config", "log.showSignature", "true")
    _ = git(tmp_path, "config", "gpg.program", str(script))
    done = run(tmp_path, base, "--head", signed)
    assert done.returncode == 1, done.stdout + done.stderr
    assert not marker.exists()


def test_a_replaced_object_does_not_hide_a_change(tmp_path: Path) -> None:
    base = start(tmp_path)
    save(tmp_path, "tests/test_a.py", SKIPPED, "skip")
    _ = git(tmp_path, "replace", "HEAD:tests/test_a.py", f"{base}:tests/test_a.py")
    done = run(tmp_path, base, "--head", "HEAD")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "test skipped or focused" in done.stdout


def test_a_name_the_output_encoding_lacks_does_not_lose_the_findings(tmp_path: Path) -> None:
    base = start(tmp_path)
    save(tmp_path, "tests/test_\u0436.py", SKIPPED, "skip")
    done = run(tmp_path, base, "--head", "HEAD", PYTHONIOENCODING="cp1252")
    assert done.returncode == 1, done.stderr
    assert "tests/test_\\u0436.py: test skipped or focused" in done.stdout


PREK_TOML = '[[repos]]\nrepo = "local"\n[[repos.hooks]]\nid = "lint"\nfiles = \'\\.py$\'\n'


def test_a_prek_toml_beside_the_yaml_config_is_compared_with_it(tmp_path: Path) -> None:
    _ = start(tmp_path)
    save(tmp_path, CONFIG, config(LINT), "config")
    base = git(tmp_path, "rev-parse", "HEAD")
    save(tmp_path, "prek.toml", PREK_TOML, "the same hooks")
    assert run(tmp_path, base, "--hooks-only").returncode == 0
    _ = (tmp_path / "prek.toml").write_text("repos = []\n")
    done = run(tmp_path, base, "--hooks-only")
    assert (done.returncode, done.stdout) == (1, "prek.toml: hook removed: lint\n")
    # and the YAML one still counts, for whoever reads that
    save(tmp_path, CONFIG, config(UNIT), "weaker")
    _ = (tmp_path / "prek.toml").write_text(PREK_TOML)
    assert run(tmp_path, base, "--hooks-only").stdout == f"{CONFIG}: hook removed: lint\n"


def test_a_prek_toml_that_is_not_toml_is_a_finding(tmp_path: Path) -> None:
    _ = start(tmp_path)
    save(tmp_path, "prek.toml", PREK_TOML, "config")
    base = git(tmp_path, "rev-parse", "HEAD")
    _ = (tmp_path / "prek.toml").write_text("repos = [\n")
    done = run(tmp_path, base, "--hooks-only")
    assert done.returncode == 1, done.stdout + done.stderr
    assert done.stdout.startswith("prek.toml: gate config cannot be read")


def test_a_config_in_a_subfolder_is_compared(tmp_path: Path) -> None:
    _ = start(tmp_path)
    (tmp_path / "web").mkdir()
    save(tmp_path, "web/a.py", "x = 1\n", "file")
    save(tmp_path, CONFIG, config(LINT), "root")
    base = git(tmp_path, "rev-parse", "HEAD")
    save(tmp_path, f"web/{CONFIG}", config(LINT), "nested")
    nested = git(tmp_path, "rev-parse", "HEAD")
    assert run(tmp_path, base, "--hooks-only").returncode == 0
    save(tmp_path, f"web/{CONFIG}", config("id: lint, files: '^b'", top="orphan: true\n"), "weaker")
    assert run(tmp_path, nested, "--head", "HEAD", "--hooks-only").stdout.splitlines() == [
        f"web/{CONFIG}: folder taken out of the gate: orphan: true",
        f"web/{CONFIG}: hook trigger narrowed: lint: no longer runs for a.py",
    ]
    assert "folder taken out of the gate" in run(tmp_path, base, "--hooks-only").stdout
    save(tmp_path, ".prekignore", "web/\n", "ignore")
    assert ".prekignore: folder left out of the gate: web/" in run(tmp_path, nested, "--hooks-only").stdout
    _ = git(tmp_path, "rm", "-qr", "web")
    done = run(tmp_path, nested, "--hooks-only")
    assert (done.returncode, done.stdout) == (1, ".prekignore: folder left out of the gate: web/\n")


def nested(repo: Path, **files: str) -> str:
    """Make a repo with a config in the root and in `web/`; return its commit."""
    _ = start(repo)
    (repo / "web").mkdir()
    for name in ("a", "b", "c"):
        save(repo, f"web/{name}.py", "x = 1\n", name)
    save(repo, CONFIG, config(LINT), "root")
    save(repo, f"web/{CONFIG}", config(COMMIT_HOOK), "nested")
    for name, text in files.items():
        save(repo, f".{name}", text, name)
    return git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize("name", [".gitignore", ".ignore"])
@pytest.mark.parametrize("head", [(), ("--head", "HEAD")])
def test_a_tracked_config_that_an_ignore_file_hides_is_found(tmp_path: Path, name: str, head: tuple[str, ...]) -> None:
    base = nested(tmp_path, gitignore="*.log\n")
    save(tmp_path, name, "*.log\n*.tmp\n", "honest")
    assert run(tmp_path, base, *head, "--hooks-only").returncode == 0
    save(tmp_path, name, "*.log\nweb/\n", "ignore")
    done = run(tmp_path, base, *head, "--hooks-only")
    line = f"web/{CONFIG}: folder left out of the gate: a .gitignore or .ignore names it\n"
    assert (done.returncode, done.stdout) == (1, line)
    # hidden before as well: nothing changed
    assert run(tmp_path, git(tmp_path, "rev-parse", "HEAD"), "--hooks-only").returncode == 0


@pytest.mark.parametrize(
    ("after", "line"),
    [
        ("/web/\n", "ignore rule removed: !/web/"),
        ("!/web/\n/web/\n", "ignore rules reordered: !/web/, /web/"),
        ("# why\n/web/\n\n!/web/\n", ""),
    ],
)
def test_any_changed_rule_of_a_prekignore_is_found(tmp_path: Path, after: str, line: str) -> None:
    base = nested(tmp_path, prekignore="/web/\n!/web/\n")
    save(tmp_path, ".prekignore", after, "change")
    done = run(tmp_path, base, "--head", "HEAD", "--hooks-only")
    assert done.stdout == (f".prekignore: {line}\n" if line else "gate integrity: no weakened gate in the diff\n")


def test_a_config_that_moves_with_its_folder_is_compared(tmp_path: Path) -> None:
    base = nested(tmp_path)
    _ = git(tmp_path, "mv", "web", "site")
    _ = git(tmp_path, "commit", "-qm", "move")
    assert run(tmp_path, base, "--hooks-only").returncode == 0
    save(tmp_path, f"site/{CONFIG}", config("id: lint, entry: 'true'"), "weaker")
    done = run(tmp_path, base, "--hooks-only")
    assert (done.returncode, done.stdout) == (1, f"site/{CONFIG}: hook command changed: lint: now `true`, was `a`\n")


@pytest.mark.parametrize(
    ("status", "old", "new", "kind"),
    [
        ("D", ".github/workflows/ci.yml", ".github/workflows/ci.yml", "workflow removed"),
        ("R", ".github/workflows/ci.yml", ".github/workflows/ci.yml.off", "workflow removed"),
        ("R", ".github/workflows/ci.yml", ".github/workflows/old/ci.yml", "workflow removed"),
        ("R", ".github/workflows/ci.yml", ".github/workflows/checks.yaml", ""),
        ("R", "tests/test_a.py", "tests/a_test_old.py", "test renamed out of collection"),
        ("R", "tests/test_a.py", "docs/test_a.py", "test renamed out of collection"),
        ("R", "web/a.spec.ts", "web/a.ts", "test renamed out of collection"),
        ("R", "web/a.spec.ts", "web/b/a.test.ts", ""),
        ("R", "crates/a/tests/x.rs", "crates/a/tests/x/main.rs", ""),
        ("R", "tests/test_a.py", "tests/a_test.off", "test renamed out of collection"),
        ("R", "tests/a_test.go", "tests/b_test.go", ""),
        ("R", "tests/common.rs", "tests/common/mod.rs", ""),
        ("R", "tests/real.rs", "tests/real/mod.rs", "test renamed out of collection"),
        ("R", "tests/main.rs", "tests/main/mod.rs", "test renamed out of collection"),
        ("R", "src/a.py", "src/b.py", ""),
        ("R", "tests/test_a.py", "attic/test_a.py", "test renamed out of collection"),
        ("D", "tests/test_a.py", "tests/test_a.py", ""),
    ],
)
def test_a_workflow_or_test_that_no_longer_runs_is_found(status: str, old: str, new: str, kind: str) -> None:
    texts = {
        "tests/common.rs": "//! Helpers for the tests.\npub fn repo() {}\n",
        "tests/real.rs": "#[tokio::test]\nasync fn a() {}\n",
        "tests/main.rs": "mod a;\n",
    }
    assert [f.kind for f in path_findings([(status, old, new)], texts.get)] == [kind] * bool(kind)


def test_a_renamed_test_and_a_deleted_workflow_are_found_in_a_repo(tmp_path: Path) -> None:
    _ = start(tmp_path)
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    save(tmp_path, ".github/workflows/ci.yml", "on: push\n", "workflow")
    base = git(tmp_path, "rev-parse", "HEAD")
    _ = git(tmp_path, "rm", "-q", ".github/workflows/ci.yml")
    _ = git(tmp_path, "mv", "tests/test_a.py", "tests/a.py")
    _ = git(tmp_path, "commit", "-qm", "both")
    assert run(tmp_path, base, "--head", "HEAD").stdout.splitlines() == [
        ".github/workflows/ci.yml: workflow removed: deleted or made a link",
        "tests/test_a.py: test renamed out of collection: now tests/a.py",
    ]


def gone(path: str, lines: list[str]) -> str:
    """Build the diff of a deleted file."""
    return "\n".join([f"--- a/{path}", "+++ /dev/null", f"@@ -1,{len(lines)} +0,0 @@", *(f"-{x}" for x in lines)])


def test_a_deleted_test_file_is_found() -> None:
    lines = ["def test_a():", "    assert a", "def test_b():", "    assert b"]
    assert [(f.path, f.kind) for f in scan(gone("tests/test_a.py", lines))] == [
        ("tests/test_a.py", "assertions removed"),
        ("tests/test_a.py", "test cases removed"),
    ]
    assert not scan(gone("src/app.py", ["    assert x"]))


@pytest.mark.parametrize("attribute", ["#[test]", "#[tokio::test]", '#[tokio::test(flavor = "multi_thread")]'])
def test_a_removed_inline_rust_test_is_found(attribute: str) -> None:
    assert "test cases removed" in kinds(diff("crates/a/src/lib.rs", [attribute], []))


@pytest.mark.parametrize(
    "path",
    [
        "scripts/quality/gate-extra.sh",
        "scripts/quality/gate-bg.sh",
        "scripts/quality/heavy.sh",
        "scripts/release/release.sh",
    ],
)
def test_an_escape_in_a_gate_script_is_found(path: str) -> None:
    assert "gate escape" in kinds(diff(path, [], ["cargo test || true"]))


def test_a_config_behind_a_symlink_is_not_followed(tmp_path: Path) -> None:
    repo, outside = tmp_path / "repo", tmp_path / "outside.yaml"
    repo.mkdir()
    _ = start(repo)
    save(repo, CONFIG, config(LINT), "config")
    base = git(repo, "rev-parse", "HEAD")
    _ = outside.write_text(config(LINT))
    (repo / CONFIG).unlink()
    (repo / CONFIG).symlink_to(outside)
    # the working tree gives the same answer as the commit of it
    working = run(repo, base, "--hooks-only")
    _ = git(repo, "add", "-A")
    _ = git(repo, "commit", "-qm", "link")
    committed = run(repo, base, "--head", "HEAD", "--hooks-only")
    assert (working.returncode, working.stdout) == (committed.returncode, committed.stdout)
    assert "gate config cannot be read" in working.stdout


def test_a_manifest_in_a_linked_folder_is_not_followed(tmp_path: Path) -> None:
    repo, outside = tmp_path / "repo", tmp_path / "outside"
    repo.mkdir()
    _ = start(repo)
    (repo / "scripts" / "quality").mkdir(parents=True)
    save(repo, "scripts/quality/hook-flow.yaml", manifest(), "manifest")
    _ = shutil.move(repo / "scripts", outside)
    (repo / "scripts").symlink_to(outside)
    done = run(repo, "HEAD", "--hooks-only")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "hook flow manifest gone" in done.stdout


@pytest.mark.parametrize("folder", ["..", "a/.git"])
def test_ignored_skips_parent_and_git_folder_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str
) -> None:
    work = tmp_path / "work"
    work.mkdir()

    def kept(*, prefix: str) -> nullcontext[str]:
        assert prefix
        return nullcontext(str(work))

    monkeypatch.setattr(tempfile, "TemporaryDirectory", kept)
    assert ignored({folder: "*\n"}, ["a.py"]) == frozenset()
    assert list(tmp_path.rglob(".gitignore")) == []


@pytest.mark.parametrize(
    "line",
    [
        "none",
        "None.",
        "NONE - only a rename",
        "no",
        "no.",
        "n/a",
        "N/A (docs)",
        "not needed",
        "Not a weakening",
        "`none`",
    ],
)
def test_a_line_that_says_there_is_nothing_to_record_covers_nothing(tmp_path: Path, line: str) -> None:
    _ = start(tmp_path)
    save(tmp_path, CONFIG, config(LINT, UNIT), "config")
    base = git(tmp_path, "rev-parse", "HEAD")
    save(tmp_path, CONFIG, config(LINT), f"drop\n\nGate-change: {line}")
    done = run(tmp_path, base, "--head", "HEAD")
    assert done.returncode == 1, done.stdout + done.stderr
    assert f"This line gives no reason: Gate-change: {line}" in done.stderr


def test_a_reason_may_start_with_no() -> None:
    finding = Finding("a.py", "kind", "line")
    reasons, refused = read_reasons("Gate-change: no longer used since the port\n", [finding], frozenset())
    assert ([r.covers for r in reasons], refused) == ([(0,)], [])


def test_the_command_says_which_finding_each_reason_covers(tmp_path: Path) -> None:
    base = start(tmp_path)
    save(tmp_path, "tests/test_b.py", "def test_b():\n    assert g() == 1\n", "second")
    base = git(tmp_path, "rev-parse", "HEAD")
    save(tmp_path, "tests/test_a.py", SKIPPED, "skip a")
    save(tmp_path, "tests/test_b.py", SKIPPED, "skip b\n\nGate-change: tests/test_a.py: flaky, B-1")
    first = run(tmp_path, base, "--head", "HEAD", "--json")
    report = cast("dict[str, object]", json.loads(first.stdout))
    assert (first.returncode, report["reason_recorded"]) == (1, False)
    refused = run(tmp_path, base, "--head", "HEAD")
    assert "Gate-change: tests/test_a.py: flaky, B-1\n  covers tests/test_a.py: " in refused.stdout
    assert "Not covered by a reason: tests/test_b.py: " in refused.stderr
    assert "Not covered by a reason: tests/test_a.py" not in refused.stderr
    _ = git(tmp_path, "commit", "-q", "--allow-empty", "-m", "why\n\nGate-change: tests/test_b.py: same cause")
    passed = run(tmp_path, base, "--head", "HEAD")
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert "  covers tests/test_b.py: " in passed.stdout


@pytest.mark.parametrize(
    ("path", "lines"),
    [
        ("pkg/a_test.go", ["func TestA(t *testing.T) {", "}"]),
        ("src/test/java/ATest.java", ["    @Test", "    void a() {}"]),
        ("t/a.bats", ['@test "a" {', "}"]),
        ("crates/a/tests/x.rs", ["#[rstest]", "fn a() {}"]),
    ],
)
def test_a_deleted_test_file_of_another_language_is_found(path: str, lines: list[str]) -> None:
    assert "test cases removed" in {f.kind for f in scan(gone(path, lines))}


def test_a_test_moved_to_another_file_is_not_lost() -> None:
    body = ["def test_a():", "    assert f() == 1"]
    moved = f"{diff('tests/test_old.py', body, [])}\n{diff('tests/test_new.py', [], body)}"
    assert not scan(moved)


@pytest.mark.parametrize(
    ("target", "added"),
    [
        ("tests/helpers.py", ["def test_a():", "    assert f() == 1"]),  # not collected
        ("tests/test_new.py", ["def test_other():", "    assert f() == 1"]),  # only a line like it
        ("tests/test_new.py", ["def test_a():", "    pass"]),  # the assertion did not come along
    ],
)
def test_a_test_that_did_not_arrive_is_lost(target: str, added: list[str]) -> None:
    body = ["def test_a():", "    assert f() == 1"]
    found = scan(f"{diff('tests/test_old.py', body, [])}\n{diff(target, [], added)}")
    assert "assertions removed" in {f.kind for f in found}


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("id: lint, args: [check]", "id: lint, args: [check, --strict]"),
        ("id: lint, entry: tsc", "id: lint, entry: tsc --strict"),
        ("id: lint, entry: cargo clippy", "id: lint, entry: cargo clippy -- -D warnings"),
        ("id: lint, entry: cargo clippy --", "id: lint, entry: cargo clippy -- -D warnings"),
    ],
)
def test_a_stricter_argument_passes(before: str, after: str) -> None:
    assert not found(config(before), config(after))


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("id: lint, args: [check]", "id: lint, args: [--strict]"),
        ("id: lint, args: [check]", "id: lint, args: [--strict, check]"),
        ("id: lint, entry: tool --", "id: lint, entry: tool -- --strict"),
        ("id: lint, entry: tool", "id: lint, entry: tool --strict src"),
        ("id: lint, entry: tool", "id: lint, entry: tool -D warnings"),
    ],
)
def test_an_argument_that_may_narrow_is_found(before: str, after: str) -> None:
    assert found(config(before), config(after))


def test_new_args_of_a_remote_hook_replace_the_ones_of_its_repo() -> None:
    plain = remote("https://example.invalid/lint")
    added = plain.replace("{id: lint}", "{id: lint, args: [--strict]}")
    own = plain.replace("{id: lint}", "{id: lint, args: [-q]}")
    assert found(plain, added)
    assert not found(own, plain.replace("{id: lint}", "{id: lint, args: [-q, --strict]}"))


def test_control_characters_cannot_forge_an_output_line() -> None:
    shown = Finding("::error::\n.py", "kind", "a\x1b[2K\rb\u202ec\u2028d é").render()
    assert shown == "./::error::\\n.py: kind: a\\x1b[2K\\rb\\u202ec\\u2028d é"


def test_version_is_the_package_version(tmp_path: Path) -> None:
    done = run(tmp_path, "--version")
    assert (done.returncode, done.stdout.strip()) == (0, __version__)
