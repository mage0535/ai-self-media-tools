"""Free stock footage: bounded downloads, complete rights, uncut takes, and an honest stop without them."""
import io
import json
import shutil
import tempfile
import unittest
import urllib.error
from dataclasses import replace
from email.message import Message
from pathlib import Path
from unittest.mock import patch

import numpy as np

from content_platform import image_provider
from content_platform.studio import operations, scene_media, video
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger
from tests.studio.test_scene_evidence import film, texture

TOPIC = "猫咪到家第一周：5项用品清单"
STORY = "猫咪总爱蹭纸袋，怎么陪它玩更安心"
KEY = "fixture-key-value"


def pan(seed, seconds):
    """One uncut take. The view sways, so any length keeps moving."""
    wide = texture(seed, (560, 480))
    return [wide[:, (x := int(100 + 99 * np.sin(i / 14))):x + 360].copy() for i in range(int(seconds * 24))]


def pexels(number=1, *, slug="a-cat-playing-at-home", author="Ana", seconds=30, files=None, **extra):
    return dict(id=number, url=f"https://www.pexels.com/video/{slug}-{number}/", user=dict(name=author), duration=seconds,
                video_files=files or [dict(file_type="video/mp4", width=1080, height=1920,
                                           link=f"https://videos.pexels.com/video-files/{number}/a.mp4")], **extra)


def pixabay(number=1, *, tags="cat, playing, home", **extra):
    return dict(dict(id=number, pageURL=f"https://pixabay.com/videos/id-{number}/", type="film", tags=tags, duration=30, user="Ben",
                     videos=dict(large=dict(url=f"https://cdn.pixabay.com/video/{number}.mp4", width=1920, height=1080, size=9000))),
                **extra)


class Reply(io.BytesIO):
    def __init__(self, data=b"", length=None):
        super().__init__(data)
        self.headers = {} if length is None else {"Content-Length": str(length)}


