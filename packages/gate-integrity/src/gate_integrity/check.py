"""Compare two states of a repo and name every change that weakens its gate.

The gate configs of the root and of subfolders with the hook flow manifest (`hooks.py`); the `offline` setting of
`dev-flow.toml`; removed workflows and renamed tests; and text patterns in the diff.
`runs.py` compares what the gate files run. `docs/findings.md` lists the rules and what is left to review.
"""

from __future__ import annotations

import re
import tomllib
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import PurePosixPath
from typing import Final

from gate_integrity.finding import Finding
from gate_integrity.hooks import CONFIGS, MANIFEST, TIERS, hook_findings, line_findings, orphan_findings, parse_config
from gate_integrity.repo import State, committed, ignored, read_as_other_text, working_tree
from gate_integrity.units import GATE_FILES

SKIP_MARKERS: Final = re.compile(
    # pytest and unittest, also through an alias or an import of the bare name
    r"\bmark\.(skip|xfail)|\bpytest\.(skip|xfail)\(|\bimportorskip\(|\.skipTest\(|\bSkipTest\b"
    r"|^\s*@(\w+\.)*(skip|skipIf|skipUnless|expectedFailure)\b"
    r"|^\s*from\s+(pytest|unittest)\s+import\b.*\b(skip|skipIf|skipUnless|expectedFailure|xfail|importorskip)\b"
    r"|^\s*(__test__\s*=\s*False|collect_ignore(_glob)?\s*=)"
    # JavaScript runners: a modifier anywhere in the chain, and the short forms
    r"|\b(it|test|describe|suite|context)(\.\w+)*\.(skip|skipIf|runIf|only|fixme|todo|fail|fails)\b\s*[.(]|\.only\("
    r"|^\s*x(it|test|describe|context)\b\s*[.(]|^\s*(fit|fdescribe|fcontext)\(\s*[\"'`]"
    # Rust, the JVM, Go
    r"|#\[ignore|\bcfg_attr\(.*\bignore\b|@Disabled|^\s*@Ignore\b|t\.Skip(f|Now)?\(",
)
GATE_ESCAPES: Final = re.compile(
    r"--no-verify|\bcontinue-on-error[\"']?\s*:\s*(?![\"']?false\b)[^\s#]"
    r"|\|\|\s*((\S{0,100}/)?true\b|:(?=\s*($|[;)}\"'#&|]))|(exit|return)(\s+0\b|(?=\s*($|[;)}\"'#&|]))))"
    r"|\bset\s+\+([a-df-z]*e|o\s+(errexit|pipefail)\b)"
    # hooks left out by name, and a job or step that never runs
    r"|(^|\s)(PREK_)?SKIP=[\"']?\w|(^|[\s{,])[\"']?(PREK_)?SKIP[\"']?\s*:\s*[^\s:]"
    r"|^\s*(-\s+)?[\"']?if[\"']?\s*:\s*[\"']?(\$\{\{\s*)?(false|0|!\s*true)\b",
)
SUPPRESSION: Final = re.compile(
    r"noqa|type:\s*ignore|pyright:\s*ignore|eslint-disable|@ts-ignore|@ts-expect-error|#\[allow\(",
)
REASON: Final = re.compile(r"\s(--|-|—)\s+\S|\sbecause\s|\sreason:")
ASSERTION: Final = re.compile(r"\bassert\b|\bassert_\w*!?\(|\bexpect(?:\.(?:poll|soft|element))?\(|\bassert[A-Z]\w*\(")
TEST_CASE: Final = re.compile(
    r"^\s*(def test_|async def test_|#\[(tokio::)?(test|rstest)\b|(it|test)\()"
    # Go, JUnit, bats
    r"|^func (Test|Fuzz|Benchmark)\w*\(|^\s*@(Test|ParameterizedTest|RepeatedTest)\b|^\s*@test\s"
)
TIMEOUT: Final = re.compile(r"timeout\w*\W{1,4}(\d+)", re.IGNORECASE)
TEST_FOLDER: Final = re.compile(r"(^|/)(tests?|__tests__)/")
IGNORED: Final = re.compile(
    # Prose, and the files that name the markers on purpose: this checker, its tests and a command guard.
    r"\.md$|^practices/|^docs/|scripts/quality/(test_)?check_gate_integrity\.py$|scripts/claude/guard/"
    r"|(^|/)gate_integrity/check\.py$|^packages/gate-integrity/tests/",
)
# Ways a test stays green without checking anything. Anchored to the start of the line (or of the `except`), so that a
# test which only quotes such code in a string is not a hit.
TAUTOLOGY: Final = re.compile(
    r"^\s*(assert\s+(True\b\s*(,|#|$)|(?P<py>\d+|True|False)\s*==\s*(?P=py)\s*(,|#|$))"
    r"|assert!\(\s*true\s*[,)]"
    r"|assert_eq!\(\s*(?P<rs>\d+|true|false)\s*,\s*(?P=rs)\s*[,)]"
    r"|self\.assertTrue\(\s*True\s*[,)]"
    r"|expect\(\s*(?P<js>\d+|true|false)\s*\)\.(toBe|toEqual|toStrictEqual)\(\s*(?P=js)\s*\))",
)
EXIT_ZERO: Final = re.compile(r"^\s*(sys\.exit|os\._exit|process\.exit)\(\s*0?\s*\)")
BROAD_EXCEPT: Final = r"^\s*except(\s*\(?\s*(Exception|BaseException)\s*\)?(\s+as\s+\w+)?)?\s*:"
ALWAYS_EQUAL: Final = r"^\s*def __eq__\([^)]*\)[^:]*:"
# (kind, header, the whole body that empties it): on the header's line or on the next added one
EMPTIED: Final = (
    ("failure swallowed", re.compile(BROAD_EXCEPT), re.compile(r"\s*(pass|\.\.\.)\s*(#.*)?$")),
    ("always-equal override", re.compile(ALWAYS_EQUAL), re.compile(r"\s*return True\s*(#.*)?$")),
)

