"""Lightweight MIT-inspired stdlib-only editorial v2 helpers.

Provides deterministic offline utilities for:
- ``score_hook``: 0-3s hook quality scoring (specificity, curiosity/contrast, brevity, filler penalty)
- ``verify_closure``: narrative loop closure check between opening hook, body, and ending
- ``salvage_json``: fault-tolerant JSON extraction and repair for LLM outputs
"""

from __future__ import annotations

import json
import re
from typing import Any


_FILLER_OPENERS = (
    "大家好",
    "哈喽大家好",
    "欢迎来到",
    "今天给大家分享",
    "今天我们来聊聊",
    "hi everyone",
    "hello everyone",
    "welcome back",
)
_CONTRAST_RE = re.compile(r"不是|而是|其实|别再|千万别|反转|真相|误区|为什么|竟然|居然|对比|vs", re.I)
_SPECIFIC_RE = re.compile(r"\d+(?:\.\d+)?(?:%|步|秒|分钟|天|元|万|倍|个|条)?|第[一二三四五1-5]")
_IDENTITY_RE = re.compile(r"你|打工人|老板|新手|商家|门店|创作者|运营|同学|宝妈|学生")
_QUESTION_RE = re.compile(r"[？?]|为什么|怎么|到底|值不值|是不是|能不能")
_CLOSURE_SIGNALS = re.compile(r"所以|因此|结论|总结|记住|照着做|步骤|方法|答案|核心|关键|收藏|留言|评论区|带走")
_LOOP_STOPWORDS = frozenset({
    "这个", "那个", "什么", "怎么", "为什么", "到底", "其实", "就是", "可以", "真的", "还是",
    "我们", "你们", "大家", "今天", "一下", "一个", "不是", "而是", "如果", "因为", "所以",
})


def _extract_key_tokens(text: str) -> set[str]:
    cleaned = str(text or "").strip().lower()
    tokens: set[str] = set()
    for word in re.findall(r"[a-z]{3,}|\d+(?:\.\d+)?(?:%|步|分钟|秒|元|天)?", cleaned):
        tokens.add(word)
    for chunk in re.findall(r"[\u4e00-\u9fff]{2,}", cleaned):
        if len(chunk) <= 4:
            if chunk not in _LOOP_STOPWORDS:
                tokens.add(chunk)
        else:
            for i in range(0, len(chunk) - 1):
                bi = chunk[i : i + 2]
                if bi not in _LOOP_STOPWORDS:
                    tokens.add(bi)
    return tokens


def score_hook(
    hook_text: str,
    *,
    platform: str = "",
    target_max_chars: int = 25,
) -> dict[str, Any]:
    """Score a 0-3s opening hook (0..100) across specificity, tension, brevity, and filler restraint."""
    text = str(hook_text or "").strip()
    if not text:
        return {
            "score": 0,
            "grade": "F",
            "char_count": 0,
            "platform": str(platform or ""),
            "breakdown": {"specificity": 0, "tension": 0, "identity": 0, "brevity": 0, "filler_penalty": 0},
            "warnings": ["empty_hook"],
            "suggestions": ["Provide a concrete 0-3s opening hook within 25 characters."],
        }

    char_count = len(re.sub(r"\s+", "", text))
    warnings: list[str] = []
    suggestions: list[str] = []

    specificity = 25 if _SPECIFIC_RE.search(text) else 8
    tension = 30 if (_CONTRAST_RE.search(text) or _QUESTION_RE.search(text)) else 10
    identity = 20 if _IDENTITY_RE.search(text) else 8

    max_len = max(10, int(target_max_chars))
    if 6 <= char_count <= max_len:
        brevity = 25
    elif char_count < 6:
        brevity = 10
        warnings.append("hook_too_short")
        suggestions.append("Add a concrete outcome or tension cue so viewers know why to stay.")
    elif char_count <= max_len + 10:
        brevity = 16
        warnings.append("hook_slightly_long")
        suggestions.append(f"Trim opening sentence closer to <= {max_len} characters for 0-3s punch.")
    else:
        brevity = 6
        warnings.append("hook_too_long")
        suggestions.append(f"Cut opening hook to <= {max_len} characters so it lands within 3 seconds.")

    lowered = text.lower()
    filler_hits = [f for f in _FILLER_OPENERS if f in lowered]
    filler_penalty = min(25, 15 * len(filler_hits))
    if filler_hits:
        warnings.append("filler_opener_detected")
        suggestions.append("Remove slow greetings like '大家好' and start directly on the conflict or result.")

    if specificity < 20:
        suggestions.append("Include a concrete number, step count, or observable outcome.")
    if tension < 20:
        suggestions.append("Add a contrast, counter-intuitive claim, or curiosity gap.")

    total = max(0, min(100, specificity + tension + identity + brevity - filler_penalty))
    grade = "A" if total >= 80 else "B" if total >= 65 else "C" if total >= 50 else "D"
    return {
        "score": total,
        "grade": grade,
        "char_count": char_count,
        "platform": str(platform or ""),
        "breakdown": {
            "specificity": specificity,
            "tension": tension,
            "identity": identity,
            "brevity": brevity,
            "filler_penalty": -filler_penalty,
        },
        "warnings": warnings,
        "suggestions": suggestions,
    }


