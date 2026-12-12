"""Compare package output with KiCad's re-save as significant token streams (#85).

This is test machinery for the ADR 0003 amendment (2026-11-11), write contract
part 1: created and changed nodes must match what KiCad itself writes. Layout
(whitespace) and comments do not count. Every other token difference fails,
unless an ``AllowEntry`` with a written reason and an exact matcher covers it.
Allowed differences are reported, never hidden.

The tokens come from the package's one S-expression parser (ADR 0003).
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher

from lossless_sexpr import AtomNode, ListNode, parse


@dataclass(frozen=True)
class Difference:
    """One token hunk where the package output and KiCad's re-save disagree.

    ``path`` holds the heads of the lists that enclose the hunk in the package
    output. ``package`` and ``kicad`` hold the disagreeing tokens of each side;
    one of them is empty for a pure insertion or deletion.
    """

    path: tuple[str, ...]
    package: tuple[str, ...]
    kicad: tuple[str, ...]


@dataclass(frozen=True)
class AllowEntry:
    """A reasoned exception that matches one exact kind of difference.

    The matcher is exact: the full ``path`` and the tokens of both sides must
    be equal to the difference. An entry without a reason or without tokens is
    refused, so no entry can hide a broad class of differences.
    """

    name: str
    reason: str
    path: tuple[str, ...]
    package: tuple[str, ...]
    kicad: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError(f"allowlist entry {self.name!r} needs a reason")
        if not self.path or not (self.package or self.kicad):
            raise ValueError(f"allowlist entry {self.name!r} needs a narrow matcher")

    def matches(self, difference: Difference) -> bool:
        """Return whether this entry covers *difference* exactly."""
        return (
            difference.path == self.path
            and difference.package == self.package
            and difference.kicad == self.kicad
        )


@dataclass(frozen=True)
class GateResult:
    """The verdict on one comparison: allowed differences and failures."""

    allowed: tuple[tuple[Difference, AllowEntry], ...]
    failures: tuple[Difference, ...]

    @property
    def passed(self) -> bool:
        """True when every difference has an allowlist entry."""
        return not self.failures


Canonical = str | tuple["Canonical", ...]


def _canonical(node: AtomNode | ListNode) -> Canonical:
    """A hashable form of *node*: raw atom text, or a tuple of children."""
    if isinstance(node, AtomNode):
        return node.raw
    return tuple(_canonical(child) for child in node.children())


def _flatten(items: tuple[Canonical, ...]) -> tuple[str, ...]:
    """The significant token stream of *items*."""
    tokens: list[str] = []
    for item in items:
        if isinstance(item, str):
            tokens.append(item)
        else:
            tokens.extend(("(", *_flatten(item), ")"))
    return tuple(tokens)


def _head(item: Canonical) -> str | None:
    if isinstance(item, tuple) and item and isinstance(item[0], str):
        return item[0]
    return None


def _diff(
    ours: tuple[Canonical, ...],
    theirs: tuple[Canonical, ...],
    path: tuple[str, ...],
    out: list[Difference],
) -> None:
    """Append node-level hunks between two child sequences under *path*."""
    matcher = SequenceMatcher(None, ours, theirs, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        left, right = ours[i1:i2], theirs[j1:j2]
        pairs = tuple(zip(left, right, strict=False))
        if (
            tag == "replace"
            and len(left) == len(right)
            and all(
                isinstance(a, tuple) and _head(a) is not None and _head(a) == _head(b)
                for a, b in pairs
            )
        ):
            for a, b in pairs:
                assert isinstance(a, tuple) and isinstance(b, tuple)
                _diff(a, b, (*path, str(_head(a))), out)
            continue
        out.append(Difference(path, _flatten(left), _flatten(right)))


def compare(package: str, kicad: str) -> tuple[Difference, ...]:
    """Return the node-level token hunks where *package* and *kicad* disagree.

    Both texts are parsed with the package's one parser; whitespace and
    comments do not count. Lists with the same head at the same place are
    compared child by child, so each hunk names the innermost list it is in.
    """
    ours = tuple(_canonical(n) for n in parse(package).roots())
    theirs = tuple(_canonical(n) for n in parse(kicad).roots())
    differences: list[Difference] = []
    _diff(ours, theirs, (), differences)
    return tuple(differences)


def judge(
    differences: tuple[Difference, ...], allowlist: tuple[AllowEntry, ...]
) -> GateResult:
    """Split *differences* into allowed (with their entry) and failures."""
    allowed: list[tuple[Difference, AllowEntry]] = []
    failures: list[Difference] = []
    for difference in differences:
        entry = next((e for e in allowlist if e.matches(difference)), None)
        if entry is None:
            failures.append(difference)
        else:
            allowed.append((difference, entry))
    return GateResult(tuple(allowed), tuple(failures))
