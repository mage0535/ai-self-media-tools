"""Deterministic prompt and keyword compilation for content workflows.

This module intentionally stays offline and side-effect free.  It turns a small
content intent specification into reusable prompt sections, search keyword
families, and a quality contract.  Expensive model calls belong in an offline
evaluation layer, not in this hot path.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from .prompt_registry import PromptRegistry
from .video_recipe import finite_number

VERSION = "prompt_bundle_v1"

_AI_SCENARIO_FIELDS = (
    "actor",
    "inputs",
    "process",
    "outcome",
    "boundaries",
    "human_handoff",
    "evidence_status",
)
_EVIDENCE_STATUSES = {"verified", "assumption", "hypothesis", "verification_required"}

_FAILURE_RULES = {
    "input_invalid": (
        "missing_",
        "invalid_",
        "empty_",
        "unsupported_platform",
        "topic_too_short",
        "constraint_missing",
    ),
    "provider_failure": (
        "http 429",
        "http 5",
        "timeout",
        "rate limit",
        "quota",
        "connection reset",
        "provider",
    ),
    "quality_failure": (
        "semantic_asset_mismatch",
        "visual_gate",
        "subtitle",
        "audio_missing",
        "unreadable",
        "duplicate_style",
        "low_contrast",
    ),
    "pipeline_failure": (
        "checkpoint",
        "manifest",
        "state mismatch",
        "renderer mismatch",
        "stale_cache",
        "stale cache",
    ),
}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [_text(value)] if _text(value) else []
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return [_text(item) for item in value if _text(item)]
    return []


def _canonical(value: Mapping[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint_bundle(bundle: Mapping[str, Any]) -> str:
    """Return a stable content fingerprint excluding the fingerprint itself."""
    payload = {key: value for key, value in bundle.items() if key != "fingerprint"}
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()[:16]


def _platform_terms(platform: str, profile: Mapping[str, Any]) -> list[str]:
    return [platform.replace("_", " "), _text(profile.get("prompt_profile"))]


def _topic_terms(topic: str, scenario: Mapping[str, Any] | None = None) -> list[str]:
    compact = re.sub(r"\s+", " ", topic).strip()
    if not compact:
        return []
    terms: list[str] = [compact]
    # d91c: Extract concise capability, scenario, and verification phrases so keyword_tool evidence
    # records structured multi-facet query terms rather than only the raw source title string.
    for part in re.split(r"[：:|｜—\-/，,；;！？!?（）()\[\]【】]+", compact):
        cleaned = part.strip()
        if 2 <= len(cleaned) <= 28 and cleaned not in terms:
            terms.append(cleaned)
    if isinstance(scenario, Mapping):
        actor = scenario.get("actor") if isinstance(scenario.get("actor"), Mapping) else {}
        outcome = scenario.get("outcome") if isinstance(scenario.get("outcome"), Mapping) else {}
        inputs = scenario.get("inputs") if isinstance(scenario.get("inputs"), list) else []
        process = scenario.get("process") if isinstance(scenario.get("process"), Mapping) else {}
        steps = process.get("steps") if isinstance(process.get("steps"), list) else []
        scenario_phrases = [
            _text(actor.get("role")),
            _text(actor.get("context")),
            _text(inputs[0].get("type")) if inputs and isinstance(inputs[0], Mapping) else "",
            _text(steps[0].get("ai_function")) if steps and isinstance(steps[0], Mapping) else "",
            _text(outcome.get("deliverable")),
            _text(outcome.get("measurement_method")),
        ]
        for phrase in scenario_phrases:
            if 2 <= len(phrase) <= 32 and phrase not in terms:
                terms.append(phrase)
    return terms[:10]


def _valid_scenario(scenario: Any) -> bool:
    if not isinstance(scenario, Mapping) or any(field not in scenario for field in _AI_SCENARIO_FIELDS):
        return False
    actor = scenario.get("actor")
    inputs = scenario.get("inputs")
    process = scenario.get("process")
    outcome = scenario.get("outcome")
    boundaries = scenario.get("boundaries")
    handoff = scenario.get("human_handoff")
    return bool(
        isinstance(actor, Mapping)
        and all(_text(actor.get(key)) for key in ("role", "context"))
        and isinstance(inputs, list)
        and inputs
        and all(isinstance(row, Mapping) and all(_text(row.get(key)) for key in ("type", "source", "example_or_schema")) for row in inputs)
        and isinstance(process, Mapping)
        and isinstance(process.get("steps"), list)
        and len(process["steps"]) >= 2
        and all(isinstance(row, Mapping) and all(_text(row.get(key)) for key in ("action", "ai_function", "output")) for row in process["steps"])
        and isinstance(outcome, Mapping)
        and all(_text(outcome.get(key)) for key in ("deliverable", "measurement_method", "value_or_verification"))
        and outcome.get("status") in {"measured", "hypothesis", "verification_required"}
        and isinstance(boundaries, list)
        and boundaries
        and all(isinstance(row, Mapping) and _text(row.get("detail")) for row in boundaries)
        and isinstance(handoff, Mapping)
        and all(_text(handoff.get(key)) for key in ("trigger", "responsible_role", "review_or_action", "acceptance_or_escalation_rule"))
        and scenario.get("evidence_status") in _EVIDENCE_STATUSES
    )


def _visual_terms(topic: str, style: str) -> list[str]:
    terms = _topic_terms(topic)
    style_terms = [part.strip() for part in re.split(r"[+,，；;]", style) if part.strip()]
    return list(dict.fromkeys(terms + style_terms + ["真实工作场景", "留出文字安全区"]))


def _prompt_sections(
    spec: Mapping[str, Any], keywords: Mapping[str, list[str]], scenario: Mapping[str, Any] | None = None
) -> dict[str, str]:
    platform = _text(spec.get("platform"))
    content_type = _text(spec.get("content_type"))
    topic = _text(spec.get("topic"))
    audience = _text(spec.get("audience"))
    goal = _text(spec.get("goal"))
    evidence = _list(spec.get("evidence"))
    style_refs = _list(spec.get("style_references"))
    style = _text(spec.get("visual_style"))
    duration = _text(spec.get("duration"))
    constraints = _list(spec.get("constraints"))
    evidence_text = "、".join(evidence) or "只使用可验证证据"
    style_ref_topic = (
        f"\n写作结构对标（仅作表达与结构参考，非本题事实来源）：{'；'.join(style_refs)}"
        if style_refs
        else ""
    )
    style_ref_copy = (
        f"写作结构仅参考以下同赛道对标（不得当作本题事实依据）：{'；'.join(style_refs)}。"
        if style_refs
        else ""
    )
    constraint_text = "、".join(constraints) or "不得使用随机占位素材"
    scenario_text = ""
    if scenario:
        scenario_text = "\ncanonical_scenario=" + json.dumps(
            {field: scenario[field] for field in _AI_SCENARIO_FIELDS},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )

    topic_prompt = (
        f"平台：{platform}\n内容类型：{content_type}\n主题：{topic}\n"
        f"受众：{audience}\n目标：{goal}\n证据：{evidence_text}{style_ref_topic}\n"
        f"硬约束：{constraint_text}{scenario_text}"
    )
    copy_prompt = (
        f"围绕“{topic}”为{audience}写{content_type}。目标是{goal}。"
        f"先给具体结果或冲突，再给方法和证据；只使用以下证据：{evidence_text}。{style_ref_copy}"
        f"语气要口语、具体、像真实操作者，不写空泛的效率宣言。"
    )
    visual_prompt = (
        f"主体：{topic}；环境：真实工作场景；光线：自然或屏幕环境光；"
        f"风格：{style or '写实、电影感、信息可视化'}；构图：移动端安全区，主体清晰，"
        f"为标题和字幕预留空间。禁止：{constraint_text}。"
    )
    video_prompt = (
        f"制作{platform}的{duration or '短视频'}：3秒钩子→痛点→真实操作→结果证据→单一CTA。"
        f"主题为“{topic}”，受众是{audience}，目标是{goal}。"
        f"每个段落必须绑定一个可验证画面，不得用空洞大字卡。"
    )
    return {
        "topic": topic_prompt,
        "copy": copy_prompt,
        "visual": visual_prompt,
        "video": video_prompt,
    }


def compile_prompt_bundle(spec: Mapping[str, Any]) -> dict[str, Any]:
    """Compile intent into deterministic prompts, keywords, and gates."""
    if not isinstance(spec, Mapping):
        raise TypeError("spec must be a mapping")
    platform_id = _text(spec.get("platform")) or "generic_image"
    registry = PromptRegistry.from_default()
    registry_platform_id = {"douyin_pet": "douyin_ai"}.get(platform_id, platform_id)
    profile = registry.platform(registry_platform_id)
    scenario_value = spec.get("scenario")
    scenario = dict(scenario_value) if isinstance(scenario_value, Mapping) else {}
    requested_profile = _text(spec.get("policy_profile"))
    requested_lane = _text(spec.get("lane"))
    is_ai_lane = bool(scenario) or (
        bool(requested_profile) and requested_profile == _text(profile.get("policy_profile"))
    ) or requested_lane in {
        "real_world_ai_implementation", "real_world_ai_implementation_v1"
    }
    contract: dict[str, str] = {}
    if is_ai_lane:
        expected_contract = {
            "policy_profile": _text(profile.get("policy_profile")),
            "policy_revision": _text(profile.get("policy_revision")),
            "prompt_profile": _text(profile.get("prompt_profile")),
        }
        for field, expected in expected_contract.items():
            actual = _text(spec.get(field))
            if actual != expected:
                raise ValueError(f"{field}_mismatch")
        if not _valid_scenario(scenario):
            raise ValueError("scenario_contract_invalid")
        contract = expected_contract
    user_constraints = _list(spec.get("constraints"))
    profile_constraints = _list(profile.get("required_constraints"))
    requested_content_type = _text(spec.get("content_type"))
    # YouTube is a family, not a single aspect ratio.  Keep the neutral
    # youtube profile neutral and let an explicit content form select the
    # variant without changing the platform routing graph.
    effective_aspect_ratio = profile.get("aspect_ratio")
    effective_content_type = requested_content_type or _text(profile.get("content_type"))
    if platform_id == "youtube":
        if effective_content_type in {"youtube_shorts", "short_video", "shorts"}:
            effective_aspect_ratio = "9:16"
        elif effective_content_type in {"youtube_long_form", "long_video", "longform_video", "video"}:
            effective_aspect_ratio = "16:9" if effective_content_type != "video" else None
    style_references = _list(spec.get("style_references"))
    normalized = {
        "platform": platform_id,
        "content_type": effective_content_type,
        "topic": _text(spec.get("topic")),
        "audience": _text(spec.get("audience")),
        "goal": _text(spec.get("goal")),
        "evidence": _list(spec.get("evidence")),
        "visual_style": _text(spec.get("visual_style")),
        "duration": _text(spec.get("duration")),
        "user_constraints": user_constraints,
        "constraints": list(dict.fromkeys(user_constraints + profile_constraints)),
        "language": _text(profile.get("language")),
        "aspect_ratio": effective_aspect_ratio,
    }
    if style_references:
        normalized["style_references"] = style_references
    keywords = {
        "platform": _platform_terms(normalized["platform"], profile),
        "topic": _topic_terms(normalized["topic"], scenario if is_ai_lane else None),
        "visual": _visual_terms(normalized["topic"], normalized["visual_style"]),
        "evidence": normalized["evidence"],
    }
    bundle = {
        "version": VERSION,
        "contract": contract,
        "scenario": scenario if is_ai_lane else {},
        "input": normalized,
        "keywords": keywords,
        "prompts": _prompt_sections(normalized, keywords, scenario if is_ai_lane else None),
        "quality_contract": {
            "registry_version": registry.version,
            "language": normalized["language"],
            "aspect_ratio": normalized["aspect_ratio"],
            "duration_required": profile.get("duration_seconds") is not None,
            "duration_limits": profile.get("duration_seconds"),
            "evidence_required": True,
            "semantic_asset_match_required": True,
            "platform_constraints_required": True,
            "negative_constraints_required": True,
            "forbidden": _list(profile.get("forbidden")),
        },
    }
    bundle["fingerprint"] = fingerprint_bundle(bundle)
    return bundle


def validate_prompt_bundle(bundle: Mapping[str, Any]) -> dict[str, Any]:
    """Validate identity, content, and integrity without attempting repair."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(bundle, Mapping):
        return {"passed": False, "errors": ["bundle_not_mapping"], "warnings": []}
    if bundle.get("version") != VERSION:
        errors.append("bundle_version_mismatch")
    source_value = bundle.get("input")
    source: Mapping[str, Any] = source_value if isinstance(source_value, Mapping) else {}
    if not _text(source.get("topic")):
        errors.append("missing_topic")
    if not _text(source.get("audience")):
        errors.append("missing_audience")
    platform = _text(source.get("platform"))
    if not platform:
        errors.append("missing_platform")
    if not _list(source.get("user_constraints")):
        errors.append("missing_constraints")
    if not _list(source.get("evidence")):
        errors.append("missing_evidence")
    if not isinstance(bundle.get("keywords"), Mapping):
        errors.append("missing_keywords")
    prompts = bundle.get("prompts")
    if not isinstance(prompts, Mapping):
        errors.append("missing_prompts")
    else:
        for prompt_name in ("topic", "copy", "visual", "video"):
            if not _text(prompts.get(prompt_name)):
                errors.append(f"empty_prompt:{prompt_name}")
    try:
        registry = PromptRegistry.from_default()
        registry_platform = {"douyin_pet": "douyin_ai"}.get(platform, platform)
        profile = registry.platform(registry_platform) if platform else {}
        contract_value = bundle.get("contract")
        scenario_value = bundle.get("scenario")
        if (isinstance(contract_value, Mapping) and bool(contract_value)) or (
            isinstance(scenario_value, Mapping) and bool(scenario_value)
        ):
            contract = bundle.get("contract") if isinstance(bundle.get("contract"), Mapping) else {}
            expected = {
                "policy_profile": profile.get("policy_profile"),
                "policy_revision": profile.get("policy_revision"),
                "prompt_profile": profile.get("prompt_profile"),
            }
            if dict(contract) != expected:
                errors.append("canonical_contract_mismatch")
            if not _valid_scenario(bundle.get("scenario")):
                errors.append("scenario_contract_invalid")
    except (KeyError, TypeError, ValueError):
        errors.append("registry_contract_invalid")
    fingerprint = _text(bundle.get("fingerprint"))
    if not fingerprint or fingerprint != fingerprint_bundle(bundle):
        errors.append("fingerprint_mismatch")
    if _text(source.get("content_type")) in {"short_video", "video"} and not _text(source.get("duration")):
        warnings.append("missing_duration")
    return {"passed": not errors, "errors": list(dict.fromkeys(errors)), "warnings": warnings}


