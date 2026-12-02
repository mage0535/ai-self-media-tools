"""Recoverable, serial overnight execution planning and event reporting."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .risk import redact_secrets
from .trends import normalize_topic
from .trend_candidate import build_trend_candidate, validate_trend_candidate
try:
    from .distilled_loader import load_distilled_per_account_compact
    _HAS_DISTILLED = True
except Exception:
    load_distilled_per_account_compact = None  # type: ignore
    _HAS_DISTILLED = False

ROOT = Path(__file__).resolve().parents[1]

# Model calls per lane for new candidates.  r57: with the strict real-world positioning 3 left two of
# five lanes without an eligible topic; r61: 5 still left Juejin with only headline-"case" industry
# overviews (rejected) ahead of its eligible scenario titles.  Each analysis is about a minute of prepare.
# MED55 (11-07 CST): 8 left Juejin with nothing while candidates 12 and 15 of 42 were eligible (probe m56); the
# window had 135 spare minutes, so 14. d90 (11-27): Zhihu article stopped at 17/18 one step before an eligible
# scenario that Zhihu answer immediately picked; raising to 20 avoids stopping right before eligible cases.
MAX_TOPIC_ANALYSES = 20

MANUAL_HANDOFF_PLATFORMS = {
    "bilibili",
    "douyin",
    "douyin_ai",
    "douyin_pet",
    "shipinhao",
    "xiaohongshu",
    "youtube",
    "tiktok",
    # Owner 10-20: short-lived cookies, posted by hand. WeChat MP is manual too, but its
    # articles are text, so it is handled in content_policy, not in this video/image handoff set.
    "kuaishou",
    # Owner 10-27 (D24): X/Twitter is a manual three-piece package; no automatic posting.
    "twitter",
    "x",
}

# Publishing keeps the historical ``twitter`` identifier, while analytics and
# strategy snapshots use the canonical X key.  Keep the two concerns aligned
# without changing the publisher-facing platform name.
STRATEGY_PLATFORM_ALIASES = {"twitter": "x"}

# Kuaishou left this set on 11-04 (MED26), and WeChat left it in d91 (11-27): WeChat MP API is IP-whitelisted
# to OLD (NEW gets errcode 40164) and runs manual-handoff per Owner 10-20, so WeChat uses the labelled
# cross-platform overnight benchmarks and cold-start account_data_analysis contract just like Juejin/Zhihu/XHS.
SOURCE_COLLECTED_PLATFORMS: set[str] = set()

# A source's popularity is not enough to make it a channel topic.  These
# defaults prevent a general-news item from being turned into an AI or pet
# account post when a private slot does not provide narrower keywords.
PLATFORM_TOPIC_KEYWORDS = {
    "douyin_pet": ("pet", "cat", "dog", "animal", "宠物", "猫", "狗", "动物"),
    "douyin_ai": ("ai", "agent", "automation", "人工智能", "智能体", "自动化"),
}
DEFAULT_AI_TOPIC_KEYWORDS = ("ai", "agent", "automation", "llm", "model", "人工智能", "智能体", "自动化", "大模型")


def load_hot_work_parameter_pack_compact(platform: str, *, path: str | Path | None = None) -> dict[str, Any]:
    """Load the latest same-lane hot-work pack for provider input.

    The full pack may contain large raw titles and evidence.  Generation only
    needs the platform-specific patterns, requirements, and top evidence
    snippets, so keep this bounded and path-free for providers.
    """
    source = Path(path) if path else ROOT / "data" / "intel" / "hot_work_parameter_pack_latest.json"
    if not source.is_file():
        return {"version": "hot_work_parameter_pack_compact_v1", "status": "missing"}
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"version": "hot_work_parameter_pack_compact_v1", "status": "invalid", "error": str(exc)[:160]}
    platform = str(platform or "").casefold().strip()
    aliases = {"twitter": "x", "douyin_ai": "douyin"}
    platform_payloads = payload.get("platforms") or {}
    direct = platform_payloads.get(platform) if isinstance(platform_payloads, dict) else None
    fallback = platform_payloads.get(aliases.get(platform, "")) if isinstance(platform_payloads, dict) else None
    direct_count = int(direct.get("sample_count") or len(direct.get("top_samples") or []) + len(direct.get("top_discovery_samples") or [])) if isinstance(direct, dict) else 0
    fallback_count = int(fallback.get("sample_count") or len(fallback.get("top_samples") or []) + len(fallback.get("top_discovery_samples") or [])) if isinstance(fallback, dict) else 0
    data = fallback if isinstance(fallback, dict) and fallback_count > direct_count else direct
    if not isinstance(data, dict):
        return {"version": "hot_work_parameter_pack_compact_v1", "status": "missing_platform"}
    samples = []
    for sample in (data.get("top_samples") or [])[:5]:
        if not isinstance(sample, dict):
            continue
        samples.append({
            "title": str(sample.get("title") or "")[:120],
            "author": str(sample.get("author") or "")[:60],
            "metric": sample.get("views") or sample.get("likes") or sample.get("favorites") or sample.get("engagement") or "",
            "evidence_strength": sample.get("evidence_strength", ""),
            "source": sample.get("source", ""),
            "analysis": sample.get("analysis", {}),
        })
    discovery_samples = []
    for sample in (data.get("top_discovery_samples") or [])[:5]:
        if not isinstance(sample, dict):
            continue
        discovery_samples.append({
            "title": str(sample.get("title") or "")[:120],
            "author": str(sample.get("author") or "")[:60],
            "metric": sample.get("views") or sample.get("likes") or sample.get("favorites") or sample.get("engagement") or "",
            "source": sample.get("source", ""),
            "analysis": sample.get("analysis", {}),
            "generation_only": True,
            "auto_selection_eligible": False,
        })
    return {
        "version": "hot_work_parameter_pack_compact_v1",
        "status": "ready" if data.get("ready") else "insufficient",
        "strong_sample_count": data.get("strong_sample_count", 0),
        "recommended_patterns": data.get("recommended_patterns") or [],
        "generation_requirements": data.get("generation_requirements") or [],
        "top_samples": samples,
        "discovery_samples": discovery_samples,
    }


def normalize_delivery_boundary(platform: str, requested_state: str) -> str:
    """Keep manual channels out of a published/drafted success state."""
    if str(platform or "").casefold() in MANUAL_HANDOFF_PLATFORMS:
        return "handoff_ready"
    return str(requested_state or "blocked")


def build_batch_plan(
    tasks: list[dict[str, Any]],
    *,
    start_minute: int = 0,
    deadline_minute: int = 280,
    finalization_minutes: int = 20,
) -> dict[str, Any]:
    """Create a serial schedule which fails closed before the morning window.

    ``deadline_minute`` is measured from the batch start.  The finalization
    reserve is intentionally unavailable to content work so 05:00 reporting
    cannot be starved by rendering, browser, or upload retries.
    """
    available_until = int(deadline_minute) - max(int(finalization_minutes), 0)
    cursor = int(start_minute)
    rows: list[dict[str, Any]] = []
    blocked = False
    for raw in tasks:
        estimate = max(1, int(raw.get("estimate_minutes") or 1))
        row = {**raw, "estimate_minutes": estimate, "starts_at_minute": cursor, "ends_at_minute": cursor + estimate}
        upstream_state = str(raw.get("state") or "").casefold()
        if upstream_state in {"blocked", "deferred"}:
            row["state"] = upstream_state
            if upstream_state == "blocked":
                row.setdefault("reason", "upstream planning blocked this channel")
                blocked = True
        elif cursor + estimate > available_until:
            row.update({"state": "blocked", "reason": "estimated work exceeds overnight deadline reserve"})
            blocked = True
        else:
            row["state"] = "queued"
            cursor += estimate
        rows.append(row)
    queued_count = sum(1 for row in rows if row.get("state") == "queued")
    return {
        "version": "overnight_batch_plan_v1",
        "status": "partial_capacity" if blocked and queued_count else "capacity_blocked" if blocked else "scheduled",
        "start_minute": int(start_minute),
        "deadline_minute": int(deadline_minute),
        "finalization_minutes": int(finalization_minutes),
        "work_deadline_minute": available_until,
        "remaining_minutes": max(0, available_until - cursor),
        "tasks": rows,
    }


def build_due_tasks(
    slots: list[dict[str, Any]],
    *,
    items: list[dict[str, Any]],
    source_report: list[dict[str, Any]],
    rank_for_platform: Any,
    candidate_filter: Any | None = None,
    requery_for_platform: Any | None = None,
    max_research_rounds: int = 3,
    growth_strategy_status: dict[str, dict[str, Any]] | None = None,
    weekday: int | None = None,
    strict_trend_evidence: bool = False,
    trend_evidence_mode: str = "",
    report_path: str = "runtime:overnight_trend_collection",
    reserved_topic_fingerprints: set[str] | None = None,
    reserved_topics_by_platform: dict[str, set[str]] | None = None,
    reserved_directions: set[str] | None = None,
    reserved_directions_by_platform: dict[str, set[str]] | None = None,
    runtime_capabilities: dict[str, Any] | None = None,
    stage_payload_binder: Any | None = None,
    topic_analyzer: Any | None = None,
    topic_analysis_workers: int = 1,
    creative_history: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Turn due-channel slots into independent, source-evidenced work rows.

    ``topic_analyzer(platform, candidate, slot)`` returns the selected topic's
    scenario contract when the slot carries none (overnight slots never do).
    """
    def planning_bound_payload(contract,stage,payload):
        from .run_contract import bound_stage_payload
        prepared=stage_payload_binder(contract,stage,payload)if stage_payload_binder is not None else payload
        return bound_stage_payload(contract,stage,prepared)
    tasks: list[dict[str, Any]] = []
    selected_topics: dict[str, dict[str, str]] = {}
    selected_originality_strategies: list[str] = []
    # r43: nine lanes each analysed the same ineligible top topic and were all blocked.  A lane now
    # moves on to its next candidate, and an analysis is shared by lanes using the same prompt family.
    analyses: dict[tuple[str, str], Any] = {}
    reserved_topic_fingerprints = {str(value).strip() for value in (reserved_topic_fingerprints or set()) if str(value).strip()}
    reserved_topics_by_platform = {
        str(k).casefold(): {str(v).strip() for v in (vs or set()) if str(v).strip()}
        for k, vs in (reserved_topics_by_platform or {}).items()
    }
    reserved_directions = {str(value).strip() for value in (reserved_directions or set()) if str(value).strip()}
    reserved_directions_by_platform = {
        str(k).casefold(): {str(v).strip() for v in (vs or set()) if str(v).strip()}
        for k, vs in (reserved_directions_by_platform or {}).items()
    }
    from .ops_run import _normalized_direction as _ops_normalized_direction
    trend_evidence_mode = str(trend_evidence_mode or ("enforce" if strict_trend_evidence else "off")).casefold()
    growth_strategy_status = growth_strategy_status or {}
    if runtime_capabilities is None:
        from .runtime_capabilities import build_runtime_capability_snapshot

        runtime_capabilities = build_runtime_capability_snapshot()
    weekday = datetime.now().weekday() if weekday is None else int(weekday)
    for raw in slots:
        platform = str(raw.get("platform") or "").casefold()
        row = {**raw, "platform": platform}
        strategy = growth_strategy_status.get(platform) or {}
        if raw.get("enabled") is False:
            row.update({"state": "deferred", "reason": "slot disabled"})
            tasks.append(row)
            continue
        due_days = raw.get("weekdays")
        if isinstance(due_days, list) and weekday not in {int(day) for day in due_days}:
            row.update({"state": "deferred", "reason": "not scheduled for this weekday"})
            tasks.append(row)
            continue
        if strategy.get("status") in {"missing", "stale", "invalid"}:
            row.update({"state": "blocked", "reason": f"growth strategy snapshot {strategy['status']}", "growth_strategy_key": strategy.get("key", "")})
            tasks.append(row)
            continue
        candidates = list(rank_for_platform(platform, items, raw) or [])
        if candidate_filter is not None:
            candidates = [candidate for candidate in candidates if candidate_filter(platform, candidate, raw)]
        # d117+d123+d124: Broaden multi-source topic sourcing by round-robin interleaving
        # across distinct source families, while keeping English/case priority tiers intact
        # on international lanes so Chinese/non-case fallback items don't crowd the pool.
        if platform in {"wechat", "juejin", "zhihu", "xiaohongshu", "twitter", "youtube", "tiktok"} and len(candidates) > 1:
            candidates = _interleave_platform_candidates(platform, candidates)
        research_attempts: list[dict[str, int]] = []
        if not candidates and requery_for_platform is not None:
            for round_number in range(1, max(0, int(max_research_rounds)) + 1):
                researched = list(requery_for_platform(platform, items, raw, round_number) or [])
                if candidate_filter is not None:
                    researched = [candidate for candidate in researched if candidate_filter(platform, candidate, raw)]
                if platform in {"wechat", "juejin", "zhihu", "xiaohongshu", "twitter", "youtube", "tiktok"} and len(researched) > 1:
                    researched = _interleave_platform_candidates(platform, researched)
                research_attempts.append({"round": round_number, "candidate_count": len(researched)})
                if researched:
                    candidates = researched
                    break
        editorial = _editorial_fallback_candidate(raw)
        _raw_editorial_evidence = dict(raw.get("editorial_fallback") or {})
        editorial_evidence = _raw_editorial_evidence

        selection_mode = "native_trend"
        selected_matrix: dict[str, Any] | None = None
        if not platform:
            row.update({"state": "blocked", "reason": "slot has no platform"})
        else:
            selected = None
            rejected_candidate = None
            rejected_matrix = None
            needs_analysis = topic_analyzer is not None and not any(
                isinstance(value, dict) and value.get("scenario_contract")
                for value in (raw, raw.get("dual_lane_work_plan"), raw.get("production_intent")))
            analysed, ineligible, pre_analysis = 0, 0, None
            ineligible_titles = []  # Kept so a slot with no eligible scenario can be diagnosed (MED30).
            ineligible_reasons = []  # MED96: the analysis model's own reason per rejected title.
            if needs_analysis and int(topic_analysis_workers or 1) > 1:
                from .overnight_topic_analysis import ENGLISH_PLATFORMS, REAL_PHOTO_TOPIC_PLATFORMS

                family = (
                    "pet" if platform == "douyin_pet"
                    else ("en" if platform in ENGLISH_PLATFORMS
                          else ("zh_real_photo" if platform in REAL_PHOTO_TOPIC_PLATFORMS else "zh"))
                )
                slot_reserved_topics = reserved_topic_fingerprints | reserved_topics_by_platform.get(platform, set())
                slot_reserved_dirs = reserved_directions | reserved_directions_by_platform.get(platform, set())
                pool_entries: list[tuple[dict[str, Any], dict[str, Any], tuple[str, str]]] = []
                for candidate in candidates:
                    identity = _topic_identity(candidate)
                    if identity in slot_reserved_topics:
                        continue
                    if slot_reserved_dirs:
                        cand_dir = _ops_normalized_direction(
                            str(candidate.get("title") or ""),
                            str(candidate.get("direction") or ""),
                        )
                        if cand_dir in slot_reserved_dirs:
                            continue
                    previous = selected_topics.get(identity)
                    if trend_evidence_mode in {"shadow", "enforce"} and not _candidate_has_native_source(platform, candidate):
                        rejected_candidate = rejected_candidate or candidate
                        rejected_matrix = rejected_matrix or _platform_evidence_matrix(platform, candidate, source_report, strategy, report_path=report_path)
                        continue
                    matrix = _platform_evidence_matrix(platform, candidate, source_report, strategy, report_path=report_path)
                    if trend_evidence_mode in {"shadow", "enforce"} and not matrix["real_platform_collection_verified"]:
                        rejected_candidate = rejected_candidate or candidate
                        rejected_matrix = rejected_matrix or matrix
                        continue
                    if previous is None or _allows_evidenced_overlap(platform, candidate, raw, previous, source_report, strategy):
                        pool_entries.append((candidate, matrix, (identity, family)))

                workers = max(1, int(topic_analysis_workers))
                slot_errors: dict[tuple[str, str], str] = {}
                fetched_in_slot: set[tuple[str, str]] = set()
                idx_cursor = 0
                while idx_cursor < len(pool_entries):
                    candidate, matrix, key = pool_entries[idx_cursor]
                    if key in slot_errors:
                        pre_analysis = (None, f"topic analysis failed: {slot_errors[key]}")
                        selected, selected_matrix = candidate, matrix
                        break
                    if key not in analyses:
                        if analysed >= MAX_TOPIC_ANALYSES:
                            break
                        batch_budget = min(workers, MAX_TOPIC_ANALYSES - analysed)
                        to_fetch: list[tuple[tuple[str, str], dict[str, Any]]] = []
                        seen_batch_keys: set[tuple[str, str]] = set()
                        for probe_cand, _probe_matrix, probe_key in pool_entries[idx_cursor:]:
                            if probe_key in analyses or probe_key in slot_errors or probe_key in seen_batch_keys:
                                continue
                            seen_batch_keys.add(probe_key)
                            to_fetch.append((probe_key, probe_cand))
                            if len(to_fetch) >= batch_budget:
                                break
                        if len(to_fetch) == 1:
                            only_key, only_cand = to_fetch[0]
                            try:
                                res = topic_analyzer(platform, only_cand, raw)
                                analyses[only_key] = (res, str(only_cand.get("ineligible_reason") or ""))
                            except Exception as exc:
                                slot_errors[only_key] = str(exc)[:200]
                        else:
                            with ThreadPoolExecutor(max_workers=len(to_fetch)) as pool:
                                futs = {k: (c, pool.submit(topic_analyzer, platform, c, raw)) for k, c in to_fetch}
                                for k, (c, fut) in futs.items():
                                    try:
                                        res = fut.result()
                                        analyses[k] = (res, str(c.get("ineligible_reason") or ""))
                                    except Exception as exc:
                                        slot_errors[k] = str(exc)[:200]
                        analysed += len(to_fetch)
                        fetched_in_slot.update(k for k, _ in to_fetch)
                        if key in slot_errors:
                            pre_analysis = (None, f"topic analysis failed: {slot_errors[key]}")
                            selected, selected_matrix = candidate, matrix
                            break
                    elif key not in fetched_in_slot and analysed >= MAX_TOPIC_ANALYSES:
                        break
                    if analyses[key][0] is None:
                        ineligible += 1
                        ineligible_titles.append(str(candidate.get("title") or "")[:120])
                        ineligible_reasons.append(str(candidate.get("ineligible_reason") or analyses[key][1] or "")[:160])
                        idx_cursor += 1
                        continue
                    pre_analysis = analyses[key]
                    selected = candidate
                    selected_matrix = matrix
                    break
            else:
                slot_reserved_topics = reserved_topic_fingerprints | reserved_topics_by_platform.get(platform, set())
                slot_reserved_dirs = reserved_directions | reserved_directions_by_platform.get(platform, set())
                for candidate in candidates:
                    identity = _topic_identity(candidate)
                    if identity in slot_reserved_topics:
                        continue
                    if slot_reserved_dirs:
                        cand_dir = _ops_normalized_direction(
                            str(candidate.get("title") or ""),
                            str(candidate.get("direction") or ""),
                        )
                        if cand_dir in slot_reserved_dirs:
                            continue
                    previous = selected_topics.get(identity)
                    if trend_evidence_mode in {"shadow", "enforce"} and not _candidate_has_native_source(platform, candidate):
                        rejected_candidate = rejected_candidate or candidate
                        rejected_matrix = rejected_matrix or _platform_evidence_matrix(platform, candidate, source_report, strategy, report_path=report_path)
                        continue
                    matrix = _platform_evidence_matrix(platform, candidate, source_report, strategy, report_path=report_path)
                    if trend_evidence_mode in {"shadow", "enforce"} and not matrix["real_platform_collection_verified"]:
                        rejected_candidate = rejected_candidate or candidate
                        rejected_matrix = rejected_matrix or matrix
                        continue
                    if previous is None or _allows_evidenced_overlap(platform, candidate, raw, previous, source_report, strategy):
                        if needs_analysis:
                            if analysed >= MAX_TOPIC_ANALYSES:
                                break
                            from .overnight_topic_analysis import ENGLISH_PLATFORMS, REAL_PHOTO_TOPIC_PLATFORMS

                            family = (
                                "pet" if platform == "douyin_pet"
                                else ("en" if platform in ENGLISH_PLATFORMS
                                      else ("zh_real_photo" if platform in REAL_PHOTO_TOPIC_PLATFORMS else "zh"))
                            )
                            key = (identity, family)
                            if key not in analyses:
                                analysed += 1
                                try:
                                    res = topic_analyzer(platform, candidate, raw)
                                    analyses[key] = (res, str(candidate.get("ineligible_reason") or ""))
                                except Exception as exc:  # Not cached: blocks this row only, never retried.
                                    pre_analysis = (None, f"topic analysis failed: {str(exc)[:200]}")
                                    selected, selected_matrix = candidate, matrix
                                    break
                            if analyses[key][0] is None:
                                ineligible += 1
                                ineligible_titles.append(str(candidate.get("title") or "")[:120])
                                ineligible_reasons.append(str(candidate.get("ineligible_reason") or analyses[key][1] or "")[:160])
                                continue
                            pre_analysis = analyses[key]
                        selected = candidate
                        selected_matrix = matrix
                        break
            if not selected and ineligible:
                row.update({"topic": candidates[0]["title"], "state": "blocked",
                            "reason": "topic analysis returned no eligible scenario",
                            "ineligible_candidates_analysed": ineligible, "ineligible_titles": ineligible_titles,
                            "ineligible_reasons": ineligible_reasons})
                tasks.append(row)
                continue
            if not selected:
                if editorial is None:
                    if rejected_candidate is not None:
                        selected = rejected_candidate
                        selected_matrix = rejected_matrix
                    else:
                        row.update({
                            "state": "blocked",
                            "reason": "topic already reserved by recent delivery" if any(_topic_identity(candidate) in reserved_topic_fingerprints for candidate in candidates) else "no independently evidenced cross-platform topic candidate",
                        })
                        tasks.append(row)
                        continue
                else:
                    selected = editorial
                    selection_mode = "editorial_calendar"
            adaptation = str(raw.get("platform_adaptation_reason") or f"adapt {selected['title']} to {platform} with a platform-specific format and CTA")
            signal = str(raw.get("platform_signal") or f"{platform} source matrix contains current platform and cross-platform evidence")
            trend_candidate = build_trend_candidate(
                platform=platform,
                topic=selected["title"],
                direction=str(selected.get("direction") or raw.get("direction") or normalize_topic(selected["title"])),
                source_report=source_report,
                platform_signal=signal,
                platform_adaptation_reason=adaptation,
                heat_score=float(selected.get("score") or 0),
                freshness_score=float(selected.get("freshness_score") or 0),
                platform_fit_score=float(selected.get("platform_fit_score") or selected.get("score") or 0),
            )
            if "freshness_score" not in selected:
                # No collector reported freshness: unknown, not stale (same as the normal cycle).
                trend_candidate.pop("freshness_score")
            trend_gate = validate_trend_candidate(trend_candidate)
            matrix = selected_matrix or _platform_evidence_matrix(platform, selected, source_report, strategy, report_path=report_path)
            from .run_contract import RunContractError, bound_stage_payload, build_run_contract
            from .content_blueprint import build_content_blueprint, validate_content_blueprint
            from .content_quality_reference import (
                load_content_quality_reference_pack,
                validate_content_quality_reference_pack,
            )
            from .runtime_capabilities import build_runtime_capability_snapshot
            from .strategy_compiler import compact_compiled_strategy
            from .tool_selection import build_tool_selection_evidence

            run_contract = build_run_contract(platform)
            compiled_strategy = (growth_strategy_status.get(platform) or {}).get("compiled_strategy")
            content_slot = dict(raw)
            if isinstance(compiled_strategy, dict):
                content_slot["strategy_compiled"] = compiled_strategy
            early_evidence_failure = ""
            if topic_analyzer is not None and selection_mode != "editorial_calendar" and trend_evidence_mode == "enforce":
                if not trend_gate.get("passed"):
                    early_evidence_failure = "trend candidate evidence below 8-attempt/5-success threshold"
                elif not matrix["real_platform_collection_verified"]:
                    early_evidence_failure = "platform-specific real trend collection missing"
            if early_evidence_failure:
                row.update({"topic": selected["title"], "state": "blocked", "reason": early_evidence_failure,
                            "trend_evidence_gate": {"mode": trend_evidence_mode, "passed": False, "reason": early_evidence_failure}})
                tasks.append(row)
                continue
            analyzed_brief: dict[str, Any] = {}
            if topic_analyzer is not None and not any(
                isinstance(value, dict) and value.get("scenario_contract")
                for value in (raw, raw.get("dual_lane_work_plan"), raw.get("production_intent"))
            ):
                if pre_analysis is not None:
                    scenario, analysis_error = pre_analysis
                else:  # Editorial or fallback selections were not analysed in the candidate loop.
                    try:
                        scenario = topic_analyzer(platform, selected, raw)
                    except Exception as exc:  # The row is blocked with the reason; other channels continue.
                        scenario, analysis_error = None, f"topic analysis failed: {str(exc)[:200]}"
                    else:
                        analysis_error = "" if scenario else "topic analysis returned no eligible scenario"
                if not scenario:
                    row.update({"topic": selected["title"], "state": "blocked", "reason": analysis_error})
                    tasks.append(row)
                    continue
                from .overnight_topic_analysis import flatten_scenario, video_pacing_plan

                content_slot["scenario_contract"] = flatten_scenario(scenario)
                # Read by the blueprint only for video forms.
                content_slot.setdefault("subtitle_and_pacing_plan_when_video",
                                        video_pacing_plan(platform, str(selected["title"]), scenario))
                # The prompt compiler reads the structured scenario from the brief.
                # Douyin account gates require account_key and content_line (the scenario domain).
                # d116: Wire douyin_pet to royalty-free Pixabay/Pexels real pet video clips (original edit, never raw TikTok reposts).
                pet_stock_query = _derive_pet_stock_video_query(str(selected["title"]), scenario) if platform == "douyin_pet" else ""
                analyzed_brief = {
                    "lane": "pet_healing",
                    "account_key": "douyin_pet",
                    "content_line": str(scenario.get("domain") or ""),
                    "scenario": scenario,
                    "stock_video_query": pet_stock_query,
                    "stock_video_count": 3,
                    "footage_source_policy": "royalty_free_stock_video_pixabay_pexels_original_edit",
                } if platform == "douyin_pet" else {
                    "lane": "real_world_ai_implementation",
                    "policy_profile": "real_world_ai_implementation_v1",
                    **({"account_key": "douyin_ai",
                        "content_line": str(scenario.get("domain") or "")}
                       if platform == "douyin_ai" else {}),
                    "scenario": scenario,
                    "real_world_ai_package": {"policy_profile": "real_world_ai_implementation_v1",
                                              "scenario_count": 1, "scenario": scenario},
                }
            quality_reference_pack = load_content_quality_reference_pack(
                platform,
                content_form=str(content_slot.get("content_form") or content_slot.get("stage") or ""),
            )
            quality_reference_gate = validate_content_quality_reference_pack(quality_reference_pack)
            content_type = str(content_slot.get("content_form") or content_slot.get("stage") or "")
            if not content_type and platform in MANUAL_HANDOFF_PLATFORMS:
                content_type = "short_video" if str(raw.get("action") or "").casefold() != "handoff_card" else "manual_carousel"
            if creative_history is not None and not isinstance(content_slot.get("creative_combination"), dict):
                # MED12: one rule per creative layer, chosen per task; newest first so later rows in this batch differ.
                from .creative_strategy import select_combination

                history = creative_history.setdefault(platform, [])
                content_slot["creative_combination"] = select_combination(
                    platform, str(selected["title"]), content_form=content_type,
                    evidence_text=str(selected.get("summary") or selected.get("description") or ""), history=history,
        strategy=content_slot.get("strategy_compiled"))
                history.insert(0, content_slot["creative_combination"])
            tool_evidence = build_tool_selection_evidence(
                platform=platform,
                content_type=content_type or "article",
                content_goal="select an executable, platform-matched tool stack before model generation",
                capability_status={"tools": runtime_capabilities.get("tools") or {}},
                video_effect_registry=runtime_capabilities.get("video_effect_modules") or {},
                planned_manifest=raw.get("tool_invocation_manifest") or {},
            )
            try:
                content_blueprint = build_content_blueprint(
                    platform,
                    str(selected["title"]),
                    content_slot,
                    matrix,
                    quality_reference_pack=quality_reference_pack,
                )
            except ValueError as exc:  # BLD1: a failed blueprint blocks this row only.
                row.update({"topic": selected["title"], "state": "blocked", "reason": str(exc)[:300]})
                tasks.append(row)
                continue
            blueprint_gate = validate_content_blueprint(content_blueprint)
            planning_payload = {
                "content_blueprint": content_blueprint,
                "claim_ledger": list(raw.get("claim_ledger") or []),
                "tool_selection_plan": tool_evidence["tool_selection_plan"],
                "strategy": compact_compiled_strategy(compiled_strategy),
                "content_quality_reference_pack": quality_reference_pack,
                "runtime_capabilities": build_runtime_capability_snapshot(),
            }
            try:
                bounded_model_input = planning_bound_payload(run_contract, "generate", planning_payload)
            except RunContractError as exc:
                if stage_payload_binder is not None or "payload exceeds" not in str(exc):
                    raise
                # Pipeline.run rebinds the full payload per job (by reference when large, with the
                # live compiled strategy); the planning copy keeps only the task-specific parts.
                compact = {key: value for key, value in planning_payload.items()
                           if key not in {"content_quality_reference_pack", "runtime_capabilities", "tool_selection_plan", "strategy"}}
                try:
                    bounded_model_input = planning_bound_payload(run_contract, "generate", compact)
                except RunContractError as again:
                    def utf8_size(value: Any) -> int:
                        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

                    sizes = {key: utf8_size(value) for key, value in compact.items()}
                    blueprint_sizes = {key: utf8_size(value) for key, value in content_blueprint.items()}
                    row.update({"topic": selected["title"], "state": "blocked", "reason": f"{again} {sizes}"[:300],
                                "payload_bytes": {"fields": sizes, "content_blueprint": blueprint_sizes}})
                    tasks.append(row)
                    continue
            selected_topics.setdefault(
                _topic_identity(selected),
                {"platform": platform, "adaptation": adaptation, "signal": signal, "stage": str(raw.get("stage") or "")},
            )
            primary_source_evidence = None
            if platform in {"wechat", "juejin", "zhihu", "xiaohongshu"} and os.environ.get("CONTENT_PLATFORM_DISABLE_SOURCE_ENRICHMENT") != "1":
                from .source_enrichment import enrich_primary_source

                primary_source_evidence = enrich_primary_source(
                    str(selected.get("url") or ""),
                    fallback_summary=str(selected.get("summary") or selected.get("description") or ""),
                )
            from .trend_originality_strategy import select_trend_originality_strategy

            trend_originality_strategy = select_trend_originality_strategy(
                platform,
                str(selected["title"]),
                source=str(selected.get("source") or ""),
                url=str(selected.get("url") or ""),
                source_richness=str((primary_source_evidence or {}).get("source_richness") or ""),
                recent_strategies=selected_originality_strategies,
            )
            if trend_originality_strategy.get("playbook_id"):
                selected_originality_strategies.insert(0, str(trend_originality_strategy["playbook_id"]))
            wechat_brief_fields: dict[str, Any] = {}
            if platform == "wechat":
                from .growth_policy import build_wechat_pre_generation_workflow_inputs

                wc_inputs = build_wechat_pre_generation_workflow_inputs(str(selected["title"]), analyzed_brief)
                wechat_brief_fields = {**wc_inputs, "wechat_workflow_inputs": wc_inputs}
            row.update({
                "topic": selected["title"],
                "topic_fingerprint": selected.get("fingerprint", ""),
                "brief": {
                    "source": selected.get("source"),
                    "sources": [selected["url"]] if selected.get("url") else [],
                    "platform_source_matrix": matrix,
                    **({"primary_source_evidence": primary_source_evidence} if isinstance(primary_source_evidence, dict) else {}),
                    "trend_originality_strategy": trend_originality_strategy,
                    "topic_decision": {
                        "score": selected.get("score", 0),
                        "engagement_quality": selected.get("engagement_quality"),
                        "growth_signals": ["timeliness", "user_benefit"],
                    },
                    "trend_candidate": trend_candidate,
                    "run_contract": run_contract,
                    "bounded_model_input": bounded_model_input,
                    "content_blueprint": content_blueprint,
                    "content_blueprint_gate": blueprint_gate,
                    "content_quality_reference_gate": quality_reference_gate,
                    "selection_mode": selection_mode,
                    **({"publishing_plan": {"mode": "manual_handoff_package", "manual_review_required": True}}
                       if platform in MANUAL_HANDOFF_PLATFORMS else {}),
                    **analyzed_brief,
                    **wechat_brief_fields,
                    **({"editorial_evidence": editorial_evidence} if selection_mode == "editorial_calendar" else {}),
                    **({"source_collection_required": True} if platform in SOURCE_COLLECTED_PLATFORMS else {}),
                    **({"original_knowledge_intent": str(raw["original_knowledge_intent"]), "source_collection_required": True}
                       if selection_mode == "editorial_calendar" and raw.get("original_knowledge_intent") else {}),
                },
                "trend_candidate": trend_candidate,
                "trend_candidate_gate": trend_gate,
                "selection_mode": selection_mode,
                "research_attempts": research_attempts,
                "action": raw.get("action") or ("handoff" if platform in MANUAL_HANDOFF_PLATFORMS else "stage"),
                "state": "ready_for_plan",
            })
            if selection_mode == "editorial_calendar":
                row["editorial_evidence"] = selected["editorial_evidence"]
                row["trend_evidence_gate"] = {"mode": "editorial_calendar", "passed": True}
            else:
                evidence_failure = ""
                if not trend_gate.get("passed"):
                    evidence_failure = "trend candidate evidence below 8-attempt/5-success threshold"
                elif not matrix["real_platform_collection_verified"]:
                    evidence_failure = "platform-specific real trend collection missing"
                if evidence_failure and trend_evidence_mode in {"shadow", "enforce"}:
                    row["trend_evidence_gate"] = {"mode": trend_evidence_mode, "passed": False, "reason": evidence_failure}
                    if trend_evidence_mode == "enforce":
                        row.update({"state": "blocked", "reason": evidence_failure})
                else:
                    row["trend_evidence_gate"] = {"mode": trend_evidence_mode, "passed": not bool(evidence_failure)}
        tasks.append(row)
    return {"version": "overnight_due_tasks_v1", "tasks": tasks, "source_report": source_report}


