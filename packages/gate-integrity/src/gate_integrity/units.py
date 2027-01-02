"""What the gate files of one state of a repo hold: recipes, make rules, scripts, package scripts and workflow jobs.

A unit is a piece that is started by its name. A unit that starts another one counts as running the other's checks, so a
check may be renamed, merged or moved behind `just` without a finding.
"""

from __future__ import annotations

import json
import os.path
import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
from typing import Final, cast

from gate_integrity.hooks import parse_config
from gate_integrity.programs import CHECK_NAME, SHELLS, SKIP_NAMES, asked, named_check
from gate_integrity.shell import Budget, Shell, Step, TooMuchError, read

# Commands followed in one state of a repo, and the checks that one of its parts may hold: they are compared in pairs.
EXPANSION: Final = 200_000
CHECKS: Final = 5_000
CALL_COST: Final = 20  # one more reading of a called workflow or action

GATE_FILES: Final = re.compile(
    r"(^|/)(\.pre-commit-config\.ya?ml|\.?justfile|[\w-]+\.just|(GNU)?makefile|[\w-]+\.mk|package\.json"
    r"|\.husky/[\w.-]+|gate(-[\w-]+)?\.sh|scripts/(quality|release|ci)/([\w.-]+/)*([\w-]+|[\w.-]+\.(sh|bash))"
    r"|\.github/.*\.ya?ml)$",
    re.IGNORECASE,
)
JUST: Final = re.compile(r"(^|/)(\.?justfile|[\w-]+\.just)$", re.IGNORECASE)
MAKE: Final = re.compile(r"(^|/)((GNU)?makefile|[\w-]+\.mk)$", re.IGNORECASE)
PACKAGE: Final = re.compile(r"(^|/)package\.json$")
WORKFLOWS: Final = re.compile(r"(^|/)\.github/.*\.ya?ml$")
STARTED: Final = re.compile(r"\.github/workflows/[^/]+\.ya?ml")  # GitHub starts no other file
SCRIPT: Final = re.compile(r"(^|/)[\w-]+$|\.(sh|bash)$|(^|/)\.husky/[^/]+$")

STRING: Final = re.compile(r"'[^']*'|\"[^\"]*\"")
JUST_HEAD: Final = re.compile(r"@?([\w-]+)([^:]*):(?!=)(.*)")
MAKE_HEAD: Final = re.compile(r"([^\s:=#][^:=#]*?)\s*::?(?![:=])(.*)")
# Attributes of a recipe that change nothing about when and how it runs.
HARMLESS: Final = re.compile(
    r"(private|default|no-cd|no-exit-message|no-quiet|positional-arguments|parallel|script)"
    r"|(group|doc|metadata|working-directory|arg|extension|env|script)\s*[(:].*"  # `_body` reads a script's shell
)
MAKE_SETTING: Final = re.compile(r"(\.IGNORE|\.ONESHELL|-?s?include|define|ifn?eq|ifn?def)\b.*")
MAKE_VARIABLE: Final = re.compile(r"(?:export\s+|override\s+)*(SHELL|\.SHELLFLAGS|(?:GNU)?MAKEFLAGS)\s*[:+?]*=\s*(.*)")
MAKE_FLAGS: Final = re.compile(r"(--no-print-directory|--warn-undefined-variables|--no-builtin-\w+|-[rRsj]\d*|\s)*")
WIDER: Final = frozenset({"", "true", "always()", "success()", "!cancelled()", "success()||failure()"})
LEFT_OUT: Final = ("paths-ignore", "branches-ignore", "tags-ignore")
SELECTED: Final = ("paths", "branches", "tags", "types")
# Events that somebody or another workflow has to cause on purpose.
ON_DEMAND: Final = frozenset({"workflow_dispatch", "workflow_call", "repository_dispatch"})
IF: Final = "if: "


@dataclass(frozen=True)
class Run:
    """One check that counts: the file that names it, what it runs and what decides whether it does."""

    path: str
    check: str
    conditions: frozenset[str] = frozenset()
    arguments: frozenset[str] = frozenset()
    same_as: str = ""  # the text of a recipe or script that holds no known check, so that it may change its name
    home: str = ""  # the workflow that starts it
    machine: str = ""
    events: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Unit:
    """A recipe, a make rule, a script or a package script."""

    path: str
    name: str
    steps: tuple[Step, ...]
    text: str = ""


