"""Reduce blocked preparation results to stable reason codes and measured lengths."""

import re
from functools import wraps

from .playbooks import get_playbook


_DEPTH = ("word_count", "continuation_without_series_plan", "sections", "missing_code_table_or_checklist",
          "comparison_or_citation_missing", "missing_executable_example", "anti_slop")
_ARTICLE = ("enterprise_pii", "authenticity", "platform_compliance", "ai_compliance", "anti_slop",
            "plain_language", "native_editorial", "master_generation", "article_generation", "opening_hook")


def describe_failure(platform: str, result: dict) -> dict:
    """Allowlist codes. No article text, model feedback, supplier responses or paths."""
    result = result or {}
    if result.get("error") in ("duplicate_draft", "prior_draft_unverifiable", "reconcile_required",
                               "zhihu_evidence_required", "approved_topic_required", "checkpoint_invalid"):
        return {"error": result["error"]}
    reports = result.get("gates") or {}
    for name in ("master_draft", "wechat_md" if platform == "wechat" else platform):
        report = reports.get(name) if isinstance(reports, dict) else None
        if not isinstance(report, dict) or report.get("passed") is not False:
            continue
        gates = report.get("gates") or {}
        depth = gates.get("depth") or {}
        if depth.get("passed") is False:
            kinds = [v.get("kind") for v in depth.get("findings", ()) if isinstance(v, dict)]
            codes = [code for code in _DEPTH if code in kinds]
            # The progress protocol bounds an error code to 80 characters.
            issue = ":".join([name, *(codes[:2] or ["depth"])])
            info = {"error": issue if len(issue) <= 80 else name + ":" + codes[0]}
            if type(depth.get("chars")) is int:
                book = get_playbook("master" if name == "master_draft" else platform)
                info.update(body_chars=depth["chars"], min_chars=max(1500, book["min_chars"]),
                            max_chars=book["max_chars"])
            return info
        for gate in _ARTICLE:
            if gates.get(gate, {}).get("passed") is False:
                return {"error": name + ":" + gate}
    voice = result.get("tts_issue") or {}
    code = voice.get("error") if isinstance(voice, dict) else None
    if isinstance(code, str) and re.fullmatch(
            r"tts_(?:http_[45][0-9]{2}|no_audio|stream_timeout|connect_timeout|stream_failed|probe_failed|"
            r"probe_timeout|batch_timeout|concat_failed|unavailable|incomplete)", code):
        return {"error": code}
    error = result.get("error")
    if error in ("speech_failed", "narration:speech_duration_out_of_range",
                 "storyboard_invalid", "storyboard_failed", "no_valid_storyboard"):
        return {"error": error}
    if isinstance(error, str) and _STAGE_CODE.fullmatch(error):
        # The progress protocol bounds an error code to 80 characters. The full code is kept for the card.
        if len(error) <= 80:
            return {"error": error}
        return {"error": error[:80].rpartition(",")[0] or error[:80], "failure_code": error}
    return {"error": "content_gate_failed"}


_STAGES = ("visual_recipe", "storyboard", "demonstrations", "script", "narration", "music", "preflight",
           "workspace", "backgrounds", "keyframes", "motion", "poster", "render", "video_review")
# A stage plus a fixed code. A space, a slash, a URL or free model text can never match.
_STAGE_CODE = re.compile(rf"(?:{'|'.join(_STAGES)}):[A-Za-z0-9_:,;=+]{{3,260}}")

