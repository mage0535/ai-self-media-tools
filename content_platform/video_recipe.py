"""Visual recipe planning and validation for the legacy pipeline and its command-line scripts.

Studio films do not use these recipes. ``studio/recipes.py`` is the only source of a Studio film's
look. Studio imports one function from here, ``platform_safe_zone``, for optional overlay blocks.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY = ROOT / "config" / "video_effect_modules.json"
_REGISTRY_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}
_PLATFORM_ALIASES = {"douyin_ai": "douyin", "douyin_pet": "douyin", "xhs": "xiaohongshu"}


def _normalize_platform(platform: str) -> str:
    key = str(platform or "").strip().casefold()
    return _PLATFORM_ALIASES.get(key, key)


def _compile_registry_index(registry: dict[str, Any]) -> dict[str, Any]:
    fonts_raw = registry.get("commercial_fonts") or []
    allowed_fonts = frozenset(
        str(val).casefold()
        for item in fonts_raw if isinstance(item, dict)
        for val in (item.get("family"), item.get("fallback")) if val
    )
    default_font = fonts_raw[0]["family"] if (fonts_raw and isinstance(fonts_raw[0], dict) and fonts_raw[0].get("family")) else "Noto Sans CJK SC"
    forbidden_by_plat: dict[str, tuple[tuple[float, float, float, float, str], ...]] = {}
    for plat, spec in (registry.get("platform_safe_zones") or {}).items():
        if not isinstance(spec, dict):
            continue
        boxes: list[tuple[float, float, float, float, str]] = []
        top_pct = float(spec.get("top_pct") or 0.0)
        if top_pct > 0:
            boxes.append((0.0, 0.0, 1.0, top_pct, "top_safe_zone"))
        right_pct = float(spec.get("right_ui_pct") or 0.0)
        if right_pct > 0:
            boxes.append((1.0 - right_pct, 0.0, right_pct, 1.0, "right_ui_buttons"))
        bottom_pct = float(spec.get("bottom_copy_pct") or 0.0)
        if bottom_pct > 0:
            boxes.append((0.0, 1.0 - bottom_pct, 1.0, bottom_pct, "bottom_copy_zone"))
        ai_box = spec.get("ai_badge_box")
        if isinstance(ai_box, dict):
            boxes.append((float(ai_box["x"]), float(ai_box["y"]), float(ai_box["w"]), float(ai_box["h"]), str(ai_box.get("label") or "ai_badge")))
        forbidden_by_plat[str(plat).casefold()] = tuple(boxes)
    return {"registry": registry, "allowed_fonts": allowed_fonts, "default_font": default_font, "forbidden_by_plat": forbidden_by_plat}


def _get_compiled_registry(registry: dict[str, Any] | None = None, path: str | Path | None = None) -> dict[str, Any]:
    if registry is not None:
        return _compile_registry_index(registry)
    source = DEFAULT_REGISTRY if path is None else Path(path)
    try:
        st = os.stat(source)
    except OSError:
        return _compile_registry_index({"version": "video_effect_modules_v1", "modules": {}, "template_families": {}})
    cache_key = (str(source), st.st_mtime_ns, st.st_size)
    compiled = _REGISTRY_CACHE.get(cache_key)
    if compiled is None:
        compiled = _compile_registry_index(json.loads(source.read_text(encoding="utf-8-sig")))
        if len(_REGISTRY_CACHE) >= 8:
            _REGISTRY_CACHE.clear()
        _REGISTRY_CACHE[cache_key] = compiled
    return compiled


def load_effect_module_registry(path: str | Path | None = None) -> dict[str, Any]:
    return _get_compiled_registry(path=path)["registry"]


def platform_safe_zone(platform: str, registry: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Configured safe-zone insets for a platform, or None when no geometry is on record."""
    zones = _get_compiled_registry(registry=registry)["registry"].get("platform_safe_zones") or {}
    spec = zones.get(_normalize_platform(platform))
    return dict(spec) if isinstance(spec, dict) else None


DEFAULT_EXEMPLAR = "clean_talking_head"
DEFAULT_REQUIRED_KEYS = {
    "template_family",
    "modules",
    "style_variants",
    "asset_strategy",
    "selection_reason",
    "differentiation_reason",
    "scene_asset_match",
    "avoid",
}