type Key = tuple[str, str]


def mapping(value: object) -> dict[object, object]:
    """Return a parsed mapping, or an empty one."""
    # YAML and JSON give no key types; keys are only looked up or turned into str
    return cast("dict[object, object]", value) if isinstance(value, dict) else {}


def items(value: object) -> list[object]:
    """Return a parsed list, or an empty one."""
    # isinstance proves the list; its items stay `object`
    return cast("list[object]", value) if isinstance(value, list) else []


def _joined(text: str) -> Iterator[str]:
    """Join the lines that end in a backslash."""
    pending = ""
    for line in text.splitlines():
        pending += line
        if line.endswith("\\"):
            pending = pending[:-1] + " "
            continue
        yield pending
        pending = ""
    if pending:
        yield pending


def _with(steps: Iterable[Step], conditions: frozenset[str]) -> Iterator[Step]:
    return (Step(step.words, step.conditions | conditions) for step in steps)


def _body(lines: Sequence[str], shell: Shell, attributes: Sequence[str] = ()) -> list[Step]:
    """Return the commands of a recipe: one script if it says so, else each line on its own."""
    bare = [line.strip() for line in lines]
    text = "\n".join(bare).strip()
    chosen = next((a for a in attributes if a.startswith("script")), None)
    if chosen is not None and not text.startswith("#!"):
        words = [found[1:-1] for found in cast("list[str]", STRING.findall(chosen))]
        if words and PurePosixPath(words[0]).name not in SHELLS:
            return [*_with(read(text, Shell()), frozenset({f"[{chosen}]"}))]
        own = Shell(errexit=not words)
        own.configure(words[1:])
        return read(text, own)
    if text.startswith("#!"):
        return read(text, Shell())
    steps: list[Step] = []
    for line in _joined("\n".join(bare)):
        prefix = re.match(r"[@+-]*", line)
        marks = prefix[0] if prefix is not None else ""
        if "-" not in marks and not line.startswith("#"):  # a dash in front ignores the failure
            steps += read(line[len(marks) :].lstrip(), replace(shell))
    return steps


def _blocks(text: str) -> Iterator[tuple[str, list[str]]]:
    """Return each line at the margin with the indented lines below it."""
    head, body = "", list[str]()
    for line in [*text.splitlines(), "\n"]:
        if (line[:1].isspace() and line != "\n") or not line.strip(" \t"):
            body.append(line)
            continue
        if head.endswith("\\") and not body:
            head = head[:-1] + " " + line
            continue
        yield head, body
        head, body = line.rstrip(), []


def _head_joined(head: str, body: list[str]) -> tuple[str, list[str]]:
    """Move the continued lines of a head, which are often indented, from the body to the head."""
    while head.endswith("\\") and body:
        head, body = head[:-1] + " " + body[0].strip(), body[1:]
    return head, body


def _just_units(path: str, text: str) -> Iterator[Unit]:
    shell = Shell()
    around: frozenset[str] = frozenset()
    if (chosen := re.search(r"^set\s+shell\s*:=\s*\[(.*?)\]", text, re.MULTILINE | re.DOTALL)) is not None:
        words = [found[1:-1] for found in cast("list[str]", STRING.findall(chosen[1]))]
        shell.configure(words[1:])
        if not words or PurePosixPath(words[0]).name not in SHELLS:
            around = frozenset({chosen[0]})
    attributes: list[str] = []
    for raw, below in _blocks(text):
        head, body = _head_joined(raw, below)
        if (attribute := re.fullmatch(r"\[(.*)\]\s*(#.*)?", head)) is not None:
            attributes.append(attribute[1].strip())
            continue
        blank = STRING.sub(lambda found: "_" * len(found[0]), head)
        found = JUST_HEAD.match(blank)
        if found is not None and not blank.startswith("#"):
            names = re.sub(r"\(\s*([\w:-]+)[^)]*\)", r"\1", found[3].partition("#")[0]).replace("&&", " ").split()
            steps = [Step(("just", name)) for name in names] + _body(body, shell, attributes)
            conditions = around | {f"[{a}]" for a in attributes if not HARMLESS.fullmatch(a)}
            yield Unit(path, found[1], tuple(_with(steps, conditions)), "\n".join([*names, *body]).strip())
        if head and not head.startswith("#"):
            attributes = []


