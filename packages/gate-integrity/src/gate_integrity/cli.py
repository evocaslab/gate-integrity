"""`gate-integrity [BASE]`: report gate-weakening changes of the repo in the current folder.

Exit 1 and one line per finding unless a commit in BASE..HEAD (or BASE..REF) carries a `Gate-change: <reason>` line:
someone recorded why. Every finding is printed, covered or not. Exit 2: git cannot read BASE or REF, or the command
itself failed: no verdict.
"""

import json
import sys
from dataclasses import asdict, dataclass
from enum import StrEnum
from io import TextIOWrapper
from pathlib import Path
from typing import Annotated

import typer

from gate_integrity import __version__, records
from gate_integrity.check import attribute_findings, compare_hooks, path_findings, recorded_reason, scan
from gate_integrity.finding import Finding, encodable, printable
from gate_integrity.repo import (
    GitError,
    changed_paths,
    committed,
    diff_text,
    is_ref,
    merge_base,
    root_folder,
    working_tree,
)
from gate_integrity.runs import run_findings

app = typer.Typer(add_completion=False)


class Format(StrEnum):
    """What stdout holds."""

    TEXT = "text"
    CHECK_RESULT = "check-result"


@dataclass(frozen=True)
class Verdict:
    """What a run found between `ref` and the head, and whether a commit records why."""

    ref: str
    findings: list[Finding]
    recorded: bool


def _show_version(*, value: bool) -> None:
    if value:
        typer.echo(__version__)
        raise typer.Exit


def _findings(ref: str, head: str, *, hooks_only: bool) -> list[Finding]:
    found = compare_hooks(ref, head)
    if not hooks_only:
        changes, old = changed_paths(ref, head), committed(ref)
        new = committed(head) if head else working_tree()
        found += path_findings(changes, old.read) + run_findings(changes, (old.names, old.read), (new.names, new.read))
        found += scan(diff_text(ref, head))
        if not head:
            found += attribute_findings(ref)
    return found


def _judge(base: str, head: str, *, hooks_only: bool, clash: bool) -> Verdict:
    if clash:
        message = "not with --format check-result"
        raise typer.BadParameter(message, param_hint="--json")
    for name, given in (("BASE", base), ("--head", head)):
        if given and not is_ref(given):
            message = f"not a ref of this repo: {given!r}"
            raise typer.BadParameter(message, param_hint=name)
    ref = base or merge_base(head or "HEAD")
    findings = _findings(ref, head, hooks_only=hooks_only)
    return Verdict(ref, findings, bool(findings) and recorded_reason(ref, head or "HEAD"))


def _subject() -> str:
    """Name the checked repo by its top folder; the current folder when git cannot say."""
    try:
        folder = root_folder()
    except GitError:
        folder = Path.cwd()
    return folder.name or str(folder)


def _text(verdict: Verdict, head: str) -> None:
    for finding in verdict.findings:
        typer.echo(finding.render())
    if verdict.recorded:
        compared = f"{verdict.ref}..{head or 'HEAD'}"
        typer.echo(f"{len(verdict.findings)} finding(s), reason recorded by a Gate-change: line in {compared}")
    elif not verdict.findings:
        typer.echo("gate integrity: no weakened gate in the diff")


def _records(verdict: Verdict, head: str, *, hooks_only: bool) -> None:
    compared = f"{verdict.ref}..{head or 'the working tree'}" + (" (hook set only)" if hooks_only else "")
    for line in records.verdict(_subject(), verdict.findings, recorded=verdict.recorded, compared=compared):
        typer.echo(line)


@app.command()
def run(  # noqa: PLR0913 - typer: one parameter per command-line option
    base: Annotated[str, typer.Argument(help="Compare with this ref (default: merge base with origin/main).")] = "",
    *,
    head: Annotated[str, typer.Option(help="Compare up to this ref (default: the working tree).")] = "",
    hooks_only: Annotated[bool, typer.Option("--hooks-only", help="Only the hook set, no text patterns.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="One JSON object instead of lines; same exit code.")] = False,
    output: Annotated[
        Format, typer.Option("--format", help="check-result: check-result/1 records, one JSON line each.")
    ] = Format.TEXT,
    version: Annotated[
        bool, typer.Option("--version", callback=_show_version, is_eager=True, help="Print the version and exit.")
    ] = False,
) -> None:
    """Report gate-weakening changes; fail unless a commit records a `Gate-change:` reason."""
    del version  # handled by the eager callback
    as_records = output is Format.CHECK_RESULT
    try:
        verdict = _judge(base, head, hooks_only=hooks_only, clash=as_records and as_json)
    except Exception as error:
        if as_records:  # a run that cannot check still says so in a record
            typer.echo(records.unable(_subject(), str(error) or repr(error)))
        if not isinstance(error, GitError):
            raise
        typer.echo(printable(str(error)), err=True)
        raise typer.Exit(2) from error
    if as_json:
        rows = [asdict(Finding(encodable(f.path), f.kind, encodable(f.line))) for f in verdict.findings]
        report = {"base": verdict.ref, "head": head, "findings": rows, "reason_recorded": verdict.recorded}
        typer.echo(json.dumps(report))
    elif as_records:
        _records(verdict, head, hooks_only=hooks_only)
    else:
        _text(verdict, head)
    if verdict.findings and not verdict.recorded:
        if not as_json:
            typer.echo("Fix them, or record why in a commit message line: Gate-change: <reason>", err=True)
        raise typer.Exit(1)


def main() -> None:
    """Run the command."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):  # a letter the terminal's encoding lacks must not lose the findings
            stream.reconfigure(errors="backslashreplace")
    try:
        app()
    except Exception as error:  # noqa: BLE001 - whatever broke, exit code 1 would claim a finding
        typer.echo(f"cannot tell: gate-integrity itself failed: {printable(repr(error))}", err=True)
        sys.exit(2)
