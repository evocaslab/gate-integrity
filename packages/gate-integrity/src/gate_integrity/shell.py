"""Read a shell script: the commands whose failure fails it, each with the lines that decide whether it runs.

A small part of the shell is followed: lists, pipes, `&&` and `||`, functions of the same script, `set -e`, guards that
end in a failure. Everything else is not judged; its text becomes a condition of the commands it may keep from counting.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
from typing import Final, final

from gate_integrity.programs import ASSIGNMENT, CHECKERS, RUNNERS, SHELLS, SUBCOMMANDS, WRAPPERS

# What may hold `<<` and starts no here-document, then the operator with its delimiter word.
HEREDOC: Final = re.compile(
    r"""\\. | '[^']*' | "(?:\\.|[^"\\])*" | (?<!\S)\#.* | \(\(.*?\)\) | <<<
    | <<(?P<dash>-?)[^\S\n]*(?P<word>(?:\\.|'[^']*'|"(?:\\.|[^"\\])*"|[^\s;&|()<>'"\\])+)""",
    re.VERBOSE,
)
# A new value of PATH that keeps what was there first: it hides no program.
APPENDS: Final = re.compile(r"\$\{?PATH\}?(:|$)")
# Commands followed in one script. Functions that call each other may stand for far more.
COMMANDS: Final = 20_000
SCAN: Final = re.compile(
    r"""(?P<skip>[^\S\n]+|\\\r?\n)
    |(?P<comment>\#[^\n]*)
    |(?P<redirect>(?:\d+|&)?(?:<<<|<<-?|<>|<&|>&|>>|>\||[<>](?!\()))
    |(?P<word>\[\[\s.*?\s\]\]|\(\(.*?\)\)|\w+\+?=\([^)]*\))
    |(?P<op>&&|\|\||\|&|;;&?|;&|[;&|()\n])
    |(?P<text>(?:\\.|'[^']*'|"(?:\\.|[^"\\])*"|\$\{[^}]*\}|\$\(\(.*?\)\)|`[^`]*`|[^\s;&|()<>'"\\`])+)
    |(?P<other>.)""",
    re.VERBOSE | re.DOTALL,
)
QUOTED: Final = re.compile(r"""\\(.)|'([^']*)'|"((?:\\.|[^"\\])*)\"""", re.DOTALL)
NON_ZERO: Final = re.compile(r"0*[1-9]\d*")
LEAVES: Final = re.compile(r"\b(exit|return|exec)\b")
# Commands that may stand before `&&` without being a condition.
PLAIN: Final = (
    frozenset("cd pushd popd echo printf mkdir rm cp mv touch chmod export true : set git uv node docker pip".split())  # noqa: SIM905 - a list
    | {"bundle", "coverage"}
    | CHECKERS
    | frozenset(SUBCOMMANDS)
    | frozenset(RUNNERS)
)
SAYS: Final = frozenset({"true", ":", "echo", "printf"})
# Commands after which any word may mean something else.
REDEFINES: Final = frozenset({"eval", "source", ".", "alias", "enable", "shopt"})

type Status = bool | str  # whether a failure counts; a text when only that line knows


class TooMuchError(Exception):
    """The gate files stand for more than is followed, so what they run cannot be told."""


@dataclass
class Budget:
    """How much may still be followed."""

    left: int

    def spend(self, amount: int = 1) -> None:
        """Take from what is left; stop the reading when it is used up."""
        self.left -= amount
        if self.left < 0:
            raise TooMuchError


@dataclass(frozen=True)
class Step:
    """One command whose failure fails the script, and the lines that decide whether it runs."""

    words: tuple[str, ...]
    conditions: frozenset[str] = frozenset()


@dataclass
class Shell:
    """How a shell treats a failed command."""

    errexit: bool = False
    pipefail: bool = False
    unclear: frozenset[str] = frozenset()

    def configure(self, words: Sequence[str], shown: str = "") -> None:
        """Follow a `set` command, or the options of a shell."""
        after = iter([*words[1:], ""])
        for word in words:
            following = next(after)
            on = word.startswith("-")
            if word == "--":
                return
            if not re.fullmatch(r"[-+][a-zA-Z]+", word):
                if word.startswith("$"):
                    self.unclear |= {shown or word}
                continue
            if "e" in word:
                self.errexit = on
            if on and ("n" in word or (word.endswith("o") and following == "noexec")):
                self.unclear |= {shown or f"shell option {word}"}
            if word.endswith("o") and following == "errexit":
                self.errexit = on
            if word.endswith("o") and following == "pipefail":
                self.pipefail = on