def _make_units(path: str, text: str) -> Iterator[Unit]:
    shell = Shell()
    around: set[str] = set()
    rules: dict[str, tuple[list[Step], str]] = {}
    text = re.sub(r"\$\((\w+)\)", r"${\1}", text)
    for raw, below in _blocks(text):
        head, body = _head_joined(raw, below)
        if MAKE_SETTING.match(head):
            around.add(head)
        elif (setting := MAKE_VARIABLE.match(head)) is not None:
            name, value = setting[1], setting[2].partition("#")[0].strip()
            if name == "SHELL":
                known = PurePosixPath(value).name in SHELLS
            elif name == ".SHELLFLAGS":
                shell.configure(value.split())
                known = not shell.unclear and "c" in value
            else:
                known = MAKE_FLAGS.fullmatch(value) is not None
            around |= set() if known else {head}
        elif (found := MAKE_HEAD.match(head)) is not None:
            names = [name for name in found[2].partition("#")[0].partition(";")[0].split() if name != "|"]
            depends = [Step(("make", name)) for name in names if "=" not in name]
            own = _body([line.replace("$$", "$") for line in body], shell)
            for target in found[1].split():
                before, was = rules.get(target, ([], ""))
                kept = [step for step in before if step.words[0] == "make"] if own else before
                rules[target] = ([*kept, *depends, *own], "\n".join([was, *names, *body]).strip())
    for target, (steps, whole) in rules.items():
        if target != ".PHONY":
            yield Unit(path, target, tuple(_with(steps, frozenset(around))), whole)


def _package_units(path: str, text: str) -> Iterator[Unit]:
    try:
        data = cast("object", json.loads(text))
    except ValueError:
        return
    for name, command in mapping(mapping(data).get("scripts")).items():
        yield Unit(path, str(name), tuple(read(str(command), Shell())), str(command))


def _units(path: str, text: str) -> Iterator[Unit]:
    if JUST.search(path):
        yield from _just_units(path, text)
    elif MAKE.search(path):
        yield from _make_units(path, text)
    elif PACKAGE.search(path):
        yield from _package_units(path, text)
    elif SCRIPT.search(path):
        # husky starts its hooks with `sh -e`
        yield Unit(path, "", tuple(read(text, Shell(errexit=".husky/" in path))), text)


def triggers(text: str | None) -> dict[str, dict[object, object]]:
    """Return the events that start a workflow, each with its filters."""
    whole = mapping(parse_config(".yml", text))
    events = whole.get("on", whole.get(True))  # YAML 1.1 reads the key `on` as true
    named = mapping(events)
    if named:
        return {str(name): mapping(filters) for name, filters in named.items()}
    return {str(name): {} for name in (items(events) or [events]) if name}


def _events(text: str) -> frozenset[str]:
    """Return the events that start a workflow by themselves, each with its filters as text."""
    found: set[str] = set()
    for name, filters in triggers(text).items():
        kept = {key: filters[key] for key in (*SELECTED, *LEFT_OUT) if key in filters}
        if name not in ON_DEMAND:
            found.add(f"{name} {json.dumps(kept, sort_keys=True, default=str)}" if kept else name)
    return frozenset(found)


def _condition(part: dict[object, object]) -> frozenset[str]:
    """Return the `if` of a job or step, as a set that is empty when it does not narrow anything."""
    if "if" not in part:
        return frozenset()
    text = str(part["if"]).strip()
    text = re.sub(r"\s+", "", text.removeprefix("${{").removesuffix("}}"))
    return frozenset() if text.lower() in WIDER else frozenset({IF + text})


def _needed(jobs: dict[object, object], name: object) -> frozenset[str]:
    """Return the conditions of a job and of the jobs it needs: a skipped job skips those that need it."""
    found: set[str] = set()
    todo, seen = [str(name)], set[str]()
    while todo:
        if (current := todo.pop()) in seen:
            continue
        seen.add(current)
        job = mapping(jobs.get(current))
        found |= _condition(job)
        always = re.search(r"always\(\)|cancelled\(\)|failure\(\)", str(job.get("if", ""))) is not None
        needs = job.get("needs")
        todo += [] if always else [str(need) for need in (items(needs) or ([needs] if needs else []))]
    return frozenset(found)


def _ignored(part: dict[object, object]) -> bool:
    return part.get("continue-on-error") not in (None, False, "false")


