"""Unit tests for multi-model LLM fallback, Responses SSE parsing, Critique-Refine loop, and KMM cleaning."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from content_platform.studio.composer import compose_master_and_adaptations
from content_platform.studio.config import load_studio_config
from content_platform.studio.llm import StudioLLMClient, clear_llm_circuit_breakers
from content_platform.studio.sources import read_kmm_note_full, strip_yaml_frontmatter
from content_platform.studio.templates import smart_xhs_title


class LLMAndCritiqueTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_llm_circuit_breakers()

    def tearDown(self) -> None:
        clear_llm_circuit_breakers()

    def test_frontmatter_stripping_full_note_and_smart_xhs_title(self) -> None:
        self.assertEqual(smart_xhs_title("从29元ESP32到进阶RK3576：桌面AI机器人选型与避坑", max_len=20), "从29元ESP32到进阶RK3576")
        self.assertEqual(smart_xhs_title("从29元ESP32到进阶RK3576：桌面AI机器人选型与避坑", max_len=14), "从29元ESP32到进阶")
        self.assertEqual(smart_xhs_title("ESP32与MCP网关实战", max_len=20), "ESP32与MCP网关实战")
        self.assertNotIn("ESP3", smart_xhs_title("从29元ESP32到RK3576", max_len=10).replace("ESP32", ""))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kmm_dir = root / "学习笔记"
            note = kmm_dir / "专业技术" / "ESP32音箱" / "ESP32音箱.md"
            note.parent.mkdir(parents=True)
            note.write_text(
                "---\ntitle: 桌面机器人选型\ncategory: 专业技术\ntags: [ESP32, RK3576]\n---\n\n"
                "# 从 ESP32 到 RK3576 硬件选型笔记\n\n"
                "来源：https://github.com/espressif/esp-idf\n\n"
                "实测发现 29 元基础模块只适合唤醒和流式转发，端侧视觉需要 NPU 算力支持。\n",
                encoding="utf-8",
            )
            full = read_kmm_note_full(kmm_dir, "专业技术/ESP32音箱/ESP32音箱.md")
            self.assertTrue(full["ok"])
            self.assertNotIn("category: 专业技术", full["content"])
            self.assertIn("NPU", full["content"])
            self.assertEqual(full["urls"], ["https://github.com/espressif/esp-idf"])

            stripped = strip_yaml_frontmatter("title: Foo\ncategory: Bar\n\n# 真实正文\n内容")
            self.assertTrue(stripped.startswith("# 真实正文"))

            cfg = load_studio_config(workspace_dir=root / "ws", kmm_notes_dir=kmm_dir)
            bundle = compose_master_and_adaptations(
                cfg,
                topic="从ESP32到RK3576硬件选型",
                pillar="opensource_automation",
                kmm_note_ref="专业技术/ESP32音箱/ESP32音箱.md",
                use_llm=False,
            )
            master = Path(bundle["bundle_dir"], "master_draft.md").read_text(encoding="utf-8")
            wechat = Path(bundle["bundle_dir"], "wechat.md").read_text(encoding="utf-8")
            self.assertNotIn("category: 专业技术", master)
            # Non-admin pillars must not force unrelated administrative SOP templates
            self.assertNotIn("Prompt 模板", wechat)

    def test_llm_responses_sse_fallback_circuit_breaker_and_critique_refine(self) -> None:
        call_counts = {"chat_fail": 0, "responses_ok": 0}

        good_payload_1 = {
            "titles": ["ESP32到RK3576选型…", "开源硬件怎么选更稳", "企业硬件原型落地边界"],
            "mermaid_diagram": "A[语音终端] --> B[网关转发] --> C[本地算力]",
            "master_draft": "在当今数字化时代，我们对比了多个硬件方案。",
            "juejin": "# 架构\n在当今数字化时代，这是一个没有证据的演示。",
            "zhihu": "# 结论\n太短",
            "wechat_md": "# 选型\n在当今数字化时代",
            "xiaohongshu": {"titles": ["ESP3…"], "body": "太短", "tags": ["#ESP32"], "cards": []},
        }
        good_payload_2 = {
            "titles": ["ESP32与RK3576选型实测", "嵌入式端侧AI如何分阶选型", "别急着上高配板卡：端侧选型复盘"],
            "mermaid_diagram": "A[ESP32拾音] --> B[网关流式鉴权] --> C[RK3576本地推理]",
            "master_draft": (
                "# 从 ESP32 到 RK3576：桌面 AI 终端硬件分阶选型\n\n"
                "先把结论说清楚：入门验证语音链路优先轻量 MCU；需要本地视觉或离线模型再切换带 NPU 的核心板。\n\n"
                "参考源码与文档：https://github.com/espressif/esp-idf 。\n"
                "实测按两步拆解成本：1) 麦克风拾音与音频缓存；2) 服务侧异步识别与状态反馈。\n\n"
                "实际部署时最容易踩的坑是把拾音、网络重连和重推理全塞进一颗芯片。"
                "先跑通串行诊断与断点日志，再决定是否采购带 NPU 的进阶开发板。\n"
            ),
            "juejin": (
                "# ESP32 与 RK3576 的工程职责拆分\n\n"
                "端侧设备最怕算力与功耗错配。参考 https://github.com/espressif/esp-idf 文档，"
                "建议用轻量 MCU 只做语音帧采样和状态灯控制，把长上下文推理交给后端服务或 RK3576 NPU 节点。\n\n"
                "检查命令：`idf.py size-components`。"
            ),
            "zhihu": (
                "# 先看选型边界：什么时候用 ESP32，什么时候上 RK3576？\n\n"
                "| 阶段 | 推荐平台 | 适用边界 | 依据 |\n|---|---|---|---|\n"
                "| 语音交互原型 | ESP32-S3 | 网络可达且延迟可接受 | https://github.com/espressif/esp-idf |\n\n"
                "一句话建议：先验证真实使用频次，再决定是否增加端侧 NPU 物料投入。"
            ),
            "wechat_md": (
                "# 做桌面 AI 硬件原型，先别急着买最贵的板子\n\n"
                "很多团队做硬件调研时容易陷入参数焦虑。结合 https://github.com/espressif/esp-idf 社区实操经验，"
                "拆成「轻量拾音前端 + 独立算力网关」两段验证，往往能明显减少返工。\n\n"
                "建议在采购清单阶段就写清供电、散热和离线降级策略，避免样机做完才发现续航和接口不匹配。"
            ),
            "xiaohongshu": {
                "titles": ["ESP32选型避坑", "桌面AI硬件分阶清单", "别盲目买高配板卡"],
                "body": "整理自个人 ESP32 与 RK3576 硬件调研笔记。先跑通拾音与联网边界，再按真实场景升级本地算力节点，参考 espressif 官方文档。",
                "tags": ["#ESP32", "#嵌入式", "#硬件选型"],
                "cards": [
                    {"title": "先定职责再选芯片", "bullets": ["MCU只负责拾音与状态灯", "重推理放到网关或NPU"]},
                    {"title": "成本与供电边界", "bullets": ["先做单功能最小闭环", "记录峰值功耗与散热余量"]},
                ],
            },
        }

        class _MockHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or 0)
                _ = self.rfile.read(length)
                if self.path.endswith("/chat/completions"):
                    call_counts["chat_fail"] += 1
                    self.send_response(503)
                    self.end_headers()
                    self.wfile.write(b'{"error":"upstream overloaded"}')
                    return
                if self.path.endswith("/responses"):
                    call_counts["responses_ok"] += 1
                    payload = good_payload_1 if call_counts["responses_ok"] == 1 else good_payload_2
                    chunk = json.dumps(payload, ensure_ascii=False)
                    sse = (
                        f"event: response.output_text.delta\ndata: {json.dumps({'type': 'response.output_text.delta', 'delta': chunk}, ensure_ascii=False)}\n\n"
                        f"event: response.completed\ndata: {json.dumps({'type': 'response.completed', 'response': {'usage': {'input_tokens': 120, 'output_tokens': 240}}})}\n\n"
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Content-Length", str(len(sse)))
                    self.end_headers()
                    self.wfile.write(sse)
                    return
                self.send_response(404)
                self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            fallbacks = [
                {
                    "provider": "openai-responses",
                    "base_url": f"http://127.0.0.1:{port}/v1/responses",
                    "api_key": "mock-token-2",
                    "model": "gpt-test-responses",
                }
            ]
            with tempfile.TemporaryDirectory() as tmp:
                cfg = load_studio_config(
                    workspace_dir=Path(tmp) / "ws",
                    env={
                        "STUDIO_WORKSPACE": str(Path(tmp) / "ws"),
                        "STUDIO_LLM_ENABLED": "1",
                        "STUDIO_LLM_BASE_URL": f"http://127.0.0.1:{port}/v1",
                        "STUDIO_LLM_API_KEY": "mock-token-1",
                        "STUDIO_LLM_MODEL": "mock-chat-model",
                        "STUDIO_LLM_FALLBACKS": json.dumps(fallbacks),
                    },
                )
                client = StudioLLMClient(cfg)
                self.assertTrue(client.available)

                bundle = compose_master_and_adaptations(
                    cfg,
                    topic="ESP32与RK3576硬件分阶选型",
                    pillar="opensource_automation",
                    evidence_urls=["https://github.com/espressif/esp-idf"],
                    use_llm=True,
                )
                self.assertTrue(bundle["gate_passed"], msg=json.dumps(bundle["gates"], ensure_ascii=False))
                self.assertEqual(bundle["generation_mode"], "llm_critique_pass_2")
                # Primary /chat/completions should only be hit once due to the 60s circuit breaker!
                self.assertEqual(call_counts["chat_fail"], 1)
                self.assertEqual(call_counts["responses_ok"], 2)
                self.assertTrue(Path(bundle["diagram_svg"]).is_file())
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
