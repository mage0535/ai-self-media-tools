"""Offline, isolated upload/readback simulations. No platform credentials or browser profile are used."""
from __future__ import annotations

import json
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

from content_platform.studio import draft_media, publishers
from content_platform.studio.config import PolicyViolationError, load_studio_config


class ArticleMediaTests(unittest.TestCase):
    def setUp(self):
        space = tempfile.TemporaryDirectory()
        self.addCleanup(space.cleanup)
        self.root = Path(space.name)
        self.config = load_studio_config(workspace_dir=self.root, env={})
        self.title = "数据导入核对操作"
        self.body = "按列验证日期，逐行核对数据，最后保留原始记录以便回滚。\n" * 92
        self.cover = self.root / "cover.png"
        self.images = [self.root / f"section-{i}.png" for i in range(3)]
        for i, path in enumerate([self.cover, *self.images]):
            Image.new("RGB", (320, 180), (i * 72, 60, 125)).save(path)
        self.fetch = self.enterContext(patch.object(draft_media, "http_fetch", side_effect=self.downloader))

    def downloader(self, url, **kwargs):
        key = url.split("?")[0].rsplit("/", 1)[1]
        return {p.name: p.read_bytes() for p in [self.cover, *self.images]}[key]

    def markdown(self, platform):
        return self.body + "\n".join(f"![图{i}](./{platform}/{p.name})" for i, p in enumerate(self.images))

    def test_juejin_uploads_cover_and_all_images_then_reads_detail(self):
        urls = ["https://a.juejin.cn/" + p.name for p in [self.cover, *self.images]]
        calls = []
        request = {}

        def api(url, data, **kwargs):
            calls.append(url.rsplit("/", 1)[-1])
            if calls[-1] == "create":
                request.update(json.loads(data))
                return b'{"err_no":0,"data":{"id":"123"}}'
            saved = dict(request, id="123")
            saved["mark_content"] = saved["mark_content"].replace("a.juejin.cn", "b.juejin.cn")
            return json.dumps({"err_no": 0, "data": {"article_draft": saved}}).encode()

        with (patch.object(publishers, "http_fetch", side_effect=api),
              patch.object(publishers, "run_in_browser", return_value=urls)):
            result = publishers._push_juejin_live_draft(self.title, self.markdown("juejin"), "", {},
                                                         self.cover, self.images)
        self.assertEqual(calls, ["create", "detail"])
        self.assertEqual(request["cover_image"], urls[0])
        self.assertNotIn("./juejin", request["mark_content"])
        self.assertEqual(draft_media.MARKDOWN_IMAGE.findall(request["mark_content"]), urls[1:])
        self.assertEqual(result["readback"]["remote_images"], 3)
        self.assertTrue(result["readback"]["cover_verified"])
        self.assertEqual(self.fetch.call_count, 4)

    def test_missing_juejin_image_never_creates_a_text_only_draft(self):
        with (patch.object(publishers, "http_fetch") as api,
              patch.object(publishers, "run_in_browser", return_value=["https://a.juejin.cn/cover.png"])):
            result = publishers._push_juejin_live_draft(self.title, self.markdown("juejin"), "", {},
                                                         self.cover, self.images)
            self.assertTrue(result["unsent"])
            api.assert_not_called()

    def test_wechat_preserves_layout_and_slots_and_confirms_all_remote_images(self):
        original = f"<section><p>{self.body}</p>" + "".join(
            f'<img alt="图{i}" src="./wechat/{p.name}">' for i, p in enumerate(self.images)) + "</section>"
        order = []
        saved = {}

        def api(url, **kwargs):
            order.append(url.split("?")[0].rsplit("/", 1)[1])
            if order[-1] == "token":
                return json.dumps({"access_token": secrets.token_urlsafe()}).encode()
            if order[-1] == "add":
                saved.update(json.loads(kwargs["data"])["articles"][0])
                return b'{"media_id":"sample"}'
            return json.dumps({"news_item": [saved]}).encode()

        def upload(url, path, proxy):
            return {"media_id": "image", "url": f"https://mmbiz.qpic.cn/{path.name}?a=1&b=2"}

        with (patch.object(publishers, "load_env_key_values", return_value=MagicMock()),
              patch.object(publishers, "_wechat_upload", side_effect=upload) as uploads,
              patch.object(publishers, "http_fetch", side_effect=api)):
            result = publishers._push_wechat_live_draft(self.config, self.title, original, self.body,
                                                         self.cover, self.images)
        self.assertEqual(order, ["token", "add", "get"])
        self.assertEqual(uploads.call_count, 4)
        self.assertEqual(result["status"], "draft_saved")
        self.assertTrue(saved["content"].startswith("<section><p>"))
        self.assertIn("&amp;b=2", saved["content"])
        self.assertNotIn("./wechat/", saved["content"])
        self.assertEqual(result["readback"]["remote_images"], 3)
        self.assertGreaterEqual(result["readback"]["body_chars"], 1800)

    def test_zhihu_readback_uses_a_fresh_context_and_rejects_reordered_images(self):
        browser = MagicMock()
        page = browser.new_context.return_value.new_page.return_value
        page.url = "https://zhuanlan.zhihu.com/p/123/edit"
        locator = page.locator.return_value
        locator.input_value.return_value = self.title
        locator.inner_text.return_value = self.body
        locator.first.evaluate.return_value = "https://pic1.zhimg.com/cover.png"
        urls = ["https://pic1.zhimg.com/" + p.name for p in self.images]
        actual = locator.locator.return_value.evaluate_all
        actual.return_value = [u.replace("pic1", "pic2") for u in urls]
        args = browser, {}, page.url, self.title, self.markdown("zhihu"), urls, self.images, self.cover
        proof = publishers._zhihu_readback(*args)
        self.assertTrue(proof["verified"])
        browser.new_context.assert_called_once()
        browser.new_context.return_value.close.assert_called_once()
        actual.return_value = urls[::-1]
        with self.assertRaises(ValueError):
            publishers._zhihu_readback(*args)

    def test_asset_references_reject_modified_files_and_missing_reviews(self):
        folder = self.root / "zhihu"
        folder.mkdir()
        for path in [self.cover, *self.images]:
            (folder / path.name).write_bytes(path.read_bytes())

        def review(path):
            return {"sha256": draft_media.digest(path.read_bytes()), "passed": True}

        body = self.markdown("zhihu")
        assets = {"title_sha256": draft_media.digest(self.title.encode()), "body_sha256": draft_media.digest(body.encode()),
                  "cover": review(self.cover), "illustrations": [review(p) for p in self.images]}
        args = self.root, "zhihu", self.title, body, assets
        _, images, _ = draft_media.article_files(*args)
        self.assertEqual(len(images), 3)
        assets["illustrations"][0]["passed"] = False
        with self.assertRaises(PolicyViolationError):
            draft_media.article_files(*args)
        assets["illustrations"][0]["passed"] = True
        images[0].write_bytes(self.cover.read_bytes())
        with self.assertRaises(PolicyViolationError):
            draft_media.article_files(*args)

    def test_duplicate_remote_files_and_unknown_hosts_are_blocked(self):
        urls = ["https://pic1.zhimg.com/" + p.name for p in self.images]
        self.fetch.side_effect = None
        self.fetch.return_value = self.cover.read_bytes()
        with self.assertRaises(ValueError):
            draft_media.verify_remote("zhihu", visible=self.body, expected=urls, actual=urls, images=self.images,
                                      cover=self.cover, cover_url="https://pic1.zhimg.com/cover.png")
        with self.assertRaises(ValueError):
            draft_media.cdn_key("zhihu", "https://zhimg.com.example.org/path")
        with self.assertRaises(ValueError):
            draft_media.replace_images("zhihu", self.markdown("zhihu"), self.images, [urls[0]] * 3)

    def test_zhihu_nonempty_editor_is_never_cleared(self):
        from content_platform.zhihu_publisher import ZhihuPublisher

        browser = MagicMock()
        page = browser.new_context.return_value.new_page.return_value
        page.url = "https://zhuanlan.zhihu.com/write"
        page.locator.return_value.input_value.return_value = "应保留的既有草稿"
        with (patch.object(publishers, "run_in_browser", side_effect=lambda fn, **kw: fn(browser)),
              patch.object(ZhihuPublisher, "_upload_to_zhihu_cdn") as upload):
            result = publishers._push_zhihu_live_draft(self.title, self.markdown("zhihu"), {}, self.cover, self.images)
        self.assertFalse(result["ok"])
        self.assertTrue(result["unsent"])
        page.keyboard.press.assert_not_called()
        page.locator.return_value.fill.assert_not_called()
        upload.assert_not_called()
        browser.new_context.return_value.close.assert_called_once()

    def test_wechat_rewritten_paths_require_matching_downloads_in_order(self):
        base = "https://mmbiz.qpic.cn/"
        urls = [base + p.name for p in self.images]
        rewritten = [base + "new/" + p.name for p in self.images]
        options = dict(visible=self.body, expected=urls, images=self.images, cover=self.cover,
                       cover_url=base + self.cover.name)
        proof = draft_media.verify_remote("wechat", actual=rewritten, **options)
        self.assertTrue(proof["verified"])
        self.assertEqual(self.fetch.call_count, 7)
        with self.assertRaises(ValueError):
            draft_media.verify_remote("wechat", actual=rewritten[::-1], **options)

    def test_readback_of_private_media_still_checks_all_pixels(self):
        urls = ["https://a.juejin.cn/" + p.name for p in [self.cover, *self.images]]
        bits = {draft_media.cdn_key("juejin", url): path.read_bytes()
                for url, path in zip(urls, [self.cover, *self.images], strict=True)}
        options = dict(visible=self.body, actual=urls[1:], expected=urls[1:], images=self.images,
                       cover=self.cover, cover_url=urls[0], downloaded=bits)
        self.assertTrue(draft_media.verify_remote("juejin", **options)["verified"])
        bits[draft_media.cdn_key("juejin", urls[-1])] = self.images[0].read_bytes()
        with self.assertRaises(ValueError):
            draft_media.verify_remote("juejin", **options)

    def test_temporary_upload_page_rejects_editor_autosave(self):
        route = MagicMock()
        route.request.url = "https://zhuanlan.zhihu.com/api/articles/drafts"
        route.request.method = "POST"
        publishers._zhihu_media_only(route)
        route.abort.assert_called_once()
        route.continue_.assert_not_called()

    def test_private_image_identity_is_limited_to_the_editor_cdn(self):
        canonical = draft_media.cdn_key("zhihu", "https://pic1.zhimg.com/sample")
        ref = draft_media.cdn_key("zhihu", "https://pic-private.zhihu.com/sample~resize:size")
        self.assertEqual(canonical, ref)
        with self.assertRaises(ValueError):
            draft_media.cdn_key("zhihu", "https://pic-private.zhihu.com.example.org/sample")
