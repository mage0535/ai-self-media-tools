"""Versioned weekly editorial plans. Scheduling never changes delivery permissions."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from typing import Any

from . import trends
from .config import PILLAR_LABELS, SUPPORTED_PILLARS, StudioConfig
from .gates import EnterprisePIIGate
from .ledger import _CST, StudioLedger, _now_iso
from .llm import StudioLLMClient
from .metrics import metrics_dashboard, sync_metrics
from .runtime import assert_in_workspace, atomic_write_text, extract_json_object

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_SLOTS = (
    (0, "09:20", "wechat"), (0, "19:10", "douyin_ai"),
    (1, "12:20", "juejin"), (1, "20:15", "shipinhao"),
    (2, "10:30", "zhihu"), (2, "18:40", "xiaohongshu"),
    (3, "19:25", "kuaishou"), (4, "17:30", "bilibili"),
    (5, "11:10", "douyin_pet"), (5, "20:30", "youtube_shorts"),
    (6, "16:20", "tiktok"),
)
PLATFORMS = tuple(platform for _, _, platform in _SLOTS)
_SEEDS = {
    "enterprise_admin_ai": [
        ("用合成数据整理会议纪要", "把结论、责任和未决问题拆成可复核的表格"),
        ("采购申请表的 AI 脱敏检查", "从空白模板演示字段最小化与人工复核"),
    ],
    "opensource_automation": [
        ("用公开样例验证 AI 输出的 JSON", "从一个缺字段的反例开始，展示校验和重试"),
        ("用开源工具定位慢查询", "比较索引建立前后的执行计划"),
    ],
    "manufacturing_ai": [
        ("用模拟工单验证分类规则", "比较置信度阈值与人工复核队列"),
        ("设备巡检记录如何去重", "用两条近似记录解释误合并风险"),
    ],
    "douyin_pet": [
        ("怎样记录猫咪的日常活动", "用观察日记区分个体习惯和偶发行为"),
        ("为猫咪布置安静的休息区", "比较动线、光照与躲藏空间"),
    ],
}
_DEFAULT_STYLE = {
    "enterprise_admin_ai": ("模板拆解", "办公场景与验收清单"),
    "manufacturing_ai": ("工程复盘", "故障现象与排查步骤"),
    "opensource_automation": ("实操演示", "问题与可复现解法"),
    "douyin_pet": ("观察日记", "生活场景提问"),
}
_EDITABLE = {"calendar", "pillar_mix", "topic_pool", "styles", "experiments"}


def _monday(week: str | None, automatic: bool = False) -> str:
    day = date.fromisoformat(week) if week else datetime.now(_CST).date()
    if week and day.weekday():
        raise ValueError("week_start must be a Monday")
    if automatic and not week and day.weekday() == 6:
        day += timedelta(days=1)
    return (day - timedelta(days=day.weekday())).isoformat()


def _mix(weights: dict[str, float]) -> dict[str, int]:
    base = {"enterprise_admin_ai": 30, "opensource_automation": 30, "manufacturing_ai": 25, "douyin_pet": 15}
    adjusted = {k: v * (1 + weights.get(k, 0) / 10) for k, v in base.items()}
    exact = {k: v / sum(adjusted.values()) * 100 for k, v in adjusted.items()}
    result = {k: int(v) for k, v in exact.items()}
    for k in sorted(result, key=lambda p: result[p] - exact[p])[:100 - sum(result.values())]:
        result[k] += 1
    return result


def _calendar(plan: dict) -> dict:
    calendar = {weekday: [] for weekday in DAYS}
    used = dict.fromkeys(SUPPORTED_PILLARS, 0)
    candidates = [p for p in SUPPORTED_PILLARS if p != "douyin_pet"]
    mix = plan["pillar_mix"]
    for day, slot, platform in _SLOTS:
        if platform == "douyin_pet":
            pillar = "douyin_pet"
        else:
            index = 1 + sum(used[p] for p in candidates)
            pillar = max(candidates, key=lambda p: index * mix[p] - used[p] * (100 - mix["douyin_pet"]))
        topics = [item for item in plan["topic_pool"] if item["pillar"] == pillar]
        topic = topics[used[pillar] % len(topics)]
        used[pillar] += 1
        calendar[DAYS[day]].append({"platform": platform, "time": slot, **topic, **plan["styles"][pillar]})
    return calendar


def _baseline(week: str, stats: dict, gate: EnterprisePIIGate) -> dict:
    styles = {k: {"content_style": v[0], "title_pattern": v[1]} for k, v in _DEFAULT_STYLE.items()}
    for group in reversed(stats["groups"]):
        if group["pillar"] in styles and group["score"] > 0:
            for dim in ("content_style", "title_pattern"):
                if group[dim] != "unknown" and _safe_text(group[dim], gate):
                    styles[group["pillar"]][dim] = group[dim]
    # Rotate seed angles even in a week without any newly measured posts.
    offset = date.fromisoformat(week).isocalendar().week % 2
    pool = [{"pillar": k, "topic": topic, "angle": angle} for k, pairs in _SEEDS.items()
            for topic, angle in pairs[offset:] + pairs[:offset]]
    return {
        "week_start": week, "source": "rules", "posts_reviewed": stats["posts"],
        "pillar_weights": stats["pillar_weights"], "pillar_mix": _mix(stats["pillar_weights"]),
        "rationale": "近30天每篇只取最近一次观测，按相对平均互动分调整基础配比，保留四类选题。" if stats["posts"]
                     else "暂无近30天作品观测，采用行政办公30%、开源实操30%、制造业25%、萌宠15%的起始配置。",
        "styles": styles, "topic_pool": pool,
        "experiments": [{"hypothesis": "同平台同支柱下，步骤型标题是否得到更多收藏",
                         "a": "问题型标题", "b": "步骤型标题", "metric": "saves"}],
    }


def _safe_text(s: str, gate: EnterprisePIIGate) -> bool:
    return (isinstance(s, str) and bool(s.strip()) and len(s) <= 300 and gate.audit(s).passed
            and not re.search(r"[\x00-\x1f]|(?i:bearer\s+|(?:cookie|authorization|token|secret|password|api[_-]?key)\s*[:=])", s))


def _validate_editorial(plan: dict, gate: EnterprisePIIGate) -> None:
    def validate(item, fields):
        if not isinstance(item, dict) or set(item) != set(fields):
            raise ValueError("invalid_strategy_fields")
        for key in fields:
            if not _safe_text(item[key], gate):
                raise ValueError("invalid_strategy_text")

    mix = plan["pillar_mix"]
    if (not isinstance(mix, dict) or set(mix) != set(SUPPORTED_PILLARS)
            or any(type(v) is not int or v < 0 for v in mix.values()) or sum(mix.values()) != 100):
        raise ValueError("invalid_pillar_mix")
    styles = plan["styles"]
    if not isinstance(styles, dict) or set(styles) != set(SUPPORTED_PILLARS):
        raise ValueError("invalid_styles")
    for item in styles.values():
        validate(item, ("content_style", "title_pattern"))
    pool = plan["topic_pool"]
    if not isinstance(pool, list) or not 4 <= len(pool) <= 100:
        raise ValueError("invalid_topic_pool")
    for item in pool:
        validate(item, ("pillar", "topic", "angle"))
    if {x["pillar"] for x in pool} != set(styles):
        raise ValueError("missing_pillar_topics")
    if not isinstance(plan["experiments"], list) or not 1 <= len(plan["experiments"]) <= 20:
        raise ValueError("invalid_experiments")
    for item in plan["experiments"]:
        validate(item, ("hypothesis", "a", "b", "metric"))
        if item["a"].strip() == item["b"].strip():
            raise ValueError("identical_experiment_variants")
    if "calendar" not in plan:
        return
    calendar = plan["calendar"]
    if not isinstance(calendar, dict) or set(calendar) != set(DAYS):
        raise ValueError("invalid_weekdays")
    seen = set()
    for slots in calendar.values():
        if not isinstance(slots, list) or len(slots) > len(PLATFORMS):
            raise ValueError("invalid_slots")
        times, platforms = set(), set()
        for s in slots:
            if not isinstance(s, dict):
                raise TypeError("invalid_slot")
            base = {k: v for k, v in s.items() if k not in {"hook", "keywords", "tags", "cta"}}
            validate(base, ("platform", "time", "topic", "pillar", "angle", "content_style", "title_pattern"))
            for field in ("hook", "cta"):
                if field in s and not _safe_text(s[field], gate):
                    raise ValueError("invalid_editorial_hook")
            for field in ("keywords", "tags"):
                if field in s and (not isinstance(s[field], list) or not 1 <= len(s[field]) <= 8
                                   or not all(_safe_text(x, gate) for x in s[field])):
                    raise ValueError("invalid_editorial_keywords")
            if s["platform"] not in PLATFORMS or s["pillar"] not in styles:
                raise ValueError("invalid_platform_or_pillar")
            if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", s["time"]):
                raise ValueError("invalid_slot_time")
            if s["time"] in times or s["platform"] in platforms:
                raise ValueError("duplicate_time_or_platform")
            times.add(s["time"])
            platforms.add(s["platform"])
        seen.update(platforms)
    if not seen:
        raise ValueError("empty_calendar")


def _enrich(config: StudioConfig, ledger: StudioLedger, plan: dict, gate: EnterprisePIIGate) -> dict:
    """Send only aggregated evidence and public defaults. No paths, user titles or article text."""
    try:
        client = StudioLLMClient(config)
        if not client.available:
            return plan
        client.routes = [dict(r, timeout=min(45, r["timeout"])) for r in client.routes[:3]]
        result = client.complete(
            system_prompt="你是周刊编辑。基于统计权重生成本周可核实的中文实操选题和 A/B 对照实验。不得包含隐私、发布指令或承诺收益。只返回一个 JSON 对象。",
            user_prompt=json.dumps({
                "week_start": plan["week_start"], "pillar_mix": plan["pillar_mix"],
                "posts": plan["posts_reviewed"], "pillars": PILLAR_LABELS,
                "要求": "严格按以下字段和类型返回，所有支柱均需覆盖，每个支柱至少一个主题，保留英文键名。",
                "schema": {"topic_pool": plan["topic_pool"], "experiments": plan["experiments"],
                           "styles": {k: dict(content_style=v[0], title_pattern=v[1]) for k, v in _DEFAULT_STYLE.items()}},
            }, ensure_ascii=False), expect_json=True, temperature=0.35,
        )
        if result:
            ledger.record_finops(job_id="", stage="weekly_strategy", provider=result.provider, model=result.model,
                                 input_tokens=result.input_tokens, output_tokens=result.output_tokens, latency_ms=result.latency_ms)
            proposal = extract_json_object(result.text) or {}
            if not {"topic_pool", "styles", "experiments"}.issubset(proposal):
                return plan
            candidate = {**plan, **{k: proposal[k] for k in ("topic_pool", "styles", "experiments")}}
            _validate_editorial(candidate, gate)
            return {**candidate, "source": "ai"}
    except (ValueError, OSError, KeyError, TypeError, AttributeError, RuntimeError):
        pass
    return plan


def _latest(db) -> dict | None:
    row = db.execute("SELECT strategy FROM studio_strategies ORDER BY version DESC LIMIT 1").fetchone()
    return json.loads(row[0]) if row else None


def _store(config: StudioConfig, ledger: StudioLedger, plan: dict, *, expected: int, automatic: bool) -> dict:
    # The DB serializes writers across CLI and HTTP; no LLM/network calls inside the transaction.
    _validate_editorial(plan, EnterprisePIIGate(config.pii_blocklist_file))
    with ledger._tx() as db:
        db.execute("BEGIN IMMEDIATE")
        current = _latest(db)
        if (current or {}).get("version", 0) != expected:
            if current and automatic:
                return current
            raise FileExistsError("strategy_changed_during_review")
        version = expected + 1
        doc = {**plan, "ok": True, "version": version, "effective_at": _now_iso(), "automatic": automatic}
        payload = json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        active = assert_in_workspace(config.workspace_dir / "weekly_strategy.json", config)
        archive = assert_in_workspace(config.workspace_dir / "weekly_strategy_history" /
                                      f"{doc['week_start']}-v{version}.json", config)
        db.execute("""INSERT INTO studio_strategies(version,week_start,effective_at,source,strategy)
                      VALUES(?,?,?,?,?)""", (version, doc["week_start"], doc["effective_at"], doc["source"], payload))
        atomic_write_text(archive, payload)
        atomic_write_text(active, payload)
        return doc


def current_strategy(config: StudioConfig, ledger: StudioLedger) -> dict[str, Any]:
    """A first read bootstraps a local plan without paid AI or external HTTP."""
    with ledger._tx() as db:
        plan = _latest(db)
    if plan:
        active = assert_in_workspace(config.workspace_dir / "weekly_strategy.json", config)
        if not active.exists():
            with ledger._tx() as db:
                db.execute("BEGIN IMMEDIATE")
                plan = _latest(db)
                atomic_write_text(active, json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
        return plan
    try:
        return review_week(config, ledger, use_llm=False, _bootstrap=True)
    except FileExistsError:
        with ledger._tx() as db:
            latest = _latest(db)
        if not latest:
            raise
        return latest


def strategy_history(config: StudioConfig, ledger: StudioLedger) -> list[dict[str, Any]]:
    with ledger._tx() as db:
        return [json.loads(row[0]) for row in db.execute(
            "SELECT strategy FROM studio_strategies ORDER BY version DESC LIMIT 52")]


def review_week(
    config: StudioConfig,
    ledger: StudioLedger,
    *,
    use_llm: bool = True,
    automatic: bool = False,
    week_start: str | None = None,
    refresh_metrics: bool | None = None,
    offline_only: bool = False,
    _bootstrap: bool = False,
) -> dict[str, Any]:
    if type(offline_only) is not bool:
        raise ValueError("offline_only must be a boolean")
    assert_in_workspace(config.workspace_dir / "weekly_strategy.json", config)
    week = _monday(week_start, automatic)
    with ledger._tx() as db:
        current = _latest(db)
    if current and (_bootstrap or (automatic and current["week_start"] >= week
                                   and current["source"] != "initial")):
        return current
    refresh = automatic if refresh_metrics is None else refresh_metrics
    if refresh and not offline_only:
        sync_metrics(config, ledger)
    stats = metrics_dashboard(ledger)
    gate = EnterprisePIIGate(config.pii_blocklist_file)
    plan = _baseline(week, stats, gate)
    if use_llm and not offline_only:
        plan = _enrich(config, ledger, plan, gate)
    if _bootstrap:
        plan["source"] = "initial"
    plan["calendar"] = _calendar(plan)
    radar = trends.collect(config, (current or {}).get("trend_intelligence"), offline_only=offline_only or _bootstrap)
    trends.apply(plan, radar)
    return _store(config, ledger, plan, expected=(current or {}).get("version", 0), automatic=automatic)


def save_strategy(config: StudioConfig, ledger: StudioLedger, strategy: dict[str, Any]) -> dict[str, Any]:
    """Apply only the five editorial elements. No recipe can change a service or delivery mode."""
    current = current_strategy(config, ledger)
    if not isinstance(strategy, dict) or not (_EDITABLE & strategy.keys()) or set(strategy) - current.keys():
        raise ValueError("invalid_strategy_override")
    if strategy.get("version", current["version"]) != current["version"]:
        raise FileExistsError("stale_version")
    plan = {**current, **{k: v for k, v in strategy.items() if k in _EDITABLE},
            "source": "manual", "rationale": "运营人员调整，保留本周复盘时的样本数与权重。"}
    _validate_editorial(plan, EnterprisePIIGate(config.pii_blocklist_file))
    if plan["calendar"] == current["calendar"] and any(plan[k] != current[k] for k in ("pillar_mix", "styles", "topic_pool")):
        plan["calendar"] = _calendar(plan)
    # Recompute hints when an operator changes a topic. Keep the selected schedule and version.
    radar = current.get("trend_intelligence") or trends.collect(config, offline_only=True)
    trends.apply(plan, radar, preserve_topics=True)
    return _store(config, ledger, plan, expected=current["version"], automatic=False)