def _candidate_has_native_source(platform: str, candidate: dict[str, Any]) -> bool:
    """Reject search/aggregator labels even when a native source also exists.

    Native collection is a property of the selected candidate, not merely of
    the day's source report. This prevents a web-search candidate from
    borrowing the platform's successful collection count.
    """
    source = str(candidate.get("source") or "").casefold().strip()
    canonical = {str(platform or "").casefold().strip()}
    canonical.update(CROSS_PLATFORM_EVIDENCE.get(next(iter(canonical)), set()))
    if platform in {"douyin_ai", "douyin_pet", "douyin"}:
        canonical.add("douyin")
    if platform in {"x", "twitter"}:
        canonical.update({"x", "twitter"})
    if not source:
        return False
    prefix, _, suffix = source.partition(":")
    if prefix not in canonical:
        return False
    if suffix in {"web_search", "search"}:
        from .trend_intelligence import _candidate_source_url_is_native

        return _candidate_source_url_is_native(platform, candidate)
    return suffix not in {"github", "source_fallback", "external"}


def _editorial_fallback_candidate(slot: dict[str, Any]) -> dict[str, Any] | None:
    """Return a clearly-labelled calendar item only when its evidence is complete."""
    evidence = slot.get("editorial_fallback")
    if not isinstance(evidence, dict):
        return None
    planned = evidence.get("planned_for") or evidence.get("planned_date")
    dedupe_passed = evidence.get("dedupe_passed") is True or bool(str(evidence.get("dedupe") or "").strip())
    if not all([str(evidence.get("topic") or "").strip(), str(evidence.get("strategy_source") or "").strip(), str(evidence.get("calendar_column") or "").strip(), str(planned or "").strip(), dedupe_passed]):
        return None
    topic = str(evidence["topic"]).strip()
    return {
        "title": topic,
        "source": "editorial_calendar",
        "fingerprint": str(evidence.get("fingerprint") or normalize_topic(topic)),
        "direction": str(evidence.get("direction") or normalize_topic(topic)),
        "score": 0.0,
        "freshness_score": 0.0,
        "platform_fit_score": 0.0,
        "editorial_evidence": {
            "strategy_source": str(evidence["strategy_source"]),
            "calendar_column": str(evidence["calendar_column"]),
            "planned_for": str(planned),
            "dedupe_passed": True,
        },
    }


