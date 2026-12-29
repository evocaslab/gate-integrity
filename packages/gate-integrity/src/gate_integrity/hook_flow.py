"""Read the hook flow manifest, scripts/quality/hook-flow.yaml: every hook's gate tier and effect, one line each.

A module, not a command (needs pyyaml): commit_tier.py checks the file, and stage_kinds.py, fix.py, ship_fix.py,
flow_actions.py, diagrams.py and check_gate_integrity.py read it. Nothing is implied (practices/gate-tiers.md): a
missing field reads as `unknown`, and a file with a key written twice is unreadable, so a later line never overrides an
earlier one unseen.
"""

from __future__ import annotations

from collections.abc import Hashable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final, NamedTuple, cast, final, override

import yaml

if TYPE_CHECKING:
    from yaml import SafeLoader as _SafeLoader
else:
    # libyaml where PyYAML was built with it: several times faster, and it refuses deep nesting itself
    _SafeLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

MANIFEST: Final = "scripts/quality/hook-flow.yaml"
UNKNOWN: Final = "unknown"
CHANGES: Final = "changes files"
TIERS: Final = ("T0", "T1", "T2", "T3", "T4", "manual")  # earliest first: moving right is a later check
EFFECTS: Final = ("check", CHANGES, "writes caches", "publishes")
MAX_NODES: Final = 200_000  # values in one YAML file, aliases written out; a large real config has a few thousand


class Entry(NamedTuple):
    """One line of the manifest."""

    tier: str
    effect: str
    fixer: bool = False


def _check_size(root: yaml.Node | None) -> None:
    """Refuse a document whose aliases, written out, make it huge or endless."""
    todo, seen = [root], 0
    while todo:
        node = todo.pop()
        seen += 1
        if seen > MAX_NODES:
            message = "too large with its aliases written out"
            raise yaml.YAMLError(message)
        if isinstance(node, yaml.SequenceNode):
            # PyYAML's sequence node holds nodes; its stubs say Any
            todo.extend(cast("list[yaml.Node]", node.value))
        elif isinstance(node, yaml.MappingNode):
            # ... and its mapping node holds (key, value) node pairs
            todo.extend(part for pair in cast("list[tuple[yaml.Node, yaml.Node]]", node.value) for part in pair)


class Bounded(_SafeLoader):
    """A safe loader that checks the size before it builds any value: merge keys expand while building."""

    @override
    def get_single_node(self) -> yaml.Node | None:
        root = super().get_single_node()
        _check_size(root)
        return root


@final
class _Strict(Bounded):
    """A safe loader that refuses a mapping key written twice (PyYAML keeps the last one silently)."""

    @override
    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Hashable, object]:
        seen: set[object] = set()
        # PyYAML's mapping node holds (key, value) node pairs; its stubs say Any
        for key, _ in cast("list[tuple[yaml.Node, yaml.Node]]", node.value):
            name = cast("object", key.value) if isinstance(key, yaml.ScalarNode) else None
            if isinstance(name, str) and name in seen:
                message = f"key written twice: {name}"
                raise yaml.YAMLError(message)
            seen.add(name if isinstance(name, str) else id(key))
        # the stubs give Any keys; PyYAML refuses unhashable ones
        return cast("dict[Hashable, object]", super().construct_mapping(node, deep=deep))


def read_yaml(text: str, loader: type[Bounded] = Bounded) -> object:
    """Return the document in `text`; raise `yaml.YAMLError` for anything that cannot be read (pure)."""
    try:
        # yaml.load is untyped: the caller narrows the document
        return cast("object", yaml.load(text, Loader=loader))  # noqa: S506 - a SafeLoader subclass
    except (RecursionError, ValueError) as error:  # nested too deep, or a date that does not exist
        message = "cannot be read"
        raise yaml.YAMLError(message) from error


def parse(text: str | None) -> dict[str, Entry] | None:
    """Return hook name to entry, in file order; None when there is no text or no readable `hooks:` mapping (pure)."""
    if text is None:
        return None
    try:
        data = read_yaml(text, _Strict)
    except yaml.YAMLError:
        return None
    # YAML gives no key types; keys are only looked up or turned into str, so any key type is safe
    hooks = cast("dict[str, object]", data).get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, dict):
        return None
    found: dict[str, Entry] = {}
    # isinstance proves the dict; both sides stay `object`
    for name, value in cast("dict[object, object]", hooks).items():
        row: dict[str, object] = cast("dict[str, object]", value) if isinstance(value, dict) else {}
        tier, effect = str(row.get("tier", UNKNOWN)), str(row.get("effect", UNKNOWN))
        found[str(name)] = Entry(tier, effect, row.get("fixer") is True)
    return found


def load(repo: Path) -> dict[str, Entry] | None:
    """Return the repo's manifest, or None when it has none that can be read."""
    try:
        return parse((repo / MANIFEST).read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError:
        return None


def fixers(entries: Mapping[str, Entry]) -> tuple[str, ...]:
    """Return the hooks marked `fixer: true`, in manifest order (pure)."""
    return tuple(name for name, entry in entries.items() if entry.fixer)


def unknown_line(name: str) -> str:
    """Return the manifest line to add for a hook nobody reviewed yet (pure)."""
    return f"  {name}: {{tier: {UNKNOWN}, effect: {UNKNOWN}}}"
