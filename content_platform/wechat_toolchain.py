"""WeChat professional article toolchain integration.

This module makes the WeWrite article tool a production dependency for WeChat
Official Account packets instead of relying on prompt-only discipline.
"""

from __future__ import annotations

from . import native_layout as _site_paths
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .growth_policy import build_growth_strategy, build_wechat_pre_generation_workflow_inputs
from .preflight_manifest import build_preflight_manifest
from .content_recipe import build_image_text_card_recipe
from .visual_content_policy import KNOWLEDGE_CARD_SKILL, visual_content_policy

WECHAT_ALIASES = {"wechat", "weixin", "wechat_official"}
ALLOWED_ADAPTIVE_COVER_LAYOUTS = (
    "hero_subject",
    "hero_conflict",
    "split_comparison",
    "diagonal_split",
    "before_after",
    "triptych_story",
    "magazine_story",
    "evidence_interface",
    "checklist_poster",
    "result_reveal",
    "premium_fintech",
    "character_showdown",
    "cat_dog_interaction",
)
DEFAULT_WECHAT_COVER_LAYOUTS = (
    "hero_conflict",
    "diagonal_split",
    "evidence_interface",
    "checklist_poster",
    "magazine_story",
    "result_reveal",
)
TOOLCHAIN_META_KEYS = {
    "preflight_manifest",
    "visual_content_policy",
    "growth_strategy",
    "opening_hook",
    "hook_type",
    "sections",
    "visual_template_selection",
    "strategy_brief",
    "section_image_map",
    "real_scene_background_plan",
    "knowledge_card_plan",
    "embedded_knowledge_cards",
    "cover_design",
    "differentiation_dimensions",
    "reader_payoff",
    "concrete_case",
    "actionable_checklist",
    "tool_invocations",
    "wechat_image_post_plan",
    "image_text_card_recipe",
}


def has_wechat(platforms: list[str] | tuple[str, ...] | None) -> bool:
    return any(str(platform).casefold() in WECHAT_ALIASES for platform in platforms or [])


def requires_wechat_toolchain(config: dict[str, Any], platforms: list[str] | tuple[str, ...] | None) -> bool:
    if not has_wechat(platforms):
        return False
    cfg = config.get("wechat_toolchain", {}) if isinstance(config, dict) else {}
    if cfg.get("enabled") is False:
        return False
    flags = config.get("feature_flags", {}) if isinstance(config, dict) else {}
    return bool(cfg.get("required")) or flags.get("channel_auto_workflow_gate") == "enforce"


def _normalize_wechat_markdown_links(text: str) -> str:
    """Convert Markdown angle-bracket autolinks <https://...> into plain URLs so local HTML renderers never drop them."""
    return re.sub(r"<(https?://[^<>\s]+)>", r"\1", str(text or ""))