def _allows_evidenced_overlap(
    platform: str,
    candidate: dict[str, Any],
    slot: dict[str, Any],
    previous: dict[str, str],
    source_report: list[dict[str, Any]],
    strategy: dict[str, Any],
) -> bool:
    """Allow natural resonance only when both platform executions are evidenced."""
    adaptation = str(slot.get("platform_adaptation_reason") or "").strip()
    signal = str(slot.get("platform_signal") or "").strip()
    follow_up_to = str(slot.get("follow_up_to") or "").strip()
    difference_angle = str(slot.get("difference_angle") or "").strip()
    recap_reason = str(slot.get("recap_reason") or "").strip()
    matrix = _platform_evidence_matrix(platform, candidate, source_report, strategy)
    current_stage = str(slot.get("stage") or "").strip()
    previous_stage = str(previous.get("stage") or "").strip()
    if current_stage and previous_stage and _stage_group(current_stage) == _stage_group(previous_stage):
        return False
    return bool(
        adaptation
        and signal
        and follow_up_to
        and difference_angle
        and recap_reason
        and adaptation != previous.get("adaptation")
        and platform != previous.get("platform")
        and matrix["platform_internal_verified"]
        and matrix["sources_attempted"] >= 8
        and matrix["sources_succeeded"] >= 5
    )


