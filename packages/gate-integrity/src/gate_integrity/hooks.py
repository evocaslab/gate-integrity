"""Compare the hook sets of two gate configs (`prek.toml`, `.pre-commit-config.yaml`) and of the hook flow manifest.

The rule is general: any changed field of a hook is a finding unless it is on a short list of harmless ones. A few
fields are compared by what they mean, so that a wider trigger or an earlier stage passes.
"""

from __future__ import annotations

import json
import re
import shlex
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, cast

import yaml

from gate_integrity import hook_flow
from gate_integrity.finding import Finding
from gate_integrity.patterns import CannotCompareError, Matches

CONFIG: Final = ".pre-commit-config.yaml"
CONFIGS: Final = ("prek.toml", CONFIG, ".pre-commit-config.yml")  # prek reads the first one there is
MANIFEST: Final = hook_flow.MANIFEST
TIERS: Final = "scripts/quality/commit-tier.yaml"  # the tier file before the manifest: old bases, other repos
LATER: Final = frozenset(hook_flow.TIERS[1:])
# Tiers that check at least as much as the listed ones. T1 (push) only advises, so nothing but a manual run is weaker.
STRONGER: Final = {
    "T0": frozenset({"T1", "T2", "T3", "T4", "manual"}),
    "T1": frozenset({"manual"}),
    "T2": frozenset({"T1", "T3", "T4", "manual"}),
    "T3": frozenset({"T4", "manual"}),
    "T4": frozenset({"manual"}),
}
# the old tier file's test-named rule; no tier follows from a name in a manifest
TEST_ID: Final = re.compile(r"-tests(-[a-z])?$")

COMMIT: Final = "pre-commit"
PUSH: Final = "pre-push"
MANUAL: Final = "manual"
OLD_STAGES: Final = {"commit": COMMIT, "push": "pre-push", "merge-commit": "pre-merge-commit"}
FILE_STAGES: Final = frozenset({COMMIT, "pre-push", "pre-merge-commit"})  # the automatic ones that check repo files
LISTED_FILES: Final = 3

# Fields that change what is shown or when a hook runs beside others, never what it checks.
HARMLESS: Final = frozenset(
    {
        "name",
        "description",
        "verbose",
        "log_file",
        "priority",
        "require_serial",
        "fail_fast",
        "minimum_prek_version",
        "minimum_pre_commit_version",
    }
)
FILTERS: Final = ("files", "exclude", "types", "types_or", "exclude_types")
# Fields compared by their meaning; every other one is compared as it is written.
MEANT: Final = frozenset({"id", "alias", "stages", "always_run", "entry", "args", *FILTERS})
# A local hook with a default written out is the same hook. A remote one is not: its own repo may say something else.
LOCAL_DEFAULTS: Final[Mapping[str, object]] = {
    "pass_filenames": True,
    "language_version": "default",
    "additional_dependencies": [],
    "env": {},
    "include_deleted": False,
}
VERSIONS: Final = "default_language_version"
TOP_HARMLESS: Final = frozenset(
    {"fail_fast", "hide_status", "update", "priorities", "minimum_prek_version", "minimum_pre_commit_version"}
)
TOP_MEANT: Final = frozenset(
    {"repos", "files", "exclude", "default_stages", "default_install_hook_types", "orphan", VERSIONS},
)
# A dependency's version, at its end: an update is not a change of the check.
VERSION: Final = re.compile(r"\s*(?:[=<>~!^]=?=?|@|:)\s*v?\d[\w.,<>=*+!~ -]*$")
LONGEST_DEPENDENCY: Final = 200  # a longer text is compared whole: the pattern above gets slow on it
# A version by name or number. Another value may be the path of a program.
PLAIN_VERSION: Final = re.compile(r"[a-z]{0,10}-?\d+(\.\d+){0,3}|default|system|stable|lts")
# Languages whose `entry` is one text, not a command line.
WHOLE_ENTRY: Final = frozenset({"pygrep", "fail"})
# Options that can only make a check refuse more. Added at the end of a command, they are no weakening.
STRICTER: Final = frozenset(
    """--strict --strict-markers --strict-config --pedantic --deny-warnings --error-on-warning --error-on-warnings
    --warnings-as-errors --max-warnings=0 -Werror""".split()  # noqa: SIM905 - a long list
)
DENY_WARNINGS: Final = ("-D", "warnings")
SPECIAL: Final = re.compile(r"[\s,:\[\]{}\"'`]|^$")

type Config = dict[str, object]


