"""Read the checked repo through git; the repo is untrusted, so every git call goes through `_git`.

No call starts a program named in the repo's or the user's git config, and none follows a symlink.
"""

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path, PurePosixPath
from typing import Final

GIT_FIXED: Final = (
    "-c",
    "core.quotePath=false",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "log.showSignature=false",
    "-c",
    "i18n.logOutputEncoding=UTF-8",
)
GIT_ENV: Final = {
    "GIT_NO_REPLACE_OBJECTS": "1",
    "GIT_GRAFT_FILE": os.devnull,
    "GIT_NO_LAZY_FETCH": "1",  # a fetch runs the configured ssh command; a missing object is an error instead
    "GIT_OPTIONAL_LOCKS": "0",
}
# A git hook sets these for its own repo; a call about another folder must not see them.
GIT_PLACE: Final = frozenset({"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX"})
# Attributes that make git read a file on disk as other text than it holds.
READ_AS: Final = ("working-tree-encoding", "ident")
PLAIN: Final = frozenset({"unspecified", "unset", "utf-8", "utf8"})
# Neither git config nor `.gitattributes` may change or empty the diff.
DIFF_FIXED: Final = (
    "--text",
    "--no-ext-diff",
    "--no-textconv",
    "--no-color",
    "--no-relative",
    "--find-renames",
    "-l5000",
    "--submodule=short",
    "--ignore-submodules=dirty",  # else git runs in the submodule, with that one's config
    "--src-prefix=a/",
    "--dst-prefix=b/",
)


class GitError(Exception):
    """A git call failed; the text says why."""


@dataclass(frozen=True)
class State:
    """One state of the repo: its tracked files, all file names, and a reader (None: no such file)."""

    tracked: tuple[str, ...]
    names: frozenset[str]
    read: Callable[[str], str | None]


@cache
def _program(folder: Path) -> str:
    """Return the full path of a git outside the checked repo, whatever PATH says."""
    checked = next((p for p in (folder, *folder.parents) if (p / ".git").exists()), folder).resolve()
    for place in map(Path, os.environ.get("PATH", os.defpath).split(os.pathsep)):
        # a relative entry, such as `.`, depends on the folder the command runs in
        if not place.is_absolute() or place.is_relative_to(checked):
            continue
        found = shutil.which("git", path=str(place))
        if found and Path(found).is_absolute() and not Path(found).resolve().is_relative_to(checked):
            return found
    message = "no git on PATH outside the checked repo"
    raise GitError(message)