def _stage_group(stage: str) -> str:
    normalized = str(stage or "").casefold().strip()
    if normalized in {"video", "handoff_video"}:
        return "video"
    if normalized in {"article", "handoff_article"}:
        return "article"
    if normalized in {"card", "handoff_card"}:
        return "card"
    return normalized or "unknown"


def _platform_evidence_matrix(
    platform: str,
    candidate: dict[str, Any],
    source_report: list[dict[str, Any]],
    strategy: dict[str, Any],
    *,
    report_path: str = "runtime:overnight_trend_collection",
) -> dict[str, Any]:
    attempted = [
        {
            "source": item.get("source"),
            "status": item.get("status", "unknown"),
            **({"collected_at": item["collected_at"]} if item.get("collected_at") else {}),
            **({"count": item["count"]} if item.get("count") is not None else {}),
            **({"error": item["error"]} if item.get("error") else {}),
        }
        for item in source_report
        if item.get("source")
    ]
    strategy_ok = str(strategy.get("status") or "").casefold() == "ok"
    aliases = _platform_source_aliases(platform)
    candidate_source = str(candidate.get("source") or "").casefold()
    from .trend_intelligence import _candidate_source_url_is_native

    successful_platform_sources = [
        item
        for item in attempted
        if str(item.get("status") or "").casefold() in {"ok", "success", "saved", "usable"}
        and bool(item.get("collected_at"))
        and any(alias in str(item.get("source") or "").casefold() for alias in aliases)
    ]
    # A platform collection proves only the source that actually yielded the
    # candidate.  Do not let ``platform:web_search`` inherit trust from a
    # separately collected native feed merely because both share a prefix.
    candidate_source_ok = any(
        _source_matches(candidate_source, str(item.get("source") or ""))
        for item in successful_platform_sources
    )
    if not candidate_source_ok:
        prefix, _, suffix = candidate_source.partition(":")
        candidate_source_ok = (
            suffix in {"web_search", "search"}
            and prefix in aliases
            and _candidate_source_url_is_native(platform, candidate)
            and any(str(item.get("source") or "").casefold() == prefix for item in successful_platform_sources)
        )
    samples = []
    if candidate_source_ok and str(candidate.get("title") or "").strip():
        summary_text = str(candidate.get("summary") or candidate.get("description") or "").strip()
        author_text = str(candidate.get("author") or "").strip()
        published_text = str(candidate.get("published_at") or "").strip()
        samples.append(
            {
                "source": str(candidate.get("source") or ""),
                "title": str(candidate["title"]),
                **({"url": str(candidate["url"])} if candidate.get("url") else {}),
                **({"summary": summary_text[:1000]} if summary_text else {}),
                **({"author": author_text[:80]} if author_text else {}),
                **({"published_at": published_text[:32]} if published_text else {}),
            }
        )
    # Strategy snapshots and a successful native collector are useful context,
    # but neither can validate an unrelated candidate.  The candidate must
    # come from the timestamped platform source recorded above.
    verified = candidate_source_ok
    candidate_prefix = candidate_source.partition(":")[0]
    native_names = {str(platform).casefold(), *({"douyin"} if str(platform).casefold().startswith("douyin") else set())}
    platform_fit_reason = str(candidate.get("platform_fit_reason") or "").strip()
    if verified and not platform_fit_reason:
        platform_fit_reason = f"candidate source {candidate.get('source') or platform} matches the {platform} evidence lane"
    return {
        "platform": platform,
        "attempted_sources": attempted,
        "sources_attempted": len(attempted),
        "sources_succeeded": sum(str(item.get("status") or "").casefold() in {"ok", "success", "saved", "usable"} for item in attempted),
        "platform_internal_verified": bool(verified and candidate_prefix in native_names),
        "real_platform_collection_verified": verified,
        "current_platform_specific_topic": verified,
        "platform_strategy_verified": strategy_ok,
        "shared_trend_only": not verified,
        "candidate_source": str(candidate.get("source") or ""),
        "evidence_scope": "" if not verified else ("platform_native" if candidate_prefix in native_names else "cross_platform"),
        "platform_fit_reason": platform_fit_reason,
        "report_path": str(report_path),
        "trend_evidence": {
            "source": str(candidate.get("source") or "") if verified else "",
            "collected_at": str(successful_platform_sources[0].get("collected_at") or "") if verified else "",
            "samples": samples,
        },
    }