@dataclass(frozen=True)
class HookDef:
    """One hook entry; `filters` is (top files, top exclude, files, exclude)."""

    name: str  # what a manifest keys this entry by: its alias, else its id
    source: str  # the repo that provides the hook
    command: tuple[str, ...]  # the words of `entry` (none when the hook's own repo gives it) and then `args`
    settings: tuple[tuple[str, str], ...]  # every other field that is not harmless, as text
    stages: frozenset[str]  # empty: all
    installed: frozenset[str]  # the automatic stages of an entry that names none
    filters: tuple[object, object, object, object]
    always_run: bool
    types: frozenset[str]
    types_or: frozenset[str]
    exclude_types: frozenset[str]
    overrides: frozenset[str]  # the filters a remote hook sets instead of its repo
    own_args: bool  # its `args` are all it gets; else a remote hook's repo gives some, which new ones replace

    def runs_at(self, stage: str) -> bool:
        """Say whether the hook runs at `stage`; an entry that names none runs at every one."""
        return not self.stages or stage in self.stages

    def at_commit(self) -> bool:
        """Say whether a commit (and the gate, which runs the same stage) includes the hook."""
        return self.runs_at(COMMIT)

    def manual_only(self) -> bool:
        """Say whether nothing but an explicit manual run starts the hook."""
        return self.stages == frozenset({MANUAL})

    def checked_stages(self) -> list[str]:
        """Return the stages at which a new entry has to do what this one does."""
        return sorted(self.stages or self.installed)

    def same_check(self, other: HookDef) -> bool:
        """Say whether both entries run the same thing, whenever they do."""
        return (self.source, self.command, self.settings) == (other.source, other.command, other.settings)

    def covers(self, other: HookDef) -> bool:
        """Say whether this entry does the check of `other`: the same one, or one that only got stricter."""
        added = self.command[len(other.command) :]
        return (
            (self.source, self.settings) == (other.source, other.settings)
            and self.command[: len(other.command)] == other.command
            and (not added or (other.own_args and _only_stricter(added, split="--" in other.command)))
        )

    def selects(self, matches: Matches) -> frozenset[str]:
        """Return the files that pass the filters; raises `CannotCompareError`."""
        top_files, top_exclude, files, exclude = self.filters
        chosen = frozenset(matches.paths)
        for pattern in (top_files, files):
            if pattern is not None:
                chosen &= matches.files(pattern)
        for pattern in (top_exclude, exclude):
            if pattern not in (None, "^$"):  # an empty pattern is not "none": it leaves out every file
                chosen -= matches.files(pattern)
        return chosen


def _only_stricter(added: Sequence[str], *, split: bool) -> bool:
    """Say whether the added words only make the check stricter; `split`: the command already has a `--`."""
    words = list(added)
    if words[-2:] == list(DENY_WARNINGS) and (split or words[:1] == ["--"]):  # `cargo clippy -- -D warnings`
        words = words[:-2]
        return not words or words == ["--"]
    return not split and all(word in STRICTER for word in words)


def _mapping(value: object) -> Config:
    # YAML and TOML give no key types; keys are only looked up or turned into str, so any key type is safe
    return cast("Config", value) if isinstance(value, dict) else {}


def _items(value: object) -> list[object]:
    # isinstance proves the list; its items stay `object`
    return cast("list[object]", value) if isinstance(value, list) else []


def _names(value: object) -> frozenset[str]:
    return frozenset(map(str, _items(value)))


def _text(value: object) -> str:
    """Return one text per value, whatever the order of a mapping's keys."""
    fields, items = _mapping(value), _items(value)
    if isinstance(value, dict):
        rows = sorted((str(k), _text(v)) for k, v in fields.items())
        return "{" + ", ".join(f"{k}: {v}" for k, v in rows) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(map(_text, items)) + "]"
    if isinstance(value, bool):
        return str(value).lower()
    return _word(value) if isinstance(value, str) else str(value)


def _word(text: str) -> str:
    """Quote a text that could be read as more than one, or as none."""
    return json.dumps(text, ensure_ascii=False) if SPECIAL.search(text) else text


def parse_config(name: str, text: str | None) -> Config | None:
    """Return the mapping in `text`: empty when there is no file, None when it cannot be read."""
    if text is None:
        return {}
    try:
        data = cast("object", tomllib.loads(text)) if name.endswith(".toml") else hook_flow.read_yaml(text)
    except (yaml.YAMLError, tomllib.TOMLDecodeError, RecursionError):
        return None
    # YAML and TOML give no key types, see `_mapping`
    return cast("Config", data) if isinstance(data, dict) else None


def _stages(value: object) -> frozenset[str]:
    return frozenset(OLD_STAGES.get(name, name) for name in _names(value))


