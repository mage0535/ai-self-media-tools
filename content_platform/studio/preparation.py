"""Reduce blocked preparation results to stable reason codes and measured lengths."""

import re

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
    if result.get("error") in ("speech_failed", "narration:speech_duration_out_of_range",
                               "storyboard_invalid", "storyboard_failed", "no_valid_storyboard"):
        return {"error": result["error"]}
    return {"error": "content_gate_failed"}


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
