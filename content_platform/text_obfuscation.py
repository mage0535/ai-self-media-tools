"""Match banned phrases through full-width, zero-width and spacing tricks, keeping offsets into the raw text."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

_CJK = "\u3400-\u9fff"
_CJK_GAP = re.compile(rf"(?<=[{_CJK}])(?=[{_CJK}])|(?<=[%0-9])(?=[{_CJK}])|(?<=[{_CJK}])(?=[0-9])|(?<=[0-9])(?=[%0-9])")
# "第一步" is an ordinal, not a ranking claim, so its text must never be rewritten.
ORDINAL_SUFFIX = "步条点个次天时章节版期轮遍页集"


def normalize_with_offsets(raw: str) -> tuple[str, list[int]]:
    """NFKC-normalize and drop invisible format characters. offsets[i] is the raw index of output char i."""
    chars: list[str] = []
    offsets: list[int] = []
    for index, ch in enumerate(raw):
        if unicodedata.category(ch) == "Cf":
            continue
        for out in unicodedata.normalize("NFKC", ch):
            chars.append(out)
            offsets.append(index)
    return "".join(chars), offsets


def phrase_pattern(phrases: Iterable[str]) -> re.Pattern[str]:
    """Case-insensitive alternation tolerating same-line spaces between CJK characters and digits."""
    parts = []
    for phrase in phrases:
        text = normalize_with_offsets(str(phrase))[0]
        parts.append(r"[^\S\n]*".join(re.escape(piece) for piece in _CJK_GAP.split(text)))
    return re.compile("|".join(parts), re.I)


def raw_span(match: re.Match[str], offsets: list[int]) -> tuple[int, int]:
    return offsets[match.start()], offsets[match.end() - 1] + 1


def replace_spans(raw: str, spans: list[tuple[int, int, str]]) -> str:
    """Apply non-overlapping (start, end, replacement) spans to the raw text."""
    out, cursor = [], 0
    for start, end, replacement in sorted(spans):
        out += [raw[cursor:start], replacement]
        cursor = end
    return "".join(out) + raw[cursor:]


def overlaps(span: tuple[int, int], taken: list[tuple[int, int, str]]) -> bool:
    return any(span[0] < end and start < span[1] for start, end, _ in taken)