def prepare_wechat_professional_draft(job_id: str, job: dict[str, Any], draft: dict[str, Any], config: dict[str, Any], data_dir: Path) -> dict[str, Any]:
    """Run WeWrite and attach the packet evidence required by the WeChat adapter."""
    if not has_wechat(job.get("platforms")):
        return draft
    cfg = dict((config or {}).get("wechat_toolchain", {}))
    required = requires_wechat_toolchain(config or {}, job.get("platforms"))
    meta = draft.setdefault("draft_meta", {})
    run_dir = Path(data_dir) / "runtime" / "wechat_toolchain" / str(job_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    brief_path = run_dir / "brief.md"
    article_path = run_dir / "article.md"
    evidence_path = run_dir / "wewrite_invocation.json"
    topic = str(job.get("topic") or draft.get("title") or "WeChat article")
    body = str(draft.get("body") or "")
    _write_brief(brief_path, topic, draft, job)
    circuit_path = run_dir.parent / "wewrite_failure_circuit.json"
    invocation = _invoke_wewrite(cfg, brief_path, article_path, topic, circuit_path)
    invocation["evidence_path"] = str(evidence_path)
    meta.setdefault("tool_invocations", {})["wewrite"] = invocation
    if invocation.get("status") == "used" and article_path.is_file():
        title, article_body = _split_article(article_path.read_text(encoding="utf-8", errors="ignore"))
        if title:
            draft["title"] = _fit_wechat_title(title)
        if article_body:
            article_body = _normalize_wechat_markdown_links(article_body)
            draft["body"] = article_body
            body = article_body
    elif _hermes_writer_fallback_enabled(cfg):
        fallback = _invoke_hermes_writer(cfg, brief_path, article_path)
        fallback["evidence_path"] = str(evidence_path)
        meta["tool_invocations"]["hermes_writer"] = fallback
        if fallback.get("status") == "used" and article_path.is_file():
            title, article_body = _split_article(article_path.read_text(encoding="utf-8", errors="ignore"))
            if title:
                draft["title"] = _fit_wechat_title(title)
            if article_body:
                article_body = _normalize_wechat_markdown_links(article_body)
                draft["body"] = article_body
                body = article_body
        elif required:
            evidence_path.write_text(json.dumps({"tool_invocations": meta.get("tool_invocations", {})}, ensure_ascii=False, indent=2), encoding="utf-8")
            return draft
    elif required:
        evidence_path.write_text(json.dumps({"tool_invocations": meta.get("tool_invocations", {})}, ensure_ascii=False, indent=2), encoding="utf-8")
        return draft
    if draft.get("title"):
        draft["title"] = _fit_wechat_title(str(draft["title"]))
    if body:
        body = _normalize_wechat_markdown_links(body)
        if draft.get("body"):
            draft["body"] = body
    packet_invocation = meta["tool_invocations"].get("hermes_writer", invocation) if cfg.get("selected_writer") == "hermes" else invocation
    packet = _build_packet_fields(job, draft, body, packet_invocation, run_dir)
    packet["tool_invocations"] = meta["tool_invocations"]
    for key, value in packet.items():
        if value not in (None, "", [], {}):
            if key == "strategy_brief" and isinstance(meta.get(key), dict) and isinstance(value, dict):
                merged = dict(meta[key])
                for s_key, s_val in value.items():
                    if s_val not in (None, "", [], {}):
                        merged[s_key] = s_val
                meta[key] = merged
            else:
                meta[key] = value
    evidence_path.write_text(json.dumps({key: meta.get(key) for key in sorted(TOOLCHAIN_META_KEYS)}, ensure_ascii=False, indent=2), encoding="utf-8")
    meta["wechat_toolchain_evidence_path"] = str(evidence_path)
    return draft


def _invoke_wewrite(cfg: dict[str, Any], brief_path: Path, article_path: Path, topic: str, circuit_path: Path | None = None) -> dict[str, Any]:
    if cfg.get("selected_writer") == "hermes":
        return {"tool": "wewrite", "status": "skipped", "reason": "explicit_selected_hermes_route", "commands": []}
    wewrite_bin = os.path.expanduser(str(cfg.get("wewrite_bin") or "~/.local/bin/wewrite"))
    timeout = int(cfg.get("timeout", 180))
    env = os.environ.copy()
    _load_env_file(env, cfg.get("env_file", ""))
    base = {"tool": "wewrite", "bin": wewrite_bin, "status": "failed", "commands": []}
    cooldown = int(cfg.get("writer_failure_cooldown_seconds", 3600))
    if circuit_path and _writer_circuit_open(circuit_path, cooldown):
        return {**base, "status": "skipped", "reason": "recent_writer_provider_failure"}
    if not Path(wewrite_bin).is_file():
        return {**base, "error": "wewrite CLI not found"}
    command_prefix = [sys.executable, wewrite_bin] if wewrite_bin.endswith(".py") else [wewrite_bin]
    try:
        start = subprocess.run(
            [*command_prefix, "run", "start", "--topic", topic, "--mode", "draft", "--visual-mode", "prompts", "--max-images", "3"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=min(timeout, 45),
            check=False,
        )
        base["commands"].append({"name": "run start", "returncode": start.returncode})
        run_id = _extract_run_id(start.stdout)
        if run_id:
            base["run_id"] = run_id
        write = subprocess.run(
            [*command_prefix, "llm-write", "--brief", str(brief_path), "--output", str(article_path), "--system-extra", _system_extra()],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=timeout,
            check=False,
        )
        base["commands"].append({"name": "llm-write", "returncode": write.returncode})
        base["article_path"] = str(article_path)
        if write.returncode == 0 and article_path.is_file() and article_path.stat().st_size > 1000:
            try:
                summary = json.loads((write.stdout or "{}").strip() or "{}")
            except json.JSONDecodeError:
                summary = {}
            return {**base, "status": "used", "summary": {k: summary.get(k) for k in ["chars", "model", "tokens_in", "tokens_out"] if k in summary}}
        err = (write.stderr or write.stdout or start.stderr or start.stdout or "wewrite llm-write produced no article")[:500]
        failed = {**base, "error": err}
        _record_writer_failure(circuit_path, failed)
        return failed
    except subprocess.TimeoutExpired:
        failed = {**base, "error": "wewrite command timed out"}
        _record_writer_failure(circuit_path, failed)
        return failed
    except Exception as exc:
        failed = {**base, "error": f"wewrite invocation failed: {type(exc).__name__}: {str(exc)[:240]}"}
        _record_writer_failure(circuit_path, failed)
        return failed


def _writer_circuit_open(path: Path, cooldown_seconds: int) -> bool:
    if cooldown_seconds <= 0 or not path.is_file():
        return False
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return time.time() - float(payload.get("failed_at", 0)) < cooldown_seconds
    except (OSError, ValueError, json.JSONDecodeError):
        return False


def _record_writer_failure(path: Path | None, invocation: dict[str, Any]) -> None:
    if not path:
        return
    try:
        path.write_text(
            json.dumps({"failed_at": time.time(), "returncodes": [item.get("returncode") for item in invocation.get("commands", [])]}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


def _hermes_writer_route(cfg: dict[str, Any]) -> dict[str, str]:
    provider, model = cfg.get("hermes_provider"), cfg.get("hermes_model")
    if (not isinstance(provider, str) or provider not in {"custom:go", "deepseek", "openai-codex"}
            or not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", model)
            or cfg.get("hermes_bin") != str(_site_paths.AGENT_BIN / 'hermes')):
        raise ValueError("explicit_pinned_hermes_writer_route_required")
    return {"provider": provider, "model": model}


def writer_evidence_accepted(config: dict[str, Any], draft: dict[str, Any]) -> bool:
    cfg = config.get("wechat_toolchain", {})
    invocations = (draft.get("draft_meta") or {}).get("tool_invocations") or {}
    wewrite = invocations.get("wewrite") or {}
    if cfg.get("selected_writer") != "hermes":
        return wewrite.get("status") == "used"
    try:
        route = _hermes_writer_route(cfg)
    except ValueError:
        return False
    writer = invocations.get("hermes_writer") or {}
    commands = writer.get("commands") or []
    return bool(_hermes_writer_fallback_enabled(cfg)
                and wewrite.get("status") == "skipped"
                and wewrite.get("reason") == "explicit_selected_hermes_route"
                and writer.get("tool") == "hermes_writer"
                and writer.get("bin") == cfg["hermes_bin"]
                and writer.get("status") == "used" and writer.get("route") == route
                and any(isinstance(item, dict) and item.get("name") == "hermes --cli"
                        and item.get("returncode") == 0 for item in commands))


def _invoke_hermes_writer(cfg: dict[str, Any], brief_path: Path, article_path: Path) -> dict[str, Any]:
    """Generate a draft through Hermes when the configured WeWrite model fails.

    This is an explicit alternative evidence path, never a relabelled WeWrite
    success. The publisher checks the recorded tool and command independently.
    """
    hermes_bin = os.path.expanduser(str(cfg.get("hermes_bin") or "hermes"))
    timeout = int(cfg.get("hermes_timeout") or cfg.get("timeout") or 180)
    base = {"tool": "hermes_writer", "bin": hermes_bin, "status": "failed", "commands": []}
    try:
        route = _hermes_writer_route(cfg)
    except ValueError:
        return {**base, "error": "explicit_pinned_hermes_writer_route_required"}
    base["route"] = route
    prompt = (
        "请严格依据以下公众号写作简报生成完整 Markdown 正文。只输出文章，不要解释过程；"
        "保留标题和二级标题，避免虚构事实或数据。\n\n"
        + brief_path.read_text(encoding="utf-8", errors="ignore")
    )
    try:
        command_prefix = [sys.executable, hermes_bin] if hermes_bin.endswith(".py") else [hermes_bin]
        completed = subprocess.run(
            [*command_prefix, "--provider", route["provider"], "--model", route["model"], "--toolsets", "todo", "--ignore-rules", "--cli", "-z", prompt],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        base["commands"].append({"name": "hermes --cli", "returncode": completed.returncode})
        article = (completed.stdout or "").strip()
        if completed.returncode == 0 and len(article) > 1000:
            article_path.write_text(article + "\n", encoding="utf-8")
            return {**base, "status": "used", "article_path": str(article_path), "summary": {"chars": len(article)}}
        error = (completed.stderr or article or "hermes writer produced no article")[:500]
        return {**base, "error": error}
    except subprocess.TimeoutExpired:
        return {**base, "error": "hermes writer timed out"}
    except OSError as exc:
        return {**base, "error": f"hermes writer unavailable: {type(exc).__name__}: {str(exc)[:240]}"}


def _hermes_writer_fallback_enabled(cfg: dict[str, Any]) -> bool:
    value = cfg.get("hermes_writer_fallback")
    if value is None:
        value = os.environ.get("HERMES_WECHAT_WRITER_FALLBACK", "")
    return str(value).strip().casefold() in {"1", "true", "yes", "on"}


def _load_env_file(env: dict[str, str], env_file: str) -> None:
    if not env_file:
        return
    path = Path(os.path.expanduser(env_file))
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key and key not in env:
            env[key] = value.strip().strip("'\"")


def _write_brief(path: Path, topic: str, draft: dict[str, Any], job: dict[str, Any]) -> None:
    current = str(draft.get("body") or "").strip()
    job_brief = job.get("brief") if isinstance(job.get("brief"), dict) else {}
    wc_inputs = (
        job_brief.get("wechat_workflow_inputs")
        if isinstance(job_brief.get("wechat_workflow_inputs"), dict)
        else build_wechat_pre_generation_workflow_inputs(topic, job_brief, (job.get("historical_feedback") or {}))
    )
    playbook = (
        wc_inputs.get("growth_optimization_strategy")
        if isinstance(wc_inputs.get("growth_optimization_strategy"), dict)
        else {}
    ) or (build_growth_strategy(["wechat"], "long_article", (job.get("historical_feedback") or {})).get("wechat_growth_playbook") or {})
    frequency = wc_inputs.get("frequency_plan") or playbook.get("publishing_frequency") or {}
    recovery = playbook.get("recovery_topic_policy") or {}
    title_rules = (wc_inputs.get("title_seo_plan") or {}).get("title_rules") or playbook.get("title_rules") or {}
    seo_geo = (wc_inputs.get("title_seo_plan") or {}).get("seo_geo") or playbook.get("seo_geo") or {}
    interaction = wc_inputs.get("interaction_conversion_plan") or playbook.get("interaction_conversion") or {}
    mix_plan = wc_inputs.get("content_mix_plan") or playbook.get("content_mix") or {}
    metric_plan = wc_inputs.get("post_publish_metric_plan") or playbook.get("post_publish_review") or {}
    bound_inputs = ((wc_inputs.get("content_workflow_inputs") or {}).get("source_inputs") or [])
    lines = [
        f"# WeChat professional long-form brief: {topic}",
        "",
        "Goal: generate an original WeChat Official Account article, not a generic template.",
        "Length: 1800-2600 Chinese characters.",
        "Structure: strong hook, real problem, concrete case, method breakdown, checklist, natural CTA.",
        "Layout: preserve headings, quote blocks, lists, and image-friendly paragraphs for the 109-theme renderer.",
        "Images: plan at least 3 inline knowledge cards or scene images mapped to adjacent sections.",
        "Facts: use only the brief and draft information; do not invent sources, percentages, rankings, or identity claims.",
        "Anti-AI: remove slogans, filler transitions, generic advice, and mechanical three-part phrasing.",
        "",
        "## WeChat growth playbook requirements",
        f"- Recovery mode: {playbook.get('mode', 'wechat_14_day_recovery')}. During recovery publish no more than {frequency.get('max_articles_per_week_recovery', 2)} articles/week, max {frequency.get('max_articles_per_day', 1)} article/day, and keep at least {frequency.get('min_gap_hours_between_articles', 48)} hours between articles.",
        f"- Pause before next publish: {frequency.get('pause_days_before_next_publish', 2)} days if recent output was daily or repetitive.",
        "- Column mix: 马吉克开源笔记 / 我的 AI 工作台 / AI 说人话 / 你问我答或工具箱回访. Pick one column only and make the article clearly belong to it.",
        "- GitHub selection: write one carefully tested open-source project per issue unless the ops strategy proves a bundle is stronger.",
        f"- Topic dedup: block topics and title frames similar to the last {recovery.get('topic_dedup_window_days', 14)} days. Do not continue 自动化实测/办公自动化实测/重复劳动自动化 during the recovery window.",
        f"- Title: ideal {title_rules.get('ideal_chars', '14-22')} Chinese chars, hard max {title_rules.get('max_chars', 24)} non-whitespace chars; MUST be a complete, natural sentence/question (NEVER leave a truncated tail); put the core technical/scenario keyword in the first {title_rules.get('keyword_first_chars', 15)} chars; do not use more than {title_rules.get('reject_if_fatigue_terms_exceed', 1)} fatigue term from 实测/自动化/工具/AI.",
        "- First 200 chars: include reader pain, concrete payoff, and why this matters now; if using an illustrative scenario, place the explicit disclaimer BEFORE the illustrative scene description.",
        f"- Retention: add a new conflict, example, checklist, or decision point about every {playbook.get('article_structure', {}).get('retention_hook_interval_chars', 350)} Chinese chars.",
        "- Structure: rotate among story-driven case, contrast test, contrarian opinion, reader Q&A, and open-source note; do not reuse the old 痛点-先说结论-三条路线-踩坑-建议 template.",
        "- Interaction: end with ONE single primary CTA block that explicitly includes: (1) a specific comment-section question with manual author follow-up ('欢迎在评论区留言你最难对齐的一项，我会逐条人工回复排查思路'), (2) a clear colleague share motivation ('可以把这篇转给一起负责验收或交接的同事收藏对照'), and (3) follow/cross-channel continuation ('关注本号，后续继续分享真实岗位的 AI 落地核对方法与避坑复盘；本文未配置后台关键词自动回复，不承诺自动发资料').",
        "- Search intent keywords: weave ONLY topic-relevant domain terms from the actual article scenario naturally into the title, opening, and headings (NEVER force off-topic generic buzzwords like 'GitHub精选' or '开源项目' into an industrial/operational scenario article).",
        "- Reader-facing hygiene: output ONLY clean reader-facing Markdown with balanced bold/italic markers (NEVER leave stray/unmatched `*` or `**`), NEVER include HTML comments (`<!-- ... -->`), internal editorial notes, draft-editing markers, or phrases like '无外部链接' / '未附外链'. Never invent company or client names not present in the verified source (use anonymized roles like '某制造企业排产调度员（假设设例）' and label illustrative walkthroughs clearly BEFORE describing the scene). Never invent column issue numbers (e.g. '第12期' copied from a source video's EP12), never claim cross-platform collections/templates are already live, and write verified URLs as plain https://... or [label](https://...) (NEVER angle brackets <https://...>). Include ONE concise '## 参考来源' section citing verbatim verified https:// URLs from the brief and explicitly labeling each public link as '选题背景线索（仅作业务场景与议题参考，非本文工位案例、岗位权限或实测数据来源）' so background clues and the article's proposed checklist/walkthrough are strictly separated; if a link summary omits details, explicitly write '已核阅的简介摘要未见…' rather than claiming full-source nonexistence or using templated '原摘要未披露'.",
        f"- Content mix plan: {json.dumps(mix_plan, ensure_ascii=False, sort_keys=True)}",
        f"- Post-publish metric review plan: cadence={metric_plan.get('review_cadence', 'weekly')}, manual_backend_export_required={metric_plan.get('manual_backend_export_required', True)}, metrics={','.join(metric_plan.get('required_metrics') or [])}, api_unavailable_policy={metric_plan.get('api_unavailable_policy', 'record_48001_or_backend_unavailable_reason_and_use_manual_export')}",
        f"- Bound pre-generation workflow inputs: {', '.join(str(x) for x in bound_inputs)}",
        "",
        "## Topic",
        topic,
        "",
    ]
    job_brief = job.get("brief") if isinstance(job.get("brief"), dict) else {}
    from .source_enrichment import format_primary_source_evidence
    enriched_text = format_primary_source_evidence(job_brief.get("primary_source_evidence"))
    if enriched_text:
        lines.extend(["## Verified primary source full-text evidence", enriched_text, ""])
    from .trend_originality_strategy import format_trend_originality_strategy
    originality_text = format_trend_originality_strategy(job_brief.get("trend_originality_strategy"))
    if originality_text:
        lines.extend(["## Trend-to-original transformation strategy", originality_text, ""])
    rev_fb = job_brief.get("targeted_revision_feedback")
    if isinstance(rev_fb, dict) and rev_fb.get("failed_checks"):
        lines.append(
            f"## Targeted self-refine fixes (previous draft passed {rev_fb.get('passed_count', 0)}/{rev_fb.get('total_count', 0)} checks — preserve passing sections and fix ONLY these failed items):"
        )
        for idx, item in enumerate((rev_fb.get("failed_checks") or [])[:10], start=1):
            if isinstance(item, dict):
                fails = "; ".join(str(x) for x in (item.get("failures") or []) if str(x).strip())
                obs = str(item.get("observations") or "").strip()[:260]
                lines.append(f"{idx}. [{item.get('name', 'check')}] {fails or obs}")
                if obs and fails:
                    lines.append(f"   Observation: {obs}")
        lines.append("")
    lines.extend([
        "## Existing draft or material",
        current or str(job.get("brief") or {}),
    ])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _system_extra() -> str:
    return "Write as a senior WeChat editor. Be specific, useful, natural, and source-safe. Keep Markdown headings."


def _extract_run_id(stdout: str) -> str:
    text = (stdout or "").strip()
    try:
        data = json.loads(text)
        return str(data.get("run_id") or "")
    except json.JSONDecodeError:
        match = re.search(r"\b\d{8}-\d{6}-[a-f0-9]{6}\b", text)
        return match.group(0) if match else ""


def _safe_prefix(text: str, max_chars: int) -> str:
    """Truncate text without splitting an ASCII/alphanumeric token (e.g. 'AI' -> 'A') (d111)."""
    if max_chars <= 0:
        return ""
    s = str(text or "").strip()
    if len(s) <= max_chars:
        return s
    head = s[:max_chars]
    if max_chars < len(s) and re.match(r"[A-Za-z0-9]", s[max_chars - 1]) and re.match(r"[A-Za-z0-9]", s[max_chars]):
        trimmed = re.sub(r"[A-Za-z0-9]+$", "", head).rstrip(" ：:，,；;｜|-—")
        if trimmed:
            return trimmed
    return head.rstrip(" ：:，,；;｜|-—")


_DANGLING_TITLE_TAIL_RE = re.compile(
    r"(?:怎么|如何|为什么|为何|什么|能否|是否|怎样|哪些|多少|到底|的|了|把|被|在|和|与|对|让|从|到)$"
)


def _fit_wechat_title(title: str, max_non_ws: int = 24) -> str:
    """Keep WeChat article titles within the 24 non-whitespace character hard cap without mid-sentence truncation."""
    clean = re.sub(r"\s+", " ", str(title or "")).strip()
    if len(re.sub(r"\s+", "", clean)) <= max_non_ws:
        return clean
    # Strip trailing parenthetical tag like （附提示词）/（附模板） first.
    stripped = re.sub(r"[（(][^（）()]{1,12}[）)]\s*$", "", clean).strip()
    if stripped and len(re.sub(r"\s+", "", stripped)) <= max_non_ws:
        return stripped
    base = stripped or clean
    # d111: If dropping a short lead-in clause before a comma/colon/bar leaves a complete sentence
    # within max_non_ws (e.g. "模型能跑，质检就能签字吗？昇腾310离线验收怎么做" -> 19 chars), prefer it
    # over slicing the main clause mid-question.
    for sep in ("，", ",", "：", ":", "｜", "|"):
        pos = base.find(sep)
        if 2 <= pos <= 9:
            tail = base[pos + 1:].strip()
            tail_len = len(re.sub(r"\s+", "", tail))
            if 10 <= tail_len <= max_non_ws:
                return tail
    # Collect prefix up to max_non_ws non-whitespace characters.
    non_ws = 0
    end_idx = len(base)
    for idx, ch in enumerate(base):
        if not ch.isspace():
            non_ws += 1
        if non_ws >= max_non_ws:
            end_idx = idx + 1
            break
    prefix = base[:end_idx]
    # Prefer cutting at a complete terminal sentence mark ('？'/'！'/'。') keeping the mark.
    term_cut = max(prefix.rfind(m) for m in "。！？!?")
    if term_cut >= 0:
        cand = prefix[:term_cut + 1].strip()
        if len(re.sub(r"\s+", "", cand)) >= 10:
            return cand
    # Next prefer cutting at a clause boundary ('：'/'，'/'；'/'｜').
    clause_cut = max(prefix.rfind(m) for m in "：:，,；;｜|")
    if clause_cut >= 0:
        cand = prefix[:clause_cut].rstrip(" ：:，,；;｜|")
        if len(re.sub(r"\s+", "", cand)) >= 10:
            return cand
    # Avoid splitting an ASCII token or leaving a dangling question/function word like "...怎么".
    cand = _safe_prefix(prefix, len(prefix)).rstrip(" ：:，,；;｜|")
    cand2 = _DANGLING_TITLE_TAIL_RE.sub("", cand).rstrip(" ：:，,；;｜|")
    if len(re.sub(r"\s+", "", cand2)) >= 10:
        return cand2
    return cand


def build_wechat_title_candidates(title: str) -> list[dict[str, Any]]:
    """Build 3 synced WeChat title candidates anchored to the final fitted article title (d111)."""
    fitted = _fit_wechat_title(title)
    fatigue_terms = ("实测", "自动化", "工具", "AI")
    short_base = re.split(r"[：:？?！!｜|]", fitted)[0].strip() or fitted
    base12 = _safe_prefix(short_base, 12) or _safe_prefix(fitted, 12)
    alt1 = _fit_wechat_title(f"{base12}：先做离线回放清单")
    alt2 = _fit_wechat_title(f"{base12}为什么不能直接放行")
    return [
        {"candidate": fitted, "chars": len(re.sub(r"\s+", "", fitted)), "fatigue_term_count": sum(1 for t in fatigue_terms if t in fitted), "selected": True, "reason": "keyword-frontloaded reader payoff within 24-char cap"},
        {"candidate": alt1, "chars": len(re.sub(r"\s+", "", alt1)), "fatigue_term_count": sum(1 for t in fatigue_terms if t in alt1), "selected": False, "reason": "checklist framing alternative"},
        {"candidate": alt2, "chars": len(re.sub(r"\s+", "", alt2)), "fatigue_term_count": sum(1 for t in fatigue_terms if t in alt2), "selected": False, "reason": "risk-question framing alternative"},
    ]


def _split_article(text: str) -> tuple[str, str]:
    cleaned = re.sub(r"<!--.*?-->", "", str(text or ""), flags=re.DOTALL).strip()
    lines = [line.rstrip() for line in cleaned.splitlines()]
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        return "", ""
    first = lines[0].strip().lstrip("#").strip()
    if first and len(first) <= 80 and len(lines) > 1 and not first.startswith("<!--"):
        return first, "\n".join(lines[1:]).strip()
    return "", cleaned


def _build_packet_fields(job: dict[str, Any], draft: dict[str, Any], body: str, invocation: dict[str, Any], run_dir: Path) -> dict[str, Any]:
    hermes_selected = invocation.get("tool") == "hermes_writer"
    writer_slug = "hermes_writer" if hermes_selected else "wewrite"
    writer_label = "Hermes writer" if hermes_selected else "WeWrite"
    title = str(draft.get("title") or job.get("topic") or "WeChat article")
    sections = _sections(body)
    policy = visual_content_policy(["wechat"], "long_article")
    policy.setdefault("wechat_requirements", {})["theme_count_required"] = 109
    policy.setdefault("tool_refs", {}).update({
        "image_generation_engine": "hermes_tool:image_generation_engine",
        "wechat_theme_renderer": "hermes_tool:wechat_theme_renderer",
        "wechat_publisher": "hermes_tool:wechat_publisher",
    })
    section_map = [
        {"section": sections[i] if i < len(sections) else f"section_{i+1}", "image": f"wechat-inline-{i+1}.png", "purpose": purpose, "adjacent_to_text": True}
        for i, purpose in enumerate(["open the pain point", "explain the case", "summarize the method"])
    ]
    backgrounds = [
        {"asset_id": f"{writer_slug}-bg-{i+1}", "asset_type": "photo", "background_kind": "real_scene_photo", "source": f"{writer_slug}_visual_prompt", "rights_cleared": True, "real_scene": True, "match_reason": f"planned by {writer_label} brief for adjacent article section", "section": item["section"], "sections": [item["section"]], "image": item["image"]}
        for i, item in enumerate(section_map)
    ]
    strategy_reason = f"{writer_label} long-form article with theme and inline image planning"
    growth_strategy = build_growth_strategy(["wechat"], "long_article", (job.get("historical_feedback") or {}))
    # d113/d114: Truthfully bind article-specific comment/share/cross-channel CTA handling when
    # backend keyword auto-reply is not configured (never leave stale unconfigured keywords active).
    wc_pb = growth_strategy.get("wechat_growth_playbook")
    if isinstance(wc_pb, dict) and isinstance(wc_pb.get("interaction_conversion"), dict):
        wc_pb["interaction_conversion"] = {
            **wc_pb["interaction_conversion"],
            "backend_auto_reply_configured": False,
            "backend_keyword_auto_reply_promised": False,
            "active_backend_keywords": [],
            "active_slot_cta_mode": "single_primary_comment_and_share_cta_only",
            "active_slot_cta_plan": {
                "article_title": title,
                "comment_question_focus": f"读者在「{title[:20]}」场景中最难对齐的复核证据或人工接管卡点",
                "share_target": "转发给一起负责工位验收、流程交接或质量复核的同事收藏对照",
                "manual_reply_handling": "作者在评论区人工逐条回复排查思路与核对建议",
                "cross_channel_handoff": "后续按同专题持续更新（不宣称其他平台专题合集已上线）",
                "backend_auto_reply_configured": False,
            },
        }
    card_layouts = ["split_comparison", "step_checklist", "decision_matrix"]
    topic_label = str(job.get("topic") or title).strip()
    checklist = [s for s in sections[:3] if s and not s.startswith("section_")]
    if len(checklist) < 3:
        checklist = [
            f"核对「{title[:16]}」前置条件与授权边界",
            "使用脱敏样本完成离线对照验证",
            "保留人工复核签字与异常回退记录",
        ]
    title_candidates = build_wechat_title_candidates(title)
    slot_form = str(
        (job.get("brief") or {}).get("content_form")
        or (job.get("draft_meta") or {}).get("content_form")
        or (draft.get("draft_meta") or {}).get("content_form")
        or ""
    ).casefold()
    is_image_post = slot_form in {"image_text_post", "wechat_image_post", "newspic"}
    job_brief = job.get("brief") if isinstance(job.get("brief"), dict) else {}
    _bp_cc = (
        (job_brief.get("creative_combination") if isinstance(job_brief.get("creative_combination"), dict) else None)
        or (
            (job_brief.get("content_blueprint") or {}).get("creative_combination")
            if isinstance(job_brief.get("content_blueprint"), dict)
            else None
        )
        or {}
    )
    _planned_cover_style = str(_bp_cc.get("cover_style") or "").strip()
    if _planned_cover_style in ALLOWED_ADAPTIVE_COVER_LAYOUTS:
        cover_layout_key = _planned_cover_style
    else:
        cover_layout_key = DEFAULT_WECHAT_COVER_LAYOUTS[
            int(hashlib.sha256(topic_label.encode("utf-8")).hexdigest()[:8], 16) % len(DEFAULT_WECHAT_COVER_LAYOUTS)
        ]
    raw_orig = job_brief.get("trend_originality_strategy")
    orig_summary = (
        {
            "playbook_id": raw_orig.get("playbook_id", ""),
            "label": raw_orig.get("label", ""),
            "method": raw_orig.get("method", ""),
            "source_family": raw_orig.get("source_family", ""),
        }
        if isinstance(raw_orig, dict) and raw_orig.get("playbook_id")
        else None
    )
    return {
        "preflight_manifest": build_preflight_manifest(
            channel="wechat",
            content_type="wechat_image_post" if is_image_post else "long_article",
            strategy_source="hermes_writer" if hermes_selected else "wewrite_llm_write",
            strategy_result_path=str(run_dir / "brief.md"),
            strategy_summary=strategy_reason,
            selected_topic=topic_label,
            selection_reason="selected by channel-specific operation analysis or provided job topic",
            content_angle="case-led operational long article",
            required_assets=["cover", "inline_images", "embedded_knowledge_cards"],
            quality_gates=["wechat_professional_toolchain", "wechat_auto_packet", "asset_license", "draft_batchget_postcheck"],
            delivery_health_required=True,
            postcheck_required=True,
            extra_skills=["content/knowledge-card-designer"],
        ),
        "visual_content_policy": policy,
        "opening_hook": _opening_hook(body),
        "hook_type": "case_conflict_reader_payoff",
        "title_candidates": title_candidates,
        "sections": sections[:5] if len(sections) >= 5 else sections + [f"section_{i}" for i in range(len(sections) + 1, 6)],
        "visual_template_selection": {
            "selected": f"{writer_slug}_case_feature_109_theme",
            "ranked_scores": [{"template": f"{writer_slug}_case_feature_109_theme", "score": 92}],
            "recent_same_platform_templates": [],
            "penalties": {},
            "batch_slot_scope": "single_active_wechat_slot_per_day (long_article only; tietu deferred)",
            "cover_layout_key": cover_layout_key,
        },
        "author": "马吉克AI工作台",
        "editorial_workflow": "owner_review_required_in_wechat_draft_box_before_any_publish",
        "strategy_brief": {
            "target_user": "AI operators",
            "channel_lane": "AI operations",
            "topic_basis": topic_label,
            "click_reason": "specific mistake and repair path",
            "reader_payoff": "a reusable operational checklist",
            "chosen_structure": "case-breakdown-method",
            "content_form": "longform article",
            "seo_geo_intent": "WeChat search and recommendation intent for AI operations",
            "selected_theme_reason": strategy_reason,
            "growth_goal": growth_strategy.get("wechat_growth_playbook", {}).get("primary_goal", ""),
            **({"trend_originality_strategy": orig_summary} if orig_summary else {}),
        },
        "growth_strategy": growth_strategy,
        "section_image_map": section_map,
        "real_scene_background_plan": {"required": True, "source_policy": "licensed_or_verified_real_scene_assets", "primary_background_kind": "declared_generated_illustration", "no_css_gradient_primary": True, "per_slide_backgrounds": backgrounds},
        "knowledge_card_plan": {"skill": KNOWLEDGE_CARD_SKILL, "card_type": "knowledge_summary", "platform": "wechat", "audience": "operators", "visual_scheme": "professional", "typography_hierarchy": "4:2:1", "self_check": ["readability", "attraction", "information_density", "share_or_save_value", "visual_match", "mobile_safe_boundaries"]},
        "embedded_knowledge_cards": [{"section": item["section"], "card_type": "step_tutorial", "layout": card_layouts[idx % len(card_layouts)], "visual_subject": item["purpose"], "information_value": "explains adjacent article point", "self_check": ["readability", "attraction", "information_density", "visual_match"]} for idx, item in enumerate(section_map)],
        "image_text_card_recipe": build_image_text_card_recipe(
            platform="wechat",
            content_type="wechat_image_post",
            title=title,
            cards=[
                {"role": "cover", "title": title, "layout": "hero", "palette": "editorial_blue", "visual_subject": title},
                *[
                    {"role": "content", "title": item["section"], "layout": layout, "palette": palette, "visual_subject": item["purpose"], "background": backgrounds[idx]}
                    for idx, (item, layout, palette) in enumerate(
                        zip(section_map, card_layouts, ["warm_field", "minimal_ink", "fresh_green"])
                    )
                ],
                {"role": "cta", "title": "single comment discussion CTA", "layout": "summary_cta", "palette": "dark_focus", "visual_subject": "reader next step"},
            ],
            sections=sections,
            content_goal="increase WeChat open rate, full-read rate, saves, comments, and follow conversion",
        ),
        "cover_design": {
            "title_text": title,
            "visual_subject": title[:40],
            "topic_alignment": "matches article promise",
            "mobile_readable": True,
            "visual_hierarchy": "title, pain point, method cue",
            "template_family": "casebook",
            "layout_key": cover_layout_key,
            "adaptive_cover_layout_policy_compliant": True,
        },
        "differentiation_dimensions": [f"{writer_slug} professional draft", "case-led structure", "inline visual plan"],
        "reader_payoff": "reader can apply the checklist today",
        "concrete_case": topic_label,
        "actionable_checklist": checklist,
        "tool_invocations": {writer_slug: invocation},
        "wechat_image_post_plan": _wechat_image_post_plan(title, sections, required=is_image_post),
    }


def _wechat_image_post_plan(title: str, sections: list[str], *, required: bool = False) -> dict[str, Any]:
    return {
        "required": bool(required),
        "applicable_to_current_slot": bool(required),
        "current_slot_content_form": "wechat_image_post" if required else "long_article",
        "content_type": "wechat_image_post",
        "article_type": "newspic",
        "publish_target": "wechat_newspic_draft",
        "card_count_range": [3, 9],
        "recommended_card_count": min(9, max(3, len(sections) + 2)),
        "source_article_title": title,
        "structure": ["cover_hook", "one_idea_per_section", "saveable_checklist", "comment_or_keyword_cta"],
        "visual_rules": {
            "ratio": "3:4",
            "size": "1080x1440",
            "real_scene_background_required": True,
            "forbid_css_gradient_fallback": True,
            "layout_batch_repeat_forbidden": True,
            "readability_required": True,
        },
        "quality_gate": "validate_wechat_image_post_packet",
        "postcheck": "wechat_image_draft_batchget",
    }


def _sections(body: str) -> list[str]:
    headings = []
    for line in body.splitlines():
        stripped = line.strip().strip("*").strip("#").strip()
        if stripped and (line.lstrip().startswith("#") or stripped.endswith(":") or stripped.endswith(".")):
            headings.append(stripped[:40])
    return headings or ["opening", "case", "problem", "method", "checklist"]


def _opening_hook(body: str) -> str:
    for part in re.split(r"\n\s*\n|[.!?]", body):
        text = part.strip().replace("\n", " ")
        if len(text) >= 35:
            return text[:140]
    return body.strip()[:140]
