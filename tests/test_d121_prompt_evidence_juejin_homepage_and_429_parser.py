from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

from content_platform.generator import _hermes_failure_fields
from content_platform.intelligence import build_generation_context, prepare_generation_strategy_inputs
from content_platform.juejin_native_article import SOURCE as JUEJIN_SOURCE, parse_article_html
from content_platform.performance_collectors import _probe_browser_backend_route
from content_platform.prompt_compiler import compile_prompt_bundle
from content_platform.task_source_inputs import _observed_strategy_inputs


def _scenario_fixture() -> dict:
    return {
        "actor": {"role": "官网产品资料维护人", "context": "核对点胶设备各型号官网说明"},
        "inputs": [{"type": "设备规格表", "source": "技术资料库", "example_or_schema": "型号、点胶精度、适用介质"}],
        "process": {
            "steps": [
                {"action": "整理型号", "ai_function": "字段归类", "output": "按型号分栏的草稿"},
                {"action": "核对出处", "ai_function": "引用映射", "output": "逐字段出处表"},
            ]
        },
        "outcome": {
            "deliverable": "带出处表的产品页草稿",
            "measurement_method": "人工逐条核对原资料",
            "status": "verification_required",
            "value_or_verification": "未确认字段不上线",
        },
        "boundaries": [{"type": "reliability", "detail": "型号归属不明时暂停发布"}],
        "human_handoff": {
            "trigger": "型号参数冲突",
            "responsible_role": "产品技术负责人",
            "review_or_action": "签认字段口径",
            "acceptance_or_escalation_rule": "有出处且签认后才可上线",
        },
        "evidence_status": "verification_required",
    }


def _strict_juejin_backed_brief(
    tmp_path: Path,
    platform: str,
    blueprint_form: str,
    source_url: str,
    sample_urls: list[str],
) -> dict:
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat(timespec="seconds")
    sample_items = []
    for idx, url in enumerate(sample_urls, start=1):
        html_path = tmp_path / f"{platform}_sample_{idx}.html"
        raw = (
            f'<html><head><meta itemprop="headline" content="同赛道AI实战案例 {idx}">'
            f'<meta itemprop="name" content="author-{idx}">'
            f'<meta itemprop="datePublished" content="{now_iso}"></head>'
            f'<body><article><div class="markdown-body">流程拆解、人工接管点与测试核对 {idx}。</div></article></body></html>'
        ).encode("utf-8")
        html_path.write_bytes(raw)
        parsed = parse_article_html(raw)
        sample_items.append(
            {
                "platform": "juejin",
                "source": JUEJIN_SOURCE,
                "content_id": f"post-{idx}",
                "canonical_url": url,
                "url": url,
                **parsed,
                "observed_at": now_iso,
                "metrics": {"hot_rank": 100 + idx},
                "raw_response_path": str(html_path),
                "raw_response_hash": hashlib.sha256(raw).hexdigest(),
            }
        )
    observed = _observed_strategy_inputs("juejin", {"items": sample_items}, now=now)
    brief = {
        "platform": platform,
        "platforms": [platform],
        "lane": "real_world_ai_implementation_v1",
        "scenario": _scenario_fixture(),
        "sources": [source_url],
        "content_blueprint": {"content_form": blueprint_form},
        "viral_collection": {
            "tool": "native.juejin_article",
            "collected_at": now_iso,
            "sample_count": len(sample_items),
            "max_age_seconds": 86400,
        },
        "viral_breakdown": observed["viral_breakdown"],
        "require_live_strategy_evidence": True,
        "run_contract": {"enforce_strategy_evidence": True},
    }
    if platform != "juejin":
        brief["cross_platform_source"] = "juejin"
    return brief