# The parsed script.
@dataclass
class _Simple:
    words: list[str]
    raw: str
    inside: list[_Chain] = field(default_factory=list)  # `$(...)`


@dataclass
class _Group:
    body: list[_Chain]
    raw: str
    subshell: bool = False


@dataclass
class _If:
    branches: list[tuple[list[_Chain], list[_Chain]]]
    otherwise: list[_Chain]
    raw: str


@dataclass
class _Loop:
    """A loop, or one clause of a `case`."""

    test: list[_Chain]
    bodies: list[tuple[str, list[_Chain]]]
    raw: str


@dataclass
class _Function:
    name: str
    body: _Node
    raw: str


type _Node = _Simple | _Group | _If | _Loop | _Function


@dataclass
class _Pipe:
    commands: list[_Node]
    negated: bool

    @property
    def raw(self) -> str:
        return ("! " if self.negated else "") + " | ".join(command.raw for command in self.commands)


@dataclass
class _Chain:
    """Pipes joined by `&&` and `||`; each has the operator before it."""

    items: list[tuple[str, _Pipe]]
    background: bool = False

    @property
    def raw(self) -> str:
        return " ".join(f"{op} {pipe.raw}".strip() for op, pipe in self.items)

    @property
    def only(self) -> _Node | None:
        """The one command this is, if it is one."""
        pipe = self.items[0][1]
        single = len(self.items) == 1 and len(pipe.commands) == 1 and not pipe.negated and not self.background
        return pipe.commands[0] if single else None


def _raw(chains: Sequence[_Chain]) -> str:
    return "; ".join(chain.raw for chain in chains)


def _without_documents(text: str) -> str:
    """Leave out the text of here-documents."""
    kept: list[str] = []
    waiting: list[tuple[str, bool]] = []  # (the end mark, tabs before it are left out)
    for line in text.split("\n"):
        if waiting:
            end, dash = waiting[0]
            bare = line.removesuffix("\r")
            if (bare.lstrip("\t") if dash else bare) == end:
                _ = waiting.pop(0)
            continue
        kept.append(line)
        waiting = [(_unquoted(found["word"]), bool(found["dash"])) for found in HEREDOC.finditer(line) if found["word"]]
    return "\n".join(kept)


def _tokens(text: str) -> Iterator[tuple[bool, str]]:
    """Return (is an operator, text) of each token; redirections are left out."""
    target = False
    for found in SCAN.finditer(_without_documents(text)):
        kind = found.lastgroup
        if kind in {"skip", "comment", "other"}:
            continue
        if kind == "redirect":
            target = True
        elif kind == "op":
            target = False
            yield True, found[0]
        elif target:
            target = False
        else:
            yield False, found[0]


def _unquoted(raw: str) -> str:
    return QUOTED.sub(lambda found: found[1] or found[2] or re.sub(r"\\(.)", r"\1", found[3] or ""), raw)