def _skips(*parts: dict[object, object]) -> bool:
    return any(mapping(part.get("env")).get(name) for part in parts for name in SKIP_NAMES)


def _workflow_shell(run: str, *parts: dict[object, object]) -> Shell:
    """Return the shell of a step from its own setting, else the job's or workflow's default.

    Only bash and sh are followed. What another program makes of the script is not known, so every change of it says so.
    """
    chosen = next((str(part["shell"]) for part in parts if part.get("shell")), "")
    if chosen in {"", "bash", "sh"}:
        return Shell(errexit=True, pipefail=chosen == "bash")
    program, *options = chosen.split() or [""]
    if "{0}" in chosen and PurePosixPath(program).name in {"bash", "sh"}:
        shell = Shell()
        shell.configure(options, f"shell: {chosen}")
        return shell
    return Shell(errexit=True, unclear=frozenset({f"shell: {chosen} runs {'; '.join(run.split(chr(10))).strip('; ')}"}))


def _env_path(*parts: dict[object, object]) -> frozenset[str]:
    """Return the `PATH` that these parts of a workflow set, which may hide other programs behind the same names."""
    return frozenset(f"env PATH: {path}" for part in parts if (path := mapping(part.get("env")).get("PATH")))


@dataclass
class Tree:
    """One state of a repo."""

    names: frozenset[str]
    read: Callable[[str], str | None]
    known: dict[str, dict[str, Unit]] = field(default_factory=dict)
    expanded: dict[Key, list[Run]] = field(default_factory=dict)
    started: set[Key] = field(default_factory=set)  # units that another unit or a workflow starts
    budget: Budget = field(default_factory=lambda: Budget(EXPANSION))
    circles: int = 0  # times a unit was not read again inside itself
    parsed: dict[str, dict[object, object]] = field(default_factory=dict)

    def units(self, path: str) -> dict[str, Unit]:
        """Return the units of a file by name."""
        if path not in self.known:
            text = self.read(path) if path in self.names else None
            self.known[path] = {unit.name: unit for unit in _units(path, text or "")} if text is not None else {}
        return self.known[path]

    def gate_units(self) -> Iterator[Unit]:
        """Return the units of all gate files."""
        for path in sorted(self.names):
            if GATE_FILES.search(path) and not WORKFLOWS.search(path):
                yield from self.units(path).values()

    def _find(self, tool: str, target: str, path: str) -> Unit | None:
        """Return the unit that a runner starts for this target, the nearest file first."""
        kind = {"just": JUST, "make": MAKE, "npm": PACKAGE}.get(tool)
        if kind is None:
            return None
        name = target.rpartition("::")[2] if tool == "just" else target
        holders = [file for file in self.names if kind.search(file) and name in self.units(file)]
        near = sorted(holders, key=lambda file: (file != path, -len(os.path.commonpath([file, path])), len(file), file))
        return self.units(near[0])[name] if near else None

    def _script(self, word: str) -> Unit | None:
        path = os.path.normpath(word)
        return self.units(path).get("") if path in self.names and SCRIPT.search(path) else None

    def _step(self, path: str, step: Step, active: tuple[Key, ...]) -> Iterator[Run]:
        """Return the checks behind one command."""
        self.budget.spend()
        program, rest = asked(step.words)
        conditions = step.conditions
        if program.startswith(("$", "{{")) and rest:  # a variable in front: maybe a wrapper, maybe `echo`
            program, rest = asked(rest)
            conditions |= {" ".join(step.words)}
        if program in {"just", "make", "npm", "task"}:
            for target in rest:
                yield from self._started(
                    path, f"{program} {target}", self._find(program, target, path), conditions, active
                )
                if program in {"npm", "task"}:
                    break  # the rest are arguments
            return
        name = PurePosixPath(program).name
        python = name.endswith(".py") and CHECK_NAME.search(name) is not None
        if python or ("/" in program and (self._script(program) is not None or GATE_FILES.search(program))):
            unit = self._script(program)
            named = GATE_FILES.search(program) is not None or CHECK_NAME.search(name) is not None
            yield from self._started(path, name, unit, conditions, active, named=named)
            return
        check, arguments = named_check(program, rest)
        if check:
            yield Run(path, check, conditions, arguments)

    def _started(  # noqa: PLR0913 - one call site each
        self,
        path: str,
        shown: str,
        unit: Unit | None,
        conditions: frozenset[str],
        active: tuple[Key, ...],
        *,
        named: bool = False,
    ) -> Iterator[Run]:
        """Return the checks of a unit that a command starts; the command itself when none is known."""
        inside: list[Run] = []
        if unit is not None:
            if (unit.path, unit.name) in active:
                self.circles += 1
                return
            self.started.add((unit.path, unit.name))
            inside = self.runs(unit, active)
        self.budget.spend(len(inside))
        for run in inside:
            yield replace(run, conditions=run.conditions | conditions)
        if not inside and (named or CHECK_NAME.search(shown.partition(" ")[2])):
            yield Run(path, shown, conditions, same_as=unit.text if unit is not None else "")

    def runs(self, unit: Unit, active: tuple[Key, ...] = ()) -> list[Run]:
        """Return the checks a unit runs, itself or through others."""
        key = (unit.path, unit.name)
        if key not in self.expanded:
            inside, before = (*active, key), self.circles
            found = list(dict.fromkeys(run for step in unit.steps for run in self._step(unit.path, step, inside)))
            if len(found) > CHECKS:
                raise TooMuchError
            if active and self.circles != before:
                return found  # a unit in a circle is only whole when it is the first one
            self.expanded[key] = found
        return self.expanded[key]

    def _action(self, path: str, uses: str, conditions: frozenset[str], active: tuple[Key, ...]) -> Iterator[Run]:
        """Return the checks of a called workflow or an action; its own name when it is not in this repo."""
        name = uses.partition("@")[0]
        folder = os.path.normpath(name)
        file = next((f for f in (folder, f"{folder}/action.yml", f"{folder}/action.yaml") if f in self.names), None)
        if name.startswith("./") and file is not None:
            if (file, "") not in active:
                self.budget.spend(CALL_COST)
                for run in self._jobs(file, (*active, (file, ""))):
                    yield replace(run, conditions=run.conditions | conditions)
        elif CHECK_NAME.search(name) or "pre-commit" in name or name.endswith((".yml", ".yaml")):
            yield Run(path, f"uses {name}", conditions)

    def _jobs(self, path: str, active: tuple[Key, ...]) -> Iterator[Run]:
        if path not in self.parsed:
            self.parsed[path] = mapping(parse_config(path, self.read(path)))
        whole = self.parsed[path]
        jobs = mapping(whole.get("jobs"))
        action = mapping(whole.get("runs"))
        parts = [(mapping(job), _needed(jobs, name)) for name, job in jobs.items()] + [(action, frozenset[str]())]
        for job, conditions in parts:
            if _ignored(job):
                continue
            machine = str(job.get("runs-on", ""))
            for run in self._job(path, whole, job, conditions, active):
                yield replace(run, machine=run.machine or machine)

    def _job(
        self,
        path: str,
        whole: dict[object, object],
        job: dict[object, object],
        conditions: frozenset[str],
        active: tuple[Key, ...],
    ) -> Iterator[Run]:
        if job.get("uses"):
            yield from self._action(path, str(job["uses"]), conditions, active)
        defaults = [mapping(mapping(part.get("defaults")).get("run")) for part in (job, whole)]
        prepended: frozenset[str] = frozenset()  # by earlier steps, through `$GITHUB_PATH`
        for step in map(mapping, items(job.get("steps"))):
            self.budget.spend()
            script = str(step.get("run", ""))
            around = conditions | prepended | _condition(step) | _env_path(whole, job, step)
            prepended |= {line.strip() for line in script.splitlines() if "GITHUB_PATH" in line}
            if _ignored(step):
                continue
            if step.get("uses"):
                yield from self._action(path, str(step["uses"]), around, active)
            for command in read(script, _workflow_shell(script, step, *defaults)):
                for run in self._step(path, command, active):
                    if not (run.check in {"prek", "pre-commit"} and _skips(whole, job, step)):
                        yield replace(run, conditions=run.conditions | around)

    def workflow(self, path: str) -> list[Run]:
        """Return the checks that a workflow runs."""
        events = _events(self.read(path) or "")
        return [replace(run, home=path, events=events) for run in self._jobs(path, ((path, ""),))]

    def workflows(self) -> list[Run]:
        """Return the checks of all workflows."""
        found: list[Run] = []
        for path in sorted(self.names):
            if STARTED.fullmatch(path):
                found += self.workflow(path)
                if len(found) > CHECKS:
                    raise TooMuchError
        return found