def test_prepare_and_build_generation_context_keep_single_fingerprint_for_blueprint_form(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("content_platform.intelligence._fetch_url", lambda url: "<html><title>原文</title><body>正文</body></html>")

    for platform, blueprint_form, source_url, sample_urls in (
        (
            "juejin",
            "technical_article",
            "https://juejin.cn/post/7680419326131060774",
            [
                "https://juejin.cn/post/7712021656399462415",
                "https://juejin.cn/post/7712786049819377664",
            ],
        ),
        (
            "zhihu",
            "long_article",
            "https://www.bilibili.com/video/BV197oFBFEsr",
            [
                "https://juejin.cn/post/7712021656399462415",
                "https://juejin.cn/post/7712535963520892938",
            ],
        ),
    ):
        topic = "点胶设备官网资料口径统一与AI落地复盘"
        brief = _strict_juejin_backed_brief(tmp_path, platform, blueprint_form, source_url, sample_urls)
        assert "content_form" not in brief

        prepared = prepare_generation_strategy_inputs(topic, brief)
        pre_fp = prepared["prompt_bundle"]["fingerprint"]
        assert prepared["prompt_bundle"]["input"]["content_type"] == blueprint_form

        context_from_prepared = build_generation_context(topic, prepared)
        assert context_from_prepared["strategy"]["content_form"] == blueprint_form
        assert context_from_prepared["prompt_bundle"]["fingerprint"] == pre_fp

        prepared_with_blueprint_form = dict(prepared, content_form=blueprint_form)
        context_with_explicit = build_generation_context(topic, prepared_with_blueprint_form)
        assert context_with_explicit["prompt_bundle"]["fingerprint"] == pre_fp


def test_prompt_bundle_separates_factual_sources_from_style_benchmarks_and_preserves_legacy():
    zhihu_samples = [
        "https://zhuanlan.zhihu.com/p/2103169175145427530",
        "https://www.zhihu.com/question/2010351995505111508/answer/2101011722903601336",
        "https://zhuanlan.zhihu.com/p/2078500645045265647",
    ]
    fact_source = "https://www.bilibili.com/video/BV197oFBFEsr"
    brief = {
        "platform": "zhihu",
        "platforms": ["zhihu"],
        "lane": "real_world_ai_implementation_v1",
        "scenario": _scenario_fixture(),
        "sources": [fact_source],
        "content_blueprint": {"content_form": "long_article"},
        "viral_breakdown": {"samples": [{"canonical_url": u} for u in zhihu_samples]},
    }

    prepared = prepare_generation_strategy_inputs("产线质量看板SOP拆分与复核", brief)
    bundle = prepared["prompt_bundle"]
    assert bundle["input"]["content_type"] == "long_article"
    assert bundle["input"]["evidence"] == [fact_source]
    assert bundle["input"]["style_references"] == zhihu_samples
    assert prepared["strategy_evidence"]["prompt_bundle"]["style_references"] == zhihu_samples
    assert (
        f"只使用以下证据：{fact_source}。写作结构仅参考以下同赛道对标（不得当作本题事实依据）：{'；'.join(zhihu_samples)}。"
        in bundle["prompts"]["copy"]
    )
    assert f"写作结构对标（仅作表达与结构参考，非本题事实来源）：{'；'.join(zhihu_samples)}" in bundle["prompts"]["topic"]

    legacy_brief = dict(brief)
    legacy_brief.pop("sources")
    legacy_prepared = prepare_generation_strategy_inputs("产线质量看板SOP拆分与复核", legacy_brief)
    legacy_bundle = legacy_prepared["prompt_bundle"]
    assert legacy_bundle["input"]["evidence"] == zhihu_samples
    assert "style_references" not in legacy_bundle["input"]
    assert "style_references" not in legacy_prepared["strategy_evidence"]["prompt_bundle"]
    assert "写作结构仅参考以下同赛道对标" not in legacy_bundle["prompts"]["copy"]

    baseline = compile_prompt_bundle(
        {
            "platform": "wechat",
            "content_type": "article",
            "topic": "测试无对标字段指纹兼容",
            "audience": "内容用户",
            "goal": "提高深度阅读、收藏和专业评论质量",
            "evidence": ["https://example.com/fact"],
            "visual_style": "真实工作场景与可核验画面",
            "duration": "深度图文（非视频时长）",
            "constraints": ["不得把AI画面伪装成真实事件"],
        }
    )
    assert "style_references" not in baseline["input"]


def _fake_playwright(landed_urls: dict[str, str], body_text: str):
    class FakeLocator:
        def inner_text(self, timeout=0):
            return body_text

        def is_visible(self):
            return False

    class FakePage:
        def __init__(self):
            self.url = ""

        def goto(self, url, **kwargs):
            self.url = landed_urls.get(url, url)

        def wait_for_timeout(self, ms):
            return None

        def locator(self, selector):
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

    return type("FakePlaywright", (), {"chromium": FakeChromium()})()


def test_probe_browser_backend_route_rejects_direct_public_homepage_urls():
    pw_home = _fake_playwright({"https://juejin.cn/": "https://juejin.cn/"}, "首页 点赞 324500 浏览 5 作品 1")
    res_home = _probe_browser_backend_route(
        pw_home,
        state_file="state.json",
        target={"urls": ["https://juejin.cn/"]},
        config={"timeout_ms": 1000, "settle_ms": 1},
        route_name="direct",
        proxy_url="",
        diagnostic_only=False,
    )
    assert res_home["status"] == "backend_signal_unavailable"
    assert "public_homepage_not_creator_backend" in res_home["reason"]

    pw_redir = _fake_playwright(
        {"https://creator.juejin.cn/content": "https://juejin.cn/?from=login"},
        "首页 点赞 324500 浏览 5",
    )
    res_redir = _probe_browser_backend_route(
        pw_redir,
        state_file="state.json",
        target={"urls": ["https://creator.juejin.cn/content"]},
        config={"timeout_ms": 1000, "settle_ms": 1},
        route_name="direct",
        proxy_url="",
        diagnostic_only=False,
    )
    assert res_redir["status"] == "backend_signal_unavailable"
    assert "redirected_to_public_homepage" in res_redir["reason"]

    pw_mock = _fake_playwright({"https://example.test": "https://example.test"}, "播放 100 喜欢 5")
    res_mock = _probe_browser_backend_route(
        pw_mock,
        state_file="state.json",
        target={"urls": ["https://example.test"]},
        config={"timeout_ms": 1000, "settle_ms": 1},
        route_name="direct",
        proxy_url="",
        diagnostic_only=False,
    )
    assert res_mock["status"] == "backend_signal"


def test_hermes_failure_fields_classifies_provider_http_429_and_reset_duration():
    finished = 1796183551.0
    snippet = b"Provider said: HTTP 429: The usage limit has been reached\n\nLimit resets at 15:28 (in 75h 37m).\n"
    parsed = _hermes_failure_fields(snippet, b"", finished)
    expected_seconds = float(75 * 3600 + 37 * 60)
    assert parsed["failure_reason"] == "rate_limit"
    assert parsed["http_status"] == 429
    assert parsed["retry_after_seconds"] == expected_seconds
    assert parsed["retry_after_source"] == "provider_message"
    assert parsed["retry_at_unix"] == finished + expected_seconds

    full_stdout = (
        b"ChatGPT or Codex Subscription rate-limited every one of 1 attempts \xe2\x80\x94 its usage limit resets in ~76h. "
        b"Send /retry after that, or switch models with /model.\n\n"
        + snippet
    )
    parsed_full = _hermes_failure_fields(full_stdout, b"", finished)
    assert parsed_full["failure_reason"] == "rate_limit"
    assert parsed_full["http_status"] == 429
    assert parsed_full["retry_after_seconds"] == expected_seconds
    assert parsed_full["retry_after_source"] == "provider_message"