@final
class _Parser:
    """Turns tokens into chains; text that is no shell gives odd commands, never an error."""

    def __init__(self, text: str) -> None:
        self.tokens: list[tuple[bool, str]] = [*_tokens(text)]
        self.at: int = 0

    def peek(self) -> tuple[bool, str]:
        return self.tokens[self.at] if self.at < len(self.tokens) else (True, "")

    def take(self) -> str:
        token = self.peek()[1]
        self.at += 1
        return token

    def skip(self, *texts: str) -> None:
        while self.at < len(self.tokens) and self.peek()[1] in texts:
            self.at += 1

    def block(self, *until: str) -> list[_Chain]:
        """Read chains up to one of these words, which stays."""
        found: list[_Chain] = []
        while self.at < len(self.tokens):
            before = self.at
            if self.peek()[1] in until:
                break
            chain = self.chain()
            if chain.raw:
                found.append(chain)
            if self.at == before:
                self.at += 1  # an operator with no command
        return found

    def chain(self) -> _Chain:
        chain = _Chain([("", self.pipe())])
        while self.peek() in ((True, "&&"), (True, "||")):
            op = self.take()
            self.skip("\n")
            chain.items.append((op, self.pipe()))
        if self.peek() == (True, "&"):
            chain.background = True
        return chain

    def pipe(self) -> _Pipe:
        negated = False
        while self.peek() == (False, "!"):
            negated = not negated
            self.at += 1
        commands = [self.command()]
        while self.peek() in ((True, "|"), (True, "|&")):
            self.at += 1
            self.skip("\n")
            commands.append(self.command())
        return _Pipe(commands, negated)

    def command(self) -> _Node:
        is_op, text = self.peek()
        if is_op and text != "(":
            return _Simple([], "")
        match text:
            case "(" | "{":
                self.at += 1
                end = ")" if is_op else "}"
                body = self.block(end)
                found: _Node = _Group(body, f"{text} {_raw(body)} {end}", subshell=is_op)
            case "if":
                found = self.condition()
            case "while" | "until" | "for" | "select":
                found = self.loop()
            case "case":
                found = self.case()
            case "function":
                self.at += 1
                name = self.take()
                self.skip("(", ")", "\n")
                return _Function(name, self.command(), name)
            case _:
                return self.simple()
        self.at += 1  # the closing word
        while self.at < len(self.tokens) and not self.peek()[0]:
            self.at += 1
        return found

    def condition(self) -> _If:
        branches: list[tuple[list[_Chain], list[_Chain]]] = []
        otherwise: list[_Chain] = []
        while self.peek()[1] in {"if", "elif"}:
            self.at += 1
            test = self.block("then", "fi")
            self.skip("then")
            branches.append((test, self.block("elif", "else", "fi")))
        if self.peek()[1] == "else":
            self.at += 1
            otherwise = self.block("fi")
        return _If(branches, otherwise, f"if {_raw(branches[0][0])}")

    def loop(self) -> _Loop:
        word = self.take()
        if word in {"while", "until"}:
            test = self.block("do", "done")
            raw = f"{word} {_raw(test)}"
        else:
            test, start = [], self.at
            while self.at < len(self.tokens) and self.peek()[1] not in {"do", ";", "\n"}:
                self.at += 1
            raw = " ".join([word, *(text for _, text in self.tokens[start : self.at])])
            self.skip(";", "\n")
        self.skip("do")
        return _Loop(test, [(raw, self.block("done"))], raw)

    def case(self) -> _Loop:
        start = self.at
        while self.at < len(self.tokens) and self.peek()[1] not in {"in", "\n"}:
            self.at += 1
        head = " ".join(text for _, text in self.tokens[start : self.at])
        self.skip("in", "\n")
        bodies: list[tuple[str, list[_Chain]]] = []
        while self.at < len(self.tokens) and self.peek()[1] != "esac":
            start = self.at
            self.skip("(")
            while self.at < len(self.tokens) and self.peek()[1] not in {")", "esac"}:
                self.at += 1
            pattern = "".join(text for _, text in self.tokens[start : self.at])
            self.skip(")")
            bodies.append((f"{head} in {pattern})", self.block(";;", ";;&", ";&", "esac")))
            self.skip(";;", ";;&", ";&", "\n")
        return _Loop([], bodies, head)

    def simple(self) -> _Node:
        raws: list[str] = []
        inside: list[_Chain] = []
        while True:
            is_op, text = self.peek()
            if not is_op:
                raws.append(text)
                self.at += 1
            elif text == "(":
                self.at += 1
                if len(raws) == 1 and self.peek() == (True, ")") and not raws[0].endswith("$"):
                    self.at += 1
                    self.skip("\n")
                    return _Function(raws[0], self.command(), raws[0])
                inside += self.block(")")
                self.at += 1
                raws.append(f"({_raw(inside)})")
            else:
                return _Simple([_unquoted(raw) for raw in raws], " ".join(raws), inside)