# Code prefix -> (what happened, what to do next, whether a retry of this account alone can fix it).
_ADVICE = (
    (("demonstrations", "example_"), "示例核验未通过 / A worked example failed its check",
     "只重做列出的场景，或换用备用选题 / Redo only the listed scenes, or use a backup topic", True),
    (("poster",), "封面未过审 / The cover was rejected",
     "从检查点续跑，只重画封面 / Resume from the checkpoint to redraw the cover only", True),
    (("narration", "speech_failed", "tts_"), "配音失败或时长不符 / Narration failed or ran too long or short",
     "重试该账号的配音 / Retry the narration for this account", True),
    (("storyboard", "no_valid_storyboard", "script"), "分镜或脚本未过审 / The storyboard or script was rejected",
     "换用备用选题 / Use a backup topic", True),
    (("render", "video_review", "failed:visual_verbal_sync", "remotion"), "成片或终审未通过 / The render or its final review failed",
     "从检查点续跑 / Resume from the checkpoint", True),
    (("keyframes", "motion", "gpu", "wan_motion_required"), "动态镜头不可用 / Motion footage is unavailable",
     "确认 GPU 窗口后重试，或改用零 GPU 选题 / Check the GPU window and retry, or pick a zero-GPU topic", False),
    (("blocked_missing_continuous_footage", "scene_media"), "缺少可用的连续实拍 / No usable uncut footage",
     "换选题，或在 scene_media 提供素材 / Change the topic, or supply footage in scene_media", False),
    (("duplicate_",), "近期已有相同选题 / This topic was already used recently",
     "换一个选题 / Choose another topic", False),
    (("zhihu_evidence_required",), "缺少可信来源 / A verifiable source is missing",
     "补充授权来源 / Add an approved source", False),
    (("plan_changed", "confirmation_invalid", "approved_topic_required"), "确认后的计划已变化 / The plan changed after approval",
     "重新预览并确认 / Preview and approve again", False),
    (("reconcile_required", "prior_draft_unverifiable"), "平台结果未知 / The platform result is unknown",
     "先人工对账，勿重复提交 / Reconcile by hand first; do not submit again", False),
    (("archive_", "delivery"), "归档或交付未完成 / Archiving or delivery did not finish",
     "检查云盘后重试 / Check the archive storage and retry", False),
)


def failure_card(item: dict) -> dict:
    """A short, safe explanation for one account. Fixed text and codes only."""
    error = str(item.get("failure_code") or item.get("prepare_error") or item.get("error") or item.get("status") or "unknown")
    stage = error.partition(":")[0] if _STAGE_CODE.fullmatch(error) else ""
    title, action, retryable = next(
        ((title, action, retry) for prefixes, title, action, retry in _ADVICE if error.startswith(prefixes)),
        ("内容或系统检查未通过 / A content or system check failed", "查看该账号的检查明细 / Open this account's check details", False))
    card = dict(platform=item.get("platform", ""), code=error[:80], what=title, next=action, retryable=retryable)
    if stage:
        card["stage"] = stage
    scenes = re.findall(r"(?:rejected:|,)(\d+):([a-z_]+)", error)
    if scenes:
        card["scenes"] = [dict(scene=int(i) + 1, reason=reason) for i, reason in scenes]
    return card


def with_failure_cards(run):
    """Give every finished batch one card per failed account, whichever way it ended."""
    @wraps(run)
    def wrapped(*args, **kwargs):
        result = run(*args, **kwargs)
        failed = [failure_card(item) for item in result.get("items") or () if item.get("ok") is not True]
        return dict(result, failures=failed) if failed else result

    return wrapped


def fallback_reason(result):
    """Only exhausted, local editorial failures qualify. Never retry system or write errors."""
    error = result.get("error", "")
    if result.get("reconcile_required") or result.get("external_id") or result.get("status") == "unconfirmed":
        return ""
    if error in ("duplicate_draft", "zhihu_evidence_required"):
        return error
    if error in ("storyboard_invalid", "storyboard_failed", "no_valid_storyboard",
                 "article_visuals", "failed:visual_verbal_sync"):
        return error
    if error.startswith(("poster:", "narration:", "demonstrations:", "example_")):
        return error
    if result.get("stage") == "demonstrations" and result.get("passed") is False:
        return "demonstrations_failed"
    if error.startswith("storyboard:") and result.get("storyboard_issues"):
        permitted = {"invalid_motion", "invalid_storyboard_shape", "invalid_storyboard_text",
                     "missing_narration_anchor", "motion_not_grounded", "narration_length",
                     "plain_language_required", "repeated_shot", "single_motion_required",
                     "english_script_required", "ai_solution_required"}
        if all(str(issue.get("error", "")).split(" ", 1)[0] in permitted
               for issue in result["storyboard_issues"]):
            return "storyboard_rejected"
        return ""
    if error not in ("", "script_gates_failed", "content_gate_failed"):
        return ""
    reports = result.get("gates", {})
    if "gates" in reports:
        reports = {"script": reports}
    failed = {key for report in reports.values() if isinstance(report, dict)
              for key, gate in report.get("gates", {}).items() if gate.get("passed") is False}
    if failed and failed <= {"depth", "anti_slop", "plain_language", "opening_hook",
                             "native_editorial", "card_language", "written_retention"}:
        return "content_gate_failed"
    return ""
