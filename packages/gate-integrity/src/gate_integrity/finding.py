"""One finding and its output line."""

from dataclasses import dataclass


def printable(text: str) -> str:
    """Escape what could break or colour a line: control and direction characters, and bytes that are not UTF-8."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in text)


def encodable(text: str) -> str:
    """Escape only the bytes that are not UTF-8: as lone surrogates, strict JSON readers refuse them."""
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


@dataclass(frozen=True)
class Finding:
    """One suspicious change: the file, a short kind and the line that shows it."""

    path: str
    kind: str
    line: str

    def render(self) -> str:
        """One output line; the checked repo cannot break it, colour it or start a CI command (`::`) with it."""
        shown = printable(f"{self.path}: {self.kind}: {self.line.strip()[:100]}")
        return f"./{shown}" if shown.startswith("::") else shown
