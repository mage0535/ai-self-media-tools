"""Keep platform-specific viewer requests out of other accounts' scripts and visible copy."""

import json
import unittest
from unittest.mock import patch

from content_platform.studio import cinema_script, playbooks
from content_platform.studio.llm import LLMResponse


def _story(account):
    topic = playbooks.ACCOUNT_SEEDS[account][0]
    return cinema_script.plan(None, account, topic, playbooks.get_playbook(account), False, {})


class ViewerRequestTests(unittest.TestCase):
    def test_only_bilibili_instructs_the_model_to_use_its_engagement_features(self):
        for account in cinema_script.ACCOUNTS:
            with self.subTest(platform=account), patch.object(cinema_script, "StudioLLMClient") as client:
                model = client.return_value
                model.complete.return_value = LLMResponse(json.dumps(_story(account)), "test", "fixture")
                result = cinema_script.plan(None, account, "A different topic", playbooks.get_playbook(account), True, {})
                self.assertEqual(result["mode"], "llm")
                prompt = model.complete.call_args.kwargs["system_prompt"]
                for term in ("Bilibili", "弹幕", "三连"):
                    self.assertEqual(term in prompt, account == "bilibili")
                if account != "bilibili":
                    self.assertIn("A question is optional", prompt)

    def test_chinese_script_rejects_off_platform_invitation(self):
        for account in ("douyin_ai", "douyin_pet", "shipinhao", "kuaishou", "bilibili"):
            topic = playbooks.ACCOUNT_SEEDS[account][0]
            lines = [s["narration"] for s in _story(account)["scenes"]]
            for request in ("记得三连支持。", "请投币！", "点赞、投币、收藏。", "发个弹幕吧。"):
                with self.subTest(platform=account, request=request):
                    spoken = [*lines[:-1], lines[-1] + request]
                    if account == "bilibili":
                        self.assertTrue(playbooks.validate_script(account, topic, spoken)["passed"])
                    else:
                        with self.assertRaisesRegex(ValueError, "platform_cta_mismatch"):
                            playbooks.validate_script(account, topic, spoken)

    def test_english_script_rejects_each_part_of_mismatched_invitation(self):
        for account in playbooks.ENGLISH:
            lines = [s["narration"] for s in _story(account)["scenes"]]
            for request in ("Comment your grocery list on screen and support the channel with a like, coin, and favorite.",
                            "Comment your grocery list on screen.", "Please coin and favorite!",
                            "Leave a comment on-screen.", "Like, coin, and favourite this video."):
                with self.subTest(platform=account, request=request), self.assertRaisesRegex(
                        ValueError, "platform_cta_mismatch"):
                    playbooks.validate_script(account, "Groceries", [*lines[:-1], request])

    def test_money_and_ordinary_controls_are_not_platform_requests(self):
        for account, examples in (
            ("tiktok", ["Flip a coin.", "Use the coin slot.", "Tap the favorite button.",
                        "The comment appears on screen.", "Pack a coin and favorite snack."]),
            ("kuaishou", ["拍一组三连拍。", "周三连续几场会。", "投币洗衣机怎么用？", "找到投币口。", "试试收藏功能。"]),
        ):
            with self.subTest(platform=account):
                self.assertTrue(playbooks.validate_script(account, "Daily tips", examples)["passed"])

    def test_visible_headline_is_also_checked(self):
        story = _story("shipinhao")
        story["scenes"][-1]["headline"] = "记得三连支持"
        with patch.object(cinema_script, "StudioLLMClient") as client:
            client.return_value.complete.return_value = LLMResponse(json.dumps(story), "test", "fixture")
            with self.assertRaisesRegex(ValueError, "platform_cta_mismatch"):
                cinema_script.plan(None, "shipinhao", "如何整理日程", playbooks.get_playbook("shipinhao"), True, {})
