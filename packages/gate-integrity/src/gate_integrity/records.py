"""`check-result/1` records (evocaslab/ommascore `docs/spec.md`), one JSON line each."""

import json
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from typing import Final

from gate_integrity import __version__
from gate_integrity.finding import Finding, printable

_CHECK: Final = "gate-integrity"
# `weight`: a weakened gate should be fixed before shipping. `confidence`: precise rules that are rarely wrong.
_WEIGHT: Final = 70
_CONFIDENCE: Final = 80


def _record(subject: str, outcome: str, evidence: str, *, path: str = "", confidence: int = _CONFIDENCE) -> str:
    # `printable`: a name that is not UTF-8 would be a lone surrogate, which a JSON reader refuses
    fields: dict[str, object] = {
        "subject": printable(subject),
        "check": _CHECK,
        "outcome": outcome,
        "weight": _WEIGHT,
        "confidence": confidence,
        "checker": f"{_CHECK} {__version__}",
        "evidence": printable(" ".join(evidence.split())),
    }
    if path:
        fields["part"] = {"kind": "file", "id": printable(path)}
    return json.dumps(fields)


def verdict(subject: str, findings: Sequence[Finding], *, covered: AbstractSet[int], compared: str) -> list[str]:
    """Return one `pass` for no findings, else one record per finding.

    A finding with a recorded reason is a `warn`: it does not refuse the change. Without one it is a `fail`, or
    `unknown` when the command cannot tell.
    """
    if not findings:
        return [_record(subject, "pass", f"no weakened gate in {compared}")]
    note = " (reason recorded by a Gate-change: line)"
    return [
        _record(
            subject,
            "warn" if n in covered else "unknown" if finding.kind == "cannot tell" else "fail",
            f"{finding.kind}: {finding.line.strip()[:100]}{note if n in covered else ''}",
            path=finding.path,
        )
        for n, finding in enumerate(findings)
    ]


def unable(subject: str, why: str) -> str:
    """Return the one record of a run that could not check."""
    return _record(subject, "error", why, confidence=100)