@dataclass(frozen=True)
class _Around:
    """What decides about a command from outside."""

    conditions: frozenset[str] = frozenset()
    sure: bool = True  # reached whenever the script or function is
    errexit: bool = True  # `set -e` works here: not in a tested command
    status: Status = True  # whether the status of the last command counts
    returns: Status = True  # whether that of `return` does


@dataclass
class _Reader:
    """Walks a parsed script from its first command to its last."""

    shell: Shell
    steps: list[Step] = field(default_factory=list)
    functions: dict[str, _Function] = field(default_factory=dict)
    calls: tuple[str, ...] = ()
    arguments: tuple[str, ...] = ()
    later: frozenset[str] = frozenset()  # lines that may have ended the script
    returned: frozenset[str] = frozenset()  # lines that may have ended the function
    ended: str = ""  # `exit` or `return`: nothing below is reached
    budget: Budget = field(default_factory=lambda: Budget(COMMANDS))  # one for the whole script

    def read(self, chains: Sequence[_Chain], around: _Around) -> None:
        for number, chain in enumerate(chains):
            if self.ended:
                return
            following = chains[number + 1] if number + 1 < len(chains) else None
            self._chain(chain, around, following)

    def _failing(self, chains: Sequence[_Chain], calls: tuple[str, ...] = ()) -> str:
        """Return how this list always ends as failed: `exit`, `return`, `false` or an empty text for "it may not"."""
        for number, chain in enumerate(chains):
            self.budget.spend()
            node = chain.only
            if isinstance(node, _Simple) and node.words:
                first, *rest = node.words
                if first in {"exit", "return"}:
                    return first if rest and NON_ZERO.fullmatch(rest[0]) else ""
                if first == "false" and number == len(chains) - 1:
                    return "false"
                if (function := self.functions.get(first)) is not None and first not in calls:
                    inner = self._failing([_one(function.body)], (*calls, first))
                    if inner == "exit" or (inner and number == len(chains) - 1):
                        return "exit" if inner == "exit" else "false"
            if isinstance(node, _Group) and not node.subshell and (inner := self._failing(node.body, calls)):
                return inner
            if LEAVES.search(chain.raw) or chain.background:
                return ""
        return ""

    def _by(self, how: str, around: _Around, *, otherwise: Status) -> Status:
        return {"exit": True, "return": around.returns}.get(how, otherwise)

    def _own_status(self, around: _Around, following: _Chain | None) -> Status:
        """Say whether the status of the whole chain counts."""
        if following is None:
            return around.status
        node = following.only
        if isinstance(node, _Simple) and node.words[:1] in (["exit"], ["return"]) and node.words[1:] in ([], ["$?"]):
            return self._by(node.words[0], around, otherwise=False)
        return following.raw if "$?" in following.raw else False

    def _status(self, chain: _Chain, index: int, around: _Around, following: _Chain | None) -> tuple[Status, bool]:
        """Say whether a failure of one pipe of the chain counts, and whether `set -e` works inside it."""
        if chain.background:
            return f"{chain.raw} &", False
        if chain.items[index][1].negated:
            return False, False
        after = chain.items[index + 1 :]
        own = self._own_status(around, following)
        stops: Status = own
        if around.errexit and self.shell.errexit:
            stops = True
        handler = next((number for number, (op, _) in enumerate(after) if op == "||"), None)
        if handler is not None:
            return self._handled(after[handler][1], around, stops, last=handler == len(after) - 1), False
        if after:
            return own, False  # `a && b`: `set -e` does not see that `a` failed
        return stops, around.errexit

    def _handled(self, pipe: _Pipe, around: _Around, stops: Status, *, last: bool) -> Status:
        """Say whether a failure still counts when this runs after it."""
        if (how := self._failing([_Chain([("", pipe)])])) and (last or how != "false"):
            return self._by(how, around, otherwise=stops)
        words = pipe.commands[0].words if isinstance(pipe.commands[0], _Simple) else []
        if words[:1] in (["exit"], ["return"]):
            if words[1:] in ([], ["$?"]):
                return self._by(words[0], around, otherwise=False)  # the status of what failed
            if words[1:] == ["0"]:
                return False
        if words and words[0] in SAYS and len(pipe.commands) == 1:
            return False
        return f"|| {pipe.raw}"

    def _chain(self, chain: _Chain, around: _Around, following: _Chain | None) -> None:
        before: frozenset[str] = frozenset()
        for index, (_, pipe) in enumerate(chain.items):
            if self.ended:
                return
            status, errexit = self._status(chain, index, around, following)
            here = replace(
                around,
                conditions=around.conditions | before,
                sure=around.sure and not index,
                errexit=errexit,
                status=status,
            )
            last = len(pipe.commands) - 1
            for number, command in enumerate(pipe.commands):
                kept = here if number == last or self.shell.pipefail else replace(here, status=False, errexit=False)
                if last:
                    inner = replace(self, shell=replace(self.shell), ended="")
                    inner.command(command, kept)
                else:
                    self.command(command, kept)
            if index + 1 < len(chain.items):
                op = chain.items[index + 1][0]
                if op == "||" or not self._is_plain(pipe):
                    before |= {f"{pipe.raw} {op}"}

    def _is_plain(self, pipe: _Pipe) -> bool:
        node = pipe.commands[0]
        if pipe.negated or len(pipe.commands) > 1 or not isinstance(node, _Simple):
            return False
        words = [w for w in node.words if not ASSIGNMENT.fullmatch(w) and w not in WRAPPERS and not w.startswith("-")]
        return not words or PurePosixPath(words[0]).name in PLAIN or words[0] in self.functions

    def command(self, node: _Node, around: _Around) -> None:
        """Read one command."""
        self.budget.spend()
        match node:
            case _Simple():
                self._simple(node, around)
            case _Function():
                self.functions[node.name] = node
            case _Group():
                if node.subshell:
                    replace(self, shell=replace(self.shell), ended="").read(node.body, around)
                else:
                    self.read(node.body, around)
            case _If():
                self._if(node, around)
            case _Loop():
                self.read(node.test, replace(around, status=node.raw, errexit=False, sure=False))
                for raw, body in node.bodies:
                    self.read(body, replace(around, conditions=around.conditions | {raw}, sure=False))

    def _if(self, node: _If, around: _Around) -> None:
        above: frozenset[str] = frozenset()
        for number, (test, body) in enumerate(node.branches):
            raw = f"if {_raw(test)}"
            only = test[0].items[0][1] if len(test) == 1 and len(test[0].items) == 1 else None
            status: Status = raw
            if only is not None and not test[0].background:
                other = node.otherwise if number == len(node.branches) - 1 else []
                how = self._failing(body if only.negated else other)
                # `if ! check; then exit 1; fi`, or `if check; then ...; else exit 1; fi`
                status = self._by(how, around, otherwise=raw) if how else (raw if only.negated or other else False)
                test = [_Chain([("", _Pipe(only.commands, negated=False))])]  # noqa: PLW2901 - its status is judged here
            inside = replace(around, conditions=around.conditions | above, sure=False)
            self.read(test, replace(inside, status=status, errexit=False))
            above |= {raw}
            self.read(body, replace(inside, conditions=around.conditions | above))
        self.read(node.otherwise, replace(around, conditions=around.conditions | above, sure=False))

    def _own_words(self, node: _Simple, around: _Around) -> list[str]:
        """Return the words of a command without the assignments before it; what is in `$(...)` is read first."""
        words = [part for word in node.words for part in (self.arguments if word in {"$@", "$*", "${@}"} else (word,))]
        assigned = all(ASSIGNMENT.fullmatch(word) or word.startswith("(") for word in words)
        inner = replace(self, shell=replace(self.shell), ended="")
        inner.read(node.inside, replace(around, errexit=False, status=around.status if assigned else False))
        while words and ASSIGNMENT.fullmatch(words[0]) and not words[0].startswith(("SKIP=", "PREK_SKIP=")):
            self._path(words.pop(0), node.raw)
        return words

    def _simple(self, node: _Simple, around: _Around) -> None:
        words = self._own_words(node, around)
        if not words:
            return
        first, rest = words[0], words[1:]
        if first in {"exit", "return"}:
            self._leave(first, rest, node.raw, around)
        elif first == "set":
            self._set(rest, node.raw, around)
        elif first in REDEFINES or (first == "trap" and self._may_leave(rest)):
            self.later |= {node.raw}
            if first == "eval":
                self._run(("bash", "-c", " ".join(rest)), around)
        elif first in self.functions:
            self._call(self.functions[first], rest, around)
        elif first == "exec" and rest:
            self._run(rest, replace(around, status=True))
            self._leave("exit", ["0"], node.raw, around)
        else:
            for word in rest if first in {"env", "export", "declare", "readonly", "local"} else ():
                self._path(word, node.raw)
            self._run(words, around)

    def _set(self, options: Sequence[str], raw: str, around: _Around) -> None:
        if around.sure:
            self.shell.configure(options, raw)
            self.later |= self.shell.unclear
        elif options and options[0] != "--":
            self._maybe(raw, around)

    def _may_leave(self, trapped: Sequence[str]) -> bool:
        """Say whether the handler of a `trap` may end the script with a status of its own."""
        if trapped[:1] == ["--"]:
            trapped = trapped[1:]
        words = _unquoted(trapped[0]) if trapped else ""
        return LEAVES.search(words) is not None or not self.functions.keys().isdisjoint(re.findall(r"[\w-]+", words))

    def _path(self, word: str, raw: str) -> None:
        if word.startswith("PATH=") and not APPENDS.match(word.removeprefix("PATH=")):
            self.later |= {raw}  # other programs behind the same names

    def _maybe(self, raw: str, around: _Around) -> None:
        self.later |= {"; ".join([*sorted(around.conditions), raw])}

    def _leave(self, word: str, rest: Sequence[str], raw: str, around: _Around) -> None:
        if rest and NON_ZERO.fullmatch(rest[0]):
            return  # it fails: nothing below needs to run
        if around.sure:
            self.ended = word
        elif word == "exit":
            self._maybe(raw, around)
        else:
            self.returned |= {"; ".join([*sorted(around.conditions), raw])}

    def _call(self, function: _Function, arguments: Sequence[str], around: _Around) -> None:
        if function.name in self.calls:
            return
        body = function.body
        shifts = body.raw.split().count("shift")
        inner = replace(
            self, calls=(*self.calls, function.name), returned=frozenset(), arguments=(*arguments[shifts:],)
        )
        inner.command(body, replace(around, returns=around.status))
        self.later = inner.later
        self.ended = "exit" if inner.ended == "exit" else ""

    def _run(self, words: Sequence[str], around: _Around) -> None:
        if around.status is False:
            return
        conditions = around.conditions | self.later | self.returned
        if isinstance(around.status, str):
            conditions |= {around.status}
        names = [PurePosixPath(word).name for word in words]
        start = next((number for number, name in enumerate(names) if name not in WRAPPERS or name in SHELLS), None)
        if start is not None and names[start] in SHELLS:
            number, takes_command = start + 1, False
            # options may follow `-c`: the command is the first word that is none
            while number < len(words) and words[number].startswith(("-", "+")):
                option = words[number]
                number += 1
                if option == "--":
                    break
                takes_command = takes_command or re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", option) is not None
                if re.fullmatch(r"[-+][a-zA-Z]*[oO][a-zA-Z]*", option):
                    number += 1  # the name of the option that `-o` sets
            if takes_command and number < len(words):
                shell = Shell()
                shell.configure(words[start + 1 : number])
                nested = read(words[number], shell)
                self.steps += [Step(step.words, step.conditions | conditions) for step in nested]
                return
        self.steps.append(Step(tuple(words), conditions))


def _one(node: _Node) -> _Chain:
    return _Chain([("", _Pipe([node], negated=False))])


def read(text: str, shell: Shell) -> list[Step]:
    """Return the commands of a script that count; the shell's own settings are followed from its first line on."""
    if text.startswith("#!"):
        first, _, text = text.partition("\n")
        line = first[2:].split()
        if not any(PurePosixPath(word).name in SHELLS for word in line):
            return []  # another language
        shell.configure(line[1:], first)
    reader = _Reader(shell, later=shell.unclear)
    reader.read(_Parser(text).block(), _Around())
    return reader.steps