def classify_failure(reason: str) -> str:
    """Map a gate/provider error to a bounded retry strategy category."""
    normalized = _text(reason).lower()
    for category, markers in _FAILURE_RULES.items():
        if any(marker in normalized for marker in markers):
            return category
    return "unknown"


# --- Stage 3: Director Visual Schema, 9 Lighting Mutexes, 5 Camera Rules, Anti-Drift & Layered Assets ---
DIRECTOR_VISUAL_DIMENSIONS: tuple[str, ...] = (
    "subject",
    "environment",
    "composition",
    "camera_movement",
    "lens_focal",
    "lighting",
    "color_palette",
    "texture_material",
    "atmosphere_motion",
    "negative_constraints",
)

# 9 cinematographic lighting mutual-exclusion pairs: (rule_id, pattern_a, pattern_b, description)
LIGHTING_MUTUAL_EXCLUSIONS: tuple[tuple[str, re.Pattern[str], re.Pattern[str], str], ...] = (
    (
        "noon_vs_golden_hour",
        re.compile(r"noon|midday|high sun|正午|烈日当空", re.I),
        re.compile(r"golden hour|sunset|sunrise|黄昏|日落|日出|黄金时刻", re.I),
        "Harsh midday sun cannot coexist with golden-hour low sun.",
    ),
    (
        "noon_vs_blue_hour_night",
        re.compile(r"noon|midday|bright daylight|正午|白天强光", re.I),
        re.compile(r"blue hour|midnight|nighttime|蓝调时刻|深夜|夜景", re.I),
        "Daylight noon cannot coexist with blue-hour/night lighting.",
    ),
    (
        "high_key_vs_low_key",
        re.compile(r"high[\s-]?key|bright airy|高调明亮", re.I),
        re.compile(r"low[\s-]?key|chiaroscuro|noir shadows|低调暗黑|强明暗对比", re.I),
        "High-key bright lighting conflicts with low-key chiaroscuro.",
    ),
    (
        "soft_overcast_vs_hard_spotlight",
        re.compile(r"overcast|soft diffused|阴天散射|柔和漫反射", re.I),
        re.compile(r"hard spotlight|harsh direct shadows|硬聚光|锐利硬阴影", re.I),
        "Soft overcast diffusion conflicts with hard directional spotlight.",
    ),
    (
        "warm_tungsten_vs_cold_fluorescent",
        re.compile(r"warm tungsten|amber lamp|暖钨丝|暖黄台灯", re.I),
        re.compile(r"cold fluorescent|clinical cool white|冷白荧光|医院冷光", re.I),
        "Warm tungsten conflicts with cold clinical fluorescent unless split intentionally.",
    ),
    (
        "natural_window_vs_cyberpunk_neon",
        re.compile(r"natural window daylight|morning window|自然窗光|晨间窗光", re.I),
        re.compile(r"cyberpunk neon|magenta cyan neon|赛博霓虹|霓虹夜市", re.I),
        "Natural morning window light conflicts with cyberpunk neon night.",
    ),
    (
        "candlelight_vs_stadium_floodlight",
        re.compile(r"candlelight|flickering candle|烛光|微弱火光", re.I),
        re.compile(r"stadium floodlight|industrial flood|体育场强泛光|强探照灯", re.I),
        "Intimate candlelight conflicts with stadium floodlight.",
    ),
    (
        "silhouette_backlight_vs_flat_front_light",
        re.compile(r"silhouette|strong rim backlight|逆光剪影|纯剪影", re.I),
        re.compile(r"flat front beauty light|even frontal fill|正面平光|无影平光", re.I),
        "Silhouette backlight conflicts with flat even front fill.",
    ),
    (
        "moonlight_vs_direct_sun",
        re.compile(r"moonlight|silver lunar|冷月光|月色", re.I),
        re.compile(r"direct sunlight|sunbeam|直射阳光|烈日", re.I),
        "Cool moonlight conflicts with direct sunlight.",
    ),
)

