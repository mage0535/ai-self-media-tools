"""No network, GPU or installed voice assets required."""
import asyncio
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy  # noqa: F401 - loaded before patch.dict(sys.modules), which would unload it and break the next import

from content_platform.studio import media, speech_segments, voice
from content_platform.studio.config import load_studio_config
from content_platform.tts_text_compiler import TTSTextCompiler
from content_platform.voice_plan import semantic_plan


class SpeechCompilation(TestCase):
    def compile(self, line, language="zh"):
        return TTSTextCompiler.default().compile(line, context="tech", language=language, engine="edge")

    def test_phrase_readings_and_precise_spans(self):
        line = "重新逐行核对银行 API，行走，重要，重。2026年增加15.25%，2,500.50元。"
        item = self.compile(line)
        self.assertEqual(item.display_text, line)
        self.assertEqual([r["pinyin"] for r in item.readings], ["chong2", "hang2", "hang2", "xing2", "zhong4"])
        self.assertEqual(item.ambiguous, [line.rindex("重")])
        self.assertIn("银行 A P I", item.spoken_text)
        self.assertIn("二零二六年增加百分之十五点二五，二千五百点五零元", item.spoken_text)
        pos = (0, 0)
        for a, b, c, d in item.alignment_map:
            self.assertEqual((a, c), pos)
            self.assertTrue(line[a:b])
            self.assertTrue(item.spoken_text[c:d])
            pos = b, d
        self.assertEqual(pos, (len(line), len(item.spoken_text)))

    def test_no_double_substitution_markup_or_corrupt_ids(self):
        self.assertEqual(self.compile("Mail OpenAI A12 1.2.3 10:30").spoken_text, "Mail OpenAI A12 1.2.3 10:30")
        self.assertEqual(self.compile("AI 和 AI").spoken_text, "A I 和 A I")
        self.assertEqual(self.compile("TTS costs 12%.", "en").spoken_text, "TTS costs 12%.")
        for raw in ("<行|hang2>", "[chong2]", "银行hang2", "<break/>"):
            with self.assertRaisesRegex(ValueError, "unsupported_speech_markup"):
                self.compile(raw)

    def test_projection_uses_measured_alias_onset(self):
        line = "API增长15%，重新逐行复核银行。"
        item = self.compile(line)
        marks = [(0, "A"), (.1, "P"), (.2, "I"), (.3, "增长"), (.4, "百分之"), (.5, "十五"),
                 (.8, "重新"), (.9, "逐行"), (1., "复核"), (1.1, "银行")]
        plan = semantic_plan([line], account="", rate="+0%")
        for sample, pauses, source in ((marks, [], "word_boundary"), (marks[:-1], [.8], "pause_estimate"),
                                       ([], [], "phrase_allocation")):
            cue = dict(words=sample, text=item.spoken_text, pauses=pauses, duration_s=1.6)
            voice._annotate({"ok": True}, [cue], [item], plan, ["zh"])
            self.assertEqual(cue["text"], line)
            self.assertEqual(cue["compilation"]["timing_source"], source)
            if source == "word_boundary":
                self.assertEqual(cue["words"][4:6], [(.4, "15"), (.8, "重新")])
            else:
                self.assertFalse(cue["words"])

    def test_semantic_direction(self):
        lines = ["填错就扣费。", "其实可以先看。", "第一步打开设置。", "先留出15%。", "最后核对。"]
        plan = semantic_plan(lines, account="douyin_ai", rate="+4%")
        self.assertEqual([r["style"] for r in plan], ["consequence", "contrast", "steps", "quantity", "takeaway"])
        self.assertGreater(int(plan[0]["rate"][:-1]), int(plan[3]["rate"][:-1]))
        self.assertEqual(plan[-1]["pause_after_ms"], 0)
        self.assertTrue(all(r["style"] == "gentle_pet" for r in semantic_plan(lines, account="douyin_pet", rate="-2%")))


class EdgeRecovery(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = load_studio_config(workspace_dir=self.root, env={})
        self.lines = ["第一段。", "第二段。", "第三段。"]
        self.calls = []
        self.fail = ""
        case = self

        class Transport:
            def __init__(self, text, voice, *, rate, pitch, boundary):
                self.text = text
                case.calls.append(text)

            async def stream(self):
                if self.text == case.fail:
                    await asyncio.sleep(.03)
                    raise TimeoutError
                yield dict(type="audio", data=b"fixture")
                yield dict(type="WordBoundary", text=self.text, offset=500000)

        self.enterContext(patch.dict(sys.modules, edge_tts=SimpleNamespace(Communicate=Transport)))
        self.enterContext(patch.object(media, "_TTS_RETRY_DELAY", 0))
        self.enterContext(patch.object(media, "probe_duration", return_value=.5))
        self.enterContext(patch.object(voice, "decode_segment", return_value=b"\x00\x02"*12000))

    def take(self, name, rate="+4%", speaker="zh-CN-demo"):
        self.calls.clear()
        return voice.synthesize(self.config, media.synthesize_tts_segments, [(s, speaker, 0.) for s in self.lines],
                                self.root / name / "take.mp3", rate, platform="douyin_ai")

    def test_only_failed_segment_is_resumed_in_fresh_take(self):
        self.fail = self.lines[1]
        result, _ = self.take("before")
        self.assertEqual(result["tts_issue"]["scene"], 2)
        self.assertGreater(result["segment_cache"]["attempts"][1], 1)
        self.fail = ""
        result, cues = self.take("after")
        self.assertEqual(result["engine"], "edge-tts-concurrent")
        self.assertEqual(self.calls, [self.lines[1]])
        self.assertEqual(result["segment_cache"], dict(hits=[True, False, True], attempts=[0, 1, 0]))
        self.assertEqual([x["text"] for x in cues], self.lines)
        self.assertTrue(all(x["compilation"]["timing_source"] == "word_boundary" for x in cues))

    def test_change_rate_voice_rights_and_dictionary(self):
        self.take("before")
        result, _ = self.take("same")
        self.assertTrue(all(result["segment_cache"]["hits"]))
        for name, args in (("faster", ["+9%"]), ("new_voice", ["+4%", "zh-CN-other"])):
            result, _ = self.take(name, *args)
            self.assertFalse(any(result["segment_cache"]["hits"]))
        with patch.dict(os.environ, STUDIO_TTS_AUTHORIZATION_REVISION="fixture:changed"):
            result, _ = self.take("rights")
            self.assertFalse(any(result["segment_cache"]["hits"]))
        compiler = TTSTextCompiler.default()
        before = speech_segments.signature(self.config, compiler)
        compiler.revision = "changed"
        self.assertNotEqual(before, speech_segments.signature(self.config, compiler))
        self.assertNotEqual(before, speech_segments.signature(SimpleNamespace(tts_engine="cosyvoice"),
                                                              TTSTextCompiler.default()))

    def test_corrupt_fragment_never_reused_and_link_refused(self):
        self.take("before")
        root = self.root / ".speech-cache"
        entries = list(root.iterdir())
        self.assertEqual(len(entries), 3)
        entries[0].write_bytes(b"bad")
        result, _ = self.take("after")
        self.assertEqual(sum(result["segment_cache"]["hits"]), 2)
        root.rename(self.root / "old")
        root.symlink_to(self.root / "old", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "speech_cache_boundary"):
            self.take("unsafe")
