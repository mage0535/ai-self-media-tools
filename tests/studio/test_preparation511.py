"""Regression shapes from blocked jobs, without private text or API calls."""
from unittest import TestCase
from types import SimpleNamespace
from unittest.mock import Mock

from content_platform.studio import articles, jobs, preparation, progress
from tests.studio.test_articles_v4 import _article


class PreparationTests(TestCase):
    def test_master_shortfalls_are_machine_readable(self):
        for site, measured in (("wechat", 2041), ("zhihu", 1980)):
            kinds = ["word_count", "free form finding"]
            if site == "wechat":
                kinds.insert(0, "continuation_without_series_plan")
            failed = dict(passed=False, chars=measured, hints=["untrusted text"],
                          findings=[dict(kind=k) for k in kinds])
            bundle = {"gates": {"master_draft": dict(passed=False, gates=dict(depth=failed))}}
            info = preparation.describe_failure(site, bundle)
            event = progress._event("prepare", dict(platform=site, state="blocked", **info))
            self.assertEqual((event["body_chars"], event["min_chars"], event["max_chars"]),
                             (measured, 2200, 3000))
            code = "master_draft:word_count" + (":continuation_without_series_plan" if site == "wechat" else "")
            self.assertEqual(event["error"], code)
            self.assertEqual(jobs.public_result(info)["error"], code)
            self.assertNotIn("untrusted", str(info))

    def test_speech_and_unknown_errors_are_redacted(self):
        for code in ("tts_stream_timeout", "tts_http_429", "tts_batch_timeout", "tts_no_audio"):
            info = preparation.describe_failure("tiktok", dict(error="speech_failed", tts_issue=dict(error=code)))
            self.assertEqual(info, {"error": code})
        self.assertEqual(preparation.describe_failure("wechat", {"error": "do not relay"}),
                         {"error": "content_gate_failed"})

    def test_declaring_a_series_and_underwriting_are_still_blocked(self):
        draft = _article("复核")
        head, *parts = draft.split("## ")
        short = head + "".join("## " + p for p in [*parts[:2], parts[-1]])
        send = Mock(return_value=short + "\n下一期再讲第三个办法。")
        cfg = SimpleNamespace(pii_blocklist_file=None)
        _, body, report = articles._rewrite(send, cfg, "master", "demo", "复核", "", [])
        self.assertFalse(report["passed"])
        self.assertFalse(body)
        self.assertEqual(send.call_count, 3)
        self.assertIn("没有已核准的连载计划", send.call_args.args[0])
        self.assertIn("距离下限还差", send.call_args.args[0])
