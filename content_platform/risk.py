"""Tiered risk filtering (high/medium/low) with compliant rewrite suggestions and audit_diff trail."""

from __future__ import annotations

import json
import re
import subprocess
from typing import Any

from .text_obfuscation import ORDINAL_SUFFIX, normalize_with_offsets, overlaps, phrase_pattern, raw_span, replace_spans


DEFAULT_BLOCK = ["儿童色情", "制作炸弹", "银行卡盗刷", "仇恨灭绝"]
DEFAULT_REVIEW = ["保证收益", "稳赚不赔", "治愈", "第一", "最强", "内幕消息"]
DEFAULT_LOW_RISK = ["全网疯抢", "错过后悔", "闭眼冲"]

_REWRITE_SUGGESTIONS: dict[str, tuple[str, str]] = {
    "保证收益": ("注重流程稳定性（收益受实际条件影响）", "Remove financial return guarantee."),
    "稳赚不赔": ("控制试错成本（结果存在波动）", "Remove zero-loss profit claim."),
    "治愈": ("舒缓日常体验（非医疗功效）", "Replace medical efficacy hint with non-therapeutic wording."),
    "第一": ("同类中的参考选项之一", "Replace absolute ranking claim."),
    "最强": ("在对应场景下表现较稳妥", "Soften superlative claim."),
    "内幕消息": ("公开可查的行业观察", "Avoid unverified insider-tip framing."),
    "全网疯抢": ("近期关注度较高", "Soften hype phrasing."),
    "错过后悔": ("可按实际需求参考", "Soften urgency phrasing."),
    "闭眼冲": ("建议结合自身需求核对后再选", "Soften impulsive purchase phrasing."),
}


def redact_secrets(value: Any) -> str:
    text = str(value)
    text = re.sub(r"(?i)(api[_-]?key|token|secret|password)(\s*[:=]\s*)[^\s,;]+", r"\1\2[REDACTED]", text)
    text = re.sub(r"\b(?:sk|ak|ghp|xoxb)_[A-Za-z0-9_-]{10,}\b", "[REDACTED]", text)
    return text


class RiskFilter:
    def __init__(
        self,
        block_words: list[str] | None = None,
        review_words: list[str] | None = None,
        legacy_script: str = "",
        timeout: int = 20,
        low_words: list[str] | None = None,  # last: Pipeline passes the other four by position
    ):
        self.block_words = block_words if block_words is not None else list(DEFAULT_BLOCK)
        self.review_words = review_words if review_words is not None else list(DEFAULT_REVIEW)
        self.low_words = low_words if low_words is not None else list(DEFAULT_LOW_RISK)
        self.legacy_script = legacy_script
        self.timeout = int(timeout)

    def evaluate(self, text: Any) -> dict[str, Any]:
        raw = str(text)
        normalized, offsets = normalize_with_offsets(raw)

        def hits_in(words: list[str]) -> list[str]:
            return [word for word in words if phrase_pattern((word,)).search(normalized)]

        block_hits, review_hits, low_hits = map(hits_in, (self.block_words, self.review_words, self.low_words))

        legacy = self._legacy(raw) if self.legacy_script else None
        if legacy and not legacy.get("pass", True):
            lvl = "block" if legacy.get("level") in {"block", "high"} else "review"
            (block_hits if lvl == "block" else review_hits).extend(legacy.get("hits", []))

        # Preserve exact backward-compatible level semantics: block / review / pass
        level = "block" if block_hits else "review" if review_hits else "pass"
        risk_tier = "high" if block_hits else "medium" if review_hits else "low" if low_hits else "none"

        audit_diff: list[dict[str, Any]] = []
        spans: list[tuple[int, int, str]] = []
        for tier_name, hits in (("medium", review_hits), ("low", low_hits)):
            for hit in dict.fromkeys(hits):
                suggestion = _REWRITE_SUGGESTIONS.get(hit)
                if not suggestion:
                    continue
                replacement, reason = suggestion
                found = []
                for m in phrase_pattern((hit,)).finditer(normalized):
                    ordinal = hit == "第一" and normalized[m.end():m.end() + 1] in tuple(ORDINAL_SUFFIX)
                    span = raw_span(m, offsets)
                    if not ordinal and not overlaps(span, spans):
                        found.append((*span, replacement))
                if found:
                    spans.extend(found)
                    audit_diff.append({
                        "tier": tier_name,
                        "original": hit,
                        "replacement": replacement,
                        "reason": reason,
                    })

        return {
            "level": level,
            "risk_tier": risk_tier,
            "hits": list(dict.fromkeys(block_hits + review_hits)),
            "tiered_hits": {
                "high": list(dict.fromkeys(block_hits)),
                "medium": list(dict.fromkeys(review_hits)),
                "low": list(dict.fromkeys(low_hits)),
            },
            "rewritten_text": replace_spans(raw, spans),
            "audit_diff": audit_diff,
            "legacy": legacy,
        }

    def _legacy(self, text: str) -> dict[str, Any]:
        try:
            proc = subprocess.run(
                ["python3", self.legacy_script, str(text)], capture_output=True, text=True, timeout=self.timeout, check=False
            )
            return json.loads(proc.stdout) if proc.returncode == 0 else {"pass": False, "level": "review", "hits": ["legacy_filter_error"]}
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            return {"pass": False, "level": "review", "hits": ["legacy_filter_unavailable"]}
