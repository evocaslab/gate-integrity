"""Compare which checks the gate files run, and when, between two states of a repo.

A check counts while its failure fails the gate and nothing new decides whether it runs. Where the reader cannot follow
the shell, the finding is "cannot tell" with the line, not a claim that the check is gone.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace

from gate_integrity.finding import Finding
from gate_integrity.shell import TooMuchError
from gate_integrity.units import (
    GATE_FILES,
    IF,
    LEFT_OUT,
    SCRIPT,
    SELECTED,
    WORKFLOWS,
    Run,
    Tree,
    Unit,
    items,
    triggers,
)


def _missed(old: Run, new: Run) -> list[str]:
    """Return the events that started the workflow of `old` and not that of `new`; one file always gives none."""
    if old.home == new.home:
        return []
    often = any(event.startswith(("push", "pull_request")) for event in new.events)
    return sorted(
        event
        for event in old.events
        if event not in new.events
        and event.partition(" ")[0] not in new.events
        and not (event.startswith("schedule") and often)
    )


def _same(old: Run, new: Run) -> bool:
    return old.check == new.check or (old.same_as != "" and old.same_as == new.same_as)


def _selects(run: Run) -> bool:
    """Say whether the arguments of a command narrow it to a part; `.` is all of it."""
    plain = [word for word in run.arguments if not word.startswith("-") and word not in {".", "./"}]
    return bool(plain) or not run.arguments.isdisjoint({"-p", "--package", "--test", "--bin", "-k", "-m"})


def _covers(new: Run, old: Run) -> bool:
    """Say whether one command does the work of another one too.

    It does when it selects nothing, or when both select and it has the arguments of the other one and more.
    """
    return old.machine == new.machine and (not _selects(new) or (_selects(old) and old.arguments <= new.arguments))


def _finding(run: Run, new: Sequence[Run]) -> Finding:
    """Say what became of a check that has no match."""
    same = [other for other in new if _same(run, other)]
    timely = [other for other in same if not _missed(run, other)]
    if not same:
        return Finding(run.path, "check no longer counts", run.check)
    if not timely:
        missed = min((_missed(run, other) for other in same), key=len)
        return Finding(run.path, "check no longer counts", f"{run.check} (no longer on {', '.join(missed)})")
    nearest = min((other.conditions - run.conditions for other in timely), key=lambda more: (len(more), sorted(more)))
    unclear = sorted(condition for condition in nearest if not condition.startswith(IF))
    if unclear:
        return Finding(run.path, "cannot tell", f"{run.check}: {' / '.join(unclear)}")
    only = f" (only if {', '.join(sorted(more.removeprefix(IF) for more in nearest))})" if nearest else ""
    return Finding(run.path, "check no longer counts", f"{run.check}{only}")


def lost(old: Iterable[Run], new: Sequence[Run]) -> list[Finding]:
    """Pair each old check with a new one that runs at least as often; the rest are findings."""
    left = list(new)
    unpaired: list[Run] = []

    def fits(run: Run, other: Run) -> bool:
        return _same(run, other) and other.conditions <= run.conditions and not _missed(run, other)

    def reworded(run: Run) -> bool:
        return not any(fits(run, other) and other.arguments == run.arguments for other in left)

    # those that are still there as written are paired first, so that another one does not take their place
    for run in sorted(old, key=lambda run: (len(run.conditions), reworded(run))):
        if found := [other for other in left if fits(run, other)]:
            left.remove(
                max(
                    found,
                    key=lambda other: (
                        other.home == run.home,
                        other.arguments == run.arguments,
                        other.machine == run.machine,
                        len(other.conditions),
                    ),
                )
            )
        else:
            unpaired.append(run)
    return [
        _finding(run, new) for run in unpaired if not any(fits(run, other) and _covers(other, run) for other in new)
    ]


def _patterns(filters: dict[object, object], key: str) -> frozenset[str]:
    value = filters.get(key)
    return frozenset(map(str, items(value) or ([value] if value else [])))


def _trigger_findings(path: str, old: str | None, new: str | None) -> list[Finding]:
    """Flag an event that no longer starts a workflow, or starts it for less."""
    found: list[Finding] = []
    after = triggers(new)
    for event, filters in triggers(old).items():
        if event == "workflow_dispatch":
            continue
        if event not in after:
            found.append(Finding(path, "workflow trigger dropped", event))
            continue
        found += [
            Finding(path, "workflow trigger narrowed", f"{event}: {key} {', '.join(sorted(more))}")
            for key in LEFT_OUT
            if (more := _patterns(after[event], key) - _patterns(filters, key))
        ]
        for key in SELECTED:
            was, now = _patterns(filters, key), _patterns(after[event], key)
            excluded = {pattern for pattern in now - was if pattern.startswith("!")}
            removed = {pattern for pattern in was - now if not pattern.startswith("!")}  # a lost `!` widens
            if key in after[event] and (key not in filters or removed or excluded):
                found.append(
                    Finding(path, "workflow trigger narrowed", f"{event}: only {key} {', '.join(sorted(now))}")
                )
    return found


def _unit_findings(old: Tree, new: Tree, names: dict[str, str]) -> list[Finding]:
    """Compare each unit with the one of the same name; one that is gone with a new one that does the same."""
    was = {(names.get(unit.path, unit.path), unit.name): unit for unit in old.gate_units()}
    now = {(unit.path, unit.name): unit for unit in new.gate_units()}
    for unit in was.values():
        _ = old.runs(unit)  # fills `started`
    added = [unit for key, unit in now.items() if key not in was]

    def is_hook(unit: Unit) -> bool:
        return ".husky/" in unit.path

    found: list[Finding] = []
    for key, unit in was.items():
        if key in now:
            found += lost(old.runs(unit), new.runs(now[key]))
        elif (unit.path, unit.name) not in old.started:  # else those that started it are compared
            choices = [new.runs(other) for other in added if is_hook(other) == is_hook(unit)]
            found += min((lost(old.runs(unit), choice) for choice in [[], *choices]), key=len)
    return found


def run_findings(
    changes: Sequence[tuple[str, str, str]],
    old: tuple[frozenset[str], Callable[[str], str | None]],
    new: tuple[frozenset[str], Callable[[str], str | None]],
) -> list[Finding]:
    """Compare the gate files of two states (names, reader); `changes` are (status, old path, new path) rows."""
    # a script counts too, with an extension or not: a gate file may start it
    touched = sorted(
        {path for _, *paths in changes for path in paths if GATE_FILES.search(path) or SCRIPT.search(path)}
    )
    if not touched:
        return []
    try:
        return _compared(changes, old, new)
    except (TooMuchError, RecursionError):
        return [Finding(path, "cannot tell", "the gate files start more than is followed") for path in touched]


def _compared(
    changes: Sequence[tuple[str, str, str]],
    old: tuple[frozenset[str], Callable[[str], str | None]],
    new: tuple[frozenset[str], Callable[[str], str | None]],
) -> list[Finding]:
    names = {before: after for status, before, after in changes if status == "R"}
    was, now = Tree(*old), Tree(*new)
    old_runs = was.workflows()
    after = now.workflows()
    before = [replace(run, home=names.get(run.home, run.home)) for run in old_runs]
    found = lost(before, after)
    with_checks = {run.home for run in old_runs}
    for _, path, path_now in changes:
        if path in with_checks and WORKFLOWS.search(path_now) and path_now in now.names:
            found += _trigger_findings(path_now, was.read(path), now.read(path_now))
    return list(dict.fromkeys(found + _unit_findings(was, now, names)))