def sync_batch_state(state: dict[str, Any], store: Any, *, summary_path: str | Path = "") -> dict[str, Any]:
    """Reconcile batch rows with the job and delivery records without inventing a publish state."""
    platforms = []
    for task in state.get("tasks") or []:
        job_id = str(task.get("job_id") or "")
        if not job_id:
            continue
        try:
            job = store.get_job(job_id)
        except KeyError:
            task["state"] = "blocked"
            task["reason"] = "job_record_missing"
            continue
        deliveries = store.deliveries(job_id)
        delivery_states = [str(row.get("status") or "") for row in deliveries]
        acceptance = dict(job.get("acceptance") or {})
        prior_state = str(task.get("state") or "")
        # A manual handoff can have a queued delivery while its actual media
        # package failed validation. Preserve that failure rather than turning
        # queue bookkeeping into a false handoff-ready claim.
        manual_handoff_evidence_failed = (
            str(task.get("platform") or "").casefold() in MANUAL_HANDOFF_PLATFORMS
            and str(task.get("reason") or "").startswith("handoff_")
        )
        observed = (
            "blocked"
            if prior_state == "blocked" or manual_handoff_evidence_failed
            else "blocked"
            if acceptance and not acceptance.get("passed")
            else "published_verified"
            if "published_verified" in delivery_states
            else "published_pending_verification"
            if "published" in delivery_states
            else "handoff_ready"
            if "handoff_pending" in delivery_states
            else "drafted"
            if "drafted" in delivery_states
            else "awaiting_review"
            if str(job.get("state") or "") == "review_required"
            else str(job.get("state") or "blocked")
        )
        task.update({
            "state": observed,
            "job_state": str(job.get("state") or ""),
            "delivery_states": delivery_states,
            "acceptance": acceptance,
            "synced_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        platforms.append({"platform": task.get("platform", ""), "job_id": job_id, "state": observed, "acceptance": task["acceptance"]})
    observed_states = {str(task.get("state") or "") for task in state.get("tasks") or []}
    if "failed" in observed_states:
        state["status"] = "failed"
    elif observed_states & {"blocked", "deferred"}:
        state["status"] = "partial"
    elif observed_states and observed_states <= {"published_verified", "published_pending_verification", "drafted", "handoff_ready", "staged", "awaiting_review"}:
        state["status"] = "completed"
    report = {
        "version": "overnight_acceptance_summary_v1",
        "batch_status": state.get("status", ""),
        "platforms": platforms,
        "action_required": [row for row in platforms if row["state"] in {"awaiting_review", "published_pending_verification"}],
    }
    if summary_path:
        path = Path(summary_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(_redact(report), ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return report


def _topic_identity(candidate: dict[str, Any]) -> str:
    """Return a stable batch-wide topic identity, even for incomplete feeds."""
    return str(candidate.get("fingerprint") or normalize_topic(candidate.get("title", ""))).strip()


def topic_keywords_for_slot(platform: str, slot: dict[str, Any], profile: dict[str, Any]) -> list[str]:
    """Resolve explicit slot keywords before safe platform/profile defaults."""
    configured = slot.get("topic_keywords")
    if isinstance(configured, list) and configured:
        return [str(word).casefold() for word in configured if str(word).strip()]
    resolved = [
        str(word).casefold()
        for word in PLATFORM_TOPIC_KEYWORDS.get(str(platform).casefold(), profile.get("keywords", []))
        if str(word).strip()
    ]
    return resolved or list(DEFAULT_AI_TOPIC_KEYWORDS)


def candidate_matches_topic_keywords(candidate: dict[str, Any], keywords: list[str]) -> bool:
    """Require topical fit when a channel has an explicit operating lane."""
    if candidate.get("source_unavailable"):
        return False
    if not keywords:
        return True
    text = str(candidate.get("title") or "").casefold()
    return any(
        # CJK codepoints count as \w in Python, so \b rejects the valid
        # Chinese form "抖音AI". Limit boundaries to Latin letters/digits:
        # this accepts CJK-adjacent abbreviations while still rejecting
        # incidental substrings such as the "ai" in "paid".
        re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text) is not None
        if word.isascii() and word.isalnum()
        else word in text
        for word in keywords
    )


# Bilibili categories and title markers of AI *entertainment* (AI music videos, AI-made dramas):
# they match "AI" but cannot support a practical AI-workflow post (r42 picked an AI MV for Zhihu).
ENTERTAINMENT_CATEGORIES = ("音乐", "鬼畜", "影视", "舞蹈", "动画", "游戏", "电子竞技", "搞笑", "娱乐", "综艺", "明星", "番剧", "国创")
ENTERTAINMENT_MARKERS = ("ai mv", "mv大赛", "ai翻唱", "ai全民制作人", "ai短剧", "ai漫剧", "续集", "现场版")


def candidate_fits_lane(platform: str, candidate: dict[str, Any]) -> bool:
    """AI lanes need a practical AI subject, not AI-generated entertainment; the pet lane is exempt."""
    if str(platform).casefold() == "douyin_pet":
        return True
    category = str(candidate.get("category") or "")
    title = re.sub(r"\s+", " ", str(candidate.get("title") or "").casefold())
    if any(word in category for word in ENTERTAINMENT_CATEGORIES):
        return False
    if any(marker in title or marker.replace(" ", "") in title for marker in ENTERTAINMENT_MARKERS):
        return False
    if re.search(r"第[0-9一二三四五六七八九十百]+[回集话]", title) is not None:  # serial episodes
        return False
    # Account positioning (config/real_world_ai_implementation_v1.json): one real task in one concrete
    # scene; model releases, rankings, funding, news and tool/prompt lists are not topics.
    from .real_world_ai_policy import overnight_topic_fit

    return overnight_topic_fit(str(candidate.get("title") or "")) is not None


def ai_topic_case_first(platform: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Stable: candidates whose headline already shows an outcome/case signal come first."""
    if str(platform).casefold() == "douyin_pet":
        return candidates
    from .real_world_ai_policy import overnight_topic_fit

    from .trends import CAMERA_VISIBLE_AI_QUERIES

    # MED61b: real-photo lanes analyse camera-visible scenario results first, so the analysis budget is not
    # spent on screen-only topics their photo rule rejects.
    visible_first = str(platform).casefold() in {"xiaohongshu", "rednote"}
    return sorted(candidates, key=lambda c: (visible_first and c.get("query") not in CAMERA_VISIBLE_AI_QUERIES,
                                             overnight_topic_fit(str(c.get("title") or "")) != "case"))


def _interleave_platform_candidates(platform: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Interleave candidates by source family while preserving EN/case priority tiers on international lanes (d124)."""
    if len(candidates) <= 1:
        return list(candidates)
    from .trend_originality_strategy import interleave_diverse_sources

    normalized = str(platform or "").casefold()
    if normalized not in {"twitter", "x", "youtube", "tiktok"}:
        return interleave_diverse_sources(candidates)
    from .real_world_ai_policy import overnight_topic_fit

    lang_platform = "twitter" if normalized == "x" else normalized
    tiers: tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]] = ([], [], [], [])
    for cand in candidates:
        is_en = candidate_matches_platform_language(lang_platform, cand)
        is_case = overnight_topic_fit(str(cand.get("title") or "")) == "case"
        tier_idx = (0 if is_en else 2) + (0 if is_case else 1)
        tiers[tier_idx].append(cand)
    ordered: list[dict[str, Any]] = []
    for tier in tiers:
        ordered.extend(interleave_diverse_sources(tier))
    return ordered


def candidate_matches_platform_language(platform: str, candidate: dict[str, Any]) -> bool:
    """Prevent Chinese domestic headlines from being routed into English lanes."""
    if str(platform).casefold() not in {"twitter", "youtube", "tiktok"}:
        return True
    title = str(candidate.get("title") or "")
    return bool(re.search(r"[A-Za-z]", title)) and not bool(re.search(r"[\u4e00-\u9fff]", title))


def prefer_platform_source_candidates(
    platform: str,
    candidates: list[dict[str, Any]],
    source_report: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Prefer candidates from a verified platform-native collection.

    A global trend is useful context, but it must not displace an available
    real platform signal and then make the strict evidence gate fail.
    """
    aliases = _platform_source_aliases(platform)
    verified_sources = {
        str(item.get("source") or "").casefold()
        for item in source_report
        if str(item.get("status") or "").casefold() in {"ok", "success", "saved", "usable"}
        and item.get("collected_at")
        and any(alias in str(item.get("source") or "").casefold() for alias in aliases)
    }
    if not verified_sources:
        return candidates
    def is_verified_native(row: dict[str, Any]) -> bool:
        candidate_source = str(row.get("source") or "").casefold()
        if any(_source_matches(candidate_source, source) for source in verified_sources):
            return True
        prefix, _, suffix = candidate_source.partition(":")
        return suffix in {"web_search", "search"} and prefix in verified_sources and _candidate_has_native_source(platform, row)

    native = [row for row in candidates if is_verified_native(row)]
    other = [row for row in candidates if not is_verified_native(row)]
    return native + other


# WeChat MP has no collectable native hot feed (Sogou WeChat search is captcha-gated);
# a topic verified on another domestic platform's native feed may be adapted for it.
# Owner 10-28: a platform without a usable native trend feed may take its topic from another REAL
# collected feed (never web search); the evidence matrix labels it cross_platform.
_REAL_AI_FEEDS = {"juejin", "bilibili", "douyin", "hackernews", "hn", "techcrunch", "github"}
CROSS_PLATFORM_EVIDENCE = {
    **{platform: _REAL_AI_FEEDS for platform in (
        "wechat", "zhihu", "kuaishou", "douyin_ai", "xiaohongshu", "shipinhao", "bilibili")},
    "youtube": _REAL_AI_FEEDS,
    "tiktok": _REAL_AI_FEEDS | {"youtube"},
    "twitter": _REAL_AI_FEEDS | {"youtube"},
    "x": _REAL_AI_FEEDS | {"youtube"},
    "douyin_pet": {"douyin_pet_targeted", "bilibili"},
}


def _platform_source_aliases(platform: str) -> set[str]:
    normalized = str(platform).casefold()
    aliases = {normalized, *CROSS_PLATFORM_EVIDENCE.get(normalized, set())}
    if normalized == "x":
        aliases.add("twitter")
    if normalized == "xiaohongshu":
        aliases.add("rednote")
    if normalized == "wechat":
        aliases.add("wewrite")
    if normalized.startswith("douyin"):
        aliases.add("douyin")
    return aliases


def _source_matches(candidate_source: str, collected_source: str) -> bool:
    """Match source transports without trusting search/aggregator suffixes."""
    candidate = str(candidate_source or "").casefold()
    collected = str(collected_source or "").casefold()
    if not candidate or not collected:
        return False
    if candidate == collected:
        return True
    if not candidate.startswith(collected + ":"):
        return False
    suffix = candidate.split(":", 1)[1]
    return suffix not in {"web_search", "search", "github", "source_fallback", "external"}


def growth_strategy_snapshot_status(store: Any, platforms: list[str], *, max_age_hours: int = 30) -> dict[str, dict[str, Any]]:
    """Return per-platform strategy freshness for overnight fail-closed checks.

    performance-cycle no longer rebuilds platform-wide snapshots (verified-account
    evidence only), so a missing or stale snapshot falls back to the compiled
    rulebook strategy when its gate passes, as the normal channel cycle does.
    """
    result: dict[str, dict[str, Any]] = {}
    for platform in platforms:
        normalized = str(platform or "").casefold()
        if not normalized:
            continue
        strategy_platform = STRATEGY_PLATFORM_ALIASES.get(normalized, normalized)
        key = f"growth_strategy:{strategy_platform}:latest"
        row = store.latest_tool_inventory(key)
        age_hours = _age_hours(row.get("created_at")) if row else None
        snapshot = "missing" if not row else "stale" if age_hours is not None and age_hours > max_age_hours else "fresh"
        from .platform_workflow_context import load_platform_workflow_context

        try:
            context = load_platform_workflow_context(normalized)
        except Exception as exc:  # One platform's context must not abort the batch.
            result[normalized] = {"status": "invalid", "key": key, "reason": str(exc)[:240]}
            continue
        compiled = context.get("strategy", {}).get("compiled")
        if snapshot != "fresh" and not (context.get("strategy", {}).get("compiled_gate") or {}).get("passed"):
            result[normalized] = {"status": snapshot, "key": key, "age_hours": round(age_hours, 2) if age_hours is not None else None}
            continue
        if not isinstance(compiled, dict):
            result[normalized] = {"status": "invalid", "key": key, "reason": "compiled growth strategy unavailable"}
            continue
        runtime_strategy = _runtime_growth_strategy(row.get("payload")) if snapshot == "fresh" else {}
        compiled = {**compiled, "runtime_growth_strategy": runtime_strategy}
        from .same_lane_intelligence import latest_same_lane_playbook

        result[normalized] = {
            "status": "ok",
            "key": key,
            "age_hours": round(age_hours, 2) if age_hours is not None else None,
            "runtime_snapshot": snapshot,
            "compiled_strategy": compiled,
            "runtime_growth_strategy": runtime_strategy,
            "same_lane_intelligence": latest_same_lane_playbook(store, normalized),
        }
    return result


def _runtime_growth_strategy(payload: Any) -> dict[str, Any]:
    """Bound the live growth snapshot before it reaches generation input."""
    source = payload if isinstance(payload, dict) else {}
    fields = {
        "policy_id", "platform", "content_type", "primary_metric", "secondary_metrics",
        "target_user_action", "hook_plan", "retention_plan", "interaction_plan",
        "packaging_plan", "platform_growth_rules", "quality_targets",
        "historical_feedback_status", "data_driven_improvement_plan",
    }
    return {name: source[name] for name in fields if name in source}


def _age_hours(value: str | None) -> float | None:
    if not value:
        return None
    try:
        created = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - created.astimezone(timezone.utc)).total_seconds() / 3600


TERMINAL_TASK_STATES = {"staged", "handoff_ready", "published", "published_verified", "published_pending_verification", "blocked", "failed", "deferred", "review_required", "awaiting_review"}
# MED91 (11-15 CST): socket timeouts read "timed out" and were treated as permanent.
TRANSIENT_FAILURE_MARKERS = ("timeout", "timed out", "temporar", "connection reset", "connection aborted", "rate limit", "locked", "resource busy")


# The plan's deadline counts from the batch start; preparation and planning run before execute_batch starts its clock.
SECOND_ATTEMPT_RESERVE_MINUTES = 30


def _is_transient_failure(exc: Exception) -> bool:
    """Retry only bounded infrastructure failures; never retry policy or content blocks."""
    message = str(exc).casefold()
    return any(marker in message for marker in TRANSIENT_FAILURE_MARKERS)


def execute_batch(
    pipeline: Any,
    plan: dict[str, Any],
    *,
    state_path: str | Path,
    journal: "BatchEventJournal",
    store: Any | None = None,
    require_acceptance: bool = False,
    _retry_pass: bool = False,
    route_probe: Any | None = None,
) -> dict[str, Any]:
    """Run one planned platform at a time and checkpoint after every result.

    The caller may restart this function after an agent, browser, or model
    process exits.  Completed platform rows are retained and never recreated.
    Publishing is deliberately not implicit: this worker stages automatic
    channels, prepares manual channels for handoff, and schedules a Kuaishou
    post only for a slot whose action is ``schedule_publish``.
    """
    state_file = Path(state_path)
    state = _load_state(state_file, plan)
    if state.get("status") == "capacity_blocked":
        _write_state(state_file, state)
        return state

    state["status"] = "running"
    state.setdefault("run_started_unix", time.time())
    _write_state(state_file, state)

    def _route_dead(task: dict[str, Any] | None) -> bool:
        # MED92(c) (11-15 CST): a lane that did not deliver may mean the night's text model stopped answering. Ask the
        # model again; when it stays silent, stop here with the remaining lanes untouched, so the scheduler can
        # continue the same plan on the next available model instead of failing every remaining lane on a dead one.
        if route_probe is None or task is None or task.get("state") not in {"blocked", "failed", "retry_pending"} or route_probe():
            return False
        task["route_dead_attempt"] = {key: task.pop(key, None) for key in ("job_id", "state", "reason", "pipeline_state", "acceptance")}
        task["state"] = "queued"
        state["status"] = "route_dead"
        state["route_dead_count"] = int(state.get("route_dead_count") or 0) + 1
        journal.append("text_route_dead", str(task.get("platform") or ""), {"reason": task["route_dead_attempt"].get("reason")})
        _write_state(state_file, state)
        return True

    def _batch_started_unix() -> float:
        base = float(state.get("run_started_unix") or time.time())
        env_start = os.environ.get("OVERNIGHT_BATCH_STARTED_UNIX")
        if env_start:
            try:
                base = min(base, float(env_start))
            except ValueError:
                pass
        try:
            for sibling in state_file.parent.glob("*-result.json"):
                st = sibling.stat().st_mtime
                if 0 < base - st <= 21600:
                    base = min(base, st)
        except OSError:
            pass
        return base

    batch_started_unix = _batch_started_unix()
    hard_wall_minutes = int(os.environ.get("OVERNIGHT_HARD_WALL_MINUTES") or 320)

    last = None
    for task in state.get("tasks", []):
        platform = str(task.get("platform") or "")
        if not platform or task.get("state") in TERMINAL_TASK_STATES:
            continue
        if task.get("state") == "blocked":
            continue
        if _route_dead(last):
            return state
        if (time.time() - batch_started_unix) / 60 >= hard_wall_minutes:
            journal.append("batch_wall_clock_cap_reached", platform, {"elapsed_minutes": round((time.time() - batch_started_unix) / 60, 1), "cap_minutes": hard_wall_minutes})
            break
        last = task

        journal.append("platform_started", platform, {"stage": task.get("stage"), "action": task.get("action", "handoff")})
        task["state"] = "running"
        _write_state(state_file, state)
        try:
            brief = dict(task.get("brief") or {})
            brief["batch_plan"] = {
                "source": "native.overnight_batch",
                "expected_count": len(state.get("tasks") or []),
                "item_index": next(index + 1 for index, row in enumerate(state["tasks"]) if row is task),
                "batch_state_file": str(state_file),
            }
            job = pipeline.create(
                str(task.get("topic") or ""),
                [platform],
                brief,
                str(task.get("profile") or "default"),
            )
            task["job_id"] = str(job["id"])
            journal.append(
                "platform_job_created",
                platform,
                {"job_id": task["job_id"], "stage": task.get("stage"), "action": task.get("action", "handoff")},
            )
            result = pipeline.run(task["job_id"])
            result_state = str(result.get("state") or "failed")
            task["pipeline_state"] = result_state
            artifact_kinds = sorted(
                {
                    str(artifact.get("kind") or "")
                    for artifact in (result.get("artifacts") or [])
                    if isinstance(artifact, dict) and str(artifact.get("kind") or "")
                }
            )
            journal.append(
                "platform_generation_complete",
                platform,
                {"job_id": task["job_id"], "pipeline_state": result_state, "artifact_kinds": artifact_kinds},
            )

            if require_acceptance and result_state not in {"blocked", "failed", "rejected"}:
                from .workflow_acceptance import evaluate_job_acceptance

                acceptance = evaluate_job_acceptance(store, task["job_id"], platform)
                task["acceptance"] = acceptance
                if not acceptance["passed"]:
                    task["state"] = "blocked"
                    task["reason"] = "workflow acceptance failed: " + ",".join(acceptance["failures"])
                    journal.append("platform_blocked", platform, {"job_id": task["job_id"], "reason": task["reason"]})
                    continue

            if result_state in {"blocked", "failed", "rejected"}:
                task["state"] = result_state
                task["reason"] = str(result.get("last_error") or "pipeline did not produce a reviewable artifact")
                journal.append("platform_blocked", platform, {"job_id": task["job_id"], "state": result_state, "reason": task["reason"]})
            elif platform.casefold() == "kuaishou" and str(task.get("action") or "") == "schedule_publish":
                # Explicit per-slot action (MED26): the owner runs Kuaishou as a scheduled auto-post.
                from .kuaishou_schedule import schedule_kuaishou

                outcome = schedule_kuaishou(task, result, now=datetime.now(timezone.utc),
                                            out_dir=Path(getattr(pipeline, "data_dir", "data")) / "local_ops_kuaishou" / f"overnight_{task['job_id']}")
                task["state"], task["reason"] = outcome["state"], outcome["reason"]
                journal.append("platform_blocked" if outcome["state"] == "blocked" else "platform_scheduled", platform,
                               {"job_id": task["job_id"], **outcome})
            elif platform.casefold() in MANUAL_HANDOFF_PLATFORMS:
                handoff_problem = _handoff_media_problem(platform, result)
                if handoff_problem:
                    task["state"] = "blocked"
                    task["reason"] = handoff_problem
                    journal.append("platform_blocked", platform, {"job_id": task["job_id"], "reason": handoff_problem})
                else:
                    task["state"] = "handoff_ready"
                    journal.append("handoff_ready", platform, {"job_id": task["job_id"], "pipeline_state": result_state})
            elif str(task.get("action") or "stage") == "stage":
                journal.append("platform_staging_started", platform, {"job_id": task["job_id"]})
                staged = pipeline.stage_drafts(task["job_id"])
                task["pipeline_state"] = str(staged.get("state") or result_state)
                # ``partial`` is Pipeline's aggregate delivery result.  In a
                # single-platform overnight task it means a draft was staged,
                # not that the task should be retried indefinitely.
                delivered_state = "staged" if task["pipeline_state"] in {"partial", "drafted"} else task["pipeline_state"]
                task["state"] = normalize_delivery_boundary(platform, delivered_state)
                journal.append("platform_finished", platform, {"job_id": task["job_id"], "state": task["state"]})
            else:
                # Approval and live publication are separate, auditable actions.
                task["state"] = "awaiting_review"
                task["reason"] = "live publication requires an explicit approved workflow"
                journal.append("platform_awaiting_review", platform, {"job_id": task["job_id"], "state": result_state})
            if store is not None and task.get("state") in {"staged", "handoff_ready", "awaiting_review", "published_pending_verification"}:
                fingerprint = str(task.get("topic_fingerprint") or _topic_identity({"title": task.get("topic", "")})).strip()
                if fingerprint:
                    brief = dict(task.get("brief") or {})
                    store.mark_topic_used(fingerprint, str(task.get("topic") or ""), str(brief.get("source") or ""), task["job_id"], platform=platform)
                    journal.append("topic_reserved", platform, {"job_id": task["job_id"], "topic_fingerprint": fingerprint})
        except Exception as exc:  # Keep unrelated channels recoverable.
            task["reason"] = redact_secrets(str(exc))
            if store is not None and task.get("job_id") and hasattr(store, "mark_unstarted_job_failed"):
                try:
                    store.mark_unstarted_job_failed(task["job_id"], task["reason"])
                except Exception:
                    pass
            if not _retry_pass and _is_transient_failure(exc):
                task["state"] = "retry_pending"
                task["retry_count"] = int(task.get("retry_count") or 0) + 1
                journal.append("platform_retry_scheduled", platform, {"reason": task["reason"], "retry_count": task["retry_count"]})
            else:
                task["state"] = "failed"
                journal.append("platform_failed", platform, {"reason": task["reason"]})
        finally:
            _write_state(state_file, state)
    if _route_dead(last):
        return state

    if not _retry_pass and any(task.get("state") == "retry_pending" for task in state.get("tasks", [])):
        _write_state(state_file, state)
        return execute_batch(
            pipeline,
            plan,
            state_path=state_file,
            journal=journal,
            store=store,
            require_acceptance=require_acceptance,
            _retry_pass=True,
            route_probe=route_probe,
        )

    # MED76 (11-09 PST): windows ended with 85-230 of their 290 minutes unused while a lane sat blocked by one draw
    # (an image at 0.70, a body 88 characters short). A lane whose pipeline ran and did not deliver gets one new job
    # while the plan's time allows; every gate applies to the new job unchanged. A scheduled post is never repeated.
    now_ts = time.time()
    spent = (now_ts - float(state["run_started_unix"])) / 60
    wall_spent = (now_ts - batch_started_unix) / 60
    limit = int(state.get("work_deadline_minute") or 0) - int(state.get("start_minute") or 0) - SECOND_ATTEMPT_RESERVE_MINUTES
    again = []
    for task in state.get("tasks", []):
        if (task.get("state") in {"blocked", "failed"} and task.get("job_id") and not task.get("first_attempt")
                and str(task.get("action") or "") != "schedule_publish" and not task.get("recovery_count")):
            est = max(15, int(task.get("estimate_minutes") or 15))
            if spent + est > limit or wall_spent + est > hard_wall_minutes:
                break
            spent += est
            wall_spent += est
            again.append(task)
    for task in again:
        prior_job_id = str(task.get("job_id") or "")
        prior_platform = str(task.get("platform") or "")
        task["first_attempt"] = {key: task.pop(key, None) for key in ("job_id", "state", "reason", "pipeline_state", "acceptance")}
        revision_feedback = _extract_targeted_revision_feedback(
            store,
            prior_job_id,
            prior_platform,
            Path(getattr(pipeline, "data_dir", "data")),
        )
        if revision_feedback:
            task_brief = dict(task.get("brief") or {})
            task_brief["targeted_revision_feedback"] = revision_feedback
            task["brief"] = task_brief
        task["state"] = "queued"
        journal.append(
            "platform_second_attempt",
            prior_platform,
            {
                **dict(task["first_attempt"], acceptance=None),
                "targeted_revision_attached": bool(revision_feedback),
                "targeted_revision_failed_count": len((revision_feedback or {}).get("failed_checks") or []),
                "targeted_revision_visual_failed_count": len((revision_feedback or {}).get("visual_failed_checks") or []),
            },
        )
    if again:
        _write_state(state_file, state)
        return execute_batch(pipeline, plan, state_path=state_file, journal=journal, store=store,
                             require_acceptance=require_acceptance, _retry_pass=_retry_pass, route_probe=route_probe)

    from .image_provider import paid_image_calls

    state["paid_image_calls"] = paid_image_calls()  # MED78: billed images this China-time day, per provider.
    tasks = state.get("tasks", [])
    failed = [task for task in tasks if task.get("state") == "failed"]
    unfinished = [task for task in tasks if task.get("state") not in TERMINAL_TASK_STATES]
    blocked = [task for task in tasks if task.get("state") == "blocked"]
    # Failed rows remain terminal so a resumed batch cannot silently rerun
    # them. Aggregate status still exposes failure to systemd and Hermes.
    if failed:
        state["status"] = "failed"
    elif unfinished or blocked:
        state["status"] = "partial"
    else:
        state["status"] = "completed"
    _write_state(state_file, state)
    if store is not None:
        sync_batch_state(state, store, summary_path=state_file.parent / "acceptance_summary.json")
        _write_state(state_file, state)
    return state


def _derive_pet_stock_video_query(topic: str, scenario: dict[str, Any] | None = None) -> str:
    """Derive a concrete English royalty-free stock-video search query for douyin_pet (d116)."""
    blob = f"{topic} {json.dumps(scenario or {}, ensure_ascii=False)}".casefold()
    has_cat = any(tok in blob for tok in ("猫", "喵", "cat", "kitten", "布偶", "橘猫", "英短", "美短"))
    has_dog = any(tok in blob for tok in ("狗", "汪", "犬", "dog", "puppy", "金毛", "柯基", "柴犬", "萨摩耶", "边牧", "泰迪", "哈士奇"))
    if has_cat and has_dog:
        return "cute cat and dog playing"
    if has_cat:
        if any(tok in blob for tok in ("睡", "困", "sleep", "nap")):
            return "cute cat sleeping"
        if any(tok in blob for tok in ("吃", "粮", "零食", "eat", "food")):
            return "cute cat eating"
        return "cute cat playing"
    if has_dog:
        if any(tok in blob for tok in ("睡", "sleep")):
            return "cute dog sleeping"
        if any(tok in blob for tok in ("散步", "跑", "walk", "run")):
            return "happy dog running"
        return "cute dog playing"
    return "cute cat dog pet"


def _load_latest_checks(attempts: list[Path], filenames: tuple[str, ...]) -> list[dict[str, Any]]:
    """Load the most recent review check list across typed submission artifacts."""
    for att in attempts[:2]:
        for fname in filenames:
            fp = att / fname
            if not fp.is_file():
                continue
            try:
                payload = json.loads(fp.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            raw_checks = payload.get("checks")
            if isinstance(raw_checks, list) and raw_checks:
                return [c for c in raw_checks if isinstance(c, dict)]
            if isinstance(raw_checks, dict) and raw_checks:
                return [dict(v, name=v.get("name") or k) for k, v in raw_checks.items() if isinstance(v, dict)]
    return []


def _partition_checks(checks: list[dict[str, Any]]) -> tuple[int, list[dict[str, Any]]]:
    failed_items: list[dict[str, Any]] = []
    passed_count = 0
    for chk in checks:
        if chk.get("passed") is True:
            passed_count += 1
        elif chk.get("passed") is False:
            raw_fails = chk.get("failures")
            fail_list = raw_fails if isinstance(raw_fails, list) else ([raw_fails] if raw_fails else [])
            failed_items.append({
                "name": str(chk.get("name") or chk.get("check_name") or "unknown")[:80],
                "failures": [str(x)[:220] for x in fail_list if str(x).strip()][:4],
                "observations": str(chk.get("observations") or "")[:360],
            })
    return passed_count, failed_items


def _extract_targeted_revision_feedback(
    store: Any,
    job_id: str,
    platform: str,
    data_dir: Path,
) -> dict[str, Any] | None:
    """Extract Round 1 draft + exact failed auto/vlm native_quality checks for targeted self-refine (d116/d122)."""
    if store is None or not job_id or not platform:
        return None
    try:
        prior_job = store.get_job(job_id) or {}
    except Exception:
        return None
    prev_title = str(prior_job.get("title") or "").strip()
    prev_body = str(prior_job.get("body") or "").strip()
    if len(prev_body) < 120:
        return None
    qdir = Path(data_dir) / "quality_runtime" / str(job_id) / str(platform) / "attempts"
    if not qdir.is_dir():
        return None
    attempts = sorted((p for p in qdir.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
    checks_list = _load_latest_checks(
        attempts,
        ("auto.typed-submission.payload.json", "auto.typed-submission.arguments.json", "auto.execution.json"),
    )
    vlm_checks_list = _load_latest_checks(
        attempts,
        ("vlm.typed-submission.payload.json", "vlm.typed-submission.arguments.json", "vlm.execution.json"),
    )
    if not checks_list and not vlm_checks_list:
        return None
    passed_count, failed_items = _partition_checks(checks_list)
    vlm_passed_count, visual_failed_items = _partition_checks(vlm_checks_list)
    if len(failed_items) > 10:
        return None
    has_auto_target = 1 <= len(failed_items) <= 10
    has_vlm_only_target = len(failed_items) == 0 and 1 <= len(visual_failed_items) <= 10
    if not (has_auto_target or has_vlm_only_target):
        return None
    return {
        "mode": "evaluator_optimizer_targeted_revision_v1",
        "previous_job_id": str(job_id),
        "previous_title": prev_title,
        "previous_body": prev_body[:8000],
        "passed_count": passed_count,
        "total_count": len(checks_list),
        "failed_checks": failed_items,
        "visual_failed_checks": visual_failed_items,
        "vlm_passed_count": vlm_passed_count,
        "vlm_total_count": len(vlm_checks_list),
    }


def _handoff_media_problem(platform: str, result: dict[str, Any]) -> str:
    """Reject text-only manual handoffs; delivery evidence must be usable."""
    readable: list[tuple[str, Path]] = []
    for artifact in result.get("artifacts") or []:
        if not isinstance(artifact, dict):
            continue
        path = Path(str(artifact.get("path") or ""))
        if path.is_file() and path.stat().st_size > 0:
            readable.append((str(artifact.get("kind") or "").casefold(), path))
    normalized = str(platform or "").casefold()
    videos = [path for kind, path in readable if kind == "video"]
    cover = any(kind == "cover" or path.stem.casefold().startswith("cover") for kind, path in readable)
    if normalized in {"xiaohongshu", "rednote"}:
        images = [path for kind, _path in readable if kind in {"image", "cover"}]
        if not cover:
            return "handoff_cover_missing"
        return "" if len(images) >= 3 else "handoff_image_set_missing"
    if not videos:
        return "handoff_media_missing"
    return "" if cover else "handoff_cover_missing"


def _load_state(path: Path, plan: dict[str, Any]) -> dict[str, Any]:
    if path.is_file():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            for task in state.get("tasks") or []:
                if task.get("state") == "review_required":
                    task["state"] = "awaiting_review"
                    task.setdefault("legacy_state", "review_required")
            if state.get("status") == "running":
                interrupted = False
                for task in state.get("tasks") or []:
                    if task.get("state") == "running":
                        recovery_count = int(task.get("recovery_count") or 0) + 1
                        task["recovery_count"] = recovery_count
                        if recovery_count <= 2:
                            task["state"] = "retry_pending"
                            task["reason"] = "automatic_recovery_after_interrupted_batch"
                        else:
                            task["state"] = "failed"
                            task["reason"] = "automatic_recovery_limit_exceeded"
                        interrupted = True
                if interrupted:
                    state["status"] = "partial"
            return state
        except (OSError, json.JSONDecodeError):
            pass
    return copy.deepcopy(plan)


def _write_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(_redact(state), ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


class BatchEventJournal:
    """Append-only JSONL events that survive an agent or process restart."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.heartbeat_path = self.path.with_name("heartbeat.json")

    def append(self, event: str, platform: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
        row = {
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "event": str(event),
            "platform": str(platform),
            "detail": _redact(detail or {}),
        }
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        temporary = self.heartbeat_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(row, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        temporary.replace(self.heartbeat_path)
        return row

    def latest_by_platform(self) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        if not self.path.is_file():
            return result
        for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            platform = str(row.get("platform") or "")
            if platform:
                result[platform] = row
        return result


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            name = str(key)
            if any(marker in name.casefold() for marker in ("token", "secret", "cookie", "password", "api_key")):
                result[name] = "[REDACTED]"
            else:
                result[name] = _redact(item)
        return result
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, str):
        return redact_secrets(value)
    return value