def _installed(config: Config) -> frozenset[str]:
    """Return the git hooks that `prek install` sets up."""
    return _stages(config.get("default_install_hook_types")) or frozenset({COMMIT})


def _settings(item: Config, *, local: bool) -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    for key, value in item.items():
        if str(key) in HARMLESS | MEANT or str(key).startswith("x-"):
            continue
        if local and key in LOCAL_DEFAULTS and value == LOCAL_DEFAULTS[key]:
            continue
        if key == "additional_dependencies":
            names = (d if len(d) > LONGEST_DEPENDENCY else VERSION.sub("", d) for d in _names(value))
            found.append((key, ", ".join(sorted(map(_word, names)))))
        else:
            found.append((str(key), _text(value)))
    return tuple(sorted(found))


def _words(item: Config) -> list[str]:
    """Return the `entry` as the words a tool splits it into, or whole when it may not do so."""
    entry = str(item.get("entry") or "")
    if item.get("language") in WHOLE_ENTRY or "shell" in item or "#" in entry:
        return [entry] if entry else []
    try:
        return shlex.split(entry)
    except ValueError:
        return [entry]


def _command(item: Config, *, local: bool) -> tuple[str, ...]:
    args = _items(item.get("args"))
    # an empty `args` of a remote hook takes away the ones its repo gives
    shown = ["(args: none)"] if "args" in item and not args and not local else map(str, args)
    return (*_words(item), *shown)


def hook_set(config: Config) -> dict[str, list[HookDef]]:
    """Return the hooks of a parsed config by id (one id may have several entries)."""
    default = _stages(config.get("default_stages"))
    found: dict[str, list[HookDef]] = {}
    for repo in map(_mapping, _items(config.get("repos"))):
        source = str(repo.get("repo", "")).rstrip("/").removesuffix(".git")
        local = source == "local"
        for item in map(_mapping, _items(repo.get("hooks"))):
            found.setdefault(str(item.get("id", "")), []).append(
                HookDef(
                    name=str(item.get("alias") or item.get("id", "")),
                    source=source,
                    command=_command(item, local=local),
                    settings=_settings(item, local=local),
                    stages=_stages(item.get("stages")) or default,
                    installed=(_installed(config) & FILE_STAGES) | {COMMIT},
                    filters=(config.get("files"), config.get("exclude"), item.get("files"), item.get("exclude")),
                    always_run=item.get("always_run") is True,
                    types=_names(item.get("types")),
                    types_or=_names(item.get("types_or")),
                    exclude_types=_names(item.get("exclude_types")),
                    overrides=frozenset() if local else frozenset(k for k in FILTERS if k in item),
                    own_args=local or "args" in item,
                ),
            )
    return found


def deferred(ident: str, tiers: Config, name: str) -> bool:
    """Say whether the tier file leaves this entry to a later tier; a repo without one defers nothing.

    A manifest keys an entry by `name` (its alias, else its id); the older tier file knows only the id.
    """
    if not tiers:
        return False
    if "hooks" in tiers:
        return str(_mapping(_mapping(tiers.get("hooks")).get(name)).get("tier")) in LATER
    return ident in _names(tiers.get("landing")) or (
        TEST_ID.search(ident) is not None and ident not in _names(tiers.get("commit"))
    )


def line_findings(old_text: str | None, new_text: str | None) -> list[Finding]:
    """Compare two manifests line by line; nothing when the old side had no readable manifest (pure)."""
    old = hook_flow.parse(old_text)
    if old is None:
        return []
    new = hook_flow.parse(new_text)
    if new is None:
        return [Finding(MANIFEST, "hook flow manifest gone", "no readable `hooks:` mapping any more")]
    found: list[Finding] = []
    for name, before in old.items():
        after = new.get(name)
        if after is None:
            continue  # a hook without a line fails the `commit-tier` hook; a removed hook is reported by its id
        known = before.tier in hook_flow.TIERS
        if known and after.tier != before.tier and before.tier not in STRONGER.get(after.tier, frozenset()):
            found.append(Finding(MANIFEST, "hook moved to a weaker tier", f"{name}: {before.tier} to {after.tier}"))
        if before.effect not in (after.effect, hook_flow.UNKNOWN):
            found.append(Finding(MANIFEST, "hook effect changed", f"{name}: {before.effect} to {after.effect}"))
    return found