_CAMERA_MOVE_PATTERNS: dict[str, re.Pattern[str]] = {
    "dolly": re.compile(r"dolly|push[\s-]?in|pull[\s-]?out|推镜|拉镜", re.I),
    "pan": re.compile(r"\bpan\b|摇镜|横摇", re.I),
    "tilt": re.compile(r"\btilt\b|俯仰", re.I),
    "orbit": re.compile(r"orbit|arc around|环绕", re.I),
    "tracking": re.compile(r"tracking|follow shot|跟拍", re.I),
}
_UNMOTIVATED_CAMERA_RE = re.compile(r"whip[\s-]?pan|360[\s-]?spin|violent shake|crazy zoom|急速甩镜|360度狂转|剧烈晃动", re.I)
_TEXT_IN_VIDEO_RE = re.compile(r"render text|burn subtitles|add title text|show chinese text|画面中写出文字|生成字幕|带文字标题", re.I)
_MULTI_CUT_RE = re.compile(r"\bcut to\b|\bthen switch to\b|\bnext scene\b|切到下一个场景|然后转场到|紧接着切换镜头", re.I)
_DRIFT_REFERENCE_RE = re.compile(
    r"same as previous|same as last|continue from previous|as before|from the last shot|同上一镜|同上个镜头|如前所述|保持上个画面|延续上一幕",
    re.I,
)


def validate_director_schema(shot: dict[str, Any]) -> dict[str, Any]:
    """Validate that a shot covers the 10-Dim Director Visual Schema."""
    if not isinstance(shot, dict):
        return {"passed": False, "missing_dimensions": list(DIRECTOR_VISUAL_DIMENSIONS), "coverage": 0.0}
    missing = [dim for dim in DIRECTOR_VISUAL_DIMENSIONS if not str(shot.get(dim) or "").strip()]
    coverage = round((len(DIRECTOR_VISUAL_DIMENSIONS) - len(missing)) / len(DIRECTOR_VISUAL_DIMENSIONS), 3)
    return {
        "passed": not missing,
        "missing_dimensions": missing,
        "coverage": coverage,
        "dimension_count": len(DIRECTOR_VISUAL_DIMENSIONS),
    }


def validate_lighting_mutex(lighting_text: str) -> dict[str, Any]:
    """Run all 9 cinematographic lighting mutual-exclusion validators."""
    text = str(lighting_text or "")
    conflicts: list[dict[str, str]] = []
    for rule_id, pat_a, pat_b, desc in LIGHTING_MUTUAL_EXCLUSIONS:
        ma = pat_a.search(text)
        mb = pat_b.search(text)
        if ma and mb:
            conflicts.append({
                "rule_id": rule_id,
                "term_a": ma.group(0),
                "term_b": mb.group(0),
                "reason": desc,
            })
    return {
        "passed": not conflicts,
        "rules_checked": len(LIGHTING_MUTUAL_EXCLUSIONS),
        "conflicts": conflicts,
    }


def validate_camera_anti_waste(shot: dict[str, Any]) -> dict[str, Any]:
    """Enforce 5 AI camera anti-waste rules to prevent morphing, text-baking, and wasted renders."""
    violations: list[dict[str, str]] = []
    cam = str(shot.get("camera_movement") or "")
    full_text = " ".join(str(shot.get(k) or "") for k in DIRECTOR_VISUAL_DIMENSIONS if k != "negative_constraints")
    full_text = f"{full_text} {shot.get('prompt', '')}".strip()

    # Rule 1: No compound camera moves (at most 1 primary camera move per shot)
    active_moves = [name for name, pat in _CAMERA_MOVE_PATTERNS.items() if pat.search(cam)]
    if len(active_moves) > 1:
        violations.append({
            "rule": "no_compound_camera_moves",
            "detail": f"Multiple camera moves stacked: {', '.join(active_moves)}",
        })

    # Rule 2: No unmotivated whip pan / 360 spin / erratic shake
    if _UNMOTIVATED_CAMERA_RE.search(f"{cam} {full_text}"):
        violations.append({
            "rule": "no_unmotivated_whip_or_360",
            "detail": "Whip-pan, 360 spin, or violent shake causes severe AI video artifacts.",
        })

    # Rule 3: No text/subtitles/UI generation inside video prompt
    if _TEXT_IN_VIDEO_RE.search(full_text):
        violations.append({
            "rule": "no_text_or_ui_in_video_prompt",
            "detail": "Keep text separated from base media; render text in Remotion/DOM instead.",
        })

    # Rule 4: No multi-cut inside a single shot prompt
    if _MULTI_CUT_RE.search(full_text):
        violations.append({
            "rule": "no_multi_cut_in_single_prompt",
            "detail": "Split multi-cut instructions into separate independent shot prompts.",
        })

    # Rule 5: Duration & motion budget (<= 6.0s per AI video shot)
    dur = shot.get("duration_sec")
    if isinstance(dur, (int, float)) and not isinstance(dur, bool) and dur > 6.0:
        violations.append({
            "rule": "duration_and_motion_budget",
            "detail": f"duration_sec={dur} exceeds 6.0s AI shot stability budget.",
        })

    return {"passed": not violations, "rules_checked": 5, "violations": violations}


