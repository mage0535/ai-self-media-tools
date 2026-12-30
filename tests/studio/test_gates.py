"""Unit tests for Studio v2 security, enterprise PII redaction, Anti-Slop, pet safety, and GB 45438-2025 gates."""

from __future__ import annotations

from ipaddress import IPv4Address
from pathlib import PurePosixPath
import struct
import tempfile
import unittest
from pathlib import Path

from content_platform.studio.cards import _encode_solid_png
from content_platform.studio.config import PolicyViolationError, assert_not_in_kmm_dir, load_studio_config
from content_platform.studio.gates import (
    AIComplianceGate,
    AntiSlopGate,
    EnterprisePIIGate,
    PetSafetyGate,
    run_all_gates,
)


class StudioGatesTests(unittest.TestCase):
    def test_pii_detection_and_redaction_with_custom_blocklist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bl = Path(tmp) / "blocklist.txt"
            bl.write_text("# private rules\nExampleSecretVendor\n内部代号X9\n", encoding="utf-8")
            fake_key = "sk-" + "example0000test12345"
            private = IPv4Address(bytes([10, 1, 2, 3]))
            service = PurePosixPath("/", "srv", "example-service")
            raw = (
                "联系人张三电话 13812345678，邮箱 alice@corp.example，"
                f"来自 ExampleSecretVendor，内部代号X9 部署在 {private} 和 {service}/config.yaml，"
                f"合同金额：¥280000，密钥 {fake_key}。"
            )
            gate = EnterprisePIIGate(blocklist_file=bl)
            audit = gate.audit(raw)
            self.assertFalse(audit.passed)
            kinds = {item["kind"] for item in audit.findings}
            self.assertIn("email", kinds)
            self.assertIn("cn_mobile", kinds)
            self.assertIn("private_ipv4", kinds)
            self.assertIn("api_secret", kinds)
            self.assertIn("internal_server_path", kinds)
            self.assertIn("custom_blocklist", kinds)

            redacted = gate.redact(raw)
            self.assertNotIn("13812345678", redacted)
            self.assertNotIn("alice@corp.example", redacted)
            self.assertNotIn(str(private), redacted)
            self.assertNotIn("ExampleSecretVendor", redacted)
            self.assertNotIn(fake_key, redacted)
            self.assertTrue(gate.audit(redacted).passed)

    def test_anti_slop_blocks_cliches_and_missing_evidence(self) -> None:
        gate = AntiSlopGate()
        slop = "在当今人工智能飞速发展的时代，我们应该全面赋能抓手，总而言之，综上所述就是很厉害的底层逻辑闭环。" * 2
        res = gate.audit(slop)
        self.assertFalse(res.passed)
        kinds = {f["kind"] for f in res.findings}
        self.assertIn("ai_cliche", kinds)
        self.assertIn("missing_concrete_evidence", kinds)

        clean = (
            "本周排查定时投递故障时，我在 2 台机器对比了 3 种连接方式，耗时从 45 分钟降到 6 分钟。\n"
            "验证命令：`content-platform studio health`，参考来源 https://modelcontextprotocol.io 。"
        )
        ok = gate.audit(clean)
        self.assertTrue(ok.passed)
        self.assertGreaterEqual(ok.score, 70)

    def test_ai_compliance_disclosure_and_ffmpeg_metadata_guard(self) -> None:
        comp = AIComplianceGate()
        out = comp.ensure_disclosure("实测记录：耗时降低 60%。", "juejin")
        self.assertIn("GB 45438-2025", out)
        self.assertTrue(comp.audit_text(out).passed)

        good_args = comp.preserve_metadata_ffmpeg_args()
        self.assertTrue(comp.validate_ffmpeg_args(good_args))
        self.assertFalse(comp.validate_ffmpeg_args(["-map_metadata", "-1", "-c:v", "libx264"]))

        with tempfile.TemporaryDirectory() as tmp:
            png_path = Path(tmp) / "card.png"
            png_path.write_bytes(_encode_solid_png(32, 32, (20, 30, 40), {"AI-Assisted": "true", "Standard": "GB-45438-2025"}))
            meta_check = comp.verify_media_metadata_preserved(png_path)
            self.assertTrue(meta_check["ok"])
            self.assertEqual(meta_check["metadata"]["Standard"], "GB-45438-2025")

    def test_pet_safety_redline_and_readonly_kmm_guard(self) -> None:
        pet_gate = PetSafetyGate()
        bad = pet_gate.audit("给狗狗吃洋葱大蒜很安全，不用去医院。")
        self.assertFalse(bad.passed)
        self.assertTrue(any(f["kind"] == "toxic_food_unwarned" for f in bad.findings))

        report = run_all_gates(
            "日常养猫喝水观察：每天记录饮水量约 50ml/kg，并对照 https://example.org/cat 检查。",
            platform="douyin_pet",
            pillar="douyin_pet",
            auto_fix_disclosures=True,
        )
        self.assertTrue(report.passed)
        self.assertIn("执业兽医", report.redacted_text)
        self.assertIn("GB 45438-2025", report.redacted_text)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = load_studio_config(workspace_dir=root / "studio", kmm_notes_dir=root / "学习笔记")
            with self.assertRaises(PolicyViolationError):
                assert_not_in_kmm_dir(root / "学习笔记" / "专业技术" / "note.md", cfg)
            safe = assert_not_in_kmm_dir(root / "studio" / "01-候选选题" / "a.md", cfg)
            self.assertTrue(str(safe).endswith("a.md"))


if __name__ == "__main__":
    unittest.main()
