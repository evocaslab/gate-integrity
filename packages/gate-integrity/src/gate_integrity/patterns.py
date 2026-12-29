"""Match the `files:` and `exclude:` patterns of a config, which are untrusted, against the files of the repo."""

import json
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from typing import Final, cast

PATTERN_SECONDS: Final = 10.0  # for all patterns of one config that changed

# Runs apart, so that a pattern that never finishes can be stopped from any thread and on any system.
_MATCHER: Final = """
import json, re, sys
patterns, paths = json.load(sys.stdin)
for pattern in patterns:
    try:
        hits = [n for n, path in enumerate(paths) if re.search(pattern, path)]
    except (re.error, RecursionError, OverflowError):
        hits = None
    print(json.dumps(hits), flush=True)
"""

# What Python (pre-commit) and Rust (prek) read the same way. Anything else, such as `[[:alpha:]]`, `[a&&b]`, `\\h` or
# `\\Z`, may select other files than the ones counted here.
#
# This scan has no time limit, so it must stay linear: `(?>...)` and `*+` never try a second way to read a part.


def _grammar(blank: str) -> re.Pattern[str]:
    """Return the allow-list; `blank` names the characters a class may not hold."""
    char_class = rf"\[\^?(?:\\[dDwWsSnrtfv]|\\[^A-Za-z0-9{blank}]|[^\[\]\\&~\-{blank}]|-(?!-)|&(?!&)|~(?!~))++\]"
    return re.compile(
        r"(?>"
        r"\\[dDwWsSbBnrtfv]|\\[^A-Za-z0-9<>]"
        rf"|{char_class}"
        r"|\(\?[imsx]+\)|\((?:\?(?::|=|!|<=|<!|P<\w+>|[imsx]+:))?|\)"
        r"|(?:[*+?]|\{\d+(?:,\d*)?\})\??(?![*+?{])"
        r"|[^\\\[\](){}*+?]"
        r")*+",
    )


_PORTABLE: Final = _grammar("")
_PORTABLE_VERBOSE: Final = _grammar(r"\s#")  # Rust ignores blanks in a class in verbose mode
_VERBOSE: Final = re.compile(r"\(\?[ims]*x")
_COMMENT: Final = re.compile(r"(?<!\\)#[^\n]*")


class CannotCompareError(Exception):
    """The files a pattern selects are not known; the text says why."""


def portable(pattern: str) -> bool:
    """Say whether pre-commit and prek read the pattern the same way (pure)."""
    if _VERBOSE.search(pattern):
        return _PORTABLE_VERBOSE.fullmatch(_COMMENT.sub("", pattern)) is not None
    return _PORTABLE.fullmatch(pattern) is not None


class Matches:
    """The files each pattern selects, worked out once for all of them."""

    def __init__(self, patterns: Iterable[object], paths: Sequence[str]) -> None:
        self.paths: Final = tuple(paths)
        wanted = sorted({p for p in patterns if isinstance(p, str) and portable(p)})
        self._hits: Final = dict(zip(wanted, _search(wanted, paths) if wanted else [], strict=False))

    def files(self, pattern: object) -> frozenset[str]:
        """Return the selected files; raise `CannotCompareError` when they are not known."""
        if not isinstance(pattern, str):
            message = "not a readable regex"
            raise CannotCompareError(message)
        if not portable(pattern):
            message = "a pattern that tools read differently"
            raise CannotCompareError(message)
        if pattern not in self._hits:
            message = "a pattern takes too long"
            raise CannotCompareError(message)
        if (hits := self._hits[pattern]) is None:
            message = "not a readable regex"
            raise CannotCompareError(message)
        return hits


def _search(patterns: list[str], paths: Sequence[str]) -> list[frozenset[str] | None]:
    """Return the selected paths per pattern, None for an unreadable one; shorter when the time ran out."""
    argv = [sys.executable, "-I", "-c", _MATCHER]
    data = json.dumps([patterns, list(paths)]).encode()
    try:
        # fixed program and code; the patterns go in as data
        done = subprocess.run(argv, input=data, capture_output=True, check=False, timeout=PATTERN_SECONDS)  # noqa: S603 - see above
        output = done.stdout
    except subprocess.TimeoutExpired as stopped:
        output = stopped.stdout or b""
    whole = output[: output.rfind(b"\n") + 1].decode("ascii")
    # the child prints one list of indexes, or null, per line
    rows = [cast("list[int] | None", json.loads(line)) for line in whole.splitlines()]
    return [None if row is None else frozenset(paths[n] for n in row) for row in rows]
