"""Regression tests for d114:
1. WeChat HTML renders single-asterisk italics (*AI 说人话* -> <em>AI 说人话</em>) and explicitly labels appended source URLs as background clues.
2. content_blueprint.cta_plan binds reader-facing engagement & manual follow-up (not raw internal human_handoff) and wechat_toolchain binds article-specific active_slot_cta_plan with backend_auto_reply_configured=False.
3. content_depth.build_content_depth_plan honestly labels overview URLs as topic background clues rather than measured real-site cases.
4. performance_collectors._probe_browser_backend_route rejects creator-backend redirects to public homepage root ('/').
5. image_provider._codex_image retries once on transient codex_image_failed before raising.
6. media.MediaOrchestrator._image_prompts injects blueprint section visual roles into section purposes/prompts.
"""
import json
from pathlib import Path
from unittest import mock

from content_platform.content_depth import build_content_depth_plan, validate_content_depth_plan
from content_platform.formatters import _inline_wechat_md, format_for_platform
from content_platform.image_provider import ImageProviderError, _codex_image
from content_platform.media import MediaBridge
from content_platform.performance_collectors import _probe_browser_backend_route
from content_platform.wechat_toolchain import _build_packet_fields


def test_wechat_inline_italics_and_explicit_background_source_label():
    assert _inline_wechat_md("*AI 说人话*") == "<em>AI 说人话</em>"
    assert _inline_wechat_md("**重点**与*AI 说人话*") == '<strong style="color:#111827;font-weight:700;">重点</strong>与<em>AI 说人话</em>'

    job = {
        "title": "工厂 AI 质检怎么做，谁来验收？",
        "body": "*AI 说人话*\n\n视觉质检上线前先看三类证据。\n\n## 参考来源\n本文未引用公开实测案例。",
        "brief": {"sources": ["https://www.bilibili.com/video/BV1testd114"]},
        "draft_meta": {"hashtags": ["工业AI", "视觉质检"]},
    }
    out = format_for_platform(job, "wechat")
    assert "<em>AI 说人话</em>" in out["html"]
    assert "*AI 说人话*" not in out["html"]
    assert "选题背景线索" in out["html"]
    assert "https://www.bilibili.com/video/BV1testd114" in out["html"]


def test_content_depth_honestly_labels_background_url():
    plan = build_content_depth_plan(
        "工厂 AI 质检怎么做，谁来验收？",
        "先核对输入边界。\n再做影子模式对比。\n最后由质检负责人签字确认。",
        evidence=["https://www.bilibili.com/video/BV1testd114"],
        actions=["核对输入边界", "影子模式对比", "人工签字确认"],
        platform="wechat",
    )
    assert validate_content_depth_plan(plan)["passed"] is True
    assert "选题背景线索" in plan["case_or_demo"]
    assert plan["evidence_level"] == "topic_background_clue_with_illustrative_walkthrough"


def test_wechat_toolchain_binds_article_specific_cta_plan(tmp_path: Path):
    job = {"topic": "工厂 AI 质检怎么做，谁来验收？", "brief": {"content_form": "long_article"}}
    draft = {"title": "工厂 AI 质检怎么做，谁来验收？"}
    body = "## 一、背景\n正文。\n\n## 二、流程\n步骤。\n\n## 三、验收\n清单。"
    fields = _build_packet_fields(job, draft, body, {"tool": "hermes_writer", "status": "used"}, tmp_path)
    ic = fields["growth_strategy"]["wechat_growth_playbook"]["interaction_conversion"]
    assert ic["backend_auto_reply_configured"] is False
    assert ic["backend_keyword_auto_reply_promised"] is False
    assert ic["active_backend_keywords"] == []
    assert ic["active_slot_cta_plan"]["article_title"] == "工厂 AI 质检怎么做，谁来验收？"
    assert "评论区" in ic["active_slot_cta_plan"]["manual_reply_handling"]


def test_performance_collector_rejects_redirect_to_public_homepage():
    class FakeLocator:
        def is_visible(self):
            return False

        def inner_text(self, timeout=8000):
            return "作品 1 点赞 75 阅读 170万"

    class FakePage:
        url = "https://juejin.cn/"

        def goto(self, url, wait_until="domcontentloaded", timeout=45000):
            self.url = "https://juejin.cn/"

        def wait_for_timeout(self, ms):
            return None

        def locator(self, sel):
            return FakeLocator()

        def close(self):
            return None

    class FakeContext:
        def new_page(self):
            return FakePage()

        def close(self):
            return None

    class FakeBrowser:
        def new_context(self, **kwargs):
            return FakeContext()

        def close(self):
            return None

    class FakeChromium:
        def launch(self, **kwargs):
            return FakeBrowser()

    fake_pw = type("FakePlaywright", (), {"chromium": FakeChromium()})()
    res = _probe_browser_backend_route(
        fake_pw,
        state_file="state.json",
        target={"urls": ["https://creator.juejin.cn/content", "https://juejin.cn/user/center"]},
        config={"timeout_ms": 1000, "settle_ms": 1},
        route_name="direct",
        proxy_url="",
        diagnostic_only=False,
    )
    assert res["status"] == "backend_signal_unavailable"
    assert "redirected_to_public_homepage" in res["reason"]


def test_codex_image_retries_once_on_transient_failure(tmp_path: Path):
    out = tmp_path / "img.png"
    calls = []

    def fake_run(cmd, capture_output=True, text=True, timeout=330):
        calls.append(cmd)
        if len(calls) == 1:
            return mock.Mock(returncode=1, stdout=json.dumps({"ok": False, "error_code": "codex_image_failed"}))
        return mock.Mock(returncode=0, stdout=json.dumps({"ok": True, "path": str(out)}))

    with (
        mock.patch("content_platform.image_provider.Path.is_file", return_value=True),
        mock.patch("content_platform.image_provider.subprocess.run", side_effect=fake_run),
        mock.patch("content_platform.image_provider.time.sleep") as mock_sleep,
    ):
        info = _codex_image("test prompt", out)
    assert info["ok"] is True
    assert len(calls) == 2
    mock_sleep.assert_called_once()


def test_image_prompts_inherit_blueprint_section_roles():
    job = {
        "platforms": ["juejin"],
        "topic": "飞书妙记整理启动会纪要",
        "title": "用飞书妙记整理启动会纪要：建议别写成决议",
        "body": "## 一、输入采集\n收集笔记与录音。\n\n## 二、流程拆解\n分段整理讨论与决议。\n\n## 三、人工验收\n逐条核对负责人。",
        "brief": {
            "content_blueprint": {
                "asset_and_evidence_plan": {
                    "asset_plan": [
                        {"role": "cover", "purpose": "Cover"},
                        {"role": "section_01", "purpose": "Illustrate inputs/problem: handwritten notes"},
                        {"role": "section_02", "purpose": "Illustrate workflow/process: structured review"},
                        {"role": "section_03", "purpose": "Illustrate verification/boundary: owner sign-off"},
                    ]
                }
            }
        },
        "draft_meta": {},
    }
    prompts = MediaBridge._image_prompts(job, 4)
    assert len(prompts) == 4
    assert "workflow/process" in prompts[2]["purpose"]
    assert "verification/boundary" in prompts[3]["prompt"]