def compile_shot_prompts(
    shots: list[dict[str, Any]],
    *,
    character_anchor: str = "",
    style_anchor: str = "",
    default_negative: str = "no baked-in text, no subtitles, no watermarks, no extra fingers, no warped faces",
) -> dict[str, Any]:
    """Compile independent per-shot prompts (forbids 'same as previous shot' drift references)."""
    compiled: list[dict[str, Any]] = []
    all_failures: list[str] = []

    for idx, raw in enumerate(shots or [], 1):
        shot = dict(raw) if isinstance(raw, dict) else {"subject": str(raw)}
        shot.setdefault("negative_constraints", default_negative)
        raw_blob = " ".join(str(v) for v in shot.values() if isinstance(v, str))

        drift_match = _DRIFT_REFERENCE_RE.search(raw_blob)
        drift_violations = [f"shot_{idx}_forbids_relative_reference:{drift_match.group(0)}"] if drift_match else []

        schema_res = validate_director_schema(shot)
        lighting_res = validate_lighting_mutex(f"{shot.get('lighting', '')} {shot.get('environment', '')}")
        camera_res = validate_camera_anti_waste(shot)

        shot_failures: list[str] = []
        shot_failures.extend(drift_violations)
        if not schema_res["passed"]:
            shot_failures.append(f"shot_{idx}_missing_dims:{','.join(schema_res['missing_dimensions'])}")
        if not lighting_res["passed"]:
            shot_failures.extend(f"shot_{idx}_lighting_mutex:{c['rule_id']}" for c in lighting_res["conflicts"])
        if not camera_res["passed"]:
            shot_failures.extend(f"shot_{idx}_camera_rule:{v['rule']}" for v in camera_res["violations"])
        all_failures.extend(shot_failures)

        # Build self-contained independent prompt with explicit anchors
        segments = [
            f"Character/Subject anchor: {character_anchor}." if character_anchor else "",
            f"Visual style anchor: {style_anchor}." if style_anchor else "",
            f"Subject: {shot.get('subject', '')}." if shot.get("subject") else "",
            f"Environment: {shot.get('environment', '')}." if shot.get("environment") else "",
            f"Composition: {shot.get('composition', '')}." if shot.get("composition") else "",
            f"Camera: {shot.get('camera_movement', '')}." if shot.get("camera_movement") else "",
            f"Lens: {shot.get('lens_focal', '')}." if shot.get("lens_focal") else "",
            f"Lighting: {shot.get('lighting', '')}." if shot.get("lighting") else "",
            f"Palette: {shot.get('color_palette', '')}." if shot.get("color_palette") else "",
            f"Texture: {shot.get('texture_material', '')}." if shot.get("texture_material") else "",
            f"Atmosphere: {shot.get('atmosphere_motion', '')}." if shot.get("atmosphere_motion") else "",
        ]
        compiled_prompt = " ".join(s for s in segments if s).strip()
        compiled.append({
            "shot_index": idx,
            "independent": not drift_violations,
            "compiled_prompt": compiled_prompt,
            "negative_prompt": str(shot.get("negative_constraints") or default_negative),
            "schema_check": schema_res,
            "lighting_check": lighting_res,
            "camera_check": camera_res,
            "passed": not shot_failures,
            "failures": shot_failures,
        })

    return {
        "passed": bool(compiled) and not all_failures,
        "shot_count": len(compiled),
        "shots": compiled,
        "failures": all_failures,
    }


def plan_layered_assets(
    beats: list[dict[str, Any]],
    *,
    available_footage: list[dict[str, Any]] | None = None,
    max_ken_burns_ratio: float = 0.25,
) -> dict[str, Any]:
    """Plan layered visual assets prioritizing real_footage + remotion_diagram; Ken Burns is low-frequency fallback only."""
    footage_pool = [dict(f) for f in (available_footage or []) if isinstance(f, dict)]
    total = len(beats or [])
    if total == 0:
        return {"beat_count": 0, "layers": [], "ken_burns_count": 0, "ken_burns_ratio": 0.0, "passed": True}

    max_kb = max(1 if max_ken_burns_ratio > 0 else 0, int(total * max(0.0, min(0.5, max_ken_burns_ratio))))
    kb_used = 0
    last_was_kb = False
    layers: list[dict[str, Any]] = []

    for idx, raw_beat in enumerate(beats, 1):
        beat = dict(raw_beat) if isinstance(raw_beat, dict) else {"text": str(raw_beat)}
        needs_diagram = bool(beat.get("has_data") or beat.get("diagram_type") or beat.get("is_step"))
        footage = footage_pool[idx - 1] if (idx - 1) < len(footage_pool) else None

        if footage and str(footage.get("kind") or "real_footage").casefold() in {"real_footage", "screen_recording", "clip"}:
            base_layer = str(footage.get("kind") or "real_footage")
            source = str(footage.get("source") or f"clip_{idx:02d}.mp4")
            overlay_layer = "remotion_diagram" if needs_diagram else "remotion_caption_overlay"
            last_was_kb = False
        elif needs_diagram:
            base_layer = "remotion_diagram"
            source = f"programmatic_diagram:beat_{idx:02d}"
            overlay_layer = "remotion_caption_overlay"
            last_was_kb = False
        elif kb_used < max_kb and not last_was_kb and beat.get("allow_still_fallback", True):
            base_layer = "ken_burns_fallback"
            source = str((footage or {}).get("source") or f"still_fallback_{idx:02d}.png")
            overlay_layer = "remotion_caption_overlay"
            kb_used += 1
            last_was_kb = True
        else:
            base_layer = "remotion_diagram"
            source = f"programmatic_card:beat_{idx:02d}"
            overlay_layer = "remotion_caption_overlay"
            last_was_kb = False

        layers.append({
            "beat_index": idx,
            "base_layer": base_layer,
            "overlay_layer": overlay_layer,
            "source": source,
            "text_separated_from_base_media": True,
        })

    kb_ratio = round(kb_used / total, 3)
    return {
        "beat_count": total,
        "layers": layers,
        "ken_burns_count": kb_used,
        "ken_burns_ratio": kb_ratio,
        "passed": kb_ratio <= max_ken_burns_ratio + 1e-6 or (total < 4 and kb_used <= 1),
    }


SURREAL_METAPHOR_MOTIFS: dict[str, dict[str, str]] = {
    "highlighter": {
        "object": "giant translucent neon highlighter pen",
        "metaphor": "glowing ink stroke transforming into a miniature illuminated architectural skyline along a matte paper surface",
        "materials": "frosted acrylic barrel, felt chisel tip, luminous pigment sheen, fine paper grain",
    },
    "fountain_pen": {
        "object": "giant brushed-metal fountain pen with polished gold nib",
        "metaphor": "flowing ink trail turning into a winding miniature river bordered by tiny trees and a stone arch bridge",
        "materials": "anodized aluminum, specular metallic nib, glossy wet ink reflection, textured cotton paper",
    },
    "eraser": {
        "object": "giant two-tone rubber block eraser",
        "metaphor": "sweeping away dark clutter crumbs to reveal a clean, calm minimalist miniature courtyard underneath",
        "materials": "matte natural rubber, subtle graphite dust texture, crisp paper sleeve edge",
    },
    "stamp": {
        "object": "giant wooden-handle desk stamp",
        "metaphor": "pressing a crisp vermilion geometric relief that rises into an isometric miniature architectural maze",
        "materials": "warm turned walnut wood, carved rubber pad, matte mineral ink texture on heavy cardstock",
    },
    "tape": {
        "object": "giant translucent matte adhesive tape roll",
        "metaphor": "bridging two separated terrain slabs like a sleek architectural suspension bridge over a miniature valley",
        "materials": "frosted cellulose tape with soft edge highlight, brushed steel dispenser teeth, smooth ceramic base",
    },
    "paperclip": {
        "object": "giant polished steel paperclip",
        "metaphor": "curving across a clean studio plane as a sculptural elevated railway linking two miniature work hubs",
        "materials": "chrome-plated bent wire, crisp specular highlights, soft natural contact shadow on matte stone",
    },
}

