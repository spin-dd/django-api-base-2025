"""RFC 9110 の If-Match の解析とバージョンの照合。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ExpectedVersion:
    """`If-Match` で求められたバージョン。`tags` が None なら `*`（今の表現があればよい）.

    `tags` は強い entity-tag の opaque-tag の集合。バージョンは 10 進の整数を引用符で囲んだ形
    （`"12"`）で出すので、照合は octet 単位（`"012"` はバージョン 12 と一致しない。RFC 9110 §8.8.3.2）。
    複数の tag はどれか 1 つが現在のバージョンと一致すれば満たす（§13.1.1）。
    `text` は要求に書かれた値で、エラーの文言に出す（比較には使わない）。
    """

    tags: frozenset[str] | None
    text: str = field(default="", compare=False)

    def matches(self, current: int) -> bool:
        """現在のバージョンが条件を満たすか."""
        return self.tags is None or str(current) in self.tags

    def __str__(self) -> str:
        if self.text:
            return self.text
        if self.tags is None:
            return "*"
        return ", ".join(f'"{tag}"' for tag in sorted(self.tags))


class EntityVersionConflict(Exception):
    """An update precondition failed against the current version."""

    def __init__(self, *, expected: int | ExpectedVersion, actual: int) -> None:
        self.expected = expected
        self.actual = actual
        super().__init__("The expected version does not match the current version.")


def version_matches(expected: int | ExpectedVersion, current: int) -> bool:
    """内部のバージョン（int）か `If-Match` のバージョン（ExpectedVersion）が現在のバージョンと合うか."""
    if isinstance(expected, ExpectedVersion):
        return expected.matches(current)
    return expected == current


_ENTITY_TAG = r'(?P<weak>W/)?"(?P<opaque>[\x21\x23-\x7e\x80-\xff]*)"'
_FIRST_ITEM = re.compile(r"(?:,[ \t]*)*" + _ENTITY_TAG)
_NEXT_ITEM = re.compile(r"[ \t]*,[ \t]*(?:,[ \t]*)*" + _ENTITY_TAG)
_LIST_TAIL = re.compile(r"[ \t]*(?:,[ \t]*)*")


def parse_if_match(value: str) -> ExpectedVersion:
    """強いタグの候補を解析する。構文不正だけを ValueError にする.

    弱い tag は一致候補に含めず、空の list はどのバージョンとも一致しない条件にする。
    """
    text = value.strip(" \t")
    if text == "*":
        return ExpectedVersion(tags=None, text=text)
    tags: set[str] = set()
    position = 0
    match = _FIRST_ITEM.match(text)
    while match is not None:
        if match.group("weak") is None:
            tags.add(match.group("opaque"))
        position = match.end()
        match = _NEXT_ITEM.match(text, position)
    tail = _LIST_TAIL.match(text, position)
    if tail is None or tail.end() != len(text):
        raise ValueError(value)
    return ExpectedVersion(tags=frozenset(tags), text=text)