def _run(args: tuple[str, ...], env: Mapping[str, str], data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    # resolved program, refs and paths as separate arguments, no shell
    argv = [_program(Path.cwd()), *GIT_FIXED, *args]
    return subprocess.run(argv, input=data, capture_output=True, check=False, env=env)  # noqa: S603 - see above


@cache
def _environment(_folder: Path) -> dict[str, str]:
    """Return the environment of every git call; it turns off each configured filter by name, git has no one switch."""
    env = {k: v for k, v in os.environ.items() if k not in {"GIT_EXTERNAL_DIFF", "GIT_DIFF_OPTS"}} | GIT_ENV
    keys = _decode(_run(("config", "--null", "--name-only", "--get-regexp", r"^filter\."), env).stdout).split("\0")
    drivers = {key.removeprefix("filter.").rpartition(".")[0] for key in keys if key}
    settings = [
        (f"filter.{driver}.{name}", value)
        for driver in sorted(drivers)
        for name, value in (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false"))
    ]
    given = env.get("GIT_CONFIG_COUNT", "")
    start = int(given) if given.isdecimal() else 0
    for number, (key, value) in enumerate(settings, start):
        env |= {f"GIT_CONFIG_KEY_{number}": key, f"GIT_CONFIG_VALUE_{number}": value}
    return env | {"GIT_CONFIG_COUNT": str(start + len(settings))}


def _git(*args: str, data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    return _run(args, _environment(Path.cwd()), data)


def _decode(data: bytes) -> str:
    # not text mode: that would turn a lone carriage return into a line end, and stop at a byte that is not UTF-8
    return data.decode("utf-8", errors="surrogateescape")


def _encode(paths: Iterable[str]) -> bytes:
    return "\0".join(paths).encode("utf-8", errors="surrogateescape")


def _text(args: tuple[str, ...], result: subprocess.CompletedProcess[bytes], *, good: tuple[int, ...] = (0,)) -> str:
    if result.returncode not in good:
        message = f"git {args[0]}: {_decode(result.stderr).strip() or 'failed'}"
        raise GitError(message)
    return _decode(result.stdout)


def _output(*args: str, data: bytes = b"") -> str:
    return _text(args, _git(*args, data=data))


def _paths(text: str) -> tuple[str, ...]:
    return tuple(p for p in text.split("\0") if p)


def is_ref(ref: str) -> bool:
    """Say whether git can read `ref` as a state of the repo; never true for text git would take for an option."""
    return not ref.startswith("-") and _git("rev-parse", "--verify", "--quiet", f"{ref}^{{tree}}").returncode == 0


def merge_base(head: str) -> str:
    """Return the commit where `head` left origin/main."""
    result = _git("merge-base", head, "origin/main")
    if result.returncode != 0:
        message = f"no merge base of {head} and origin/main; name a base ref"
        raise GitError(message)
    return _decode(result.stdout).strip()


def messages(base: str, head: str) -> str:
    """Return the messages of the commits in ``base..head``."""
    return _output("log", "--no-show-signature", "--format=%B", f"{base}..{head}", "--")


def _refs(base: str, head: str) -> list[str]:
    return [base, *([head] if head else []), "--"]


def diff_text(base: str, head: str = "") -> str:
    """Return the diff between `base` and `head` (empty: the working tree)."""
    return _output("diff", "--unified=0", "--inter-hunk-context=0", *DIFF_FIXED, *_refs(base, head))


def changed_paths(base: str, head: str = "") -> list[tuple[str, str, str]]:
    """Return (status letter, old path, new path) of each changed file; both paths are the same but for a rename."""
    fields = iter(_output("diff", "--name-status", "-z", *DIFF_FIXED, *_refs(base, head)).split("\0"))
    found: list[tuple[str, str, str]] = []
    for status in fields:
        if status:
            old = next(fields)
            found.append((status[0], old, next(fields) if status[0] in "RC" else old))
    return found


def committed(ref: str) -> State:
    """Return the state of a commit."""
    tracked = _paths(_output("ls-tree", "-r", "-z", "--name-only", "--full-tree", ref))
    names = frozenset(tracked)

    def read(name: str) -> str | None:
        # a file that is listed but cannot be read is an error, never "no such file"
        return _output("cat-file", "blob", f"{ref}:{name}") if name in names else None

    return State(tracked, names, read)


def root_folder() -> Path:
    """Return the top folder of the checked repo."""
    return Path(_output("rev-parse", "--show-toplevel").removesuffix("\n"))


def ignored(rules: Mapping[str, str], paths: Sequence[str]) -> frozenset[str]:
    """Return the `paths` that ignore rules (folder: text) leave out, tracked or not.

    The rules are tried in an empty repo of their own, so this works for a commit as well as for the files on disk.
    """
    if not rules or not paths:
        return frozenset()
    env = {k: v for k, v in _environment(Path.cwd()).items() if k not in GIT_PLACE}
    with tempfile.TemporaryDirectory(prefix="gate-integrity-") as name:
        for folder, text in rules.items():
            if {"..", ".git"} & set(PurePosixPath(folder).parts):  # only a forged tree has such a name
                continue
            place = Path(name) / folder
            place.mkdir(parents=True, exist_ok=True)
            _ = (place / ".gitignore").write_bytes(text.encode("utf-8", errors="surrogateescape"))
        make = ("-C", name, "init", "--quiet", "--template=")
        _ = _text(make, _run(make, env))
        ask = ("-C", name, "-c", f"core.excludesFile={os.devnull}", "check-ignore", "--no-index", "-z", "--stdin")
        # exit code 1: none of them is ignored
        return frozenset(_paths(_text(ask, _run(ask, env, _encode(paths)), good=(0, 1))))


def read_as_other_text(base: str) -> dict[str, list[str]]:
    """Return {attribute=value: files on disk} where git reads other text than the file holds, and did not in `base`."""
    root = str(root_folder())
    names = _encode(_paths(_output("-C", root, "ls-files", "-z")))

    def values(*source: str) -> set[tuple[str, str]]:
        args = ("-C", root, "check-attr", *source, "--stdin", "-z", *READ_AS)
        result = _git(*args, data=names)
        if source and result.returncode != 0:
            return set()  # a git before 2.40 cannot read the attributes of a commit: every file counts as new
        fields = iter(_text(args, result).split("\0"))
        rows = zip(fields, fields, fields, strict=False)
        return {(path, f"{key}={value}") for path, key, value in rows if value.lower() not in PLAIN}

    found: dict[str, list[str]] = {}
    for path, setting in sorted(values() - values(f"--source={base}")):
        found.setdefault(setting, []).append(path)
    return found


def working_tree() -> State:
    """Return the state of the files on disk; names include files git does not track yet."""
    root = root_folder()
    tracked = _paths(_output("-C", str(root), "ls-files", "-z"))
    others = _paths(_output("-C", str(root), "ls-files", "-z", "--others", "--exclude-standard"))

    def read(name: str) -> str | None:
        """Return what a commit of the file would hold: a link is its target's name, not followed."""
        path = root / name
        if path.is_symlink():
            return str(path.readlink())
        if path.parent.resolve() != root.resolve() / Path(name).parent or not path.is_file():
            return None
        return _decode(path.read_bytes())

    return State(tracked, frozenset(tracked + others), read)