def build_visual_recipe(
    plan: dict[str, Any] | None,
    *,
    script_body: str = "",
    title: str = "",
    prompt: str = "",
    platform: str = "",
    cinema_scenes: list[dict[str, Any]] | None = None,
    shotcraft_plan: dict[str, Any] | None = None,
    visual_assets: dict[str, Any] | None = None,
    recent_templates: list[str] | None = None,
    performance_weights: dict[str, float] | None = None,
    registry: dict[str, Any] | None = None,
    adaptive_routing: bool = False,
) -> dict[str, Any]:
    """Build a conservative recipe from the existing plan and verified modules.

    Adaptive exemplar routing is experimental and opt-in: pass ``adaptive_routing=True``
    (or set it on the plan). An explicit ``template_family`` always wins, so the
    recipe never names an exemplar whose family and modules were not applied.
    """
    plan = plan or {}
    registry = registry or load_effect_module_registry()
    explicit = plan.get("visual_recipe")
    if isinstance(explicit, dict) and explicit:
        recipe = dict(explicit)
    else:
        selected_pipeline = str(plan.get("selected_pipeline") or "knowledge_card_video")
        adaptive = None
        if (adaptive_routing or plan.get("adaptive_routing") is True) and not plan.get("template_family"):
            adaptive = select_adaptive_exemplar(
                title=title or str(plan.get("title") or plan.get("topic") or ""),
                script_body=script_body,
                prompt=prompt or str(plan.get("prompt") or ""),
                platform=platform or str((plan.get("platforms") or [""])[0]),
                visual_assets=visual_assets or {},
                recent_templates=recent_templates or list(plan.get("recent_templates") or []),
                performance_weights=performance_weights or dict(plan.get("performance_weights") or {}),
                modality=str(plan.get("modality") or "short_video"),
                registry=registry,
            )
        template_family = str(plan.get("template_family") or (adaptive or {}).get("template_family") or "knowledge_card_motion_case")
        effect_stack = [str(item) for item in (plan.get("effect_stack") or []) if str(item).strip()][:8]
        if not effect_stack:
            effect_stack = (adaptive or {}).get("modules") or _default_modules(selected_pipeline, template_family, registry)[:8]
        scene_count = max(3, min(8, len(cinema_scenes or []) or len(_beats(script_body)) or 3))
        has_visual_assets = bool((visual_assets or {}).get("assignments"))
        recipe = {
            "version": "visual_recipe_v1",
            "auto_generated": True,
            "selected_pipeline": selected_pipeline,
            "content_form": str(plan.get("content_form") or selected_pipeline),
            "template_family": template_family,
            "modules": effect_stack,
            "style_variants": _style_variants(cinema_scenes or [], plan, title, script_body),
            # Part of the core fingerprint: changing this text blinds the 7-day reuse gate to older rows.
            "asset_strategy": {
                "primary": "verified_visual_assets" if has_visual_assets else "generated_or_stock_visual_assets",
                "fallback": "html_css_knowledge_card_fallback",
                "forbidden": ["random_unmatched_background", "single_static_background_loop"],
            },
            "selection_reason": _selection_reason(selected_pipeline, template_family, title),
            "differentiation_reason": _differentiation_reason(selected_pipeline, template_family, plan, title),
            "scene_asset_match": _scene_asset_match(scene_count, visual_assets or {}),
            "requires_visual_asset_resolution": not has_visual_assets,
            "avoid": [
                "same_template_as_last_7_days",
                "same_recipe_fingerprint",
                "same_bgm_fingerprint",
                "cross_platform_final_reuse",
            ],
        }
        if adaptive:
            recipe.update(
                adaptive_exemplar=adaptive["exemplar_id"],
                adaptive_scores=adaptive["feature_scores"],
                asset_mode=adaptive["asset_mode"],
                commercial_font=adaptive["commercial_font"],
                restraint_guard=dict(registry.get("restraint_policy") or {}),
                selection_reason=adaptive["selection_reason"],
                requires_external_media=not has_visual_assets and adaptive["asset_mode"] != "pure_programmatic",
            )
    if "clay_motion_remake" in plan and plan.get("clay_motion_remake") is not None:
        clay_spec = plan.get("clay_motion_remake")
        clay_check = validate_clay_motion_remake_contract(clay_spec if isinstance(clay_spec, dict) else None)
        recipe["clay_motion_remake"] = {
            "enabled": True,
            "valid": clay_check["passed"],
            "failures": clay_check["failures"],
            "contract": clay_check["normalized"],
        }
    recipe.setdefault("version", "visual_recipe_v1")
    recipe.setdefault("selected_pipeline", str(plan.get("selected_pipeline") or ""))
    recipe.setdefault("content_form", str(plan.get("content_form") or plan.get("selected_pipeline") or ""))
    recipe.setdefault("template_family", str(plan.get("template_family") or "knowledge_card_motion_case"))
    recipe.setdefault("modules", _default_modules(str(plan.get("selected_pipeline") or ""), str(recipe["template_family"]), registry or load_effect_module_registry()))
    recipe.setdefault("style_variants", _style_variants(cinema_scenes or [], plan, title, script_body))
    recipe.setdefault("asset_strategy", {"primary": "verified_visual_assets", "fallback": "html_css_knowledge_card_fallback", "forbidden": ["random_unmatched_background"]})
    recipe.setdefault("avoid", ["same_recipe_fingerprint", "same_bgm_fingerprint"])
    scene_contract = plan.get("visual_contract") or plan.get("scene_contract") or []
    if scene_contract and not recipe.get("scene_contract_sequence"):
        recipe["scene_contract_sequence"] = _structural_scene_sequence(scene_contract)
    recipe["core_fingerprint"] = recipe_core_fingerprint(recipe)
    recipe["fingerprint"] = recipe_instance_fingerprint(recipe)
    return recipe


def validate_visual_recipe(recipe: dict[str, Any] | None, registry: dict[str, Any] | None = None) -> dict[str, Any]:
    registry = registry or load_effect_module_registry()
    modules_registry = registry.get("modules") if isinstance(registry, dict) else {}
    modules_registry = modules_registry if isinstance(modules_registry, dict) else {}
    failures: list[str] = []
    if not isinstance(recipe, dict) or not recipe:
        return {"passed": False, "failures": ["visual_recipe missing"], "failed_dimensions": ["visual_recipe"]}
    for key in sorted(DEFAULT_REQUIRED_KEYS):
        if recipe.get(key) in (None, "", [], {}):
            failures.append(f"missing {key}")
    modules = recipe.get("modules") if isinstance(recipe.get("modules"), list) else []
    if len(modules) < 3:
        failures.append("modules must include at least 3 entries")
    unknown = [str(item) for item in modules if str(item) not in modules_registry]
    if unknown:
        failures.append("unknown modules: " + ", ".join(unknown[:5]))
    scene_matches = recipe.get("scene_asset_match") if isinstance(recipe.get("scene_asset_match"), list) else []
    if len(scene_matches) < 3:
        failures.append("scene_asset_match must include at least 3 scenes")
    else:
        for index, item in enumerate(scene_matches, 1):
            if not isinstance(item, dict) or not item.get("script_beat") or not item.get("visual_source") or not item.get("match_reason"):
                failures.append(f"scene_asset_match[{index}] incomplete")
                break
    style = recipe.get("style_variants") if isinstance(recipe.get("style_variants"), dict) else {}
    if not all(style.get(key) for key in ["color_mood", "motion_density", "text_layout", "scene_change_interval_sec"]):
        failures.append("style_variants must include color_mood, motion_density, text_layout, scene_change_interval_sec")
    asset = recipe.get("asset_strategy") if isinstance(recipe.get("asset_strategy"), dict) else {}
    if not asset.get("primary") or not asset.get("fallback") or "forbidden" not in asset:
        failures.append("asset_strategy must include primary, fallback, and forbidden")
    avoid = set(str(item) for item in (recipe.get("avoid") or []))
    if "same_recipe_fingerprint" not in avoid:
        failures.append("avoid must include same_recipe_fingerprint")
    if "same_bgm_fingerprint" not in avoid:
        failures.append("avoid must include same_bgm_fingerprint")
    if "clay_motion_remake" in recipe and recipe.get("clay_motion_remake") is not None:
        failures.extend(f"clay_motion_remake:{err}" for err in _clay_block_failures(recipe["clay_motion_remake"]))
    return {
        "passed": not failures,
        "failures": failures,
        "failed_dimensions": ["visual_recipe"] if failures else [],
        "module_count": len(modules),
        "core_fingerprint": recipe.get("core_fingerprint") or recipe_core_fingerprint(recipe),
        "fingerprint": recipe.get("fingerprint") or recipe_instance_fingerprint(recipe),
    }


