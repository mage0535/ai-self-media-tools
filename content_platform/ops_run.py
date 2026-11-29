"""Run-scoped operational evidence and direction-level topic safeguards."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _run_path(root: Path, date: str) -> Path:
    return root / "data" / "ops_runs" / str(date) / "run_manifest.json"


def _parse_date(value: str) -> datetime:
    return datetime.strptime(str(value), "%Y%m%d")


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def create_run(root: Path, date: str, lookback_days: int = 7) -> dict:
    """Create or return a date-scoped run manifest without replacing evidence."""
    path = _run_path(Path(root), date)
    if path.is_file():
        return _read(path)
    manifest = {
        "version": 1,
        "date": str(date),
        "initialized_at": _utc_now(),
        "lookback_days": int(lookback_days),
        "direction_register": [],
        "assets": [],
        "quality_gate_result": {},
        "exceptions": [],
    }
    _write(path, manifest)
    return manifest


def _normalized_direction(topic: str, direction: str) -> str:
    explicit = re.sub(r"[^a-z0-9_\-]+", "_", str(direction or "").casefold()).strip("_")
    if explicit:
        return explicit
    text = str(topic or "").casefold()
    domains = {
        "code_review": ("code review", "review bot", "代码审查", "代码评审"),
        "unit_testing": ("unit test", "testing", "测试", "单元测试"),
        "prompt_engineering": ("prompt", "提示词"),
        "agent_workflow": ("ai agent", "agent workflow", "智能体", "工作流"),
        "video_creation": ("video", "shorts", "剪辑", "视频"),
        "spreadsheet_cleanup": ("spreadsheet", "excel", "表格"),
    }
    for name, words in domains.items():
        if any(word in text for word in words):
            return name
    return re.sub(r"\s+", " ", text).strip()[:80]


def _recent_records(root: Path, date: str, lookback_days: int, *, include_date: bool = False) -> list[dict]:
    cutoff = _parse_date(date).date().toordinal() - lookback_days
    records: list[dict] = []
    for path in (Path(root) / "data" / "ops_runs").glob("*/run_manifest.json"):
        try:
            manifest = _read(path)
            run_date = str(manifest.get("date") or path.parent.name)
            if _parse_date(run_date).date().toordinal() < cutoff:
                continue
            for item in manifest.get("direction_register", []):
                if isinstance(item, dict):
                    records.append({**item, "_run_date": run_date} if include_date else item)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    return records


def record_topic(
    root: Path,
    date: str,
    platform: str,
    topic: str,
    *,
    direction: str = "",
    follow_up_to: str = "",
    difference_angle: str = "",
    recap_reason: str = "",
    require_trend_evidence: bool = False,
    job_id: str = "",
    allow_same_platform_retry: bool = False,
) -> dict:
    """Record one choice, blocking same-direction reuse unless it is documented."""
    root = Path(root)
    manifest = create_run(root, date)
    normalized = _normalized_direction(topic, direction)
    target_day = _parse_date(date).date()
    recent = _recent_records(root, date, int(manifest["lookback_days"]), include_date=True)
    conflicts = [
        {k: v for k, v in item.items() if k != "_run_date"}
        for item in recent
        if str(item.get("direction") or "") == normalized
        and not (
            allow_same_platform_retry
            and item.get("_run_date")
            and _parse_date(str(item.get("_run_date"))).date() == target_day
            and str(item.get("platform") or "").casefold() == str(platform).casefold()
        )
    ]
    documented_follow_up = bool(follow_up_to and difference_angle and recap_reason)
    failed_dimensions = [] if not conflicts or documented_follow_up else ["direction_already_selected"]

    # Fail-Closed: douyin_ai requires real 11-source trend matrix evidence on disk
    is_douyin_ai = str(platform).casefold().strip() in {"douyin_ai"}
    trend_enforced = os.environ.get("OPS_RUN_BYPASS_TREND_CHECK") != "1"
    if (require_trend_evidence or is_douyin_ai) and trend_enforced:
        matrix_ops = Path(root) / "data" / "ops_runs" / str(date) / "11sources_matrix.json"
        matrix_local = Path(root) / "data" / "local_ops_douyin" / f"platform_source_matrix_{date}.json"
        if not matrix_ops.is_file() and not matrix_local.is_file():
            failed_dimensions.append("missing_11sources_trend_evidence")

    record = {
        "platform": str(platform),
        "topic": str(topic),
        "direction": normalized,
        "follow_up_to": str(follow_up_to),
        "difference_angle": str(difference_angle),
        "recap_reason": str(recap_reason),
        "recorded_at": _utc_now(),
        **({"job_id": str(job_id)} if job_id else {}),
    }
    accepted = not failed_dimensions
    if accepted:
        if allow_same_platform_retry:
            existing_idx = next(
                (
                    i
                    for i, item in enumerate(manifest.get("direction_register") or [])
                    if isinstance(item, dict)
                    and str(item.get("platform") or "").casefold() == str(platform).casefold()
                    and str(item.get("direction") or "") == normalized
                ),
                None,
            )
            if existing_idx is not None:
                manifest["direction_register"][existing_idx] = record
            else:
                manifest["direction_register"].append(record)
        else:
            manifest["direction_register"].append(record)
        _write(_run_path(root, date), manifest)
    return {
        "accepted": accepted,
        "date": str(date),
        "initialized_at": str(manifest.get("initialized_at") or ""),
        "record": record,
        "conflicts": conflicts,
        "failed_dimensions": failed_dimensions,
        "manifest_path": str(_run_path(root, date)),
    }


def direction_register_issues(root: Path, date: str) -> list[dict]:
    """Report manually edited or legacy manifests that bypassed topic recording."""
    path = _run_path(Path(root), date)
    if not path.is_file():
        return []
    try:
        records = _read(path).get("direction_register") or []
    except (OSError, json.JSONDecodeError):
        return [{"failed_dimensions": ["direction_register_invalid"]}]
    grouped: dict[str, list[dict]] = {}
    for record in records:
        if isinstance(record, dict) and str(record.get("direction") or ""):
            grouped.setdefault(str(record["direction"]), []).append(record)
    issues = []
    for direction, entries in grouped.items():
        unresolved = [item for item in entries[1:] if not (item.get("follow_up_to") and item.get("difference_angle") and item.get("recap_reason"))]
        if unresolved:
            issues.append(
                {
                    "failed_dimensions": ["direction_register_duplicate"],
                    "direction": direction,
                    "platforms": [str(item.get("platform") or "") for item in entries],
                }
            )
    return issues
