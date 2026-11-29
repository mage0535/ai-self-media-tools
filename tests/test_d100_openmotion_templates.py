from __future__ import annotations

import re

from PIL import Image

from content_platform.video_gpu_motion import (
    KINETIC_MOTION_RUNTIME_JS,
    OPENMOTION_MOTION_CSS,
    OPENMOTION_TEMPLATES_VERSION,
    extract_scene_points,
    inject_kinetic_runtime,
)
from scripts.film_renderer import build_prompt_lab_shot, build_shot_a, build_shot_b
from scripts.visual_contract_gate import FORBIDDEN_GENERIC, _html_evidence


UPGRADED_MODES = (
    "before_after_split",
    "prompt_typewriter",
    "annotation_callout",
    "location_selector",
    "light_split_compare",
    "composition_push_in",
    "error_fix_compare",
    "checklist_stamp",
    "timeline_reveal",
    "terminal_evidence",
    "result_reveal",
    "result_hold",
)


def _make_bg(tmp_path) -> str:
    bg = tmp_path / "bg.jpg"
    Image.new("RGB", (64, 64), (24, 48, 72)).save(bg)
    return str(bg)


def test_openmotion_runtime_and_css_primitives_are_self_contained():
    assert OPENMOTION_TEMPLATES_VERSION == "openmotion_templates_v1"
    for kind in ("wipe-split", "card-glass", "stamp-drop", "bar-grow", "svg-draw", "typewriter"):
        assert f"kind === '{kind}'" in KINETIC_MOTION_RUNTIME_JS
    assert "window.__applyDeclarativeTimeline" in KINETIC_MOTION_RUNTIME_JS
    assert "window.__inSeekFrame" in KINETIC_MOTION_RUNTIME_JS
    assert "Array.from(fullTxt)" in KINETIC_MOTION_RUNTIME_JS
    for css_cls in (
        ".om-aurora",
        ".om-glass",
        ".om-glass-warn",
        ".om-glass-ok",
        ".om-glass-gold",
        ".om-badge",
        ".om-bar-track",
        ".om-bar-fill",
        ".om-terminal-win",
        ".om-viewfinder",
        ".om-stamp-box",
    ):
        assert css_cls in OPENMOTION_MOTION_CSS
    assert "http://" not in OPENMOTION_MOTION_CSS
    assert "https://" not in OPENMOTION_MOTION_CSS
    assert "three" not in KINETIC_MOTION_RUNTIME_JS.lower()


def test_extract_scene_points_is_grounded_and_bounded():
    pts = extract_scene_points(
        "AI 工作流稳定性拆解",
        "先锁定输入结构；再拆解核心步骤。最后通过人工复核把关！先锁定输入结构。",
        max_items=4,
        max_chars=20,
    )
    assert pts == ["先锁定输入结构", "再拆解核心步骤", "最后通过人工复核把关"]

    fallback = extract_scene_points("只看标题兜底", "短", max_items=3, max_chars=20)
    assert fallback == ["只看标题兜底"]


def test_all_12_upgraded_modes_zh_are_grounded_kinetic_and_free_of_stale_leaks(tmp_path):
    bg = _make_bg(tmp_path)
    title = "AI 自动工作流避坑指南"
    body_text = "先拆清真实业务边界。再固化执行模板。接着核对输出差异。最后保留人工把关。"
    dom_sigs: set[str] = set()

    for idx, mode in enumerate(UPGRADED_MODES, start=1):
        rendered = build_prompt_lab_shot(
            idx,
            title,
            body_text,
            bg,
            mode,
            "结构化演示",
            template_id=f"{mode}_v1",
            group_motion=["split_reveal"],
            platform_reason="d100_test",
            shot_purpose=f"{mode}:test",
        )
        assert f'data-openmotion-pack="{OPENMOTION_TEMPLATES_VERSION}"' in rendered
        assert 'class="veil om-aurora"' in rendered
        assert "data-motion-kind=" in rendered
        assert "om-glass" in rendered
        assert "if(!window.__inSeekFrame&&typeof window.__applyDeclarativeTimeline==='function')" in rendered
        # Must not leak stale hardcoded placeholder strings or English invoice fields in non-invoice ZH shots.
        for forbidden in ("雨夜街道", "便利店", "地点决定故事", "COOL LIGHT", "WARM LIGHT", "ACME", "INV-2048", "SUBJECT", "中近景"):
            assert forbidden not in rendered, f"{mode} leaked {forbidden}"

        # Must not introduce forbidden generic classes into body.
        shot_file = tmp_path / f"shot_{idx:02d}A.html"
        shot_file.write_text(rendered, encoding="utf-8")
        ev = _html_evidence(shot_file)
        assert not (set(ev["classes"]) & FORBIDDEN_GENERIC), f"{mode} used forbidden classes: {ev['classes']}"
        dom_sigs.add(ev["dom_signature"])

    # Majority of modes must produce distinct DOM structures to avoid public_shell_overuse.
    assert len(dom_sigs) >= 10