def verify_closure(
    opening_hook: str,
    script_body: str,
    ending: str = "",
) -> dict[str, Any]:
    """Verify whether the tension/question/promise raised in the opening hook is closed in body/ending."""
    hook = str(opening_hook or "").strip()
    body = str(script_body or "").strip()
    tail = str(ending or "").strip()
    resolution_text = f"{body}\n{tail}".strip()

    failures: list[str] = []
    if not hook:
        failures.append("missing_opening_hook")
    if not resolution_text:
        failures.append("missing_body_and_ending")
    if failures:
        return {
            "passed": False,
            "closure_score": 0.0,
            "open_loops": [],
            "resolved_loops": [],
            "has_resolution_signal": False,
            "failures": failures,
        }

    hook_tokens = _extract_key_tokens(hook)
    res_tokens = _extract_key_tokens(resolution_text)
    overlap = sorted(hook_tokens & res_tokens)
    unresolved = sorted(hook_tokens - res_tokens)

    overlap_ratio = (len(overlap) / len(hook_tokens)) if hook_tokens else 1.0
    has_question = bool(_QUESTION_RE.search(hook))
    has_resolution_signal = bool(_CLOSURE_SIGNALS.search(resolution_text))
    has_ending_substance = len(tail or body.splitlines()[-1]) >= 8

    score = 0.0
    score += min(0.50, max(overlap_ratio * 0.85, 0.25 if overlap else 0.0))
    score += 0.30 if has_resolution_signal else 0.0
    score += 0.20 if has_ending_substance else 0.0
    closure_score = round(min(1.0, score), 3)

    if hook_tokens and not overlap:
        failures.append("opening_topic_not_resolved_in_body")
    if has_question and not has_resolution_signal and len(body) < 20:
        failures.append("opening_question_unanswered")
    if not has_ending_substance:
        failures.append("weak_or_missing_ending")

    passed = not failures and closure_score >= 0.55
    return {
        "passed": passed,
        "closure_score": closure_score,
        "open_loops": unresolved[:8],
        "resolved_loops": overlap[:8],
        "has_resolution_signal": has_resolution_signal,
        "failures": failures,
    }


_MAX_SALVAGE_CHARS = 200_000
_MAX_SCAN_STEPS = 1_000_000  # bounds the restart-per-bracket scan on input such as "{" * 200_000


def _extract_balanced_json(text: str) -> str | None:
    """Find the first balanced {...} or [...] slice while respecting JSON strings."""
    steps = 0
    for start_idx, ch in enumerate(text):
        if ch not in "{[":
            continue
        if steps > _MAX_SCAN_STEPS:
            return None
        stack = [ch]
        in_str = False
        escaped = False
        for i in range(start_idx + 1, len(text)):
            steps += 1
            c = text[i]
            if in_str:
                if escaped:
                    escaped = False
                elif c == "\\":
                    escaped = True
                elif c == '"':
                    in_str = False
                continue
            if c == '"':
                in_str = True
            elif c in "{[":
                stack.append(c)
            elif c in "}]":
                if (stack[-1], c) not in {("{", "}"), ("[", "]")}:
                    break
                stack.pop()
                if not stack:
                    return text[start_idx : i + 1]
    return None


def _strip_trailing_commas(text: str) -> str:
    """Drop commas directly before } or ], never inside a string literal."""
    out: list[str] = []
    closing = ""
    escaped = False
    for i, c in enumerate(text):
        if closing:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == closing:
                closing = ""
        elif c in '"“':
            closing = '"' if c == '"' else "”"
        elif c in "}]":
            j = len(out) - 1
            while j >= 0 and out[j].isspace():
                j -= 1
            if j >= 0 and out[j] == ",":
                del out[j]
        out.append(c)
    return "".join(out)


def salvage_json(raw_text: str, *, default: Any = None) -> dict[str, Any]:
    """Parse or repair malformed LLM JSON output using stdlib only (no external deps).

    Repairs run from least to most invasive, and parsing is retried after each one.
    """
    if not isinstance(raw_text, str) or not raw_text.strip():
        return {"ok": False, "data": default, "repaired": False, "repair_steps": [], "error": "empty_input"}
    if len(raw_text) > _MAX_SALVAGE_CHARS:
        return {"ok": False, "data": default, "repaired": False, "repair_steps": [], "error": "input_too_large"}

    def strip_fence(text: str) -> str:
        fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.I)
        return fence.group(1).strip() if fence else text

    repairs = (
        ("strip_markdown_fence", strip_fence),
        ("extract_balanced_json", lambda text: _extract_balanced_json(text) or text),
        ("remove_trailing_commas", _strip_trailing_commas),
        ("normalize_smart_quotes", lambda text: re.sub("[“”]", '"', re.sub("[‘’]", "'", text))),
        ("strip_control_chars", lambda text: re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)),
    )
    candidate = raw_text.strip()
    steps: list[str] = []
    try:
        return {"ok": True, "data": json.loads(candidate), "repaired": False, "repair_steps": [], "error": None}
    except (ValueError, RecursionError) as exc:
        error = str(exc)
    for name, repair in repairs:
        repaired = repair(candidate)
        if repaired == candidate:
            continue
        candidate = repaired
        steps.append(name)
        try:
            return {"ok": True, "data": json.loads(candidate), "repaired": True, "repair_steps": steps, "error": None}
        except (ValueError, RecursionError) as exc:
            error = str(exc)
    return {"ok": False, "data": default, "repaired": False, "repair_steps": steps, "error": error}