class Transport(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("content_platform.studio.runtime.socket.getaddrinfo", return_value=[]))
        self.enterContext(patch.object(image_provider, "load_secret", return_value=KEY))
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory())) / "a.mp4"

    def answer(self, reply):
        opener = self.enterContext(patch.object(image_provider.urllib.request, "build_opener")).return_value
        opener.open.side_effect = [reply]
        return opener.open

    def find(self, provider, rows):
        asked = self.answer(Reply(json.dumps({"videos" if provider == "pexels" else "hits": rows}).encode()))
        found = image_provider.search_stock_videos(provider, "cat", landscape=False)
        return found, asked.call_args.args[0]

    def test_pexels_keeps_rights_and_prefers_a_sharp_portrait_file(self):
        sizes = ((2160, 3840), (540, 960), (1920, 1080), (1080, 1920), (240, 426))
        files = [dict(file_type="video/mp4", width=w, height=h, link=f"https://videos.pexels.com/{w}.mp4") for w, h in sizes]
        (row,), request = self.find("pexels", [pexels(7, files=files)])
        self.assertEqual((row["width"], row["height"]), (1080, 1920))
        self.assertEqual(request.get_header("Authorization"), KEY)
        self.assertNotIn(KEY, request.full_url)
        record = scene_media.rights("real_video", row["rights"])
        self.assertEqual((record["author"], record["asset_id"]), ("Ana", "pexels:7"))
        self.assertTrue(record["retrieved_at"].endswith("+00:00"))
        self.assertIn("pexels.com/license", record["license"])

    def test_small_or_incomplete_results_are_dropped(self):
        small = [dict(file_type="video/mp4", width=320, height=568, link="https://videos.pexels.com/s.mp4")]
        rows = [pexels(1, files=small), dict(id=2), pexels(3, slug="ai-generated-cat"), pexels(4)]
        self.assertEqual([r["rights"]["asset_id"] for r in self.find("pexels", rows)[0]], ["pexels:4"])

    def test_pixabay_uploads_marked_as_ai_or_animation_are_never_real_video(self):
        rows = [pixabay(1, tags="cat, ai generated"), pixabay(2, isAiGenerated=True), pixabay(3, type="animation"),
                pixabay(4, tags="cat, midjourney"), pixabay(5)]
        self.assertEqual([r["rights"]["asset_id"] for r in self.find("pixabay", rows)[0]], ["pixabay:5"])

    def refuse(self, reply, reason, url="https://videos.pexels.com/a.mp4", limit=10**8):
        asked = self.answer(reply)
        with patch.object(image_provider, "VIDEO_MAX_BYTES", limit), self.assertRaises(image_provider.ImageProviderError) as caught:
            image_provider.download_stock_video(dict(provider="pexels", url=url), self.out, seconds=5)
        self.assertEqual(str(caught.exception), reason)
        self.assertFalse(self.out.exists())
        return asked

    def test_only_the_library_host_over_https_is_contacted(self):
        for url in ("http://videos.pexels.com/a.mp4", "https://127.0.0.1/a.mp4", "https://videos.pexels.com.example.com/a.mp4",
                    "https://x@videos.pexels.com/a.mp4", "https://videos.pexels.com:8443/a.mp4"):
            with self.subTest(url=url):
                self.refuse(Reply(), "stock_video_address", url).assert_not_called()
        with patch("content_platform.studio.runtime.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("10.0.0.8", 443))]):
            self.refuse(Reply(), "stock_video_unavailable").assert_not_called()

    def test_size_time_type_and_redirects_are_bounded(self):
        self.refuse(Reply(length=10**10), "stock_video_too_large")
        self.refuse(Reply(b"x" * 300_000), "stock_video_too_large", limit=100_000)
        self.refuse(Reply(b"<html>not a film</html>"), "stock_video_not_mp4")
        with patch.object(image_provider.time, "monotonic", side_effect=[0, 99]):
            self.refuse(Reply(b"x" * 10), "stock_video_timeout")
        self.assertIsNone(image_provider._NoRedirect().redirect_request(None, None, 302, "", {}, "https://a.example.com"))

    def test_an_error_never_repeats_the_key(self):
        self.answer(urllib.error.HTTPError("https://pixabay.com/?key=" + KEY, 429, KEY, Message(), io.BytesIO(KEY.encode())))
        with self.assertRaises(image_provider.ImageProviderError) as caught:
            image_provider.search_stock_videos("pixabay", "cat", landscape=False)
        self.assertEqual(str(caught.exception), "stock_video_http_429")
        self.assertIsNone(caught.exception.__cause__)


class Sourcing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.films = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        film(cls.films / "long.mp4", pan(1, 9.5))
        for n in range(2, 7):
            film(cls.films / f"{n}.mp4", pan(n, 2.5))
        film(cls.films / "cut.mp4", pan(7, 5)[:60] + pan(8, 5)[:60])
        film(cls.films / "still.mp4", [texture(9)] * 228)

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.cfg = load_studio_config(workspace_dir=self.root, env={})
        # Short scenes keep the real cutting and the real uncut check fast.
        account = replace(scene_media.VIDEO["douyin_pet"], seconds=(2, 4))
        self.enterContext(patch.dict(scene_media.VIDEO, douyin_pet=account))
        self.enterContext(patch.object(scene_media, "MAX_STILL_S", 1.0))
        self.enterContext(patch.object(image_provider, "stock_video_providers", return_value=["pexels", "pixabay"]))
        self.searched, self.fetched, self.library = [], [], {}
        self.enterContext(patch.object(image_provider, "search_stock_videos", side_effect=self.search))
        self.enterContext(patch.object(image_provider, "download_stock_video", side_effect=self.download))

    def search(self, provider, query, *, landscape):
        self.searched.append((provider, query))
        rows = self.library.get(provider, [])
        if isinstance(rows, Exception):
            raise rows
        return json.loads(json.dumps(rows))

    def download(self, row, path, *, seconds):
        self.fetched.append(row["url"])
        shutil.copyfile(self.films / row["url"], path)

    def take(self, name, seconds, *, author="Ana", words="a cat playing at home", provider="pexels"):
        return dict(provider=provider, url=name, width=1080, height=1920, duration=seconds, words=words,
                    rights=dict(author=author, asset_id=f"{provider}:{name}", source_url=f"https://www.pexels.com/video/{name}/",
                                license="Pexels License", retrieved_at="2026-12-30T10:00:00+00:00", tags=words))

    def source(self, topic=TOPIC):
        return scene_media.source(self.cfg, "douyin_pet", topic)

    def left(self):
        folder = self.root / "scene_media" / "douyin_pet"
        return sorted(p.name for p in folder.iterdir()) if folder.exists() else []

    def test_one_long_uncut_take_fills_five_scenes_and_is_kept(self):
        self.library["pexels"] = [self.take("long.mp4", 9.5)]
        found = self.source()
        self.assertEqual(sorted(found), [1, 2, 3, 4, 5])
        self.assertEqual([found[n]["start_s"] for n in range(1, 6)], [0, 1.7, 3.4, 5.1, 6.8])
        self.assertEqual({m["continuity"]["hard_cuts"] for m in found.values()}, {0})
        self.assertEqual(found[1]["shows"], "猫玩耍，地点在室内，网络图库实拍")
        self.assertNotEqual(found[1]["rights"]["retrieved_at"], "2026-12-30T10:00:00+00:00")
        self.assertEqual({p for p, _ in self.searched}, {"pexels"})
        self.assertEqual(scene_media.load(self.cfg, "douyin_pet", TOPIC), found)
        self.assertTrue(scene_media.supplied(self.cfg, "douyin_pet", TOPIC))
        scenes = [dict(scene=n, duration_s=1.7, media_file=m["path"], board=dict(media=m)) for n, m in found.items()]
        scene_media.check_lengths(scenes)
        for seconds, reason in ((2.0, "scene_media_repeated"), (9.6, "scene_media_too_short")):
            with self.subTest(seconds=seconds), self.assertRaisesRegex(ValueError, reason):
                scene_media.check_lengths([dict(s, duration_s=seconds) for s in scenes])

    def test_one_author_comes_first_and_a_cut_take_is_replaced(self):
        self.library["pexels"] = [self.take("6.mp4", 2.5, author="Zed"), self.take("cut.mp4", 5, author="Cai"),
                                  *(self.take(f"{n}.mp4", 2.5) for n in range(2, 6))]
        found = self.source()
        self.assertEqual([found[n]["rights"]["author"] for n in range(1, 6)], ["Ana"] * 4 + ["Zed"])
        self.assertIn("cut.mp4", self.fetched)
        self.assertEqual(len(list(Path(found[1]["path"]).parent.iterdir())), 6)     # Five takes and the manifest.

    def test_the_second_library_completes_the_first(self):
        self.library = dict(pexels=image_provider.ImageProviderError("stock_video_http_429"),
                            pixabay=[self.take("long.mp4", 9.5, provider="pixabay")])
        self.assertEqual(self.source()[1]["rights"]["asset_id"], "pixabay:long.mp4")

    def test_nothing_is_kept_when_the_checks_leave_fewer_than_five_scenes(self):
        for rows in ([], [self.take("cut.mp4", 9.5)], [self.take("still.mp4", 9.5)], [self.take("2.mp4", 2.5)],
                     [dict(self.take("long.mp4", 9.5), rights=dict(author="", license="x"))],
                     [self.take("long.mp4", 1.0)], [self.take("long.mp4", 9.5, words="a dog and a cat")],
                     [self.take("long.mp4", 9.5, words="cartoon cat")]):
            with self.subTest(rows=rows):
                self.library["pexels"] = rows if all("source_url" in r["rights"] for r in rows) else [
                    dict(r, rights=dict(r["rights"], source_url="https://www.pexels.com/video/1/", asset_id="1")) for r in rows]
                shutil.rmtree(self.root / ".stock-search", ignore_errors=True)
                self.assertEqual(self.source(), {})
                self.assertEqual(self.left(), [])

    def test_downloads_are_capped_and_footage_is_not_used_in_a_second_film(self):
        self.library["pexels"] = [self.take("cut.mp4", 5, author=f"a{n}") | dict(
            rights=self.take("cut.mp4", 5, author=f"a{n}")["rights"] | dict(asset_id=str(n))) for n in range(20)]
        self.assertEqual(self.source(), {})
        self.assertEqual(len(self.fetched), scene_media.SOURCE_DOWNLOADS)
        self.library["pexels"] = [self.take("long.mp4", 9.5)]
        shutil.rmtree(self.root / ".stock-search")
        self.assertTrue(self.source())
        self.assertEqual(self.source("猫咪换了新窝怎么办"), {})

    def test_a_search_is_kept_for_a_day_and_an_operator_folder_is_left_alone(self):
        self.source()
        asked = len(self.searched)
        self.source()
        self.assertEqual(len(self.searched), asked)
        self.library["pexels"] = [self.take("long.mp4", 9.5)]
        shutil.rmtree(self.root / ".stock-search")
        folder = self.root / "scene_media" / "douyin_pet" / scene_media.slugify(TOPIC)
        folder.mkdir()
        (folder / "mine.mp4").write_bytes(b"unfinished")
        self.assertEqual(self.source(), {})
        self.assertEqual([p.name for p in folder.iterdir()], ["mine.mp4"])

    def test_a_ten_second_clip_that_really_lasts_a_little_less_still_fills_one_scene(self):
        account = replace(scene_media.VIDEO["douyin_pet"], seconds=(30, 45))     # The real length of this account.
        cuts = []
        with patch.dict(scene_media.VIDEO, douyin_pet=account), patch.object(scene_media, "continuity"), \
                patch.object(scene_media, "prepare", side_effect=lambda root, scenes, *a: cuts.append(scenes[0]["duration_s"])), \
                patch.object(scene_media, "load", return_value="loaded"):
            for real, found in ((9.78, "loaded"), (9.4, {})):
                shutil.rmtree(self.root / "scene_media", ignore_errors=True)
                shutil.rmtree(self.root / ".stock-search", ignore_errors=True)
                self.library["pexels"] = [self.take(f"{n}.mp4", 10.0) for n in range(2, 7)]
                with self.subTest(real=real), patch.object(scene_media, "_stream", return_value=(1080, 1920, real, 30.0)):
                    self.assertEqual(self.source(), found)
        slot = cuts[0]
        self.assertEqual(slot, 9.5)
        self.assertGreater(slot, 8.5)
        # The measured narration still decides.
        item = dict(evidence_kind=scene_media.LIVE, source_sha256="a", start_s=0, duration_s=9.78)
        scene_media.check_lengths([dict(duration_s=8.5, media_file="x", board=dict(media=item))])
        with self.assertRaisesRegex(ValueError, "scene_media_too_short"):
            scene_media.check_lengths([dict(duration_s=9.9, media_file="x", board=dict(media=item))])

    def test_queries_come_from_a_fixed_list_and_other_accounts_never_search(self):
        self.source("幼犬喝水太快怎么办")
        self.assertEqual(self.searched[:2], [("pexels", "dog drinking water"), ("pexels", "dog at home")])
        self.searched.clear()
        self.source("养猫和养狗有什么不同")
        scene_media.source(self.cfg, "douyin_ai", TOPIC)
        self.assertEqual(self.searched, [])


class Routing(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.cfg = load_studio_config(workspace_dir=self.root, env={})
        self.source = self.enterContext(patch.object(scene_media, "source", return_value={}))
        self.plan = self.enterContext(patch.object(video, "plan", side_effect=ValueError("reached")))

    def build(self, config=None, topic=TOPIC, **kwargs):
        return video.build_video_pack(config or self.cfg, platform="douyin_pet", topic=topic, **kwargs)["error"]

    def test_without_footage_a_film_stops_before_any_model_unless_the_gpu_is_allowed(self):
        on = replace(self.cfg, gpu_mode="auto")
        pilot = replace(on, pilot_id="p1")
        for config, topic in ((self.cfg, STORY), (pilot, STORY), (pilot, TOPIC)):
            with self.subTest(topic=topic, pilot=config.pilot_id):
                self.assertEqual(self.build(config, topic=topic), "blocked_missing_continuous_footage")
        self.plan.assert_not_called()
        self.assertIn("reached", self.build(on, topic=STORY))
        with patch("content_platform.studio.nightly.claim_film", return_value=False):
            self.assertEqual(self.build(on, topic=STORY), "gpu_film_cap")

    def test_a_checklist_topic_keeps_its_zero_gpu_tables(self):
        self.assertIn("reached", self.build(self.cfg))
        self.assertEqual(self.plan.call_args.kwargs["choice"]["compute"], "cpu")

    def test_preview_and_offline_runs_never_search(self):
        self.build(offline_only=True)
        self.build(render_video=False)
        self.source.assert_not_called()

    def test_found_footage_takes_the_zero_gpu_route(self):
        self.source.return_value = {n: dict(shows="猫玩耍", evidence_kind="live_observation") for n in range(1, 6)}
        with patch("content_platform.studio.nightly.claim_film") as claim:
            self.assertIn("reached", self.build(replace(self.cfg, gpu_mode="auto"), topic=STORY))
        claim.assert_not_called()
        self.assertEqual(self.plan.call_args.kwargs["choice"]["compute"], "cpu")
        self.assertIn("猫玩耍", self.plan.call_args.args[6])

    def test_the_delivery_entry_reaches_real_footage_with_the_gpu_off(self):
        ledger = StudioLedger(self.cfg.db_path)
        def deliver():
            return operations.video_delivery(self.cfg, ledger, topic=STORY, platform="douyin_pet", sync_onedrive=False)["error"]
        self.assertEqual(deliver(), "wan_motion_required")
        self.source.assert_not_called()
        with patch.object(image_provider, "stock_video_providers", return_value=["pexels"]):
            self.assertEqual(deliver(), "blocked_missing_continuous_footage")
        self.source.assert_called_once()