_PLATFORM_NEGATIVE_SPACE: dict[str, str] = {
    "wechat": "hero subject positioned in the right 45% of frame; left 55% reserved as calm, dark, uncluttered negative space for native headline typography",
    "zhihu": "hero subject positioned in the right 50% of frame; left 50% reserved as quiet matte negative space for native title overlay",
    "juejin": "hero subject positioned in the right 50% of frame; left 50% reserved as clean studio negative space for native title overlay",
    "bilibili": "hero subject positioned in the right 52% of frame; left 48% reserved as uncluttered negative space for horizontal cover title",
    "xiaohongshu": "hero subject centered in the lower 62% of 3:4 portrait frame; upper 38% reserved as smooth uncluttered negative space for native headline",
    "douyin_ai": "hero subject centered in the lower 58% of 9:16 vertical frame; upper 42% reserved as clean negative space for native title and safe-zone clearance",
    "shipinhao": "hero subject centered in the lower 58% of 9:16 vertical frame; upper 42% reserved as clean negative space",
    "kuaishou": "hero subject centered in the lower 58% of 9:16 vertical frame; upper 42% reserved as clean negative space",
    "tiktok": "hero subject centered in the lower 60% of 9:16 vertical frame; upper 40% reserved as uncluttered negative space",
    "youtube_shorts": "hero subject centered in the lower 60% of 9:16 vertical frame; upper 40% reserved as uncluttered negative space",
}

SURREAL_METAPHOR_MINIATURE_PRESET: dict[str, Any] = {
    "preset_id": "surreal_metaphor_miniature",
    "label": "Surreal Functional Metaphor & Miniature Scale Contrast",
    "text_separated_from_base_media": True,
    "motifs": tuple(SURREAL_METAPHOR_MOTIFS.keys()),
    "default_lighting": "soft directional studio key light from upper right with gentle fill and crisp natural contact shadow",
    "default_lens": "85mm commercial macro lens, f/4 subtle tilt-shift depth of field, sharp focus on hero contact plane",
    "default_negative": (
        "no text, no letters, no numbers, no glyphs, no signage, no logos, no brand marks, "
        "no watermarks, no UI overlays, no floating typography, no cluttered background"
    ),
}


def compile_surreal_metaphor_background(
    topic: str,
    *,
    platform: str = "wechat",
    motif: str = "highlighter",
    accent_color: str = "warm amber and deep slate blue",
    series_anchor: str = "",
    custom_object: str = "",
    custom_metaphor: str = "",
) -> dict[str, Any]:
    """Compile an opt-in text-free surreal functional-metaphor miniature background prompt.

    Guarantees strict text/background separation, platform-aware negative space for native
    HTML/Playwright typography, 10-dim director schema completeness, and lighting mutex safety.
    """
    motif_key = str(motif or "highlighter").strip().casefold()
    spec = SURREAL_METAPHOR_MOTIFS.get(motif_key, SURREAL_METAPHOR_MOTIFS["highlighter"])
    hero_obj = _text(custom_object) or spec["object"]
    metaphor_scene = _text(custom_metaphor) or spec["metaphor"]
    materials = spec["materials"]
    safe_comp = _PLATFORM_NEGATIVE_SPACE.get(
        str(platform or "wechat").strip().casefold(),
        _PLATFORM_NEGATIVE_SPACE["wechat"],
    )
    anchor_prefix = f"Series visual anchor: {_text(series_anchor)}. " if _text(series_anchor) else ""

    shot: dict[str, Any] = {
        "subject": f"{anchor_prefix}{hero_obj} embodying '{_text(topic) or 'focused workflow'}' via {metaphor_scene}",
        "environment": "clean commercial tabletop studio cyclorama with seamless matte backdrop",
        "composition": f"dramatic giant-object to miniature-world scale contrast; {safe_comp}",
        "camera_movement": "static editorial still frame",
        "lens_focal": SURREAL_METAPHOR_MINIATURE_PRESET["default_lens"],
        "lighting": SURREAL_METAPHOR_MINIATURE_PRESET["default_lighting"],
        "color_palette": f"restrained 3-color editorial palette anchored by {_text(accent_color) or 'warm amber and deep slate blue'}",
        "texture_material": f"hyper-tactile commercial product photography: {materials}",
        "atmosphere_motion": "calm poised stillness with micro-scale architectural precision",
        "negative_constraints": SURREAL_METAPHOR_MINIATURE_PRESET["default_negative"],
    }
    schema_check = validate_director_schema(shot)
    lighting_check = validate_lighting_mutex(f"{shot['lighting']} {shot['environment']}")
    prompt = (
        f"{shot['subject']}. {shot['composition']}. {shot['environment']}. "
        f"{shot['lens_focal']}. {shot['lighting']}. {shot['color_palette']}. "
        f"{shot['texture_material']}. {shot['atmosphere_motion']}. "
        "Never print words, letters, signs, or typography anywhere in the image."
    )
    return {
        "preset_id": SURREAL_METAPHOR_MINIATURE_PRESET["preset_id"],
        "platform": str(platform or "wechat").strip().casefold(),
        "motif": motif_key if motif_key in SURREAL_METAPHOR_MOTIFS else "highlighter",
        "series_anchor": _text(series_anchor),
        "text_separated_from_base_media": True,
        "shot": shot,
        "prompt": prompt,
        "negative_prompt": shot["negative_constraints"],
        "schema_check": schema_check,
        "lighting_check": lighting_check,
        "passed": bool(schema_check["passed"] and lighting_check["passed"]),
    }


HALFTONE_DOT_MATRIX_PRESET: dict[str, Any] = {
    "preset_id": "halftone_dot_matrix",
    "label": "Editorial Fine Halftone & Dot-Matrix Print Study",
    "text_separated_from_base_media": True,
    "default_lighting": "even diffused archival print studio lighting with subtle paper-grain relief and zero harsh glare",
    "default_lens": "50mm flat-lay reproduction lens, edge-to-edge sharpness, crisp dot-matrix geometry",
    "default_negative": (
        "no text, no letters, no numbers, no glyphs, no captions, no labels, no logos, "
        "no video game pixel sprites, no neon clutter, no watermarks"
    ),
}


def compile_halftone_dot_matrix_background(
    topic: str,
    *,
    platform: str = "wechat",
    subject_object: str = "clean geometric botanical or precision tool silhouette",
    ink_color: str = "deep cobalt blue and charcoal ink",
    paper_tone: str = "warm ivory archival cotton paper",
    series_anchor: str = "",
) -> dict[str, Any]:
    """Compile an opt-in text-free editorial halftone dot-matrix print background prompt."""
    plat = str(platform or "wechat").strip().casefold()
    safe_comp = _PLATFORM_NEGATIVE_SPACE.get(plat, _PLATFORM_NEGATIVE_SPACE["wechat"])
    anchor_prefix = f"Series visual anchor: {_text(series_anchor)}. " if _text(series_anchor) else ""

    shot: dict[str, Any] = {
        "subject": (
            f"{anchor_prefix}fine editorial halftone dot-matrix study of {_text(subject_object) or 'precision object'} "
            f"representing '{_text(topic) or 'structured workflow'}', rendered via disciplined square-dot density gradients"
        ),
        "environment": f"flat archival print surface on {_text(paper_tone) or 'warm ivory archival cotton paper'}",
        "composition": f"minimalist printmaker grid balance; {safe_comp}",
        "camera_movement": "static overhead editorial print frame",
        "lens_focal": HALFTONE_DOT_MATRIX_PRESET["default_lens"],
        "lighting": HALFTONE_DOT_MATRIX_PRESET["default_lighting"],
        "color_palette": f"restrained 2-tone risograph print palette of {_text(ink_color) or 'deep cobalt blue and charcoal ink'} on {_text(paper_tone) or 'warm ivory paper'}",
        "texture_material": "tactile cotton rag paper fibers, crisp matte halftone ink dots, subtle letterpress edge",
        "atmosphere_motion": "quiet graphic precision with museum-grade editorial restraint",
        "negative_constraints": HALFTONE_DOT_MATRIX_PRESET["default_negative"],
    }
    schema_check = validate_director_schema(shot)
    lighting_check = validate_lighting_mutex(f"{shot['lighting']} {shot['environment']}")
    prompt = (
        f"{shot['subject']}. {shot['composition']}. {shot['environment']}. "
        f"{shot['lens_focal']}. {shot['lighting']}. {shot['color_palette']}. "
        f"{shot['texture_material']}. {shot['atmosphere_motion']}. "
        "Never print words, letters, signs, or typography anywhere in the image."
    )
    return {
        "preset_id": HALFTONE_DOT_MATRIX_PRESET["preset_id"],
        "platform": plat,
        "series_anchor": _text(series_anchor),
        "text_separated_from_base_media": True,
        "shot": shot,
        "prompt": prompt,
        "negative_prompt": shot["negative_constraints"],
        "schema_check": schema_check,
        "lighting_check": lighting_check,
        "passed": bool(schema_check["passed"] and lighting_check["passed"]),
    }