FLOW_FILE: Final = "dev-flow.toml"
IGNORE_FILE: Final = ".prekignore"
OTHER_IGNORES: Final = (".gitignore", ".ignore")  # prek reads these too, the later one wins
LISTED_FILES: Final = 3
HALF: Final = 0.5
# Files GitHub runs: a deleted one checks nothing any more.
WORKFLOW: Final = re.compile(r"^\.github/workflows/[^/]+\.ya?ml$")
# Names a test runner collects on its own.
COLLECTED: Final = re.compile(
    r"(^|/)(test_[^/]*|[^/]*_test)\.py$|\.(test|spec)\.\w+$|_test\.\w+$|(^|/)tests/([^/]+|[^/]+/main)\.rs$",
)
SOURCE: Final = re.compile(r"\.(py|rs|go|exs|dart|rb|php|c|cc|cpp|[cm]?[jt]sx?)")
# What makes a Rust file under `tests/` a test: a test attribute or macro, or a module it pulls in.
RUST_TESTS: Final = re.compile(
    r"#!?\[[^\]]*(test|check|case)|\w*(test|check)\w*!|^\s*(pub\s+)?mod\s+\w+\s*;", re.MULTILINE
)


def _offline(text: str | None) -> str:
    """Return a `dev-flow.toml`'s `offline` value as "true", "false" (also no file or key) or "unreadable"."""
    if text is None:
        return "false"
    try:
        settings: dict[str, object] = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return "unreadable"
    value = settings.get("offline", False)
    return str(value).lower() if isinstance(value, bool) else "unreadable"


def offline_findings(old_text: str | None, new_text: str | None) -> list[Finding]:
    """Flag a changed `offline` setting; nothing when the old side could not be read (pure)."""
    old, new = _offline(old_text), _offline(new_text)
    if old in (new, "unreadable"):
        return []
    return [Finding(FLOW_FILE, "offline setting changed", f"{old} to {new}")]


def _below(folder: str, state: State) -> list[str]:
    """Return the tracked files below a folder, named from there."""
    prefix = f"{folder}/" if folder else ""
    return [p.removeprefix(prefix) for p in state.tracked if p.startswith(prefix)]


def _has_config(folder: str, state: State) -> bool:
    return any(f"{folder}/{name}" in state.names for name in CONFIGS)


def _moved_from(folder: str, folders: Sequence[str], old: State, new: State) -> str:
    """Return the folder that `folder` was called before: its config is gone and half of its files are here now."""
    if not folder or _has_config(folder, old) or not _has_config(folder, new):
        return folder
    here = set(_below(folder, new))
    shares: list[tuple[float, str]] = []
    for other in folders:
        if other and _has_config(other, old) and not _has_config(other, new):
            files = _below(other, old)
            shares.append((len(here.intersection(files)) / max(len(files), 1), other))
    share, best = max(shares, default=(0.0, folder))
    return best if share >= HALF else folder


