from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from content_platform.studio import articles


class ArticleGPUReceiptTests(TestCase):
    def test_count_only_selected_images_after_retries(self):
        gpu = SimpleNamespace(client=True, images=0, reason="")
        local = {"source": "studio_t2i"}
        remote = {"source": "cloudflare"}

        def illustrate(request, config, root, platform, title, topic, body):
            gpu.images += 4  # Some generated candidates failed visual review.
            cover = local if platform in ("zhihu", "xiaohongshu") else remote
            photos = {"juejin": [remote, {"source": "cache"}], "zhihu": [local], "wechat": [local]}
            return title, dict(cover=cover, illustrations=[{"kind": "diagram"}, *photos.get(platform, [])])

        def rewrite(request, config, platform, *args):
            return platform, platform, dict(passed=True, overall_score=100, gates={})

        store = MagicMock()
        store.record_job.return_value = "job"
        with patch.object(articles, "_rewrite", rewrite), patch.object(articles, "_xhs", return_value=(
                "cards", {"body": "cards"}, dict(passed=True, overall_score=100, gates={}))), patch.object(
                articles, "illustrate", illustrate), patch.object(articles, "atomic_write_text"), patch.object(
                articles, "render_wechat_html", return_value="<img ><img >"):
            task = articles.produce_articles(
                SimpleNamespace(workspace_dir=Path("no-such-workspace"), pii_blocklist_file=None, shipinhao_qr_file=None), store, Path("."), _defer=True,
                topic="怎样核对 AI 周报", pillar="opensource_automation", summary="", platforms=None, note_text="",
                calendar=True, evidence_urls=[], kmm_note_ref="", include_admin_template=False, voice=SimpleNamespace(raw_guide=""),
                date_str="2026-01-01", slug="test", client=None)
            task.generate(gpu)
            assets = task.finish()["assets"]
        self.assertEqual([assets[p]["gpu_images_count"] for p in articles.CHANNELS], [0, 2, 1, 1])
        self.assertEqual(assets["juejin"]["render_backend"], "v42_fallback")
        self.assertEqual(assets["juejin"]["gpu_fallback_reason"], "t2i_unavailable")
        self.assertEqual(assets["xiaohongshu"]["render_backend"], "digital_24g_t2i")
