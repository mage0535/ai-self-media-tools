"""Tiered compliance checking (high/medium/low), automatic compliant rewrite, and audit_diff trail."""

from __future__ import annotations

import re
from typing import Any

from .text_obfuscation import ORDINAL_SUFFIX, normalize_with_offsets, overlaps, phrase_pattern, raw_span, replace_spans


class ComplianceChecker:
    ABSOLUTE_PATTERNS = ("稳赚", "保证成功", "绝对安全", "100%有效", "第一名", "best ever")

    # Tiered rewrite rules: (tier, code, pattern, replacement, reason)
    TIERED_REWRITE_RULES: tuple[tuple[str, str, re.Pattern[str], str, str], ...] = (
        # High-risk: medical efficacy hints & illegal guarantee promises
        (
            "high",
            "medical_efficacy_claim",
            phrase_pattern(("包治百病", "药到病除", "根治", "彻底治愈", "立竿见影消炎", "抗癌防癌", "替代药物治疗")),
            "辅助日常调理（具体请遵医嘱）",
            "Medical efficacy claims require compliant non-therapeutic wording.",
        ),
        (
            "high",
            "medical_efficacy_hint",
            phrase_pattern(("治愈", "治疗功效", "疗效显著", "降血压降血糖")),
            "有助于日常状态管理（非医疗建议）",
            "Medical efficacy hint rewritten to non-medical phrasing.",
        ),
        (
            "high",
            "guaranteed_profit_claim",
            phrase_pattern(("稳赚不赔", "稳赚", "保证收益", "保证成功", "零风险高回报")),
            "在可控流程下提升稳定性（存在客观波动）",
            "Guaranteed outcome/profit promise rewritten to bounded phrasing.",
        ),
        # Medium-risk: absolute/superlative marketing claims
        (
            "medium",
            "absolute_claim",
            phrase_pattern(("100%有效", "绝对安全", "全网最低", "全网第一", "第一名", "最强", "best ever")),
            "在实测场景下表现更稳妥",
            "Absolute/superlative claim softened to evidence-scoped phrasing.",
        ),
        # Low-risk: hype/urgency phrasing
        (
            "low",
            "hype_urgency",
            phrase_pattern(("错过后悔一辈子", "全网疯抢", "不买就亏")),
            "有需要可按需参考",
            "Exaggerated urgency toned down to restraint-first copy.",
        ),
    )

    def evaluate(self, text: Any, brief: dict[str, Any] | None = None, platforms: list[str] | None = None) -> dict[str, Any]:
        brief = brief or {}
        raw = str(text)
        lowered = raw.lower()
        normalized, offsets = normalize_with_offsets(raw)
        findings: list[dict[str, Any]] = []
        audit_diff: list[dict[str, Any]] = []

        # Preserve legacy ABSOLUTE_PATTERNS findings for 100% backward compatibility
        for phrase in self.ABSOLUTE_PATTERNS:
            if phrase_pattern((phrase,)).search(normalized):
                tier = "high" if phrase in {"稳赚", "保证成功"} else "medium"
                findings.append({"code": "absolute_claim", "level": "review", "tier": tier, "detail": phrase})

        # Apply tiered detection + automatic compliant rewrite with structured audit_diff
        absolute = {re.sub(r"\s+", "", p).lower() for p in self.ABSOLUTE_PATTERNS}
        seen_diff_keys: set[tuple[str, str]] = set()
        spans: list[tuple[int, int, str]] = []
        for tier, code, pattern, replacement, reason in self.TIERED_REWRITE_RULES:
            for m in pattern.finditer(normalized):
                span = raw_span(m, offsets)
                if overlaps(span, spans):
                    continue
                matched_text = raw[span[0]:span[1]]
                if code != "absolute_claim" or re.sub(r"\s+", "", m.group(0)).lower() not in absolute:
                    findings.append({"code": code, "level": "review", "tier": tier, "detail": matched_text})
                if m.group(0).endswith("第一") and normalized[m.end():m.end() + 1] in tuple(ORDINAL_SUFFIX):
                    continue
                spans.append((*span, replacement))
                diff_key = (code, matched_text)
                if diff_key not in seen_diff_keys:
                    seen_diff_keys.add(diff_key)
                    audit_diff.append({
                        "tier": tier,
                        "code": code,
                        "original": matched_text,
                        "replacement": replacement,
                        "reason": reason,
                    })
        rewritten = replace_spans(raw, spans)

        numeric_claim = re.search(r"(?:\d+(?:\.\d+)?%|\b20\d{2}\b|[$¥￥]\s*\d+)", raw)
        if numeric_claim and not brief.get("sources"):
            findings.append({
                "code": "numeric_claim_without_source",
                "level": "review",
                "tier": "medium",
                "detail": numeric_claim.group(0),
            })
        if not brief.get("sources") and any(name in lowered for name in ("研究表明", "数据显示", "according to")):
            findings.append({
                "code": "attribution_without_source",
                "level": "review",
                "tier": "medium",
                "detail": "source required",
            })

        tiers_present = {f.get("tier") for f in findings if f.get("tier")}
        if "high" in tiers_present:
            risk_tier = "high"
        elif "medium" in tiers_present:
            risk_tier = "medium"
        elif "low" in tiers_present:
            risk_tier = "low"
        else:
            risk_tier = "none"

        return {
            "level": "review" if findings else "pass",
            "risk_tier": risk_tier,
            "findings": findings,
            "platforms": platforms or [],
            "rewritten_text": rewritten,
            "audit_diff": audit_diff,
        }