# ---------------------------------------------------------------------------
# Prompt Compiler v1.1: Micro-acting anti-overacting audit, 4-beat timeline,
# per-model intensity calibration, silent-shot lock, and camera v1.1 checks
# ---------------------------------------------------------------------------

OVERACTING_RESULT_WORDS: dict[str, str] = {
    "泪流满面": "眼睑轻颤、下巴微皱后视线移开，再抿嘴收回并静止 1 秒",
    "嚎啕大哭": "鼻翼微张、下唇轻收、忍住不哭",
    "泣不成声": "轻咽一口、停顿半拍后抿平嘴角",
    "咬牙切齿": "下颌轻收后自然松开，收回情绪静止 1 秒",
    "面目狰狞": "眼神收紧、嘴角微沉",
    "瞪大眼睛": "瞳孔轻收、眼神短暂停滞",
    "惊恐万分": "呼吸停半拍、视线微微移开，收回情绪静止 1 秒",
    "目瞪口呆": "动作停顿半拍、眼神空出半秒",
    "嘴角疯狂上扬": "一侧嘴角轻提后自然抿住",
    "笑得合不拢嘴": "眼角先柔和弯起、嘴角轻提",
    "怒不可遏": "下颌微紧、手指轻攥",
    "浑身颤抖": "手指轻颤或指节微白",
    "深呼吸平复情绪": "仅选一处轻微起伏（如鼻翼微张或肩部轻落）",
}

MODEL_ACTING_PROFILES: dict[str, dict[str, Any]] = {
    "jimeng": {
        "intensity": "low",
        "max_signals": 1,
        "require_part_and_second": False,
        "note": "即梦表现力最满：自动降一档，单镜头仅保留 1 个核心微表情信号。",
    },
    "kling": {
        "intensity": "standard",
        "max_signals": 2,
        "require_part_and_second": False,
        "note": "可灵表现力居中：按标准四段（起/转/释/收）时间轴输出。",
    },
    "h3": {
        "intensity": "explicit",
        "max_signals": 2,
        "require_part_and_second": True,
        "note": "H3 表现力最收：需精确到具体面部部位与秒数区间。",
    },
    "wan": {
        "intensity": "restrained",
        "max_signals": 1,
        "require_part_and_second": True,
        "note": "Wan 为保守起步值（尚无实测校准数据）：1 个微表情信号，并写明部位与秒数。",
    },
}
_MODEL_DIRECTIVES = {
    "jimeng": "表演强度降一档，整镜只保留 1 个微表情，其余部位不动",
    "kling": "表演强度标准，整镜最多 2 个微表情，按起、转、释、收推进",
    "h3": "表演需写清部位与秒数，整镜最多 2 个微表情，动作幅度清晰可见",
    "wan": "表演克制，整镜只保留 1 个写明部位与秒数的微表情，动作连续缓慢",
}

SILENT_SHOT_NEGATIVE_LOCK = (
    "不说话，嘴唇闭着；不频繁眨眼；画面稳定、主体不变形、无额外人物；单镜头、不切镜、无字幕"
)

_EMOTION_TURN_CLUSTERS: dict[str, re.Pattern[str]] = {
    "sad": re.compile(r"难过|悲伤|委屈|忍哭|眼泪|塌下|下巴微皱|下唇内收|泪流满面|大哭|痛哭|哭泣|啜泣|泣不成声"),
    "anger": re.compile(r"愤怒|生气|压火|下颌咬紧|眉间收紧|冷笑|暴怒|狂怒|大怒|怒吼|怒不可遏|咬牙切齿|面目狰狞"),
    "joy": re.compile(r"开心|高兴|心动|微笑|笑意|大笑|狂笑|嘴角上提|得意|嘴角疯狂上扬|笑得合不拢嘴"),
    "fear": re.compile(r"害怕|恐惧|惊慌|紧张|受惊|瞳孔收缩|后退|不安|惊恐万分|目瞪口呆|瞪大眼睛"),
}
# "镜头缓慢后退" moves the camera, not the character.
_CAMERA_RETREAT_RE = re.compile(r"(?:镜头|机位|相机|摄影机|摄像机|画面)[^，。,；;\n]{0,6}后退|后退(?=运镜|镜头|跟拍)")
_SETTLE_CUE_RE = re.compile(
    r"收回|抿平|抿住|退潮|回落|放松|平复|装作没事|恢复平静|留\s*1\s*秒|静止|落幅|\bsettles?\b|\bpull back\b|\bcompose[sd]?\b", re.I
)
_HOLD_RE = re.compile(r"留|停|保持|持续|维持|定格")
_MIN_SETTLE_SEC = 1.0
_CN_SECONDS = {"半": 0.5, "一": 1.0, "两": 2.0, "二": 2.0, "三": 3.0}
_SECOND_RANGE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:秒|s)?\s*(?:到|至|-|–|~|～|→)\s*(\d+(?:\.\d+)?)\s*(?:秒|s\b)", re.I)
# "第 3 秒" is a timestamp and "1 秒内" an upper bound, so neither proves a hold.
_SECONDS_RE = re.compile(r"(?<![第\d.])(?<!第\s)(\d+(?:\.\d+)?|[半一两二三])\s*(?:秒(?!内)|s\b)", re.I)
_BREATH_PARTS = ("胸口", "锁骨", "鼻翼")
_SILENT_LOCK_RE = re.compile(r"(不说话|嘴唇闭合|嘴唇闭着|双唇紧闭|嘴唇紧闭|mouth closed|lips closed|no speaking)", re.I)
_DOUBLE_NEGATION_RE = re.compile(r"(?:不是|并非|没有)$")
_SPEECH_RE = re.compile(r"说(?:话|道|着|出|台词|[：:])|[她他它我你们]说(?!不)|开口|讲话|台词|对白|喊|念出|朗读|\b(?:says|speaks|talks)\b", re.I)
_SIGNAL_PARTS: dict[str, re.Pattern[str]] = {
    "brow": re.compile(r"眉"),
    "eyelid": re.compile(r"眼睑|眼皮|眼角"),
    "pupil": re.compile(r"瞳孔"),
    "nose": re.compile(r"鼻翼|鼻尖"),
    "mouth": re.compile(r"嘴角|嘴唇|下唇|上唇|抿嘴"),
    "jaw": re.compile(r"下巴|下颌"),
    "cheek": re.compile(r"脸颊"),
    "hand": re.compile(r"手指|指节|拳头"),
    "shoulder": re.compile(r"肩"),
    "breath": re.compile(r"胸口|锁骨|呼吸"),
}

