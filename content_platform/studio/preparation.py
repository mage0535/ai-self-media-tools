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
    if result.get("error") in ("zhihu_evidence_required", "approved_topic_required", "checkpoint_invalid"):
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