def _folder_findings(folder: str, was_folder: str, old: State, new: State) -> list[Finding]:
    """Compare the gate config of one folder; prek reads the first of `CONFIGS`, pre-commit only the YAML one."""
    prefix = f"{folder}/" if folder else ""
    was_prefix = f"{was_folder}/" if was_folder else ""
    before = {name: text for name in CONFIGS if (text := old.read(was_prefix + name)) is not None}
    after = {name: text for name in CONFIGS if (text := new.read(prefix + name)) is not None}
    tracked = _below(folder, new)
    first = next(iter(after), next(iter(before), ""))
    was = next(iter(before), first)
    found = orphan_findings(prefix + first, parse_config(was, before.get(was)), parse_config(first, after.get(first)))

    def tiers(state: State) -> str | None:
        return None if folder else state.read(MANIFEST) or state.read(TIERS)

    if not before:
        return found if folder else line_findings(tiers(old), tiers(new))
    if folder and not tracked:  # the whole folder is gone
        return found
    # the config in force, and each one that both sides have: another tool may read that
    pairs = dict.fromkeys([(was, first), *((name, name) for name in CONFIGS if name in before and name in after)])
    for one, other in pairs:
        sides = (before[one], tiers(old)), (after.get(other), tiers(new))
        found.extend(hook_findings(*sides, tracked, (was_prefix + one, prefix + other)))
    return found


def _rules(text: str | None) -> list[str]:
    return [line for line in (text or "").splitlines() if line.strip() and not line.startswith("#")]


def _prekignore_findings(old: State, new: State) -> list[Finding]:
    """Flag any changed rule of a `.prekignore`: it may stop prek from looking for configs in a folder."""
    found: list[Finding] = []
    for path in sorted(p for p in old.names | new.names if PurePosixPath(p).name == IGNORE_FILE):
        before, after = _rules(old.read(path)), _rules(new.read(path))
        lines = [Finding(path, "folder left out of the gate", rule) for rule in after if rule not in before]
        lines += [Finding(path, "ignore rule removed", rule) for rule in before if rule not in after]
        if not lines and before != after:
            lines = [Finding(path, "ignore rules reordered", ", ".join(after))]
        found += lines
    return found


def _ignored_configs(configs: Sequence[str], state: State) -> frozenset[str]:
    """Return the configs that prek does not find because an ignore file names them or a folder above them."""
    above = {str(folder) for path in configs for folder in PurePosixPath(path).parents}
    texts = {
        folder: "\n".join(text for name in OTHER_IGNORES if (text := state.read(str(PurePosixPath(folder, name)))))
        for folder in sorted(above)
    }
    return ignored({folder: text for folder, text in texts.items() if text}, configs)


def _hidden_findings(old: State, new: State) -> list[Finding]:
    """Flag the subfolder configs that an ignore file newly hides from prek, tracked as they are."""
    configs = sorted(p for p in old.names & new.names if "/" in p and PurePosixPath(p).name in CONFIGS)
    hidden = _ignored_configs(configs, new) - _ignored_configs(configs, old)
    return [Finding(path, "folder left out of the gate", "a .gitignore or .ignore names it") for path in sorted(hidden)]


def attribute_findings(base: str) -> list[Finding]:
    """Flag files on disk whose text git newly reads as another one, so that the diff may not show what they hold."""
    found: list[Finding] = []
    for setting, paths in read_as_other_text(base).items():
        more = f" and {len(paths) - LISTED_FILES} more" if len(paths) > LISTED_FILES else ""
        listed = ", ".join(paths[:LISTED_FILES])
        found.append(Finding(".gitattributes", "file text hidden from the diff", f"{setting}: {listed}{more}"))
    return found


def compare_hooks(base: str, head: str = "") -> list[Finding]:
    """Return the hook-set and `offline` findings of this repo between `base` and `head` (empty: the working tree)."""
    old, new = committed(base), committed(head) if head else working_tree()
    paths = [PurePosixPath(p) for p in old.names | new.names]
    folders = {"" if str(p.parent) == "." else str(p.parent) for p in paths if p.name in CONFIGS} | {""}
    was = {folder: _moved_from(folder, sorted(folders), old, new) for folder in sorted(folders)}
    found = [finding for folder in was for finding in _folder_findings(folder, was[folder], old, new)]
    if len(folders) > 1:
        found += _prekignore_findings(old, new) + _hidden_findings(old, new)
    return list(dict.fromkeys(found)) + offline_findings(old.read(FLOW_FILE), new.read(FLOW_FILE))