_CLAUSE_SPLIT_RE = re.compile(r"[，,；;。！!？?\n]|\.(?!\d)")
_SENTENCE_SPLIT_RE = re.compile(r"[；;。！!？?\n]|\.(?!\d)")
# These contain a negator character but do not negate what follows ("忍不住微笑", "特别开心").
_AFFIRMING_RE = re.compile(
    r"忍不住|禁不住|不由得|不由自主|不禁|不自觉|不知不觉|不经意|不停|不断|不安|不舍|"
    r"特别|分别|区别|个别|告别|别人|别扭|无奈|无声|无助|无辜|无力|无比|无限|未来"
)
_NEGATED_ZH_RE = re.compile(
    r"(?:绝不|并不|从不|毫不|不再|不要再?|不会|不能|不肯|不用|不必|不许|不|没有|没|未|无需|无|别|并非|避免|禁止|严禁|拒绝)"
    r"[^，,；;。只而但却改\s]{0,3}$"
)
_NEGATED_EN_RE = re.compile(r"\b(?:no|not|don't|do not|never|without|avoid)\s+(?:[a-z]+\s+){0,2}$", re.I)


def _live_matches(pattern: re.Pattern[str], text: str) -> list[re.Match[str]]:
    """Matches that are not negated inside their own clause."""
    live = []
    for match in pattern.finditer(text):
        clause = _CLAUSE_SPLIT_RE.split(text[:match.start()])[-1]
        clause = _AFFIRMING_RE.sub("＿", clause)
        if not _NEGATED_ZH_RE.search(clause) and not _NEGATED_EN_RE.search(clause):
            live.append(match)
    return live


def _overacting_hits(text: str) -> list[str]:
    return [word for word in OVERACTING_RESULT_WORDS if _live_matches(re.compile(re.escape(word)), text)]


def _live_clusters(text: str) -> list[str]:
    actor_text = _CAMERA_RETREAT_RE.sub("", text)
    return [name for name, pattern in _EMOTION_TURN_CLUSTERS.items() if _live_matches(pattern, actor_text)]


def _seconds(text: str) -> list[float]:
    return [_CN_SECONDS.get(raw) or float(raw) for raw in _SECONDS_RE.findall(_SECOND_RANGE_RE.sub("", text))]


def _settle_violation(text: str) -> dict[str, str] | None:
    """The last emotion must be followed by (or share a clause with) a settle cue held for at least one second."""
    best: float | None = None
    found = False
    sentences = _SENTENCE_SPLIT_RE.split(_CAMERA_RETREAT_RE.sub("", text))
    clauses = [(i, clause) for i, sentence in enumerate(sentences) for clause in _CLAUSE_SPLIT_RE.split(sentence)]
    last_emotion = max((n for n, (_, clause) in enumerate(clauses) if _live_clusters(clause)), default=0)
    for n, (i, clause) in enumerate(clauses):
        if n < last_emotion or not _live_matches(_SETTLE_CUE_RE, clause):
            continue
        found = True
        same_sentence = [c for j, c in clauses[n + 1:] if j == i and (_HOLD_RE.search(c) or _SETTLE_CUE_RE.search(c))]
        held = [sec for c in (clause, *same_sentence) for sec in _seconds(c)]
        if not held:
            held = [float(end) - float(start) for start, end in _SECOND_RANGE_RE.findall(sentences[i])]
        best = max([*held, *([best] if best is not None else [])], default=None)
    if not found:
        return {"rule": "missing_settle_phase", "detail": "Dynamic emotional acting requires a >=1s settle/pull-back cue to avoid abrupt cutoff."}
    if best is None or best < _MIN_SETTLE_SEC:
        stated = "no duration" if best is None else f"{best:g}s"
        return {"rule": "settle_too_short", "detail": f"State a settle of at least 1 second, e.g. '收回情绪，静止 1 秒' (found {stated})."}
    return None


def _signal_parts(text: str) -> list[str]:
    """Distinct body parts performing a signal. The closing settle sentence only withdraws one, so it is excluded."""
    sentences = [part for part in _SENTENCE_SPLIT_RE.split(text.replace(SILENT_SHOT_NEGATIVE_LOCK, "")) if part.strip()]
    if len(sentences) > 1 and _live_matches(_SETTLE_CUE_RE, sentences[-1]):
        sentences.pop()
    active = "。".join(sentences)
    return [name for name, pattern in _SIGNAL_PARTS.items() if _live_matches(pattern, active)]


def audit_acting_prompt(
    text: str,
    *,
    duration_sec: float = 4.0,
    silent: bool = False,
    model: str | None = None,
) -> dict[str, Any]:
    """Audit a Chinese character acting prompt against overacting result words, multi-turn cramming,
    a missing or sub-second settle, breathing stacking, and silent-shot dialogue.

    ``model`` also enforces that profile's ``max_signals`` and ``require_part_and_second``.
    The rules are keyword-based and Chinese-only: other languages are refused, not passed.
    """
    def refuse(rule: str, detail: str) -> dict[str, Any]:
        return {"passed": False, "violations": [{"rule": rule, "detail": detail}]}

    if not isinstance(text, str) or not text.strip():
        return refuse("empty_prompt", "Prompt text is required.")
    if not isinstance(silent, bool):
        return refuse("invalid_silent_flag", "silent must be a boolean.")
    duration = finite_number(duration_sec)
    if duration is None or duration <= 0:
        return refuse("invalid_duration_sec", "duration_sec must be a finite positive number.")
    model_key = None if model is None else str(model).strip().casefold()
    if model_key is not None and model_key not in MODEL_ACTING_PROFILES:
        return refuse("unsupported_model", f"No acting profile for '{model_key}'.")
    if len(re.findall(r"[A-Za-z]{2,}", text)) > len(re.findall(r"[\u4e00-\u9fff]", text)):
        return refuse("unsupported_language", "Acting rules only cover Chinese prompts.")

    violations: list[dict[str, str]] = []
    clean = re.sub(r"(?<=[\u4e00-\u9fff])[^\S\n]+(?=[\u4e00-\u9fff])", "", text.strip())
    hits = _overacting_hits(clean)
    if hits:
        suggestions = [f"{w} -> {OVERACTING_RESULT_WORDS[w]}" for w in hits]
        violations.append({
            "rule": "overacting_result_words",
            "detail": "; ".join(suggestions),
        })

    matched_clusters = _live_clusters(clean)
    if duration <= 4.0 and len(matched_clusters) > 1:
        violations.append({
            "rule": "too_many_emotional_turns",
            "detail": f"Multiple emotional turns in <=4s shot ({', '.join(matched_clusters)}); keep at most 1 turn.",
        })

    settle = _settle_violation(clean) if matched_clusters else None
    if settle:
        violations.append(settle)

    breath_hits = [p for p in _BREATH_PARTS if p in clean]
    if len(breath_hits) >= 2:
        violations.append({
            "rule": "breathing_cue_stacked",
            "detail": f"Choose only 1 breathing anchor instead of stacking: {', '.join(breath_hits)}.",
        })

    if silent:
        if not any(not _DOUBLE_NEGATION_RE.search(clean[:m.start()]) for m in _SILENT_LOCK_RE.finditer(clean)):
            violations.append({
                "rule": "missing_silent_mouth_lock",
                "detail": "Silent character shot must explicitly lock mouth closed / no speaking.",
            })
        if _live_matches(_SPEECH_RE, clean):
            violations.append({
                "rule": "dialogue_in_silent_shot",
                "detail": "Silent character shot must not describe spoken dialogue.",
            })

    if model_key is not None:
        profile = MODEL_ACTING_PROFILES[model_key]
        parts = _signal_parts(clean)
        if len(parts) > profile["max_signals"]:
            violations.append({
                "rule": "too_many_signals",
                "detail": f"{model_key} allows {profile['max_signals']} micro-expression signal(s), found {len(parts)}: {', '.join(parts)}.",
            })
        if profile["require_part_and_second"] and not (parts and (_seconds(clean) or _SECOND_RANGE_RE.search(clean))):
            violations.append({
                "rule": "missing_part_or_second",
                "detail": f"{model_key} needs a named body part and a time in seconds.",
            })

    return {
        "passed": not violations,
        "violations": violations,
        "overacting_hits": hits,
        "emotion_clusters": matched_clusters,
    }


