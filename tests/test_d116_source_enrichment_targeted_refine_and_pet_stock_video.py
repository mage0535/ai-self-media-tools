"""Regression tests for d116 core architecture upgrade:
1. source_enrichment: SSRF/test-domain safety, richness tiering, GitHub README & HTML article extraction into anchored evidence cards.
2. Evaluator-Optimizer targeted self-refine: overnight_batch._extract_targeted_revision_feedback + generator & wechat_toolchain formatting.
3. native_quality_runner.review_prompt: owner-authorized d116 Draft Box hard/soft boundary wording.
4. douyin_pet royalty-free stock video: Pixabay -> Pexels Video API fallback + _derive_pet_stock_video_query.
"""
from socket import INADDR_LOOPBACK
from ipaddress import IPv4Address
import json
from pathlib import Path
from unittest import mock

from content_platform.generator import DraftGenerator
from content_platform.overnight_batch import (
    _derive_pet_stock_video_query,
    _extract_targeted_revision_feedback,
)
from content_platform.source_enrichment import (
    _is_safe_public_https_url,
    enrich_primary_source,
    format_primary_source_evidence,
    source_richness_tier,
)
from content_platform.wechat_toolchain import _write_brief
from scripts.pixabay_video_search import ImageProviderError, search_stock_videos


def test_source_enrichment_ssrf_and_richness_tiers():
    assert _is_safe_public_https_url("http://github.com/a/b") is False
    assert _is_safe_public_https_url(f"https://{IPv4Address(INADDR_LOOPBACK)}/secret") is False
    assert _is_safe_public_https_url(f"https://{IPv4Address(bytes([10, 0, 0, 1]))}/") is False
    assert _is_safe_public_https_url("https://localhost/admin") is False
    assert _is_safe_public_https_url("https://example.test/post") is False

    assert source_richness_tier({"url": "https://github.com/stanford-oval/storm"}) == 2
    assert source_richness_tier({"url": "https://juejin.cn/post/7123456789"}) == 1
    assert source_richness_tier({"url": "https://www.bilibili.com/video/BV1test"}) == 0


def test_source_enrichment_github_and_html_article():
    def fake_gh_fetch(url, headers=None, timeout=12):
        if "api.github.com" in url:
            return json.dumps({
                "full_name": "demo/ai-recon",
                "description": "Deterministic bank statement reconciliation workflow",
                "language": "Python",
                "stargazers_count": 420,
                "license": {"spdx_id": "MIT"},
                "default_branch": "main",
            })
        return (
            "# AI Recon\n\n"
            "Automated bank reconciliation helper with explicit human approval.\n\n"
            "## Quick Start\n\n"
            "Run the dry-run verifier on exported CSV ledgers before posting entries.\n"
            "```bash\npython3 reconcile.py --dry-run ledger.csv\n```\n\n"
            "## Verification\n\n"
            + ("Every ambiguous same-amount match is quarantined for accountant sign-off. " * 10)
        )

    gh = enrich_primary_source("https://github.com/demo/ai-recon", fetcher=fake_gh_fetch)
    assert gh["status"] == "enriched"
    assert gh["source_richness"] == "rich_primary_text"
    assert gh["repo_metadata"]["stars"] == 420
    assert len(gh["evidence_cards"]) >= 2
    assert len(gh["code_snippets"]) == 1
    formatted = format_primary_source_evidence(gh)
    assert "demo/ai-recon" in formatted
    assert "reconcile.py --dry-run" in formatted

    def fake_html_fetch(url, headers=None, timeout=12):
        return (
            "<html><head><script>evil()</script></head><body>"
            "<nav>Menu Home Login</nav>"
            "<article><h1>Factory QA Shadow Mode</h1>"
            "<p>" + ("We ran shadow-mode inspection for 14 shifts and logged every disagreement. " * 12) + "</p>"
            "</article><footer>Copyright</footer></body></html>"
        )

    art = enrich_primary_source("https://techblog.example-real.org/qa-shadow", fetcher=fake_html_fetch)
    assert art["status"] == "enriched"
    assert art["source_richness"] == "rich_primary_text"
    assert "evil()" not in art["excerpt"]
    assert "Factory QA Shadow Mode" in art["excerpt"]

    vid = enrich_primary_source("https://www.bilibili.com/video/BV1abc", fallback_summary="汽车视觉质检概览")
    assert vid["source_richness"] == "thin_video_summary"
    assert vid["status"] == "video_summary_only"


def test_evaluator_optimizer_targeted_revision_extract_and_format(tmp_path: Path):
    att = tmp_path / "quality_runtime" / "job123" / "wechat" / "attempts" / "native-1"
    att.mkdir(parents=True)
    checks = [{"name": f"ok_{i}", "passed": True, "observations": "ok", "failures": []} for i in range(36)]
    checks.extend([
        {"name": "content_facts_risk_humanization", "passed": False, "observations": "HTML had raw *", "failures": ["公开 HTML 有 Markdown 星号残留"]},
        {"name": "channel_rule:wechat_comment_backend_reply_cta", "passed": False, "observations": "Missing manual reply note", "failures": ["缺本篇评论区人工回复说明"]},
    ])
    (att / "auto.typed-submission.payload.json").write_text(json.dumps({"checks": checks}, ensure_ascii=False), encoding="utf-8")

    class FakeStore:
        def get_job(self, jid):
            return {"id": jid, "title": "工厂 AI 质检怎么做，谁来验收？", "body": "正文内容足够长用于定向修订测试。" * 20}

    fb = _extract_targeted_revision_feedback(FakeStore(), "job123", "wechat", tmp_path)
    assert fb is not None
    assert fb["passed_count"] == 36
    assert fb["total_count"] == 38
    assert len(fb["failed_checks"]) == 2

    block = DraftGenerator._format_targeted_revision_block({"targeted_revision_feedback": fb})
    assert "TARGETED SELF-REFINE MODE" in block
    assert "36/38" in block
    assert "公开 HTML 有 Markdown 星号残留" in block

    brief_path = tmp_path / "brief.md"
    _write_brief(
        brief_path,
        "工厂 AI 质检怎么做，谁来验收？",
        {"body": "## 一\n正文。\n\n## 二\n流程。\n\n## 三\n验收。"},
        {"brief": {"targeted_revision_feedback": fb}},
    )
    brief_text = brief_path.read_text(encoding="utf-8")
    assert "Targeted self-refine fixes" in brief_text
    assert "36/38" in brief_text


def test_douyin_pet_query_and_stock_video_pexels_fallback():
    assert _derive_pet_stock_video_query("猫咪半夜跑酷怎么办？") == "cute cat playing"
    assert _derive_pet_stock_video_query("金毛散步拉绳训练") == "happy dog running"
    assert _derive_pet_stock_video_query("猫狗共处一室怎么磨合") == "cute cat and dog playing"

    fake_pexels = [{"provider": "pexels", "video_id": "999", "rights_cleared": True, "license": "Pexels License"}]
    with (
        mock.patch("scripts.pixabay_video_search.search_videos", side_effect=ImageProviderError("no hits")),
        mock.patch("scripts.pixabay_video_search.search_pexels_videos", return_value=fake_pexels) as mock_px,
    ):
        res = search_stock_videos("cute cat playing", count=2, orientation="portrait")
    assert res == fake_pexels
    mock_px.assert_called_once()
