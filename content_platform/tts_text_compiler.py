"""Compile one immutable display text into plain speech and reversible source spans."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_DIGITS = "零一二三四五六七八九"
_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.])(?P<sign>[+-]?)(?P<n>(?:[0-9]{1,3}(?:,[0-9]{3}){1,2}|[0-9]{1,8})(?:\.[0-9]+)?)"
    r"(?P<percent>[%％]?)(?![A-Za-z0-9_%％]|[.][0-9]|,[0-9]{3}(?![0-9]))"
)
_MARKUP = re.compile(
    r"<(?:/?[A-Za-z!]|\|)[^<>]*>|<[^<>\n]+\|[^<>\n]+>"
    r"|[\[【](?:breath|pause|laughter|phoneme|pinyin|[a-z]{1,6}[1-5])[\]】]"
    r"|(?<![A-Za-z0-9])(?:hang|xing|zhong|chong)[1-5](?![A-Za-z0-9])",
    flags=re.IGNORECASE,
)


def _small_integer(integer):
    result = ""
    for i, char in enumerate(integer):
        rank = len(integer) - i - 1
        if char == "0":
            if result and not result.endswith("零"):
                result += "零"
        else:
            result += _DIGITS[int(char)] + ("", "十", "百", "千")[rank]
    return result.rstrip("零") or "零"


def _chinese_number(raw, *, year=False):
    integer, _, fraction = raw.replace(",", "").partition(".")
    if year or (len(integer) > 1 and integer[0] == "0"):
        result = "".join(_DIGITS[int(i)] for i in integer)
    else:
        chunks = [integer[max(0, i-4):i] for i in range(len(integer), 0, -4)]
        result = ""
        last = len(chunks)
        for i in reversed(range(len(chunks))):
            value = int(chunks[i])
            if not value:
                continue
            if result and (value < 1000 or i + 1 < last):
                result += "零"
            result += _small_integer(str(value)) + ("", "万", "亿")[i]
            last = i
        result = result or "零"
        if result.startswith("一十"):
            result = result[1:]
    if fraction:
        result += "点" + "".join(_DIGITS[int(i)] for i in fraction)
    return result


@dataclass(frozen=True)
class CompiledTTS:
    display_text: str
    tts_text: str
    applied_rules: list[dict[str, Any]]
    unhandled_latin_tokens: list[str]
    # Half-open codepoint ranges: display start/end, spoken start/end.
    alignment_map: list[tuple[int, int, int, int]] = field(default_factory=list)
    readings: list[dict[str, Any]] = field(default_factory=list)
    ambiguous: list[int] = field(default_factory=list)

    @property
    def spoken_text(self):
        return self.tts_text


class TTSTextCompiler:
    def __init__(self, rules: list[dict[str, Any]] | None = None):
        self.revision = None
        self.rules = [row for row in (rules or []) if isinstance(row, dict) and row.get("source")]

    @classmethod
    def from_file(cls, path: str | Path) -> "TTSTextCompiler":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        obj = cls(payload.get("rules", []) if isinstance(payload, dict) else [])
        if isinstance(payload, dict):
            obj.revision = payload.get("version")
        return obj

    @classmethod
    def default(cls) -> "TTSTextCompiler":
        packaged = Path(__file__).with_name("pronunciation_dictionary.json")
        legacy = packaged.parent.parent / "config" / packaged.name
        # A wheel must not trust an unrelated site-packages/config directory.
        if (packaged.parent.parent / "pyproject.toml").is_file() and legacy.is_file():
            return cls.from_file(legacy)
        return cls.from_file(packaged)

    @staticmethod
    def validate_edge(text: str):
        if _MARKUP.search(text):
            raise ValueError("unsupported_speech_markup")

    def compile(self, display_text: str, *, context: str = "default", platform: str = "",
                language: str = "", engine: str = "") -> CompiledTTS:
        """Resolve overlaps on the source, never apply a second rule inside a replacement."""
        text = str(display_text or "")
        english = language == "en" or platform.casefold() in {"tiktok", "youtube", "youtube_shorts", "shorts"}
        picks = {}
        occupied = set()
        readings = []
        applied = []
        for rule in sorted(self.rules, key=lambda r: (-int(r.get("priority", 0)), -len(r["source"]))):
            contexts = rule.get("contexts") or []
            platforms = rule.get("platforms") or []
            if (contexts and context not in contexts) or (platforms and platform and platform not in platforms):
                continue
            source = str(rule["source"])
            alias = str((rule.get("edge_alias") if engine == "edge" else None) or rule.get("alias") or source)
            if english and re.search(r"[\u3400-\u9fff]", alias):
                continue
            pattern = re.escape(source)
            if source.isascii():
                pattern = r"(?<![A-Za-z0-9_])" + pattern + r"(?![A-Za-z0-9_])"
            for match in re.finditer(pattern, text, re.IGNORECASE if source.isascii() else 0):
                a, b = match.span()
                if occupied.intersection(range(a, b)):
                    continue
                occupied.update(range(a, b))
                if rule.get("reading"):
                    # Keep unambiguous Chinese phrases intact. Never send a phoneme tag
                    # through Edge's plain-text transport or invent a homophone.
                    readings.append(dict(index=a + int(rule["at"]), pinyin=rule["reading"], phrase=source))
                if alias != match[0]:
                    picks[a] = b, alias
                applied.append((a, dict(source=source, alias=alias, priority=int(rule.get("priority", 0)), context=context)))
        if language == "zh" and not english:
            for match in _NUMBER.finditer(text):
                a, b = match.span()
                if occupied.intersection(range(a, b)):
                    continue
                if ((a >= 2 and text[a-1] == "," and text[a-2].isdigit() and len(match["n"].split(".")[0]) == 3)
                        or (a >= 2 and text[a-1] in "-/:" and text[a-2].isdigit())
                        or (text[b:b+1] in {"/", ":"} and text[b+1:b+2].isdigit())
                        or (text[a] in "+-" and text[a-1:a] in {"%", "％"})
                        or (text[a] in "+-" and a and text[a-1].isdigit())
                        or (text[b:b+1] in {"+", "-"} and text[b+1:b+2].isdigit())
                        ):
                    continue
                prefix = {"-": "负", "+": "正", "": ""}[match["sign"]]
                if match["percent"]:
                    prefix += "百分之"
                picks[a] = b, prefix + _chinese_number(
                    match["n"], year=len(match["n"]) == 4 and text[b:b+1] == "年")
        spoken, spans, start = "", [], 0
        for a, (b, alias) in sorted(picks.items()):
            if a > start:
                spans.append((start, a, len(spoken), len(spoken) + a - start))
                spoken += text[start:a]
            spans.append((a, b, len(spoken), len(spoken) + len(alias)))
            spoken += alias
            start = b
        if start < len(text):
            spans.append((start, len(text), len(spoken), len(spoken) + len(text) - start))
            spoken += text[start:]
        if engine == "edge":
            self.validate_edge(spoken)
        applied = [row for _, row in sorted(applied)]
        unhandled = []
        allowed = {token for row in applied for token in re.findall(r"[A-Za-z][A-Za-z0-9+#.-]*", row["alias"])}
        for token in re.findall(r"[A-Za-z][A-Za-z0-9+#.-]*", spoken):
            if token not in allowed and token not in unhandled and token.upper() not in {"A", "I"}:
                unhandled.append(token)
        resolved = {r["index"] for r in readings}
        ambiguous = [i for i, char in enumerate(text) if char in "行重" and i not in resolved]
        return CompiledTTS(text, spoken, applied, unhandled, spans,
                           sorted(readings, key=lambda r: r["index"]), ambiguous)