def recipe_core_fingerprint(recipe: dict[str, Any]) -> str:
    style_source = recipe.get("style_variants") or {}
    style = {
        key: style_source[key]
        for key in ("motion_density", "text_layout", "scene_change_interval_sec")
        if key in style_source
    }
    stable = {
        "selected_pipeline": recipe.get("selected_pipeline") or "",
        "content_form": recipe.get("content_form") or "",
        "template_family": recipe.get("template_family"),
        "modules": recipe.get("modules") or [],
        "style_variants": style,
        "asset_strategy": recipe.get("asset_strategy") or {},
        "dom_structure_signatures": recipe.get("dom_structure_signatures") or [],
        "scene_contract_sequence": _structural_scene_sequence(
            recipe.get("scene_contract_sequence")
            or recipe.get("scene_contract")
            or recipe.get("visual_contract")
            or []
        ),
    }
    blob = json.dumps(stable, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(blob).hexdigest()


def _structural_scene_sequence(scenes: Any) -> list[Any]:
    """Keep ordered scene structure while excluding copy and decoration."""
    sequence: list[Any] = []
    for scene in scenes if isinstance(scenes, (list, tuple)) else []:
        if not isinstance(scene, dict):
            sequence.append(str(scene))
            continue
        sequence.append(
            {
                key: scene[key]
                for key in (
                    "visual_mode",
                    "template_id",
                    "group_motion",
                    "structure_family",
                    "scene_structure_signature",
                    "layout_family",
                    "motion_grammar",
                    "transition_grammar",
                    "shot_grammar",
                )
                if scene.get(key) not in (None, "", [], {})
            }
        )
    return sequence


def recipe_instance_fingerprint(recipe: dict[str, Any]) -> str:
    stable = {
        "core_fingerprint": recipe_core_fingerprint(recipe),
        "style_variants": recipe.get("style_variants") or {},
        "scene_asset_match": recipe.get("scene_asset_match") or [],
        "selection_reason": recipe.get("selection_reason") or "",
    }
    clay = recipe.get("clay_motion_remake")
    if clay is not None:  # absent for ordinary recipes, whose fingerprint must not move
        stable["clay_motion_remake"] = clay.get("contract") if isinstance(clay, dict) else str(clay)
    blob = json.dumps(stable, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(blob).hexdigest()


def recipe_fingerprint(recipe: dict[str, Any]) -> str:
    """Backward-compatible alias for the per-render recipe identity."""
    return recipe_instance_fingerprint(recipe)


def _default_modules(selected_pipeline: str, template_family: str, registry: dict[str, Any]) -> list[str]:
    family = ((registry.get("template_families") or {}).get(template_family) or {}) if isinstance(registry, dict) else {}
    preferred = [str(item) for item in family.get("default_modules") or [] if str(item).strip()]
    if preferred:
        return preferred
    if selected_pipeline == "localized_repost_video":
        return ["source_video_preserved", "localized_repost_packaging", "lower_third_subtitles", "licensed_bgm_mix"]
    return [
        "template_theme",
        "cinema_color_css",
        "cinema_composition_layout",
        "shotcraft_motion_css",
        "motion_card_layouts",
        "lower_third_subtitles",
        "licensed_bgm_mix",
        "post_render_anti_template_gate",
    ]


def _style_variants(cinema_scenes: list[dict[str, Any]], plan: dict[str, Any], title: str = "", script_body: str = "") -> dict[str, Any]:
    scheme = {}
    for scene in cinema_scenes:
        if isinstance(scene, dict) and isinstance(scene.get("color_scheme"), dict):
            scheme = scene["color_scheme"]
            break
    variant = _recipe_variant(plan, title)
    layouts = ["headline_plus_lower_third", "split_screen_steps", "timeline_cards", "large_number_story", "diagonal_hook_cards"]
    moods = ["content_matched", "warm_editorial", "clean_blueprint", "fresh_green", "high_contrast_note"]
    densities = ["medium", "medium_high", "calm", "fast_cut"]
    index = int(variant[:2], 16) if variant else 0
    return {
        "color_mood": str(scheme.get("mood") or plan.get("color_mood") or moods[index % len(moods)]),
        "motion_density": str(plan.get("motion_density") or densities[index % len(densities)]),
        "text_layout": str(plan.get("text_layout") or layouts[index % len(layouts)]),
        "scene_change_interval_sec": plan.get("scene_change_interval_sec") or (3 + index % 4),
        "semantic_visual_pattern": _semantic_visual_pattern(script_body),
        "recipe_variant": variant,
        "variant_driven": not any(plan.get(key) for key in ["color_mood", "motion_density", "text_layout", "scene_change_interval_sec"]),
    }


def _recipe_variant(plan: dict[str, Any], title: str) -> str:
    """Keep same-template videos distinguishable without binding modules to one channel."""
    identity = {
        "platforms": plan.get("platforms") or [],
        "selected_pipeline": plan.get("selected_pipeline") or "",
        "content_form": plan.get("content_form") or "",
        "template_family": plan.get("template_family") or "",
        "title": title or plan.get("topic") or plan.get("title") or "",
    }
    blob = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:12]


def _semantic_visual_pattern(script_body: str) -> str:
    beats = _beats(script_body)
    if not beats:
        return "strategy_default"
    normalized = "|".join(" ".join(beat.casefold().split())[:120] for beat in beats[:8])
    blob = json.dumps({"beat_count": len(beats), "beats": normalized}, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:12]


def _scene_asset_match(count: int, visual_assets: dict[str, Any]) -> list[dict[str, Any]]:
    assignments = list((visual_assets or {}).get("assignments") or [])
    rows = []
    for index in range(max(3, count)):
        item = assignments[index % len(assignments)] if assignments else {}
        rows.append(
            {
                "scene": index + 1,
                "script_beat": str(item.get("script_beat") or item.get("purpose") or f"beat-{index + 1}"),
                "visual_source": str(item.get("background_image") or item.get("image") or item.get("source") or f"planned_generated_or_stock_asset:beat-{index + 1}"),
                "match_reason": str(item.get("match_reason") or item.get("purpose") or f"visual asset must be resolved to match beat-{index + 1} before final publishing"),
            }
        )
    return rows


def _selection_reason(selected_pipeline: str, template_family: str, title: str) -> str:
    return f"{template_family} selected as a starting visual family for {selected_pipeline}; modules are combined per topic rather than fixed per platform. {title[:80]}".strip()


def _differentiation_reason(selected_pipeline: str, template_family: str, plan: dict[str, Any], title: str) -> str:
    platforms = ",".join(str(item) for item in (plan.get("platforms") or [])) or "unspecified-platform"
    form = str(plan.get("content_form") or selected_pipeline)
    variant = _recipe_variant(plan, title)
    return (
        f"{template_family} is varied for {platforms}/{form}: module stack, text layout, color mood, "
        f"scene rhythm, and resolved assets must differ from recent renders; variant={variant}"
    )


def _beats(text: str) -> list[str]:
    return [part.strip() for part in str(text or "").replace("\r", "\n").split("\n") if part.strip()]


_FEATURE_PATTERNS = {
    "contrast": re.compile(r"对比|前后(?!端)|反差|代际|红黑榜|对错|升级|旧版|新版|旧方案|(?<![\d.])3\.0(?![\d%])|(?<![a-z])before\W{0,3}(?:and\W)?after(?![a-z])|(?<![a-z])vs(?![a-z])|区别|淘汰|替代", re.I),
    "checklist": re.compile(r"步骤|清单|避坑|标准|第[一二三四五1-5]步?|教程|拆解|流程|干货|攻略|方法|指南|架构|原理|要点", re.I),
    "qa": re.compile(r"粉丝|私信|问答|提问|有同学问|很多人问|质疑|真假|真的吗|是不是|Q&A|\?|？|评论区问", re.I),
    "cta": re.compile(r"评论区|留言|扣\s*[1-9]|领取|私信|免费|低门槛|福利|引流|置顶|收藏|关注|带走", re.I),
    "narrative": re.compile(r"故事|经历|老板|实诚说|复盘|创业|内心|感受|情绪|那年|那天|真话|金句|观点|思考|朋友", re.I),
    "multi_scene": re.compile(r"多场景|镜头|分屏|画中画|实拍|户外|对比画面|切换|前后效果|展示|演示|视觉|盲测|场景", re.I),
    "local_store": re.compile(r"探店|门店|店铺|小店|老店|招牌|团购|套餐|到店|排队|打卡|同城|本地|门头|堂食|人均|商圈|美食店|咖啡馆|火锅|小吃|进店", re.I),
}


# "这个工具不是用来对比的" is not a comparison. "是不是" is a question, and "不是A而是B" affirms B.
_NEGATED = re.compile(r"(?:(?<!是)不是|并非|无需|不需要|不用|不涉及|不含|并非做)(?:(?!而是)[^，。！？；,.!?;\n]){0,8}$")


def _extract_content_features(title: str, script_body: str, prompt: str = "") -> dict[str, float]:
    """Soft semantic feature extraction (0.0..1.0) without rigid single-keyword lock-in."""
    combined = f"{title}\n{script_body}\n{prompt}"
    scores: dict[str, float] = {}
    for key, pattern in _FEATURE_PATTERNS.items():
        hits = sum(not _NEGATED.search(combined, max(0, m.start() - 10), m.start()) for m in pattern.finditer(combined))
        # Smooth saturating curve: 0 -> 0.0, 1 -> 0.45, 2 -> 0.72, 3+ -> 0.88..1.0
        scores[key] = round(1.0 - (0.55 ** hits), 3) if hits else 0.0
    # Structural bonus for multi-line numbered beats
    if len(_beats(script_body)) >= 4:
        scores["checklist"] = round(min(1.0, scores["checklist"] + 0.15), 3)
    return scores


def finite_number(raw: Any) -> float | None:
    """The value as a finite float, or None for bools, non-numbers, NaN, Inf and ints too large for a float."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    try:
        value = float(raw)
    except OverflowError:
        return None
    return value if math.isfinite(value) else None


_finite = finite_number


def _safe_perf_multiplier(perf: dict[str, Any], eid: str, platform: str = "") -> float:
    """Bare exemplar key, else the sample-weighted mean of this platform's by_creative_key rows."""
    weight = _finite(perf.get(eid))
    if weight is None:
        total = samples = 0.0
        for key, row in perf.items():
            parts = str(key).split("|")
            if len(parts) != 4 or parts[0] != eid or not platform or _normalize_platform(parts[3]) != platform:
                continue
            value = _finite(row.get("feedback_weight") if isinstance(row, dict) else row)
            count = _finite(row.get("completion_sample_count")) if isinstance(row, dict) else 1.0
            if value is not None and count and count > 0:
                total += value * count
                samples += count
        if not samples:
            return 1.0
        weight = total / samples
    return max(0.85, min(1.35, weight))


def select_adaptive_exemplar(
    *,
    title: str = "",
    script_body: str = "",
    prompt: str = "",
    platform: str = "",
    visual_assets: dict[str, Any] | None = None,
    recent_templates: list[str] | None = None,
    performance_weights: dict[str, float] | None = None,
    modality: str = "short_video",
    registry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Adaptively route topic + copy + script + prompt + assets across open exemplars.

    ``recent_templates`` holds the caller's 7-day history, oldest first. Unused exemplars
    always outrank used ones; when all were used, the least recently used one is chosen.
    """
    compiled = _get_compiled_registry(registry=registry)
    exemplars = compiled["registry"].get("adaptive_exemplars") or {}
    features = _extract_content_features(title, script_body, prompt)
    last_used = {str(item).strip().casefold(): i for i, item in enumerate(recent_templates or []) if item is not None and str(item).strip()}
    perf = performance_weights or {}
    norm_platform = _normalize_platform(platform)

    candidates = [(eid, spec) for eid, spec in exemplars.items() if not modality or spec.get("modality") == modality] or list(exemplars.items())
    scored: list[tuple[int, float, str, dict[str, Any]]] = []
    for eid, spec in candidates:
        dot = sum(features.get(k, 0.0) * float(w) for k, w in (spec.get("feature_weights") or {}).items())
        plat_bonus = 0.25 if norm_platform and norm_platform in (spec.get("platforms") or ()) else 0.0
        perf_mult = _safe_perf_multiplier(perf, eid, norm_platform)
        used_at = max(last_used.get(eid.casefold(), -1), last_used.get(str(spec.get("template_family") or "").casefold(), -1))
        scored.append((used_at, round((dot + plat_bonus) * perf_mult, 4), eid, spec))

    no_signal = not any(features.values())
    scored.sort(key=lambda row: (row[0], no_signal and row[2] != DEFAULT_EXEMPLAR, -row[1], row[2] != DEFAULT_EXEMPLAR, row[2]))
    _, best_score, best_id, best_spec = scored[0] if scored else (-1, 0.0, DEFAULT_EXEMPLAR, {})

    has_real_assets = bool((visual_assets or {}).get("assignments") or (visual_assets or {}).get("clips"))
    asset_mode = (
        "real_broll_first" if has_real_assets
        else ("hybrid_still_to_video" if features.get("multi_scene", 0.0) >= 0.65 and best_spec.get("preferred_asset_mode") == "hybrid_still_to_video" else "pure_programmatic")
    )
    top_feats = [k for k, v in sorted(features.items(), key=lambda kv: -kv[1]) if v > 0][:3]
    return {
        "exemplar_id": best_id,
        "label": best_spec.get("label", best_id),
        "modality": best_spec.get("modality", modality),
        "template_family": best_spec.get("template_family", "knowledge_card_motion_case"),
        "modules": list(best_spec.get("default_modules") or ()),
        "asset_mode": asset_mode,
        "feature_scores": features,
        "commercial_font": compiled["default_font"],
        "selection_reason": f"adaptive_exemplar={best_id} (score={best_score}, asset_mode={asset_mode}, signals={','.join(top_feats) or 'general'}, avoided={len(last_used)})",
        "candidates": [{"id": eid, "score": sc} for _, sc, eid, _ in scored[:4]],
    }


def validate_safe_zone(
    platform: str,
    overlay_boxes: list[dict[str, Any]],
    registry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify normalized (0..1) overlay boxes stay in-bounds and avoid top/right/bottom UI + official AI badges."""
    key = _normalize_platform(platform)
    forbidden = _get_compiled_registry(registry=registry)["forbidden_by_plat"].get(key)
    if not forbidden:
        # No geometry on record proves nothing, so an unlisted platform fails closed.
        return {"passed": False, "platform": key, "collisions": [{"overlay": "*", "zone": "unsupported_platform"}]}

    collisions: list[dict[str, str]] = []
    for box in overlay_boxes:
        name = str(box.get("name") or "overlay")
        try:
            x, y, w, h = (float(box[k]) for k in ("x", "y", "w", "h"))
        except (KeyError, TypeError, ValueError, OverflowError):
            collisions.append({"overlay": name, "zone": "invalid_box"})
            continue
        if not all(math.isfinite(v) for v in (x, y, w, h)) or w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > 1.0 + 1e-6 or y + h > 1.0 + 1e-6:
            collisions.append({"overlay": name, "zone": "out_of_bounds"})
            continue
        for zx, zy, zw, zh, zlabel in forbidden:
            if not (x + w <= zx or zx + zw <= x or y + h <= zy or zy + zh <= y):
                collisions.append({"overlay": name, "zone": zlabel})
    return {"passed": not collisions, "platform": key, "collisions": collisions}


def validate_commercial_font(font_family: str, registry: dict[str, Any] | None = None) -> dict[str, Any]:
    """Verify font family is in the 100% free-commercial CJK font whitelist."""
    allowed = _get_compiled_registry(registry=registry)["allowed_fonts"]
    return {"passed": str(font_family or "").strip().casefold() in allowed, "font_family": font_family, "allowed_count": len(allowed)}


def plan_micro_sfx(
    beat_times_sec: list[float],
    *,
    min_interval_sec: float = 3.0,
    db_level: float = -14.0,
) -> list[dict[str, Any]]:
    """Schedule restrained royalty-free micro-SFX (<=1 per 3-4s, -16..-12 dB) without altering speech clock."""
    raw_db = -14.0 if _finite(db_level) is None else _finite(db_level)
    raw_iv = 3.0 if _finite(min_interval_sec) is None else _finite(min_interval_sec)
    clamped_db = round(max(-16.0, min(-12.0, raw_db)), 1)
    interval = max(3.0, raw_iv)
    valid_times = sorted(x for x in map(_finite, beat_times_sec) if x is not None and x >= 0.0)
    events: list[dict[str, Any]] = []
    last = -interval
    for raw_t in valid_times:
        if raw_t - last >= interval - 1e-6:
            events.append({"at_sec": round(raw_t, 3), "sfx": ("soft_whoosh", "light_thud")[len(events) & 1], "gain_db": clamped_db, "preserves_speech_clock": True})
            last = raw_t
    return events


_CAPTION_SIGNALS: dict[str, re.Pattern[str]] = {
    "code_terminal": re.compile(r"代码|开源|终端|脚本|CLI|Git|API|部署|命令|调试", re.I),
    "clean_news": re.compile(r"报告|政策|行业|财报|简报|公告|新闻|数据|对比", re.I),
    "frosted_glass": re.compile(r"笔记|复盘|方法|手账|生活|审美|原则|故事|温柔", re.I),
    "high_contrast_beast": re.compile(r"避坑|翻车|千万别|警惕|红黑榜|暴雷|坑|必看", re.I),
    "pop_bounce": re.compile(r"tips|hack|fast|quick|3步|三步|技巧|干货|秒懂", re.I),
}


def select_caption_theme(
    title: str = "",
    script_body: str = "",
    *,
    platform: str = "",
    recent_themes: list[str] | None = None,
    registry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Select a commercial-font-safe word-level caption theme with platform affinity and LRU anti-repetition."""
    reg = registry if isinstance(registry, dict) else load_effect_module_registry()
    themes = reg.get("caption_themes") or {}
    if not themes:
        return {"theme_id": "karaoke_underline", "font": "Noto Sans CJK SC", "style": "underline"}
    plat = _normalize_platform(platform)
    combined = f"{title or ''}\n{str(script_body or '')[:1000]}"
    recent = [str(t).strip() for t in (recent_themes or []) if str(t).strip() in themes]
    recency = {t: idx for idx, t in enumerate(recent)}
    seed = int(hashlib.sha256(f"{title or ''}|{plat}".encode("utf-8")).hexdigest()[:8], 16)
    scored = []
    for pos, (tid, spec) in enumerate(themes.items()):
        if not isinstance(spec, dict):
            continue
        pat = _CAPTION_SIGNALS.get(tid)
        hits = len(pat.findall(combined)) if pat else 0
        signal = (1.0 - (0.55 ** hits) if hits else 0.0) + (0.35 if plat and plat in (spec.get("platforms") or []) else 0.0)
        tie = ((seed + pos * 13) % 100) / 10000.0
        used_rank = recency.get(tid, -1)
        scored.append((0 if used_rank < 0 else 1, used_rank, -(signal + tie), tid, spec))
    if not scored:
        return {"theme_id": "karaoke_underline", "font": "Noto Sans CJK SC", "style": "underline"}
    scored.sort()
    _, _, _, chosen_id, chosen_spec = scored[0]
    return {"theme_id": chosen_id, **chosen_spec}


_WAN_PRESET_SIGNALS: dict[str, re.Pattern[str]] = {
    "pet_warm_daylight": re.compile(r"猫|狗|宠|幼犬|柯基|爪|喂食|遛狗|pet|cat|dog", re.I),
    "tech_desk_macro": re.compile(r"AI|代码|开源|软件|电脑|键盘|插件|表格|工具|屏幕", re.I),
    "calm_kitchen_natural": re.compile(r"厨房|做饭|冰箱|食材|晚饭|咖啡|茶|美食|kitchen", re.I),
    "minimal_studio_product": re.compile(r"产品|评测|开箱|对比|手机|耳机|充电|硬件|商品", re.I),
    "urban_golden_hour": re.compile(r"通勤|出行|城市|街拍|户外|旅行|下班|阳光", re.I),
    "cozy_window_ambient": re.compile(r"复盘|故事|思考|阅读|写作|独处|感悟|习惯", re.I),
    "clean_corridor_tracking": re.compile(r"流程|架构|步骤|拆解|体系|工厂|车间|路线", re.I),
    "editorial_rim_portrait": re.compile(r"口播|观点|访谈|职场|汇报|老板|管理|沟通", re.I),
}


def select_wan_cinematography_preset(
    topic: str = "",
    *,
    platform: str = "",
    i2v: bool = False,
    recent_presets: list[str] | None = None,
    registry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Select a structured Wan 2.2 camera/lighting/micro-motion preset (6-layer T2V or motion-only I2V)."""
    reg = registry if isinstance(registry, dict) else load_effect_module_registry()
    presets = reg.get("wan_cinematography_presets") or {}
    if not presets:
        return {"preset_id": "default", "prompt_fragment": "Locked eye-level camera, soft natural daylight."}
    plat = str(platform or "").strip().casefold()
    topic_text = str(topic or "")
    recent = [str(p).strip() for p in (recent_presets or []) if str(p).strip() in presets]
    recency = {p: idx for idx, p in enumerate(recent)}
    seed = int(hashlib.sha256(f"{topic_text}|{plat}".encode("utf-8")).hexdigest()[:8], 16)
    scored = []
    for pos, (pid, spec) in enumerate(presets.items()):
        if not isinstance(spec, dict):
            continue
        pat = _WAN_PRESET_SIGNALS.get(pid)
        hits = len(pat.findall(topic_text)) if pat else 0
        signal = (1.0 - (0.55 ** hits) if hits else 0.0) + (0.45 if plat and plat in (spec.get("platforms") or []) else 0.0)
        tie = ((seed + pos * 17) % 100) / 10000.0
        used_rank = recency.get(pid, -1)
        scored.append((0 if used_rank < 0 else 1, used_rank, -(signal + tie), pid, spec))
    if not scored:
        return {"preset_id": "default", "i2v": bool(i2v), "prompt_fragment": "Locked eye-level camera, soft natural daylight."}
    scored.sort()
    _, _, _, pid, spec = scored[0]
    if i2v:
        fragment = str(spec.get("i2v_motion_only") or "Locked eye-level camera, calm natural motion.")
    else:
        parts = [
            str(spec.get("tags") or "").strip(),
            f"Camera: {spec['camera']}." if spec.get("camera") else "",
            f"Lighting: {spec['lighting']}." if spec.get("lighting") else "",
            f"Background dynamics: {spec['micro_motion']}." if spec.get("micro_motion") else "",
        ]
        fragment = " ".join(p for p in parts if p)
    return {"preset_id": pid, "i2v": bool(i2v), "prompt_fragment": fragment, **spec}


def _clean_cover_title(title: str, max_chars: int = 14) -> str:
    raw = re.sub(r"[\r\n\t]+", " ", str(title or "")).strip()
    if not raw:
        return "核心拆解"
    # Split on common Chinese/ASCII punctuation to keep a punchy cover phrase without cutting words mid-number.
    head = re.split(r"[：:|｜—\-，,。！？!?]", raw, maxsplit=1)[0].strip() or raw
    if len(head) <= max_chars:
        return head
    return raw[:max_chars].rstrip("，,、：: ")


def _extract_hashtags(title: str, script_body: str, topic: str, platform: str) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()
    for raw in re.findall(r"#([\w\u4e00-\u9fff]{2,20})", f"{title} {script_body} {topic}"):
        key = raw.casefold()
        if key not in seen:
            seen.add(key)
            tags.append(f"#{raw}")
    candidates = [
        topic.strip(),
        _clean_cover_title(title, 10),
        {"douyin": "抖音干货", "xiaohongshu": "小红书笔记", "shipinhao": "视频号精选", "bilibili": "B站拆解"}.get(_normalize_platform(platform), "实用拆解"),
        "实战复盘",
    ]
    for item in candidates:
        cleaned = re.sub(r"[^\w\u4e00-\u9fff]+", "", str(item or ""))[:14]
        if len(cleaned) >= 2 and cleaned.casefold() not in seen:
            seen.add(cleaned.casefold())
            tags.append(f"#{cleaned}")
        if len(tags) >= 5:
            break
    return tags[:5]


def build_four_plus_one_metadata(
    *,
    title: str,
    script_body: str = "",
    platform: str = "douyin",
    topic: str = "",
    hashtags: list[str] | None = None,
    comment_starter: str = "",
    overrides: dict[str, Any] | None = None,
    cover_main_title: str | None = None,
    cover_subtitle: str | None = None,
    publish_title: str | None = None,
    search_hashtags: list[str] | None = None,
) -> dict[str, Any]:
    """Build 4+1 publishing metadata (cover main/sub, publish title, search hashtags, comment starter).

    Supports per-field override via ``overrides`` dict or explicit keyword arguments.
    """
    norm_plat = _normalize_platform(platform) or "douyin"
    beats = _beats(script_body)
    first_beat = beats[0] if beats else str(title or "").strip()
    clean_title = str(title or topic or "实用内容拆解").strip()

    default_cover_main = _clean_cover_title(clean_title, max_chars=14)
    default_cover_sub = _clean_cover_title(first_beat if first_beat != clean_title else (topic or "关键步骤一屏看懂"), max_chars=18)
    default_publish_title = clean_title if len(clean_title) <= 30 else clean_title[:30].rstrip("，,、：: ")
    default_hashtags = [
        tag if str(tag).startswith("#") else f"#{str(tag).strip()}"
        for tag in (hashtags if hashtags is not None else _extract_hashtags(clean_title, script_body, topic, norm_plat))
        if str(tag).strip()
    ]
    default_comment = str(comment_starter or "").strip() or (
        f"关于「{default_cover_main}」，你目前最容易卡在哪一步？评论区留言我按高频问题补一条实操清单。"
    )

    result: dict[str, Any] = {
        "platform": norm_plat,
        "cover_main_title": default_cover_main,
        "cover_subtitle": default_cover_sub,
        "publish_title": default_publish_title,
        "search_hashtags": default_hashtags,
        "comment_starter": default_comment,
        "overridden_fields": [],
    }

    merged_overrides: dict[str, Any] = {}
    if isinstance(overrides, dict):
        merged_overrides.update(overrides)
    explicit_kw = {
        "cover_main_title": cover_main_title,
        "cover_subtitle": cover_subtitle,
        "publish_title": publish_title,
        "search_hashtags": search_hashtags,
    }
    for k, v in explicit_kw.items():
        if v is not None:
            merged_overrides[k] = v

    allowed_fields = ("cover_main_title", "cover_subtitle", "publish_title", "search_hashtags", "comment_starter")
    overridden: list[str] = []
    for field in allowed_fields:
        if field in merged_overrides and merged_overrides[field] is not None:
            val = merged_overrides[field]
            if field == "search_hashtags":
                if isinstance(val, str):
                    val = [tok.strip() for tok in re.split(r"[\s,，]+", val) if tok.strip()]
                result[field] = [t if str(t).startswith("#") else f"#{str(t).strip()}" for t in val if str(t).strip()]
            else:
                result[field] = str(val).strip()
            overridden.append(field)
    result["overridden_fields"] = overridden
    return result


_MATERIAL_PROCESS_MAP = {
    "real": "real_footage",
    "camera": "real_footage",
    "broll": "real_footage",
    "real_footage": "real_footage",
    "screencast": "screen_recording",
    "screen": "screen_recording",
    "screen_recording": "screen_recording",
    "remotion": "programmatic_diagram",
    "diagram": "programmatic_diagram",
    "svg": "programmatic_diagram",
    "html": "programmatic_diagram",
    "programmatic_diagram": "programmatic_diagram",
    "i2v": "still_to_video",
    "still_to_video": "still_to_video",
    "ai_video": "ai_generated_video",
    "generated_video": "ai_generated_video",
    "t2v": "ai_generated_video",
    "v2v": "ai_generated_video",
    "r2v": "ai_generated_video",
    "ai_generated_video": "ai_generated_video",
    "ai_image": "ai_image_still",
    "t2i": "ai_image_still",
    "generated_image": "ai_image_still",
    "ai_image_still": "ai_image_still",
    "stock": "licensed_stock",
    "licensed_stock": "licensed_stock",
    "voice": "voiceover_track",
    "tts": "voiceover_track",
    "voiceover_track": "voiceover_track",
    "bgm": "bgm_track",
    "bgm_track": "bgm_track",
    "sfx": "micro_sfx",
    "micro_sfx": "micro_sfx",
}

# Unknown media may be AI-generated, so it needs disclosure until someone declares what it is.
_AI_DISCLOSURE_PROCESSES = frozenset({"still_to_video", "ai_image_still", "ai_generated_video", "unknown_media"})
_CAMERA_OR_STOCK_PROCESSES = frozenset({"real_footage", "screen_recording", "licensed_stock", "unknown_media"})
_AI_ORIGINS = frozenset({"ai_generated", "ai_edited"})
# Names match as prefixes ("sora_out", "kling2"); short ones need an end boundary ("wan2.2", not "wander").
_AI_GENERATOR_RE = re.compile(
    r"(?<![a-z])(?:sora|flux|midjourney|kling|jimeng|seedance|seedream|hailuo|runway|hunyuan|cogvideo|dall-?e|"
    r"stable[-_ ]?diffusion|sdxl|wanx|wanxiang|(?:wan|veo|vidu|pika|t2v|v2v|r2v|t2i)(?![a-z])|"
    r"ai[-_ ]?(?:video|image|generated))|generated[-_ ]?(?:video|image)|即梦|可灵|海螺|通义万相"
)
_IMAGE_EXT_RE = re.compile(r"\.(?:png|jpe?g|webp|gif|bmp|avif)(?:$|[?#])")


def tag_material_processes(materials: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Tag each material asset with its normalized production process and AI-disclosure requirement."""
    tagged: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    any_ai = False
    for idx, raw in enumerate(materials or [], 1):
        item = dict(raw) if isinstance(raw, dict) else {"source": str(raw)}
        hint = str(item.get("process") or item.get("kind") or item.get("type") or item.get("source_type") or "").strip().casefold()
        src = str(item.get("source") or item.get("path") or "").strip().casefold()
        process_tag = _MATERIAL_PROCESS_MAP.get(hint)
        looks_generated = bool(_AI_GENERATOR_RE.search(hint) or _AI_GENERATOR_RE.search(src))
        if hint and not process_tag:
            process_tag = "unknown_media"
        if not process_tag:
            if any(ext in src for ext in (".svg", ".html", "remotion")):
                process_tag = "programmatic_diagram"
            elif any(tok in src for tok in ("screen", "capture", "record")):
                process_tag = "screen_recording"
            elif "i2v" in src:
                process_tag = "still_to_video"
            elif any(tok in src for tok in ("tts", "voice")):
                process_tag = "voiceover_track"
            elif "bgm" in src:
                process_tag = "bgm_track"
            elif "sfx" in src:
                process_tag = "micro_sfx"
            else:
                process_tag = "unknown_media"
        declared_ai = bool(item.get("ai_generated")) or str(item.get("origin") or "").strip().casefold() in _AI_ORIGINS
        if (declared_ai or looks_generated) and process_tag in _CAMERA_OR_STOCK_PROCESSES:
            process_tag = "ai_image_still" if _IMAGE_EXT_RE.search(src) or "image" in hint else "ai_generated_video"
        requires_ai = declared_ai or looks_generated or process_tag in _AI_DISCLOSURE_PROCESSES
        if requires_ai:
            any_ai = True
        counts[process_tag] = counts.get(process_tag, 0) + 1
        tagged.append({
            **item,
            "material_index": idx,
            "process_tag": process_tag,
            "requires_ai_disclosure": requires_ai,
            "text_baked_forbidden": True,
        })
    return {
        "items": tagged,
        "counts": counts,
        "total": len(tagged),
        "requires_ai_disclosure": any_ai,
    }


def derive_3d_variants(
    base_recipe: dict[str, Any],
    *,
    hooks: list[str],
    voices: list[str],
    camera_skins: list[str] | None = None,
    visual_skins: list[str] | None = None,
    max_variants: int = 8,
) -> list[dict[str, Any]]:
    """Derive orthogonal 3D variants (hook x voice x camera/skin) with distinct fingerprints."""
    skins = list(camera_skins if camera_skins is not None else (visual_skins or ["default_skin"]))
    hook_list = [str(h).strip() for h in (hooks or ["default_hook"]) if str(h).strip()] or ["default_hook"]
    voice_list = [str(v).strip() for v in (voices or ["default_voice"]) if str(v).strip()] or ["default_voice"]
    skin_list = [str(s).strip() for s in skins if str(s).strip()] or ["default_skin"]
    limit = max(1, int(max_variants))

    combos: list[tuple[str, str, str]] = []
    for h in hook_list:
        for v in voice_list:
            for s in skin_list:
                combos.append((h, v, s))
                if len(combos) >= limit:
                    break
            if len(combos) >= limit:
                break
        if len(combos) >= limit:
            break

    base_core = base_recipe.get("core_fingerprint") or recipe_core_fingerprint(base_recipe)
    variants: list[dict[str, Any]] = []
    for idx, (hook, voice, skin) in enumerate(combos, 1):
        style_copy = dict(base_recipe.get("style_variants") or {})
        style_copy["camera_skin"] = skin
        style_copy["voice_profile"] = voice
        style_copy["hook_variant"] = hook
        recipe_copy = {**base_recipe, "style_variants": style_copy}
        sig_payload = {
            "base_core_fingerprint": base_core,
            "hook": hook,
            "voice": voice,
            "camera_skin": skin,
        }
        v_fp = "sha256:" + hashlib.sha256(
            json.dumps(sig_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        recipe_copy["variant_fingerprint"] = v_fp
        variants.append({
            "variant_id": f"v3d_{idx:02d}",
            "hook": hook,
            "voice": voice,
            "camera_skin": skin,
            "base_core_fingerprint": base_core,
            "variant_fingerprint": v_fp,
            "recipe": recipe_copy,
        })
    return variants


def validate_style_document(
    style_doc: dict[str, Any] | None,
    *,
    registry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate a portable style_document schema (restraint-first palette, commercial fonts, typography)."""
    failures: list[str] = []
    if not isinstance(style_doc, dict) or not style_doc:
        return {"passed": False, "failures": ["style_document_missing"]}
    if not style_doc.get("schema_version"):
        failures.append("missing_schema_version")
    palette = style_doc.get("palette")
    if not isinstance(palette, list) or not palette:
        failures.append("palette_missing")
    elif len({str(c).strip().casefold() for c in palette if str(c).strip()}) > 3:
        failures.append("palette_exceeds_3_colors")
    fonts = style_doc.get("fonts")
    if not isinstance(fonts, list) or not fonts:
        failures.append("fonts_missing")
    else:
        for f in fonts:
            if not validate_commercial_font(str(f), registry=registry)["passed"]:
                failures.append(f"non_commercial_font:{f}")
    typo = style_doc.get("typography")
    if not isinstance(typo, dict):
        failures.append("typography_missing")
    else:
        body_px = _finite(typo.get("body_px"))
        headline_px = _finite(typo.get("headline_px"))
        if body_px is None or body_px < 18:
            failures.append("body_px_below_18")
        if headline_px is None or (body_px is not None and headline_px < body_px):
            failures.append("headline_px_below_body_px")
    if style_doc.get("text_separated_from_base_media") is False:
        failures.append("text_baked_into_base_media_forbidden")
    return {"passed": not failures, "failures": failures}


_ORPHAN_LEADING_PUNCT = re.compile(r"^[，。、！？；：）》」』.,!?;:\)\]]")


def validate_caption_spec(
    caption_spec: dict[str, Any] | None,
    *,
    registry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate a portable caption_spec schema (commercial font, CJK wrap bounds, highlight scale, monotonic cues)."""
    failures: list[str] = []
    if not isinstance(caption_spec, dict) or not caption_spec:
        return {"passed": False, "failures": ["caption_spec_missing"]}
    if not caption_spec.get("schema_version"):
        failures.append("missing_schema_version")
    font = str(caption_spec.get("font") or "").strip()
    if not font or not validate_commercial_font(font, registry=registry)["passed"]:
        failures.append(f"non_commercial_font:{font or 'empty'}")
    max_cpl = _finite(caption_spec.get("max_chars_per_line"))
    if max_cpl is None or not (8 <= max_cpl <= 20):
        failures.append("max_chars_per_line_out_of_range_8_20")
    hl_scale = _finite(caption_spec.get("highlight_scale", 1.0))
    if hl_scale is None or not (1.0 <= hl_scale <= 1.35):
        failures.append("highlight_scale_out_of_range_1_0_to_1_35")
    cues = caption_spec.get("cues")
    if not isinstance(cues, list):
        failures.append("cues_must_be_list")
    else:
        prev_end = -1.0
        for idx, cue in enumerate(cues, 1):
            if not isinstance(cue, dict):
                failures.append(f"cue_{idx}_invalid")
                continue
            start = _finite(cue.get("start"))
            end = _finite(cue.get("end"))
            txt = str(cue.get("text") or "")
            if start is None or end is None or start < 0 or end <= start:
                failures.append(f"cue_{idx}_invalid_timing")
            elif start < prev_end - 1e-6:
                failures.append(f"cue_{idx}_overlapping_previous")
            if end is not None:
                prev_end = max(prev_end, end)
            for line in txt.splitlines():
                if _ORPHAN_LEADING_PUNCT.match(line.strip()):
                    failures.append(f"cue_{idx}_orphan_leading_punctuation")
                    break
    return {"passed": not failures, "failures": failures}


_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_SAFE_ASSET_REF_RE = re.compile(r"[A-Za-z0-9][\w.-]*", re.ASCII)


def _is_safe_asset_ref(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    s = value.strip()
    if not (1 <= len(s) <= 128):
        return False
    return ".." not in s and _SAFE_ASSET_REF_RE.fullmatch(s) is not None


def _is_green_screen_hex(value: str) -> bool:
    """#RRGGBB whose green channel clearly dominates, so it can work as a chroma key."""
    if not _HEX_COLOR_RE.fullmatch(value):
        return False
    red, green, blue = (int(value[i:i + 2], 16) for i in (1, 3, 5))
    return green - max(red, blue) >= 64


_CLAY_COPY_FLAGS = {
    "original_audio_copied": "original_audio_copy_forbidden",
    "copyrighted_bgm_copied": "copyrighted_bgm_copy_forbidden",
    "protected_choreography_copied": "protected_choreography_copy_forbidden",
}


def _clay_block_failures(block: Any) -> list[str]:
    """Recheck a recipe's clay block. The stored verdict can only add failures, never clear them."""
    if not isinstance(block, dict):
        return ["invalid_block"]
    errors: list[str] = []
    recorded = block.get("failures")
    if not isinstance(recorded, list):
        errors.append("invalid_failures_list")
    else:
        errors.extend(map(str, recorded))
    if block.get("valid") is not True:
        errors.append("not_marked_valid")
    errors.extend(f"unexpected_outer_field:{key}" for key in block if key not in {"enabled", "valid", "failures", "contract"})
    contract = block.get("contract")
    errors.extend(validate_clay_motion_remake_contract(contract if isinstance(contract, dict) else None)["failures"])
    return list(dict.fromkeys(errors))


def validate_clay_motion_remake_contract(spec: dict[str, Any] | None) -> dict[str, Any]:
    """Validate optional P1/P2 high-tier B-path contract for pre-baked green-screen
    white-clay motion library + virtual IP turnaround sheet + first-frame remake.

    Enforces cost control (pre-baked reusable motion master), identity lock (3-view
    turnaround sheet), first-frame & frame-QA gates, copyright hygiene, AI disclosure,
    and re-entry into Remotion caption/safe-zone/switch-point QA.
    """
    failures: list[str] = []
    if not isinstance(spec, dict) or not spec:
        return {"passed": False, "failures": ["clay_motion_remake_missing"], "normalized": {}}

    raw_motion_id = spec.get("motion_library_id")
    motion_library_id = raw_motion_id.strip() if isinstance(raw_motion_id, str) else ""
    if not motion_library_id:
        failures.append("motion_library_id_required")
    elif not _is_safe_asset_ref(motion_library_id):
        failures.append("invalid_motion_library_id")

    reuse_prebaked = spec.get("reuse_prebaked_motion", False) is True
    if not reuse_prebaked:
        failures.append("must_reuse_prebaked_motion_library")

    raw_hex = spec.get("green_screen_hex")
    green_hex = "#00B140" if raw_hex is None else raw_hex.strip() if isinstance(raw_hex, str) else ""
    if not _is_green_screen_hex(green_hex):
        failures.append("invalid_green_screen_hex")

    turnaround = spec.get("turnaround_sheet")
    norm_turnaround: dict[str, str] = {}
    if not isinstance(turnaround, dict):
        failures.append("turnaround_sheet_required")
    else:
        for view in ("front", "side", "back"):
            raw_v = turnaround.get(view)
            val = raw_v.strip() if isinstance(raw_v, str) else ""
            if not val:
                failures.append(f"turnaround_missing_{view}")
            elif not _is_safe_asset_ref(val):
                failures.append(f"turnaround_invalid_{view}")
            else:
                norm_turnaround[view] = val

    raw_ff = spec.get("first_frame_ref")
    first_frame_ref = raw_ff.strip() if isinstance(raw_ff, str) else ""
    if not first_frame_ref:
        failures.append("first_frame_ref_required")
    elif not _is_safe_asset_ref(first_frame_ref):
        failures.append("invalid_first_frame_ref")
    first_frame_confirmed = spec.get("first_frame_confirmed", False) is True
    if not first_frame_confirmed:
        failures.append("first_frame_confirmation_required")

    frame_qa_required = spec.get("frame_qa_required") is True
    if not frame_qa_required:
        failures.append("frame_qa_gate_required")

    # Each flag must be an explicit False. Anything else counts as copied, so a recheck still sees it.
    copy_flags: dict[str, bool] = {}
    for flag, code in _CLAY_COPY_FLAGS.items():
        if spec.get(flag) is None:
            failures.append(f"{flag}_attestation_required")
            continue
        copy_flags[flag] = spec[flag] is not False
        if copy_flags[flag]:
            failures.append(code)

    ai_disclosure = spec.get("ai_disclosure_required") is True
    if not ai_disclosure:
        failures.append("ai_disclosure_required")

    reentry_remotion = spec.get("reentry_remotion_qa", True) is True
    if not reentry_remotion:
        failures.append("reentry_remotion_qa_required")

    normalized = {
        "motion_library_id": motion_library_id,
        "reuse_prebaked_motion": reuse_prebaked,
        "green_screen_hex": green_hex,
        "turnaround_sheet": norm_turnaround,
        "first_frame_ref": first_frame_ref,
        "first_frame_confirmed": first_frame_confirmed,
        "frame_qa_required": frame_qa_required,
        "scene_json_bound": spec.get("scene_json_bound", False) is True,
        **copy_flags,
        "ai_disclosure_required": ai_disclosure,
        "reentry_remotion_qa": reentry_remotion,
    }
    return {"passed": not failures, "failures": failures, "normalized": normalized}