def build_micro_acting_timeline(
    rise: str,
    turn: str,
    release: str,
    settle: str,
    *,
    model: str = "kling",
    silent: bool = True,
) -> dict[str, Any]:
    """Build a 4-beat (0-1s rise, 1-2s turn, 2-3s release, 3-4s settle) micro-acting timeline
    calibrated per video model with optional silent-shot negative lock.

    The compiled prompt must pass ``audit_acting_prompt`` for the same model, or no prompt is returned.
    """
    model_key = str(model or "").strip().casefold()
    if model_key not in MODEL_ACTING_PROFILES:
        return {"passed": False, "failures": [f"unsupported_model:{model_key or 'empty'}"], "prompt": ""}
    if not isinstance(silent, bool):
        return {"passed": False, "failures": ["silent_must_be_bool"], "prompt": ""}

    beats = {"rise": rise, "turn": turn, "release": release, "settle": settle}
    failures: list[str] = []
    cleaned: dict[str, str] = {}
    for name, val in beats.items():
        s = val.strip().rstrip("。；;，,. ") if isinstance(val, str) else ""
        if not s:
            failures.append(f"missing_beat:{name}")
            continue
        cleaned[name] = s
        failures.extend(f"overacting_word_in_{name}:{word}" for word in _overacting_hits(s))
    if "settle" in cleaned and not _live_matches(_SETTLE_CUE_RE, cleaned["settle"]):
        failures.append("settle_beat_without_settle_cue")

    if failures:
        return {"passed": False, "failures": failures, "prompt": ""}

    profile = MODEL_ACTING_PROFILES[model_key]
    segments = [
        f"第 0 到 1 秒（起）：{cleaned['rise']}",
        f"第 1 到 2 秒（转）：{cleaned['turn']}",
        f"第 2 到 3 秒（释）：{cleaned['release']}",
        f"第 3 到 4 秒（收）：{cleaned['settle']}",
    ]
    if silent:
        segments.append(SILENT_SHOT_NEGATIVE_LOCK)
    timeline = "。".join(segments) + "。"
    audit = audit_acting_prompt(timeline, duration_sec=4.0, silent=silent, model=model_key)
    if not audit["passed"]:
        return {"passed": False, "failures": [f"audit:{v['rule']}" for v in audit["violations"]], "prompt": ""}
    return {
        "passed": True,
        "failures": [],
        "model": model_key,
        "profile": dict(profile),
        "silent": silent,
        "segments": segments,
        "prompt": f"{_MODEL_DIRECTIVES[model_key]}。{timeline}",
    }


_BILINGUAL_CAMERA_FAMILIES: dict[str, tuple[re.Pattern[str], re.Pattern[str]]] = {
    "push": (
        re.compile(r"推镜|推进(?!项目|剧情|工作|进度|流程|情节)|推近|慢推|前推"),
        re.compile(r"\b(?:doll(?:y|ies|ying)|push(?:es|ing)?|zoom(?:s|ing)?)[\s-]+(?:slowly[\s-]+)?(?:in|forward)\b", re.I),
    ),
    "pull": (
        re.compile(r"拉镜|拉远|后拉|拉开(?!窗|门|帘|抽屉|距离|差距)|拉出"),
        re.compile(r"\b(?:(?:doll(?:y|ies|ying)|zoom(?:s|ing)?)[\s-]+(?:slowly[\s-]+)?(?:out|back|backward)|pull(?:s|ing)?[\s-]+(?:slowly[\s-]+)?(?:back|out|away))\b", re.I),
    ),
    "pan": (
        re.compile(r"摇镜|摇摄|横摇|甩镜"),
        re.compile(r"\b(?:pan(?:s|ning)?[\s-]+(?:left|right)|whip[\s-]+pan(?:s|ning)?|smooth[\s-]+pan)\b", re.I),
    ),
    "orbit": (
        re.compile(r"环绕|绕镜|绕拍"),
        re.compile(r"\b(?:orbit(?:s|ing)?|360[\s-]*(?:degrees?|deg)[\s-]+(?:orbit|spin|rotation)|arc(?:s|ing)?[\s-]+around)\b", re.I),
    ),
    "track": (
        re.compile(r"跟拍|跟移|平行跟随"),
        re.compile(r"\b(?:tracking[\s-]+shot|follow[\s-]+shot|parallel[\s-]+tracking)\b", re.I),
    ),
}
_NOT_A_SUBJECT = (
    r"(?!(?:the|an?|it|at|in|on|of|by|to|from|with|for|and|then|while|over|through|around|round|slowly|smoothly|gently|"
    r"steadily|shot|camera|move|movement|motion|path|left|right|clockwise|counterclockwise|degrees?|once|twice|shots)\b)"
)
_ORBIT_CENTER_RE = re.compile(
    r"以(?![\d\s])[^\s，。,.;；]{1,24}为(?:圆心|中心)"
    r"|围绕(?![\d\s])[^\s，。,.;；]{1,24}"
    r"|环绕着?(?!一圈|一周|半圈|半周|拍摄|运镜|镜头|移动|旋转|缓慢|平稳|匀速|慢速|低速|快速|全景|飞行|跟拍|推|拉|式|后|并|再|且|时|的|至|到|从|着)"
    r"(?:[\u4e00-\u9fff]{2}|[A-Za-z]{2})"
    r"|\b(?:orbit(?:s|ing)?|arc(?:s|ing)?|centered)(?:[\s-]+(?:shot|slowly|smoothly|gently|steadily|around|round|on))*[\s-]+"
    rf"(?:(?:the|an?|her|his|their)\s+)?{_NOT_A_SUBJECT}(?:[A-Za-z][\w-]+|[\u4e00-\u9fff]{{2,}})",
    re.I,
)
_CAMERA_TEXT_FIELDS = ("camera_movement", "prompt", "composition", "subject")


def validate_camera_v11_guardrails(shot: dict[str, Any]) -> dict[str, Any]:
    """Validate v1.1 camera guardrails: no bilingual duplicate move, orbit must name center
    subject, and no conflicting opposite directions (e.g., push + pull) in one shot.
    """
    if not isinstance(shot, dict) or not shot:
        return {"passed": False, "violations": [{"rule": "invalid_shot", "detail": "shot must be a non-empty dict."}]}

    fields = [shot[k] for k in _CAMERA_TEXT_FIELDS if shot.get(k) is not None]
    if any(not isinstance(value, str) for value in fields):
        return {"passed": False, "violations": [{"rule": "invalid_field_type", "detail": "Camera fields must be strings."}]}
    text = " ".join(fields).strip()
    if not text:
        return {"passed": False, "violations": [{"rule": "empty_shot_text", "detail": f"Provide text in one of: {', '.join(_CAMERA_TEXT_FIELDS)}."}]}
    violations: list[dict[str, str]] = []
    moves = {
        family: tuple(bool(_live_matches(pattern, text)) for pattern in patterns)
        for family, patterns in _BILINGUAL_CAMERA_FAMILIES.items()
    }

    # 1. No bilingual duplicate of the same camera movement family
    for family, (in_chinese, in_english) in moves.items():
        if in_chinese and in_english:
            violations.append({
                "rule": "bilingual_duplicate_camera_move",
                "detail": f"Camera move '{family}' written in both Chinese and English risks double-strength motion.",
            })

    # 2. Conflicting opposite directions in one shot (push + pull)
    if any(moves["push"]) and any(moves["pull"]):
        violations.append({
            "rule": "conflicting_camera_directions",
            "detail": "Do not combine push-in and pull-back in a single shot prompt.",
        })

    # 3. Orbit must explicitly name the center subject
    if (any(moves["orbit"]) or "360°" in text) and not _ORBIT_CENTER_RE.search(text):
        violations.append({
            "rule": "orbit_missing_center_subject",
            "detail": "Orbit shots must explicitly specify the center subject (e.g. '以主角为圆心' or 'around subject').",
        })

    return {"passed": not violations, "violations": violations}
