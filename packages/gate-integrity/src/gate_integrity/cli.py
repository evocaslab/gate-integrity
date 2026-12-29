"""`gate-integrity [BASE]`: report gate-weakening changes of the repo in the current folder.

Exit 1 and one line per finding unless a commit in BASE..HEAD (or BASE..REF) carries a `Gate-change: <reason>` line:
someone recorded why. Every finding is printed, covered or not. Exit 2: git cannot read BASE or REF, or the command
itself failed: no verdict.
"""

import json
import sys
from dataclasses import asdict
from io import TextIOWrapper
from typing import Annotated

import typer

from gate_integrity import __version__
from gate_integrity.check import attribute_findings, compare_hooks, path_findings, recorded_reason, scan
from gate_integrity.finding import Finding, printable
from gate_integrity.repo import GitError, changed_paths, committed, diff_text, is_ref, merge_base, working_tree
from gate_integrity.runs import run_findings

app = typer.Typer(add_completion=False)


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


@app.command()
def run(
    base: Annotated[str, typer.Argument(help="Compare with this ref (default: merge base with origin/main).")] = "",
    *,
    head: Annotated[str, typer.Option(help="Compare up to this ref (default: the working tree).")] = "",
    hooks_only: Annotated[bool, typer.Option("--hooks-only", help="Only the hook set, no text patterns.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="One JSON object instead of lines; same exit code.")] = False,
    version: Annotated[
        bool, typer.Option("--version", callback=_show_version, is_eager=True, help="Print the version and exit.")
    ] = False,
) -> None:
    """Report gate-weakening changes; fail unless a commit records a `Gate-change:` reason."""
    del version  # handled by the eager callback
    try:
        for name, given in (("BASE", base), ("--head", head)):
            if given and not is_ref(given):
                message = f"not a ref of this repo: {given!r}"
                raise typer.BadParameter(message, param_hint=name)
        ref = base or merge_base(head or "HEAD")
        findings = _findings(ref, head, hooks_only=hooks_only)
        recorded = bool(findings) and recorded_reason(ref, head or "HEAD")
    except GitError as error:
        typer.echo(printable(str(error)), err=True)
        raise typer.Exit(2) from error
    refused = bool(findings) and not recorded
    if as_json:
        rows = [asdict(finding) for finding in findings]
        typer.echo(json.dumps({"base": ref, "head": head, "findings": rows, "reason_recorded": recorded}))
    else:
        for finding in findings:
            typer.echo(finding.render())
        if recorded:
            typer.echo(f"{len(findings)} finding(s), reason recorded by a Gate-change: line in {ref}..{head or 'HEAD'}")
        elif refused:
            typer.echo("Fix them, or record why in a commit message line: Gate-change: <reason>", err=True)
        else:
            typer.echo("gate integrity: no weakened gate in the diff")
    if refused:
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
