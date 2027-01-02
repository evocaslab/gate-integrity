"""The `Gate-change:` lines of the commit messages, and the findings each of them covers.

A line covers every finding, unless it starts with the path of a file of the repo and a colon: then it covers the
findings of that file only. A line that says there is nothing to record (`none`, `no`, `n/a`, `not ...`) covers none.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Final, cast

from gate_integrity.finding import Finding

REASON_TRAILER: Final = re.compile(r"^Gate-change:[ \t]*(\S.*)$", re.MULTILINE)
# "no" alone or before punctuation; "no longer used ..." goes on to say why
NO_REASON: Final = re.compile(r"[\W_]*((none|n/?a|not)\b|no\b(?!\s+\w)|$)", re.IGNORECASE)
SCOPED: Final = re.compile(r"(\S+):(?:\s+|$)(.*)")


@dataclass(frozen=True)
class Reason:
    """One `Gate-change:` line: its text and the findings it covers, by position."""

    text: str
    covers: tuple[int, ...]


def read_reasons(messages: str, findings: Sequence[Finding], paths: AbstractSet[str]) -> tuple[list[Reason], list[str]]:
    """Return the reasons in the commit messages and the lines that give none (pure).

    `paths` are the files of both sides: a line that starts with one of them is about that file alone.
    """
    reasons: list[Reason] = []
    refused: list[str] = []
    lines = cast("list[str]", REASON_TRAILER.findall(messages))  # one group: each match is its text
    for text in dict.fromkeys(line.strip() for line in lines):
        scoped = SCOPED.fullmatch(text)
        only, why = (scoped[1], scoped[2]) if scoped is not None and scoped[1] in paths else ("", text)
        if NO_REASON.match(why):
            refused.append(text)
            continue
        covers = tuple(n for n, finding in enumerate(findings) if not only or finding.path == only)
        reasons.append(Reason(text, covers))
    return reasons, refused
