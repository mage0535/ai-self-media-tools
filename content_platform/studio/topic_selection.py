"""Read-only previews of real calendar slots and versioned, per-account approvals."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from . import articles, delivery, recommendations, strategy
from .delivery import CST, DRAFTS, XHS
from .gates import EnterprisePIIGate
from .video import VIDEO_PLATFORMS

_TARGETS = (*DRAFTS, XHS, *VIDEO_PLATFORMS)
_VERSION = r"topic-([1-9][0-9]{0,17})-v[1-9][0-9]{0,17}"


class SelectionError(ValueError):
    """Safe business codes for the host, never private file or SQLite diagnostics."""


def slots_for(plan, scope, day):
    """Use the same calendar resolution in previews, production and retries."""
    calendar = plan["calendar"]
    if scope == "today":
        return calendar[strategy.DAYS[day.weekday()]]
    by_platform = {}
    for weekday in strategy.DAYS:
        for slot in calendar[weekday]:
            by_platform.setdefault(slot["platform"], slot)
    slots = []
    for platform in _TARGETS:
        if platform in by_platform:
            slots.append(by_platform[platform])
            continue
        # Preserve the existing full-batch fallback for a manually omitted account.
        pillar = "douyin_pet" if platform == "douyin_pet" else "opensource_automation"
        idea = next(item for item in plan["topic_pool"] if item["pillar"] == pillar)
        slots.append({**idea, **plan["styles"][pillar], "platform": platform, "time": ""})
    return slots


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _binding(plan, scope, mode, day, slots):
    return digest([scope, mode, day.isoformat(), plan["version"], slots])


def normalize(plan_digest, overrides, *, single=False):
    if not isinstance(plan_digest, str) or not re.fullmatch("[0-9a-f]{64}", plan_digest):
        raise SelectionError("plan_changed")
    if single or not isinstance(overrides, dict) or any(
            name not in _TARGETS or name == "douyin_pet" or not isinstance(version, str)
            or not re.fullmatch(_VERSION, version) for name, version in overrides.items()):
        raise SelectionError("invalid_account_overrides")
    return dict(sorted(overrides.items()))


def _read_db(path):
    path = Path(path)
    if not path.is_absolute() or not path.is_file() or path.resolve(strict=True) != path:
        raise OSError("unavailable")
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    return db


def active(config):
    # current_strategy() would bootstrap or restore a missing file on first read.
    try:
        with closing(_read_db(config.db_path)) as db:
            plan = strategy._latest(db)
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        plan = None
    if not plan:
        raise SelectionError("plan_changed")
    return plan


def _safe(title, gate):
    return (strategy._safe_text(title, gate) and title.isprintable()
            and not re.search(r"https?://|[<>]", title, re.I))


def _cards(config, now, requested=None):
    """Read at most the twenty most recent approved cards."""
    gate = EnterprisePIIGate(config.pii_blocklist_file)
    try:
        with closing(_read_db(os.environ.get("STUDIO_APPROVED_TOPICS_DB", ""))) as db:
            rows = db.execute("""SELECT id,title,topic_version,approved_at_cst,evidence_urls,
                                 source_verified,production_authorized FROM selfmedia_topic_cards
                                 WHERE status='approved_for_media' AND
                                 julianday(approved_at_cst) BETWEEN julianday(?) AND julianday(?)
                                 ORDER BY julianday(approved_at_cst) DESC,id DESC LIMIT 20""",
                              ((now - timedelta(days=7)).isoformat(), now.isoformat())).fetchall()
    except (OSError, sqlite3.Error, RuntimeError):
        return
    for row in rows:
        version, title = row["topic_version"], row["title"]
        match = re.fullmatch(_VERSION, version) if isinstance(version, str) else None
        if (not match or int(match[1]) != row["id"] or not _safe(title, gate) or len(title) > 200
                or requested is not None and version not in requested):
            continue
        try:
            if not timedelta(0) <= now - datetime.fromisoformat(row["approved_at_cst"]) <= timedelta(days=7):
                continue
            urls = json.loads(row["evidence_urls"] or "[]")
        except (TypeError, ValueError, OverflowError):
            continue
        verified = (row["source_verified"] == 1 and isinstance(urls, list) and 1 <= len(urls) <= 8
                    and all(articles._official_document(u, gate) for u in urls) and len(set(urls)) == len(urls))
        authorized = (verified and row["production_authorized"] == 1)
        if authorized:
            authorized = articles.zhihu_source_ready(config, title, urls, version, external=True)
        yield (dict(id=row["id"], title=title, topic_version=version, source_verified=verified,
                    production_authorized=authorized), urls)


def _duplicate(db, config, name, topic):
    """Include pending intents, old source topics, and the actual saved titles and copy."""
    try:
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "studio_deliveries" not in names:
            raise SelectionError("prior_draft_unverifiable")
        sql = """SELECT job_id FROM studio_deliveries WHERE platform=:p
                 AND status IN ('draft_saved','drafted','unconfirmed')"""
        if "studio_draft_intents" in names:
            sql += " UNION SELECT job_id FROM studio_draft_intents WHERE platform=:p"
        prior = db.execute(f"SELECT topic FROM studio_jobs WHERE id IN ({sql})", {"p": name})
        old = {recommendations._normal(r[0]) for r in prior if r[0]}
        key = recommendations._normal(topic)
        if recommendations._duplicate(key, old) or any(
                delivery._overlaps(delivery._signature(key), delivery._signature(t)) for t in old):
            return True
        delivery._check_drafts(db, config, name, {"title": topic, "markdown": topic}, "")
        return False
    except delivery.DraftConflict as exc:
        if str(exc) == "duplicate_draft":
            return True
        raise SelectionError("prior_draft_unverifiable") from exc


def _choices(config, plan, scope, day):
    gate = EnterprisePIIGate(config.pii_blocklist_file)
    slots = slots_for(plan, scope, day)
    if any(not _safe(s["topic"], gate) for s in slots):
        raise SelectionError("unsafe_calendar")
    prior = plan.get("pre_analysis_report", {}).get("account_topics", {})
    try:
        report = recommendations.strategy_report(config, offline_only=True)
        local = report["account_topics"]
        pool = report["pre_analysis_report"]["recommendations"]["items"]
    except (OSError, ValueError, sqlite3.Error):
        local, pool = {}, []
    chosen, shown = [], []
    used = {s["topic"] for s in slots}
    with closing(_read_db(config.db_path)) as db:
        db.execute("BEGIN")
        for slot in slots:
            name, topic = slot["platform"], slot["topic"]
            row = prior.get(name, {})
            if row.get("topic") != topic or row.get("tier") not in (1, 2, 3):
                row = dict(tier="周策略未分层", source="周策略")
            collision = name in DRAFTS and _duplicate(db, config, name, topic)
            options = [local[name]] if name in local else []
            if name in DRAFTS:
                options.extend(r for r in pool if r["lane"] == strategy._ACCOUNT_LANE[name])
            other = ""
            for alt in options:
                idea = alt["topic"]
                if idea in used or not _safe(idea, gate):
                    continue
                if name == "zhihu" and not articles.zhihu_source_ready(config, idea):
                    continue
                if name in DRAFTS and _duplicate(db, config, name, idea):
                    continue
                if not collision:
                    other = idea
                    break
                # Do not send keywords, prompts or experiments about the discarded topic.
                topic, row, collision = idea, alt, False
                used.add(topic)
                lane = strategy._ACCOUNT_LANE[name]
                slot = dict(platform=name, time=slot["time"], pillar=lane, topic=topic,
                            angle=alt["hooks"][0], **plan["styles"][lane])
            if collision:
                slot = dict(slot, blocked=True, reason="duplicate_draft")
            chosen.append(slot)
            shown.append(dict(platform=name, topic=topic, tier=row["tier"], source=row["source"],
                              alternative=other, **({"blocked": True, "reason": "duplicate_draft"} if collision else {})))
    return chosen, shown


def selection(config, plan, scope, day):
    try:
        return _choices(config, plan, scope, day)
    except (OSError, sqlite3.Error, RuntimeError) as exc:
        raise SelectionError("prior_draft_unverifiable") from exc


def preview(config, scope, mode):
    if scope not in ("all", "today") or mode not in ("daily", "acceptance") or scope == "today" and mode != "daily":
        raise ValueError("invalid workflow mode")
    try:
        plan = active(config)
    except SelectionError:
        return {"ok": False, "error": "strategy_unavailable"}
    now = datetime.now(CST)
    try:
        slots, shown = selection(config, plan, scope, now.date())
    except SelectionError as exc:
        return {"ok": False, "error": str(exc)}
    if not slots:
        return {"ok": False, "error": "no_scheduled_work"}
    return dict(ok=True, scope=scope, mode=mode, business_date=now.date().isoformat(),
                strategy_version=plan["version"], plan_digest=_binding(plan, scope, mode, now.date(), slots),
                slots=shown, options=[card for card, _ in _cards(config, now)])


def resolve(config, plan, slots, scope, mode, plan_digest, overrides, *, started_on=None, repair=None):
    """Only the approved private records supply actual titles and URLs to production."""
    now = datetime.now(CST)
    if plan_digest != _binding(plan, scope, mode, started_on or now.date(), slots):
        raise SelectionError("plan_changed")
    selected = set(repair) if repair and mode == "daily" else {s["platform"] for s in slots}
    if started_on is None and any(s.get("blocked") and s["platform"] in selected
                                  and s["platform"] not in (overrides or {}) for s in slots):
        raise SelectionError("duplicate_draft")
    if not overrides:
        return {}
    if not set(overrides) <= selected:
        raise SelectionError("invalid_account_overrides")
    versions = set(overrides.values())
    approved = {c["topic_version"]: (c["title"], tuple(urls), c["topic_version"])
                for c, urls in _cards(config, now, versions) if c["production_authorized"]}
    if versions != approved.keys():
        raise SelectionError("topic_not_authorized")
    if started_on is None:
        try:
            with closing(_read_db(config.db_path)) as db:
                for name, version in overrides.items():
                    if name in DRAFTS and _duplicate(db, config, name, approved[version][0]):
                        raise SelectionError("duplicate_draft")
        except (sqlite3.Error, OSError) as exc:
            raise SelectionError("prior_draft_unverifiable") from exc
    return {name: approved[version] for name, version in overrides.items()}
