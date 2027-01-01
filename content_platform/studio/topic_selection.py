"""Read-only previews of real calendar slots and versioned, per-account approvals."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, time, timedelta
from pathlib import Path

from . import accounts, articles, delivery, recommendations, strategy
from .accounts import is_pet
from .delivery import CST, DRAFTS, XHS
from .gates import EnterprisePIIGate
from .video import VIDEO_PLATFORMS

DAILY_ISOLATED = frozenset({"duplicate_draft", "duplicate_delivery", "zhihu_evidence_required"})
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
        pillar = accounts.pillar(platform) if platform in VIDEO_PLATFORMS else "opensource_automation"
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
            name not in _TARGETS or is_pet(name) or not isinstance(version, str)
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


def _cards(config, now, requested=None, *, admission=True):
    """The twenty most recent approved cards, or exactly the requested versions however old the list is."""
    wanted = sorted(requested) if requested is not None else []
    exact = f" AND topic_version IN ({','.join('?' * len(wanted))})" if requested is not None else ""
    gate = EnterprisePIIGate(config.pii_blocklist_file)
    oldest = articles.ADMISSION_AGE if admission else timedelta(days=3650)
    try:
        with closing(_read_db(os.environ.get("STUDIO_APPROVED_TOPICS_DB", ""))) as db:
            rows = db.execute(f"""SELECT id,title,topic_version,approved_at_cst,evidence_urls,
                                 source_verified,production_authorized FROM selfmedia_topic_cards
                                 WHERE status='approved_for_media' AND
                                 julianday(approved_at_cst) BETWEEN julianday(?) AND julianday(?){exact}
                                 ORDER BY julianday(approved_at_cst) DESC,id DESC LIMIT 20""",
                              ((now - oldest).isoformat(), now.isoformat(), *wanted)).fetchall()
    except (OSError, sqlite3.Error, RuntimeError):
        return
    for row in rows:
        version, title = row["topic_version"], row["title"]
        match = re.fullmatch(_VERSION, version) if isinstance(version, str) else None
        if (not match or int(match[1]) != row["id"] or not _safe(title, gate) or len(title) > 200
                or requested is not None and version not in requested):
            continue
        try:
            if not timedelta(0) <= now - datetime.fromisoformat(row["approved_at_cst"]) <= oldest:
                continue
            urls = json.loads(row["evidence_urls"] or "[]")
        except (TypeError, ValueError, OverflowError):
            continue
        verified = (row["source_verified"] == 1 and isinstance(urls, list) and 1 <= len(urls) <= 8
                    and all(articles._official_document(u, gate) for u in urls) and len(set(urls)) == len(urls))
        authorized = (verified and row["production_authorized"] == 1)
        if authorized:
            authorized = articles.zhihu_source_ready(config, title, urls, version, external=True, admission=admission)
        yield (dict(id=row["id"], title=title, topic_version=version, source_verified=verified,
                    production_authorized=authorized), urls)


def _duplicate(db, config, name, topic):
    """Include pending intents, old source topics, and the actual saved titles and copy."""
    try:
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "studio_deliveries" not in names:
            raise SelectionError("prior_draft_unverifiable")
        sql = """SELECT job_id FROM studio_deliveries WHERE platform=:p
                 AND status IN ('draft_saved','drafted','unconfirmed','manual_pack_ready')"""
        if "studio_draft_intents" in names:
            sql += " UNION SELECT job_id FROM studio_draft_intents WHERE platform=:p"
        prior = db.execute(f"SELECT topic FROM studio_jobs WHERE id IN ({sql})", {"p": name})
        old = {recommendations._normal(r[0]) for r in prior if r[0]}
        key = recommendations._normal(topic)
        if recommendations._duplicate(key, old) or any(
                delivery._overlaps(delivery._signature(key), delivery._signature(t)) for t in old):
            return True
        if name not in DRAFTS:
            return False
        delivery._check_drafts(db, config, name, {"title": topic, "markdown": topic}, "")
        return False
    except delivery.DraftConflict as exc:
        if str(exc) == "duplicate_draft":
            return True
        raise SelectionError("prior_draft_unverifiable") from exc


def _pending(db, name):
    """A write without a unique platform ID freezes the account.

    Identified historical drafts stay in both exclusion checks, including
    incompletely verified ones. Only unrelated new proposals can be shown.
    Active writes and unresolved workflows remain blocked by the job ledger.
    """
    if name not in DRAFTS:
        return False
    query = """SELECT job_id,external_id FROM studio_deliveries WHERE platform=:p
               AND status IN ('draft_saved','drafted','unconfirmed') AND job_id IN (
               SELECT job_id FROM studio_deliveries WHERE platform=:p AND status='unconfirmed')"""
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_draft_intents'").fetchone():
        query += " UNION SELECT job_id,external_id FROM studio_draft_intents WHERE platform=:p"
    refs = {}
    for job, external in db.execute(query, {"p": name}):
        ids = refs.setdefault(job, set())
        if external:
            if not delivery.draft_link(name, external) or (
                    name == "wechat" and not re.fullmatch(r"wechat:[\w-]+", external)):
                return True
            ids.add(external)
    return any(len(ids) != 1 for ids in refs.values())


def scheduled_accounts(config, slots, overrides):
    """Never reserve GPU or repeat delivery for an exhausted, isolated account.
    A newly ambiguous write must still freeze the whole schedule at dispatch.
    """
    skipped = {s["platform"] for s in slots if s.get("blocked") and s["reason"] in DAILY_ISOLATED
               and s["platform"] not in overrides}
    if skipped & set(DRAFTS):
        try:
            with closing(_read_db(config.db_path)) as db:
                if any(_pending(db, name) for name in skipped):
                    raise SelectionError("reconcile_required")
        except (sqlite3.Error, OSError) as exc:
            raise SelectionError("prior_draft_unverifiable") from exc
    return [s for s in slots if s["platform"] not in skipped]


def _decide(config, platform, topic, copy=""):
    return accounts.decide(platform, topic, copy, gpu_available=getattr(config, "gpu_mode", "off") == "auto")


def _copy(slot):
    return "\n".join(str(slot.get(key) or "") for key in ("angle", "hook"))


def compute(config, platform, topic, copy=""):
    """Resolve resource needs before confirmation. A different fallback cannot escalate."""
    return _decide(config, platform, topic, copy).compute if platform in VIDEO_PLATFORMS else "article"


def slot_compute(config, slot):
    """The confirmed decision, or a fresh one for a calendar that was never previewed."""
    return slot.get("compute") or compute(config, slot["platform"], slot.get("topic", ""), _copy(slot))


def routes(config, slots, overrides=None, topic=""):
    """Compute per video account. Shared by the scheduler check, preflight and production.

    Calendar slots, one brief sent to every account and topics approved for a single account all
    share one batch limit.
    """
    overrides, decisions = overrides or {}, {}
    for slot in slots:
        name = slot["platform"]
        if name not in VIDEO_PLATFORMS:
            continue
        if name in overrides:
            decisions[name] = _decide(config, name, overrides[name][0])
        elif topic and not is_pet(name):
            decisions[name] = _decide(config, name, topic)
        else:
            fresh = _decide(config, name, slot.get("topic", ""), _copy(slot))
            decisions[name] = fresh._replace(compute=slot_compute(config, slot))
    return {name: d.compute for name, d in accounts.within_budget(decisions).items()}


def _choices(config, plan, scope, day):
    gate = EnterprisePIIGate(config.pii_blocklist_file)
    slots = slots_for(plan, scope, day)
    if any(not _safe(s["topic"], gate) for s in slots):
        raise SelectionError("unsafe_calendar")
    prior = plan.get("pre_analysis_report", {}).get("account_topics", {})
    reserves = []
    try:
        # The reserve tie-breaker and seasonal catalogue use a civil date.
        # Reconstruct a night-only card on its original editorial day, but
        # still check actual submissions and approvals at dispatch time.
        report = recommendations.recommend(config, offline_only=True, _reserves=reserves,
                                           now=datetime.combine(day, time.max, CST))
        pool = report["items"] + reserves
    except (OSError, ValueError, sqlite3.Error):
        pool = []
    chosen, shown, decisions = [], [], {}
    used = {recommendations._normal(s["topic"]) for s in slots}

    def pick(db, slot):
        name = slot["platform"]
        lane = strategy._ACCOUNT_LANE[name]
        for row in pool:
            if row["lane"] != lane:
                continue
            english = name in strategy.ENGLISH
            topic = row.get("topic_en" if english else "topic")
            if not topic or not _safe(topic, gate):
                continue
            keys = {recommendations._normal(t) for t in (row["topic"], row.get("topic_en")) if t}
            if any(recommendations._duplicate(k, used) for k in keys):
                continue
            if name == "zhihu" and not articles.zhihu_source_ready(config, topic):
                continue
            try:
                strategy.check_lane(name, topic)
            except ValueError:
                continue
            if _duplicate(db, config, name, topic):
                continue
            angle = row["hooks_en" if english else "hooks"][0]
            if "compute" in slot and compute(config, name, topic, angle) != slot["compute"]:
                continue
            used.update(keys)
            return dict(platform=name, time=slot["time"], pillar=lane, topic=topic, angle=angle,
                        **({"compute": slot["compute"]} if "compute" in slot else {}), **plan["styles"][lane]), row
        return None, None

    with closing(_read_db(config.db_path)) as db:
        db.execute("BEGIN")
        for original in slots:
            slot = dict(original)
            name, topic = slot["platform"], slot["topic"]
            row = prior.get(name, {})
            if row.get("topic") != topic or row.get("tier") not in (1, 2, 3):
                row = dict(tier="周策略未分层", source="周策略")
            reason = ""
            if _pending(db, name):
                reason = "reconcile_required"
            elif _duplicate(db, config, name, topic):
                reason = "duplicate_draft" if name in DRAFTS else "duplicate_delivery"
            elif name == "zhihu" and not articles.zhihu_source_ready(config, topic):
                reason = "zhihu_evidence_required"
            if reason:
                replacement, source = (None, None) if reason == "reconcile_required" else pick(db, slot)
                if replacement:
                    slot, row = replacement, source
                    slot["replaced"] = reason
                else:
                    slot.update(blocked=True, reason=reason)
            if name in VIDEO_PLATFORMS:
                decision = _decide(config, name, slot["topic"], _copy(slot))
                if not slot.get("blocked"):
                    decisions[name] = decision
                slot["compute"], why = decision.compute, {"compute_reason": decision.reason}
            else:
                slot["compute"], why = "article", {}
            chosen.append(slot)
            shown.append(dict(platform=name, compute=slot["compute"], **why, topic=slot["topic"], tier=row["tier"], source=row["source"],
                              alternative="", **({"blocked": True, "reason": reason} if slot.get("blocked") else {})))
        for slot, row in zip(chosen, shown, strict=True):
            kept = accounts.within_budget(decisions).get(slot["platform"])
            if kept:
                slot["compute"] = row["compute"] = kept.compute
                row["compute_reason"] = kept.reason
        # Allocate primary choices before reserving backups. Protect scarce verifiable sources.
        order = sorted(range(len(chosen)), key=lambda i: chosen[i]["platform"] != "zhihu")
        for _ in range(2):
            for i in order:
                slot = chosen[i]
                if slot.get("blocked"):
                    continue
                alternative, _source = pick(db, slot)
                if alternative:
                    backups = slot.setdefault("fallbacks", [])
                    backups.append(alternative)
                    shown[i]["alternative"] = "；".join(s["topic"] for s in backups)
    return chosen, shown


def selection(config, plan, scope, day):
    try:
        return _choices(config, plan, scope, day)
    except (OSError, sqlite3.Error, RuntimeError) as exc:
        raise SelectionError("prior_draft_unverifiable") from exc


def _card_routes(config, card):
    """What each video account would need for this card. ``kuaishou_compute`` serves older hosts."""
    table = {name: compute(config, name, card["title"]) for name in VIDEO_PLATFORMS if not is_pet(name)}
    return dict(card, compute=table, kuaishou_compute=table["kuaishou"])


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
                slots=shown, options=[_card_routes(config, card) for card, _ in _cards(config, now)])


def resolve(config, plan, slots, scope, mode, plan_digest, overrides, *, started_on=None, repair=None, admission=True):
    """Only the approved private records supply actual titles and URLs to production."""
    now = datetime.now(CST)
    if plan_digest != _binding(plan, scope, mode, started_on or now.date(), slots):
        raise SelectionError("plan_changed")
    if any(s.get("reason") == "reconcile_required" for s in slots):
        raise SelectionError("reconcile_required")
    selected = set(repair) if repair and mode == "daily" else {s["platform"] for s in slots}
    if started_on is None:
        for slot in slots:
            if (slot.get("blocked") and slot["platform"] in selected
                    and not (mode == "daily" and slot["reason"] in DAILY_ISOLATED)
                    and slot["platform"] not in (overrides or {})):
                raise SelectionError(slot["reason"])
    if not overrides:
        return {}
    if not set(overrides) <= selected:
        raise SelectionError("invalid_account_overrides")
    versions = set(overrides.values())
    approved = {c["topic_version"]: (c["title"], tuple(urls), c["topic_version"])
                for c, urls in _cards(config, now, versions, admission=admission) if c["production_authorized"]}
    if versions != approved.keys():
        raise SelectionError("topic_not_authorized")
    if started_on is None:
        try:
            with closing(_read_db(config.db_path)) as db:
                for name, version in overrides.items():
                    if _duplicate(db, config, name, approved[version][0]):
                        raise SelectionError("duplicate_draft")
        except (sqlite3.Error, OSError) as exc:
            raise SelectionError("prior_draft_unverifiable") from exc
    return {name: approved[version] for name, version in overrides.items()}