def test_before_after_split_and_en_modes_preserve_cta_and_english_localization(tmp_path):
    bg = _make_bg(tmp_path)
    en_title = "Structured AI Workflow Audit"
    en_text = "Define clear inputs. Verify every branch. Escalate edge cases to a reviewer."

    ba = build_prompt_lab_shot(1, en_title, en_text, bg, "before_after_split", "WORKFLOW")
    assert 'class="hero-compare"' in ba
    assert 'id="resultBad"' in ba
    assert 'id="resultGood"' in ba
    assert 'data-role="visual-cta"' in ba
    assert 'data-visual-role="cta"' in ba
    assert 'data-motion-kind="wipe-split"' in ba
    assert 'data-motion-kind="bar-grow"' in ba
    assert "处理前" not in ba

    for mode in ("prompt_typewriter", "location_selector", "light_split_compare", "error_fix_compare", "checklist_stamp", "timeline_reveal", "terminal_evidence", "result_reveal", "result_hold"):
        out = build_prompt_lab_shot(2, en_title, en_text, bg, mode, "WORKFLOW")
        assert "验收完成" not in out
        assert "常见错误" not in out
        assert "常见做法" not in out


def test_specialized_pet_industrial_predictive_and_invoice_modes_stay_intact(tmp_path):
    bg = _make_bg(tmp_path)

    pet_html = build_prompt_lab_shot(1, "猫咪蜷缩睡觉", "先观察呼吸和精神状态。", bg, "curled_sleep_pose", "宠物观察")
    assert "pet-observation" in pet_html
    assert "先观察" in pet_html

    ind_html = build_prompt_lab_shot(
        2,
        "工业质检人工接管",
        "低置信度样本保持工件隔离。",
        bg,
        "decision_interrupt",
        "研究驱动镜头",
        contract_mode="decision_interrupt",
    )
    assert 'data-topic-layout="true"' in ind_html
    assert 'class="veil"' in ind_html
    assert 'class="veil om-aurora"' not in ind_html
    assert "industrial-overlay decision-interrupt" in ind_html

    pm_html = build_prompt_lab_shot(
        3,
        "预测性维护对比",
        "趋势异常提前进入检修。",
        bg,
        "before_after_split",
        "设备运维",
        template_id="predictive_maintenance_before_after_split_v3",
    )
    assert 'data-predictive-layout="true"' in pm_html
    assert 'class="veil"' in pm_html
    assert 'class="veil om-aurora"' not in pm_html

    inv_html = build_prompt_lab_shot(
        4,
        "Invoice Verification",
        "Compare invoice fields before payment.",
        bg,
        "terminal_evidence",
        "AP FLOW",
    )
    assert "INV-2048" in inv_html
    assert "PO-7781" in inv_html


def test_shot_a_and_shot_b_attach_motion_kinds_except_pet_documentary(tmp_path):
    bg = _make_bg(tmp_path)

    a_ai = build_shot_a(1, "AI 效率拆解", "3x", bg, "实战", platform="douyin_ai")
    assert 'data-motion-kind="reveal-clip"' in a_ai
    assert 'data-motion-kind="scale-punch"' in a_ai

    a_pet = build_shot_a(1, "猫咪信号", "", bg, "日常", platform="douyin_pet")
    assert "data-motion-kind=" not in a_pet

    b_ai = build_shot_b(1, "关键步骤", ["步骤一", "步骤二", "步骤三"], bg, platform="bilibili")
    assert 'data-motion-kind="reveal-clip"' in b_ai
    assert b_ai.count('data-motion-kind="card-glass"') == 3

    b_pet = build_shot_b(1, "观察要点", ["看耳朵", "看尾巴", "看呼吸"], bg, platform="douyin_pet")
    assert "data-motion-kind=" not in b_pet

    # Kinetic runtime injection remains idempotent and wraps cleanly.
    injected = inject_kinetic_runtime(a_ai, progress_start=0.0, progress_end=0.5, shot_duration=3.5)
    assert "__hermesKineticReady" in injected
    assert re.search(r"window\.__seekFrame\s*=", injected)
    assert inject_kinetic_runtime(injected, progress_start=0.0, progress_end=0.5, shot_duration=3.5) == injected