def _collected(old: str, new: str, read_old: Callable[[str], str | None]) -> bool:
    """Say whether a renamed test still has a name that is collected; an odd new suffix is no source file."""
    if (
        old.endswith(".rs")
        and new == f"{old.removesuffix('.rs')}/mod.rs"
        and not RUST_TESTS.search(read_old(old) or "")
    ):
        return True  # shared code of the tests, moved to where cargo does not take it for a test
    suffix = PurePosixPath(new).suffix
    known = suffix == PurePosixPath(old).suffix or SOURCE.fullmatch(suffix) is not None
    if TEST_FOLDER.search(old) and not TEST_FOLDER.search(new):
        return False  # a runner that reads only the test folders no longer finds it
    return known and COLLECTED.search(new) is not None and not IGNORED.search(new)


def path_findings(changes: Sequence[tuple[str, str, str]], read_old: Callable[[str], str | None]) -> list[Finding]:
    """Flag workflows and tests that no longer run, from (status, old path, new path)."""
    found: list[Finding] = []
    for status, old, new in changes:
        gone = status in "DT" or (status == "R" and not WORKFLOW.search(new))
        if WORKFLOW.search(old) and gone:
            found.append(Finding(old, "workflow removed", new if status == "R" else "deleted or made a link"))
        if status == "R" and COLLECTED.search(old) and not _collected(old, new, read_old):
            found.append(Finding(old, "test renamed out of collection", f"now {new}"))
    return found


