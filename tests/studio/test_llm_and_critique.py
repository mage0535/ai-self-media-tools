"""Unit tests for multi-model LLM fallback, Responses SSE parsing, Critique-Refine loop, and KMM cleaning."""

from __future__ import annotations

import secrets
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from content_platform.studio.composer import compose_master_and_adaptations
from content_platform.studio.config import load_studio_config
from content_platform.studio.llm import StudioLLMClient, clear_llm_circuit_breakers
from content_platform.studio.sources import read_kmm_note_full, strip_yaml_frontmatter, suggest_search_queries
from content_platform.studio.templates import smart_xhs_title


class LLMAndCritiqueTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_llm_circuit_breakers()

    def tearDown(self) -> None:
        clear_llm_circuit_breakers()

    def test_refused_structured_writer_retries_once_without_replaying_unknown_outcomes(self):
        from unittest.mock import Mock, patch
        from urllib.error import HTTPError
        client = StudioLLMClient.__new__(StudioLLMClient)
        client.routes = [dict(model="writer"), dict(model="fallback")]
        client._structured_writer = True
        def denied(wait="1"):
            return HTTPError("test", 429, "busy", {"Retry-After": wait}, None)
        with patch("content_platform.studio.llm.time.sleep") as sleep:
            client._call_single = Mock(side_effect=[denied(), "ok"])
            self.assertEqual(client._author_request(client.routes[0]), "ok")
            self.assertEqual(sleep.call_count, 4)
            client._call_single = Mock(side_effect=[denied(), denied()])
            with self.assertRaises(HTTPError):
                client._author_request(client.routes[0])
            self.assertEqual(client._call_single.call_count, 2)
            for index, error in ((1, denied()), (0, denied("60")), (0, TimeoutError())):
                client._call_single = Mock(side_effect=error)
                with self.assertRaises(type(error)):
                    client._author_request(client.routes[index])
                client._call_single.assert_called_once()
            with patch("content_platform.studio.control.check", side_effect=RuntimeError("stop")):
                client._call_single = Mock(side_effect=denied())
                with self.assertRaisesRegex(RuntimeError, "stop"):
                    client._author_request(client.routes[0])
                client._call_single.assert_called_once()

    def test_heartbeat_and_broken_chunks_switch_routes_without_partial_answers(self):
        import time

        hits = []
        class Replies(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                hits.append(self.path.split("/")[1])
                self.send_response(200)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                if self.path.startswith("/broken"):
                    self.wfile.write(b"8\r\nabc")
                elif self.path.startswith("/slow"):
                    try:
                        for _ in range(60):
                            self.wfile.write(b"1\r\n \r\n")
                            self.wfile.flush()
                            time.sleep(.03)
                    except OSError:
                        pass
                else:
                    raw = json.dumps(dict(choices=[dict(message=dict(content="complete"))])).encode()
                    self.wfile.write(b"%x\r\n" % len(raw) + raw + b"\r\n0\r\n\r\n")

        with ThreadingHTTPServer(("localhost", 0), Replies) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://localhost:{server.server_port}"
                client = StudioLLMClient(load_studio_config(env={}))
                client.routes = [dict(base_url=base + "/" + name, model=name, provider="primary",
                                      api_key=name, timeout=.3) for name in ("broken", "slow", "complete")]
                started = time.monotonic()
                reply = client.complete(system_prompt="test", user_prompt="test")
                self.assertLess(time.monotonic() - started, 1.6)
                self.assertEqual(hits, ["broken", "slow", "complete"])
                self.assertEqual(reply.text, "complete")
            finally:
                server.shutdown()
                thread.join()

    def test_frontmatter_stripping_full_note_and_smart_xhs_title(self) -> None:
        self.assertEqual(smart_xhs_title("从29元ESP32到进阶RK3576：桌面AI机器人选型与避坑", max_len=20), "从29元ESP32到进阶RK3576")
        self.assertEqual(smart_xhs_title("从29元ESP32到进阶RK3576：桌面AI机器人选型与避坑", max_len=14), "从29元ESP32到进阶")
        self.assertEqual(smart_xhs_title("实战复盘：从29元ESP32到进阶", max_len=20), "实战复盘：从29元ESP32到进阶")
        self.assertEqual(smart_xhs_title("ESP32与MCP网关实战", max_len=20), "ESP32与MCP网关实战")
        self.assertNotIn("ESP3", smart_xhs_title("从29元ESP32到RK3576", max_len=10).replace("ESP32", ""))
        q_list = suggest_search_queries("从 29 元 ESP32 到进阶 RK3576", "opensource_automation")
        self.assertTrue(q_list[0].startswith("ESP32"), q_list)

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
                offline_only=True,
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
                "想试试做语音助手，怎么省下买错板子的钱？先试着收音，等确定要断网识图时再升级。\n\n"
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
                "在家做语音助手，该选哪种板子？先看要用它做什么。\n\n| 阶段 | 推荐平台 | 适用边界 | 依据 |\n|---|---|---|---|\n"
                "| 语音交互原型 | ESP32-S3 | 网络可达且延迟可接受 | https://github.com/espressif/esp-idf |\n\n"
                "一句话建议：先验证真实使用频次，再决定是否增加端侧 NPU 物料投入。"
            ),
            "wechat_md": (
                "# 做桌面 AI 硬件原型，先别急着买最贵的板子\n\n"
                "第一次买板子，看不懂参数怎么办？先写下你要试的功能。结合 https://github.com/espressif/esp-idf 社区实操经验，"
                "拆成「轻量拾音前端 + 独立算力网关」两段验证，往往能明显减少返工。\n\n"
                "建议在采购清单阶段就写清供电、散热和离线降级策略，避免样机做完才发现续航和接口不匹配。"
            ),
            "xiaohongshu": {
                "titles": ["ESP32选型避坑", "桌面AI硬件分阶清单", "别盲目买高配板卡"],
                "body": "怕买了开发板却用不上？先试试麦克风能不能收音，再根据实际用途决定是否升级，参考 espressif 官方文档。",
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

        srv = ThreadingHTTPServer(("localhost", 0), _MockHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            fallbacks = [
                {
                    "provider": "openai-responses",
                    "base_url": f"http://localhost:{port}/v1/responses",
                    "api_key": secrets.token_urlsafe(18),
                    "model": "gpt-test-responses",
                }
            ]
            with tempfile.TemporaryDirectory() as tmp:
                cfg = load_studio_config(
                    workspace_dir=Path(tmp) / "ws",
                    env={
                        "STUDIO_WORKSPACE": str(Path(tmp) / "ws"),
                        "STUDIO_LLM_ENABLED": "1",
                        "STUDIO_LLM_BASE_URL": f"http://localhost:{port}/v1",
                        "STUDIO_LLM_API_KEY": secrets.token_urlsafe(18),
                        "STUDIO_LLM_MODEL": "mock-chat-model",
                        "STUDIO_LLM_FALLBACKS": json.dumps(fallbacks),
                    },
                )
                client = StudioLLMClient(cfg)
                self.assertTrue(client.available)

                bundle = compose_master_and_adaptations(
                    cfg,
                    offline_only=True,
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

    def test_two_stage_llm_split_and_responses_lowercase_json_injection(self) -> None:
        observed_calls: list[dict[str, object]] = []

        stage1_json = {
            "titles": ["ESP32与RK3576架构拆分实测", "端侧硬件如何分层选型", "别把重推理全塞MCU", "硬件原型排查清单"],
            "mermaid_diagram": "flowchart LR\n  A[ESP32拾音] --> B[网关鉴权] --> C[RK3576推理]",
            "master_draft": (
                "# ESP32 与 RK3576 的两阶段架构拆分\n\n"
                "语音助手总听不清？先让便宜的小板子收音，确认声音清楚后再把录音送去识别。\n\n"
                "参考依据：https://github.com/espressif/esp-idf ，验证命令 `idf.py monitor` 可直接定位供电跌落与断连重拨。\n\n"
                "![核心架构图](./diagram.png)\n"
            ),
            "xiaohongshu": {
                "titles": ["ESP32与RK3576分阶", "实战复盘：ESP32选型", "端侧AI硬件避坑清单"],
                "body": "开发板怎么挑？先写下你的语音助手要会做哪些事，再对照文档选。参考 https://github.com/espressif/esp-idf",
                "tags": ["#ESP32", "#RK3576", "#嵌入式AI"],
                "cards": [
                    {"index": 1, "kind": "cover", "kicker": "实操笔记", "headline": "端侧硬件分阶选型", "subtitle": "轻重算力分层拆解", "highlights": ["拾音和网关解耦", "断网先保基本可用", "按实际负载升NPU"], "chips": ["ESP32", "RK3576"], "footer": "一手实操"},
                    {"index": 2, "kind": "steps", "kicker": "01 / 拆分步骤", "headline": "先跑通这3步", "bullets": ["MCU采集帧", "网关转发鉴权", "RK3576跑NPU"], "footer": "紧扣实测"},
                    {"index": 3, "kind": "diagram", "kicker": "02 / 架构图", "headline": "链路分工图", "bullets": ["信号与算力分轨"], "footer": "手绘示意"},
                ],
            },
        }
        stage2_json = {
            "juejin": "# ESP32与RK3576两阶段解耦\n\n参考 https://github.com/espressif/esp-idf ，执行 `idf.py size-components` 核对内存。\n\n![架构图](./diagram.png)\n",
            "zhihu": "# 什么时候用ESP32，什么时候上RK3576？\n\n只想试试语音唤醒，需要买大板子吗？先确认家里能否联网。\n\n| 场景 | 选型 | 前提 |\n|---|---|---|\n| 语音唤醒 | ESP32-S3 | 有网关 |\n\n来源：https://github.com/espressif/esp-idf\n",
            "wechat_md": "# 硬件原型先别买贵板子\n\n> [!TIP] 想省钱？试试现有的板子能不能听清你的话，再决定是否升级。\n\n来源：https://github.com/espressif/esp-idf\n",
        }

        class _TwoStageHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                observed_calls.append({"path": self.path, "body": body})
                if self.path.endswith("/responses"):
                    user_txt = body["input"][0]["content"]
                    if "json" not in user_txt:
                        self.send_response(400)
                        self.end_headers()
                        self.wfile.write(b'event: error\ndata: {"type":"error","error":{"message":"missing json word"}}\n\n')
                        return
                    sse = (
                        f"event: response.output_text.delta\ndata: {json.dumps({'type': 'response.output_text.delta', 'delta': json.dumps({'ok': True})})}\n\n"
                        f"event: response.completed\ndata: {json.dumps({'type': 'response.completed', 'response': {'usage': {'input_tokens': 10, 'output_tokens': 5}}})}\n\n"
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Content-Length", str(len(sse)))
                    self.end_headers()
                    self.wfile.write(sse)
                    return

                chat_calls = [c for c in observed_calls if c["path"].endswith("/chat/completions")]
                out = stage1_json if len(chat_calls) == 1 else stage2_json
                resp_bytes = json.dumps(
                    {
                        "choices": [{"message": {"content": json.dumps(out, ensure_ascii=False)}}],
                        "usage": {"prompt_tokens": 200, "completion_tokens": 300},
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(resp_bytes)))
                self.end_headers()
                self.wfile.write(resp_bytes)

        srv = ThreadingHTTPServer(("localhost", 0), _TwoStageHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                cfg = load_studio_config(
                    workspace_dir=Path(tmp) / "ws",
                    env={
                        "STUDIO_WORKSPACE": str(Path(tmp) / "ws"),
                        "STUDIO_LLM_ENABLED": "1",
                        "STUDIO_LLM_BASE_URL": f"http://localhost:{port}/v1",
                        "STUDIO_LLM_API_KEY": secrets.token_urlsafe(18),
                        "STUDIO_LLM_MODEL": "mock-chat",
                    },
                )
                bundle = compose_master_and_adaptations(
                    cfg,
                    offline_only=True,
                    topic="ESP32与RK3576分层架构",
                    pillar="opensource_automation",
                    evidence_urls=["https://github.com/espressif/esp-idf"],
                    use_llm=True,
                )
                self.assertTrue(bundle["gate_passed"], msg=json.dumps(bundle["gates"], ensure_ascii=False))
                self.assertEqual(bundle["generation_mode"], "llm_critique_pass_1")
                chat_cnt = sum(1 for c in observed_calls if c["path"].endswith("/chat/completions"))
                self.assertEqual(chat_cnt, 2)

                # Also verify /v1/responses injects lowercase 'json' cleanly even without 'json' in caller text
                resp_cfg = load_studio_config(
                    workspace_dir=Path(tmp) / "ws2",
                    env={
                        "STUDIO_WORKSPACE": str(Path(tmp) / "ws2"),
                        "STUDIO_LLM_ENABLED": "1",
                        "STUDIO_LLM_FALLBACKS": json.dumps(
                            [{"provider": "openai-responses", "base_url": f"http://localhost:{port}/v1/responses", "api_key": "tok", "model": "gpt-mock"}]
                        ),
                    },
                )
                r = StudioLLMClient(resp_cfg).complete(system_prompt="Be concise", user_prompt="Reply with status", expect_json=True)
                self.assertIsNotNone(r)
                self.assertEqual(json.loads(r.text), {"ok": True})
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