def _type_findings(before: HookDef, after: HookDef) -> list[str]:
    found: list[str] = []
    if added := after.types - before.types - {"file"}:
        found.append(f"types now also requires {', '.join(sorted(added))}")
    if after.types_or and (not before.types_or or before.types_or - after.types_or):
        found.append(f"types_or now selects only {', '.join(sorted(after.types_or))}")
    if added := after.exclude_types - before.exclude_types:
        found.append(f"exclude_types now leaves out {', '.join(sorted(added))}")
    if dropped := before.overrides - after.overrides:
        found.append(f"its own {', '.join(sorted(dropped))} dropped, the hook repo's applies")
    return found


def _trigger_findings(before: HookDef, peers: Sequence[HookDef], matches: Matches) -> list[str]:
    """Return how `before` starts less often now; `peers` are the entries that run its check, together."""
    found: list[str] = []
    # only an entry with no narrower types counts for the files: two halves of a trigger are not a whole one
    wide = [h for h in peers if not _type_findings(before, h)]
    if not wide:
        found.extend(_type_findings(before, peers[0]))
        wide = list(peers)
    if before.always_run and not any(h.always_run for h in wide):
        found.append("always_run dropped")
    # with no file names passed, `always_run` makes the filters meaningless
    if any((h.always_run and ("pass_filenames", "false") in h.settings) or h.filters == before.filters for h in wide):
        return found
    try:
        kept = frozenset[str]().union(*(h.selects(matches) for h in wide))
        wanted = before.selects(matches)
        lost = [p for p in matches.paths if p in wanted and p not in kept]
    except CannotCompareError as error:
        return [*found, f"its files:/exclude: changed and cannot be compared ({error})"]
    if lost:
        more = f" and {len(lost) - LISTED_FILES} more" if len(lost) > LISTED_FILES else ""
        found.append(f"no longer runs for {', '.join(lost[:LISTED_FILES])}{more}")
    return found


def _changes(old: Mapping[str, str], new: Mapping[str, str]) -> list[str]:
    def shown(side: Mapping[str, str], key: str) -> str:
        return f"`{side[key]}`" if key in side else "unset"

    keys = sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
    return [f"{key}: now {shown(new, key)}, was {shown(old, key)}" for key in keys]


def _check_findings(before: HookDef, same: Sequence[HookDef]) -> list[tuple[str, str]]:
    """Return (kind, text) when no entry in `same` runs the check of `before` (pure).

    Any difference counts but an appended strictness option: else no reader of two command lines can tell which of them
    checks less.
    """
    if any(h.covers(before) for h in same):
        return []

    def change(values: Sequence[str], was: str) -> str:
        return f"now `{'` or `'.join(dict.fromkeys(values))}`, was `{was}`"

    def command_change() -> tuple[str, str]:
        lines = [" ".join(map(_word, h.command)) for h in [before, *same]]
        return "hook command changed", change(lines[1:], lines[0])

    if all(h.source != before.source for h in same):
        found = [("hook repo changed", change([h.source for h in same], before.source))]
        if all(h.command != before.command for h in same):
            found.append(command_change())
        return found
    near = [h for h in same if (h.source, h.command) == (before.source, before.command)]
    found = [] if near else [command_change()]
    closest = (near or same)[0]
    settings = _changes(dict(before.settings), dict(closest.settings))
    return found + [("hook setting changed", text) for text in settings]


def _entry_findings(old: Sequence[HookDef], new: Sequence[HookDef], matches: Matches) -> list[tuple[str, str]]:
    """Compare the entries of one id, each old one with the new ones of its stage; (kind, text) once each.

    An entry whose name is gone is looked for in every entry of the stage, so a new `alias` alone is not a change.
    """
    found: list[tuple[str, str]] = []
    for before in old:
        for stage in before.checked_stages():
            peers = [h for h in new if h.runs_at(stage)] or [h for h in new if h.at_commit()] or list(new)
            same = [h for h in peers if h.name == before.name] or peers
            found.extend(_check_findings(before, same))
            runs_it = [h for h in peers if h.covers(before)] or same
            found.extend(("hook trigger narrowed", what) for what in _trigger_findings(before, runs_it, matches))
    return list(dict.fromkeys(found))


def _stage_finding(old: Sequence[HookDef], new: Sequence[HookDef], *, commit_installed: bool) -> tuple[str, str] | None:
    """Return (kind, text) when a stage that ran the hook has no entry of it any more.

    A hook that ran at push and now runs at commit passes, when that git hook is installed: it runs for each commit
    instead of once for all of them. One that ran at both and lost the push has lost a run.
    """
    if all(h.manual_only() for h in new) and not all(h.manual_only() for h in old):
        return "hook made manual only", ""
    lost = {stage for h in old for stage in h.checked_stages() if stage != MANUAL}
    lost -= {stage for stage in lost if any(h.runs_at(stage) for h in new)}
    at_commit = [h for h in old if h.at_commit()]
    pushed = [h for h in old if PUSH in h.checked_stages()]
    if commit_installed and not any(h in at_commit or any(h.same_check(o) for o in at_commit) for h in pushed):
        lost -= {PUSH} if any(h.at_commit() for h in new) else set()
    if not lost:
        return None
    if any(h.at_commit() for h in new):
        return "hook dropped from a stage", f": {', '.join(sorted(lost))}"
    return "hook moved to a later stage", f": now {', '.join(sorted(frozenset[str]().union(*(h.stages for h in new))))}"


