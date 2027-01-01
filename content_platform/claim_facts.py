"""Closed rules for comparing a high-risk claim with one approved quotation.

No language model and no general inference. A claim either reuses the approved wording, numbers,
polarity and scope, or it is unsupported. When in doubt the answer is no.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from fractions import Fraction

_DIGITS = dict(zip("零〇一二两三四五六七八九", (0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9)))
_SCALES = {"十": 10, "百": 100, "千": 1000, "万": 10**4, "亿": 10**8}
_WORDS = dict(two=2, three=3, four=4, five=5, six=6, seven=7, eight=8, nine=9, ten=10, eleven=11, twelve=12,
              fifteen=15, twenty=20, thirty=30, forty=40, fifty=50, sixty=60, ninety=90, hundred=100)
_TIME = {"秒": 1, "秒钟": 1, "s": 1, "sec": 1, "second": 1, "分钟": 60, "min": 60, "minute": 60,
         "小时": 3600, "h": 3600, "hr": 3600, "hour": 3600}
_MEASURES = "秒分小次个人元块天日月年周岁倍成名家款条份项张篇字台件位户折"
_NUMBER = re.compile(
    r"百分之(?P<cent>\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百点]+)|"
    r"(?<![\w.])(?P<word>" + "|".join(_WORDS) + r")(?=[ -][a-z])|"
    r"(?P<num>\d+(?:,\d{3})*(?:\.\d+)?|"
    r"[零〇一二两三四五六七八九十百千]+(?=\s*[万亿]?\s*[" + _MEASURES + r"]))", re.I)
_UNIT = re.compile(r"\s*(?P<scale>[万亿]?)\s*(?P<unit>%|个百分点|percentage points?|percent|秒钟?|分钟|小时|[a-z]+|[一-鿿])?", re.I)

_QUANTIFIERS = (
    ("max", r"最高|最多|至多|不超过|不多于|上限|\bup to\b|\bat most\b|\bmaximum\b|\bno more than\b"),
    ("min", r"至少|最低|最少|不少于|不低于|\bat least\b|\bminimum\b|\bno less than\b"),
    ("average", r"平均|\baverage\b"),
    ("some", r"部分|一些|有些|\bsome\b|\bpartial(?:ly)?\b"),
    ("usual", r"通常|一般|往往|\busually\b|\btypically\b|\bgenerally\b"),
    ("about", r"大约|约|将近|接近|左右|\babout\b|\bnearly\b|\baround\b|\balmost\b"),
    ("over", r"超过|多于|高于|以上|\bover\b|\bmore than\b"),
    ("under", r"低于|少于|以下|\bunder\b|\bless than\b"),
)
_NEGATION = re.compile(r"并非|没有|未(?!来)|不(?!仅|断)|无(?!论)|没|\bnot\b|n't\b|\bnever\b|\bno\b|\bwithout\b", re.I)
_UP = re.compile(r"增长|增加|提升|提高|上涨|上升|increas\w*|grow\w*|rais\w*|ris\w*", re.I)
_DOWN = re.compile(r"减少|降低|下降|节省|缩短|下跌|decreas\w*|reduc\w*|sav\w*|drop\w*|fell|cut\w*", re.I)
# Words that point at a source without changing what it says.
_NEUTRAL = re.compile(r"官方|原文|文档|页面|公告|写着|写明|说明|显示|查看|看看|[的了吗呢是在有为]|"
                      r"\b(?:the|a|an|is|are|of|to|for|in|on|and|per|official|source|says?)\b", re.I)
_FALSITY = re.compile(r"假|错|谣|误|不实|骗|\b(?:false|wrong|myth|fake|untrue)\b", re.I)
_QUOTED = re.compile(r"“([^“”]+)”|「([^「」]+)」|『([^『』]+)』|\"([^\"]+)\"")
_EDGE = " \t。.!！?？;；,，"

_N = r"[0-9一二三四五六七八九十百千万亿两]"
RISK = re.compile(
    r"统计|调查显示|研究(表明|发现|显示|证实)|实测|数据显示|平均每|普及率|成功率|患病率|"
    r"(?:缩短|上涨|下跌|节约)\s*[了约近至到]*" + _N + r"|"
    r"(?:免费(?:版|用户|额度)?|额度|配额|限额)[^。！？!?\n]{0,10}[0-9一二三四五六七八九十百千万两]+\s*(?:次|条|个|元|张|份|分钟|小时)|"
    r"\bfree (?:tier|plan|users?|account)\b[^.!?\n]{0,40}\b(?:\d+|ten|twenty|fifty|hundred)\b", re.I)


def quote_id(version, url, quote) -> str:
    """Identify one excerpt together with its source address and the approved revision."""
    return hashlib.sha256("\n".join((version, url, quote)).encode()).hexdigest()[:16]


def _clean(text):
    return unicodedata.normalize("NFKC", text).casefold()


def _chinese(text):
    if "点" in text:
        whole, _, part = text.partition("点")
        return _chinese(whole or "零") + Fraction(int("".join(str(_DIGITS.get(c, 0)) for c in part) or 0), 10**len(part))
    total = section = digit = 0
    for char in text:
        if char in _DIGITS:
            digit = digit * 10 + _DIGITS[char] if section == 0 and digit and "十" not in text else _DIGITS[char]
        else:
            section += (digit or 1) * _SCALES[char]
            digit = 0
    return Fraction(total + section + digit)


def _value(text):
    return Fraction(text.replace(",", "")) if text[0].isdigit() else _chinese(text)


def _quantities(text):
    """(value, dimension, span). Only time and ratio have conversions; any other unit must match literally."""
    text, out = _clean(text), []
    for match in _NUMBER.finditer(text):
        if match["cent"]:
            out.append((_value(match["cent"]) / 100, "ratio", match.span(), match[0]))
            continue
        value = Fraction(_WORDS[match["word"]]) if match["word"] else _value(match["num"])
        tail = _UNIT.match(text, match.end() + (1 if match["word"] else 0))
        unit, end = (tail["unit"] or ""), tail.end()
        value *= _SCALES.get(tail["scale"], 1)
        if unit in ("%", "percent"):
            value, unit = value / 100, "ratio"
        else:
            unit = unit.rstrip("s") if len(unit) > 1 and unit.isascii() else unit
            if unit in _TIME:
                value, unit = value * _TIME[unit], "time"
        out.append((value, unit, (match.start(), end), match[0]))
    return out


def _same(a, b):
    if a[:2] == b[:2]:
        return True
    # 0.8 and 80% are the same share. 1 and 100% are not assumed to be.
    return a[0] == b[0] and 0 < a[0] < 1 and {a[1], b[1]} == {"", "ratio"}


def same_numbers(text, quote) -> bool:
    known = _quantities(quote)
    return all(any(_same(q, k) for k in known) for q in _quantities(text))


def _scope(text):
    """Polarity, quantifiers and direction. Each has to survive unchanged."""
    text, marks = _clean(text), set()
    for name, pattern in _QUANTIFIERS:
        text, count = re.subn(pattern, " ", text, flags=re.I)
        if count:
            marks.add(name)
    marks |= {name for name, pattern in (("up", _UP), ("down", _DOWN)) if pattern.search(text)}
    return marks, len(_NEGATION.findall(text))


def _content(text):
    """Numbers, Chinese characters and English words in reading order, without neutral wording."""
    text, out, cursor = _clean(text), [], 0
    def prose(part):
        for _, pattern in _QUANTIFIERS:
            part = re.sub(pattern, " ", part, flags=re.I)
        return re.findall(r"[a-z]{2,}|[一-鿿]", _NEUTRAL.sub(" ", _NEGATION.sub(" ", part)))
    for quantity in _quantities(text):
        start, end = quantity[2]
        out += [*prose(text[cursor:start]), quantity]
        cursor = end
    return out + prose(text[cursor:])


def _matches(a, b):
    return _same(a, b) if isinstance(a, tuple) and isinstance(b, tuple) else a == b


def supported(text, quote) -> bool:
    """A shorter label may drop words. It may not add or reorder any, or change a number, polarity or scope."""
    source = iter(_content(quote))
    return _scope(text) == _scope(quote) and all(any(_matches(part, other) for other in source)
                                                 for part in _content(text))


def unquoted(text, quote) -> str | None:
    """What is left after one exact quotation in quotation marks, or None when it is not there."""
    for match in _QUOTED.finditer(text):
        if next(filter(None, match.groups())).strip(_EDGE) == quote.strip(_EDGE):
            before, after = text[:match.start()], text[match.end():]
            lead = re.split(r"[。！？!?；;，,\n]", before)[-1]
            follow = re.split(r"[。！？!?；;\n]", after.lstrip("，,。 "))[0]
            # "It is not true that “…”" reverses an accurate quotation.
            if _NEGATION.search(lead) or _FALSITY.search(lead) or _FALSITY.search(follow):
                return None
            return before + " " + after
    return None


def adds_number(text) -> bool:
    """A lone 一 is usually an article (一个, 一句), not a measured quantity."""
    return any(q[3] != "一" for q in _quantities(text))


def embedded(text, quote, risky) -> bool:
    """An exact quotation inside free narration, with no further number or factual claim around it."""
    rest = unquoted(text, quote)
    return rest is not None and not adds_number(rest) and not risky(rest)