HUNK: Final = re.compile(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")
# Line ends that Python or JavaScript know and git does not: what follows one is a line of its own.
OTHER_LINE_ENDS: Final = re.compile("[\r\u2028\u2029]")
QUOTED: Final = re.compile(r"\\([0-7]{3}|.)")
ESCAPES: Final = {"a": "\a", "b": "\b", "t": "\t", "n": "\n", "v": "\v", "f": "\f", "r": "\r"}


def _header_path(shown: str) -> str:
    """Return the path of a `---` or `+++` header: a space in it ends it with a tab, unusual ones are quoted."""
    shown = shown.removesuffix("\t")
    if shown == "/dev/null":
        return ""
    if shown.startswith('"'):
        shown = QUOTED.sub(
            lambda m: chr(int(m[1], 8)) if m[1].isdigit() else ESCAPES.get(m[1], m[1]),
            shown[1:].removesuffix('"'),
        )
    return shown[2:] if shown.startswith(("a/", "b/")) else shown


def _take_line(raw: str, added: list[str], removed: list[str]) -> tuple[int, int]:
    """File one hunk line under its side; return how many lines of the old and the new side it used."""
    mark, text = raw[:1], raw[1:].removesuffix("\r")
    if mark == "+":
        added.extend(OTHER_LINE_ENDS.split(text))
        return 0, 1
    if mark == "-":
        removed.extend(OTHER_LINE_ENDS.split(text))
        return 1, 0
    if mark == "\\":  # git's note on a missing last line end
        return 0, 0
    added.append("")  # a line both sides have
    return 1, 1


def scan(diff: str) -> list[Finding]:
    """Return the findings in a unified diff (``git diff -U0`` style).

    A hunk says how many lines it has, so a changed line is never taken for a header, whatever its text.
    """
    files: list[tuple[str, list[str], list[str]]] = []
    path = old_path = ""
    added: list[str] = []
    removed: list[str] = []
    old_left = new_left = 0  # lines the current hunk still has to give

    def close_file() -> None:
        if path and not IGNORED.search(path):
            files.append((path, added, removed))

    for raw in diff.split("\n"):  # not splitlines(): git ends a line with a line feed only
        if old_left > 0 or new_left > 0:
            old_used, new_used = _take_line(raw, added, removed)
            old_left, new_left = old_left - old_used, new_left - new_used
        elif raw.startswith("+++ "):
            close_file()
            added, removed = [], []
            # a deleted file has only its old name; what left with it still counts
            path = _header_path(raw[4:]) or old_path
        elif raw.startswith("--- "):
            old_path = _header_path(raw[4:])
        elif hunk := HUNK.match(raw):
            old_left, new_left = (int(count or 1) for count in hunk.groups())
            added.append("")  # lines of two hunks are not neighbours
    close_file()
    arrived = _arrived(files)
    return [finding for file in files for finding in _file_findings(*file, arrived)]


def _counted(lines: list[str]) -> Counter[str]:
    """Return the test case and assertion lines, without their indent."""
    return Counter(line.strip() for line in lines if TEST_CASE.search(line) or ASSERTION.search(line))


def _arrived(files: Sequence[tuple[str, list[str], list[str]]]) -> Counter[str]:
    """Return the test lines that are new in a file whose tests run: where a test of another file may have gone."""
    found: Counter[str] = Counter()
    for path, added, removed in files:
        if COLLECTED.search(path) or path.endswith((".rs", ".bats")) or "__tests__/" in path:
            found += _counted(added) - _counted(removed)
    return found


def _file_findings(path: str, added: list[str], removed: list[str], arrived: Counter[str]) -> list[Finding]:
    found: list[Finding] = []
    is_gate_file = bool(GATE_FILES.search(path))
    for line in added:
        if SKIP_MARKERS.search(line):
            found.append(Finding(path, "test skipped or focused", line))
        if (
            (is_gate_file or "--no-verify" in line)
            and not line.lstrip().startswith(("#", "//"))
            and GATE_ESCAPES.search(line)
        ):
            found.append(Finding(path, "gate escape", line))
        if SUPPRESSION.search(line) and not REASON.search(line):
            found.append(Finding(path, "suppression without a reason", line))
    if _is_test_path(path):
        found.extend(_hollow_findings(path, added))
    found.extend(_count_findings(path, added, removed, arrived))
    found.extend(_timeout_findings(path, added, removed))
    return found


def _hollow_findings(path: str, added: list[str]) -> list[Finding]:
    """Return the added test lines that pass whatever the code does."""
    found: list[Finding] = []
    for line, after in zip(added, [*added, ""][1:], strict=True):
        if TAUTOLOGY.search(line):
            found.append(Finding(path, "assertion that cannot fail", line))
        if EXIT_ZERO.search(line):
            found.append(Finding(path, "test run ended as passed", line))
        for kind, header, body in EMPTIED:
            if (start := header.match(line)) is None:
                continue
            rest = line[start.end() :]
            rest_stripped = rest.lstrip()
            if body.match(rest) or ((not rest_stripped or rest_stripped.startswith("#")) and body.match(after)):
                found.append(Finding(path, kind, line))
    return found


def _count_findings(path: str, added: list[str], removed: list[str], arrived: Counter[str]) -> list[Finding]:
    """Flag a file that ends with fewer test cases or assertions; those that moved to another file are not lost."""
    found: list[Finding] = []
    gone = _counted(removed) - _counted(added)
    moved_test = False  # an assertion moves with a test: alone, a line like it elsewhere says nothing
    for label, pattern in (("test cases removed", TEST_CASE), ("assertions removed", ASSERTION)):
        lost = sum(bool(pattern.search(x)) for x in removed) - sum(bool(pattern.search(x)) for x in added)
        # Rust keeps unit tests beside the code, so a lost test case counts in any `.rs` file.
        inline = pattern is TEST_CASE and path.endswith(".rs")
        if lost <= 0 or not (inline or _is_test_path(path)):
            continue
        if pattern is TEST_CASE or moved_test:
            moved = Counter({line: n for line, n in (gone & arrived).items() if pattern.search(line)})
            arrived -= moved
            moved_test = moved_test or bool(moved)
            lost -= moved.total()
        if lost > 0:
            found.append(Finding(path, label, f"net {lost} fewer"))
    return sorted(found, key=lambda finding: finding.kind)  # assertions first


def _timeout_findings(path: str, added: list[str], removed: list[str]) -> list[Finding]:
    before = [int(m.group(1)) for x in removed for m in [TIMEOUT.search(x)] if m]
    after = [(int(m.group(1)), x) for x in added for m in [TIMEOUT.search(x)] if m]
    if before and after and max(n for n, _ in after) > max(before):
        line = next(x for n, x in after if n == max(a for a, _ in after))
        return [Finding(path, "timeout raised", line)]
    return []


def _is_test_path(path: str) -> bool:
    return bool(re.search(r"(^|/)(tests?|__tests__)/|test_\w+\.py$|_test\.\w+$|\.(test|spec)\.\w+$|\.bats$", path))