def _top_findings(path: str, old: Config, new: Config) -> list[Finding]:
    def rest(config: Config) -> dict[str, str]:
        known = TOP_HARMLESS | TOP_MEANT
        return {str(k): _text(v) for k, v in config.items() if k not in known and not str(k).startswith("x-")}

    # a language that gets a plain version for the first time runs the same checks
    was, now = _mapping(old.get(VERSIONS)), _mapping(new.get(VERSIONS))
    now = {k: v for k, v in now.items() if k in was or not PLAIN_VERSION.fullmatch(str(v))}
    versions = [{VERSIONS: _text(side)} if side else {} for side in (was, now)]
    changes = _changes(rest(old) | versions[0], rest(new) | versions[1])
    found = [Finding(path, "gate config setting changed", text) for text in changes]
    if dropped := _installed(old) - _installed(new):
        text = f"default_install_hook_types: no longer {', '.join(sorted(dropped))}"
        found.append(Finding(path, "gate config setting changed", text))
    return found


def orphan_findings(path: str, old: Config | None, new: Config | None) -> list[Finding]:
    """Flag a subfolder config that newly takes its files away from the configs above it (pure)."""
    if "/" in path and (new or {}).get("orphan") is True and (old or {}).get("orphan") is not True:
        return [Finding(path, "folder taken out of the gate", "orphan: true")]
    return []


def hook_findings(
    base: tuple[str | None, str | None],
    head: tuple[str | None, str | None],
    tracked: Sequence[str],
    names: tuple[str, str] = (CONFIG, CONFIG),
) -> list[Finding]:
    """Compare two (config text, manifest or tier file text) pairs.

    `tracked` are the files of the new tree below the config's folder, `names` the two config files' paths.
    """
    path = names[1]
    if base == head:
        return []
    old_config, new_config = parse_config(names[0], base[0]), parse_config(path, head[0])
    if old_config is None:
        return [Finding(path, "gate config cannot be compared", "the old version is not readable")]
    if new_config is None:
        return [Finding(path, "gate config cannot be read", "the new version is not a YAML or TOML mapping")]
    old_hooks, new_hooks = hook_set(old_config), hook_set(new_config)
    old_tiers, new_tiers = parse_config(TIERS, base[1]) or {}, parse_config(TIERS, head[1]) or {}
    tier_file = MANIFEST if "hooks" in new_tiers else TIERS
    lines = line_findings(base[1], head[1])
    found = _top_findings(path, old_config, new_config) if old_hooks and head[0] is not None else []
    changed = [
        h
        for ident, old in old_hooks.items()
        for new in [new_hooks.get(ident, [])]
        if any(a.filters != b.filters for a in old for b in new)  # any two may be compared: stages can swap
        for h in [*old, *new]
    ]
    matches = Matches([p for h in changed for p in h.filters], tracked)
    for ident, old in old_hooks.items():
        new = new_hooks.get(ident)
        if new is None:
            found.append(Finding(path, "hook removed", ident))
            continue
        if stage := _stage_finding(old, new, commit_installed=COMMIT in _installed(new_config)):
            found.append(Finding(path, stage[0], f"{ident}{stage[1]}"))
        # entry by entry: a manual twin of the same id says nothing about the commit one
        elif (
            moved := [
                h.name
                for h in new
                if h.at_commit() and not deferred(ident, old_tiers, h.name) and deferred(ident, new_tiers, h.name)
            ]
        ) and any(h.at_commit() for h in old):
            # one finding per move: the line of `T0 to T2` says the same as this one, another weaker tier says more
            said = {f"{name}: T0 to T2" for name in moved}
            lines = [f for f in lines if f.line not in said]
            weaker = [f.line for f in lines if f.kind == "hook moved to a weaker tier"]
            if not all(any(line.startswith(f"{name}: ") for line in weaker) for name in moved):
                found.append(Finding(tier_file, "hook moved from commit to landing", ident))
        found.extend(Finding(path, kind, f"{ident}: {what}") for kind, what in _entry_findings(old, new, matches))
    return lines + found
