from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_wechat_formatter_strips_comments_limits_digest_and_renders_inline_css_tables():
    from content_platform.formatters import _html_article, _wechat_digest, format_for_platform

    raw_body = (
        "<!--\n公众号发布标题：内部标题\n发布后：如果微信数据 API 取不到数，请补录\n-->\n\n"
        "*AI 说人话*\n\n"
        "# 工业 AI 调度：为什么不能直接下指令\n\n"
        "急单催着换线，候选线还挂着待放行。先用离线回放把边界查清，再决定要不要给模型开权限。\n\n"
        "## 核对清单\n\n"
        "| 环节 | 检查项 | 责任人 |\n"
        "| --- | --- | --- |\n"
        "| 排产 | 设备状态 | 调度员 |\n"
        "| 放行 | 批次记录 | 质检 |\n\n"
        "- 先核对当前状态\n"
        "- 保留人工签字\n"
    )
    digest = _wechat_digest("工业 AI 调度：为什么不能直接下指令", raw_body, limit=54)
    assert "<!--" not in digest
    assert "如果微信数据" not in digest
    assert "AI 说人话" not in digest
    assert 15 <= len(digest) <= 54

    rendered = _html_article(raw_body)
    assert "<!--" not in rendered
    assert "如果微信数据" not in rendered
    assert 'style="' in rendered
    assert "<table " in rendered and "<th " in rendered and "<td " in rendered
    assert "<ul " in rendered and "<li " in rendered

    job = {
        "id": "job1",
        "title": "工业 AI 调度：为什么不能直接下指令",
        "body": raw_body,
        "platforms": ["wechat"],
        "brief": {"sources": []},
        "draft_meta": {},
    }
    copy = format_for_platform(job, "wechat")
    assert copy["kind"] == "article"
    assert len(copy["summary"]) <= 54
    assert "<!--" not in copy["summary"]
    assert "<table " in copy["html"]


def test_wechat_toolchain_split_article_and_packet_fields_are_clean(tmp_path):
    from content_platform.wechat_toolchain import _build_packet_fields, _split_article, _write_brief

    article = (
        "<!--\n内部备注\n-->\n\n"
        "# 工业 AI 调度：为什么不能直接放行\n\n"
        "## 先查设备与放行状态\n\n正文段落足够长以形成首屏摘要与痛点。\n\n"
        "## 再做离线回放对照\n\n第二段正文。\n\n"
        "## 保留人工复核签字\n\n第三段正文。\n"
    )
    title, body = _split_article(article)
    assert title == "工业 AI 调度：为什么不能直接放行"
    assert "<!--" not in title
    assert "<!--" not in body

    brief_path = tmp_path / "brief.md"
    _write_brief(brief_path, title, {"body": body}, {"brief": {}})
    brief_text = brief_path.read_text(encoding="utf-8")
    assert "manual backend metrics row" not in brief_text
    assert "ONE single primary CTA" in brief_text

    packet = _build_packet_fields(
        {"topic": title, "platforms": ["wechat"]},
        {"title": title, "body": body},
        body,
        {"tool": "hermes_writer", "status": "used"},
        tmp_path,
    )
    assert packet["actionable_checklist"] != ["remove duplicate tools", "assign a unique tool role", "set admission rules"]
    assert packet["wechat_image_post_plan"]["required"] is False
    assert packet["wechat_image_post_plan"]["applicable_to_current_slot"] is False
    layouts = [c["layout"] for c in packet["embedded_knowledge_cards"]]
    assert len(set(layouts)) == 3
    assert len(packet["title_candidates"]) == 3
    assert packet["real_scene_background_plan"]["primary_background_kind"] == "declared_generated_illustration"


def test_strip_web_residue_removes_html_comments_and_unescapes_entities():
    from content_platform.generator import strip_web_residue

    raw = "<!-- 内部提示 -->\n这些动物太搞笑了！&quot;搞笑狗子&quot;\n正文保留"
    cleaned = strip_web_residue(raw)
    assert "内部提示" not in cleaned
    assert "&quot;" not in cleaned
    assert '"搞笑狗子"' in cleaned
    assert "正文保留" in cleaned


def test_native_quality_runner_includes_article_render_text_and_wechat_phase_guidance(monkeypatch, tmp_path):
    from content_platform import native_quality_runner as runner

    rulebook = tmp_path / "rulebook.json"
    rulebook.write_text(json.dumps({"channel_rules": {"wechat": {}}}), encoding="utf-8")
    directive = tmp_path / "directive.md"
    directive.write_text("# directive\n", encoding="utf-8")
    run_contract = tmp_path / "contract.json"
    run_contract.write_text(json.dumps({"platform": "wechat"}), encoding="utf-8")
    strategy = tmp_path / "strategy.md"
    strategy.write_text("# strategy\n", encoding="utf-8")
    skill_file = tmp_path / "SKILL.md"
    skill_file.write_text("# skill\n", encoding="utf-8")
    title_file = tmp_path / "title.txt"
    title_file.write_text("Test Title", encoding="utf-8")
    html_file = tmp_path / "wechat_review.html"
    html_file.write_text('<section style="font-size:16px;"><img src="img1.png"></section>', encoding="utf-8")

    def pin(p: Path) -> dict:
        return {"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}

    class FakeStore:
        def get_job(self, job_id):
            return {"id": job_id, "topic": "t", "title": "Test Title", "body": "Body", "brief": {}, "draft_meta": {}}

        def workflow_steps(self, job_id):
            return []

        def content_candidates(self, limit=1000, exclude_job_id=None):
            return []

    monkeypatch.setattr("content_platform.task_source_inputs.project_task_source_job", lambda job, platform: job)
    monkeypatch.setattr("content_platform.native_quality_resume.current_binding", lambda store, job_id, platform: None)
    monkeypatch.setattr("content_platform.visual_candidate_revision.current_visual_binding", lambda store, job_id, platform: None)

    context = {
        "job_id": "jobw",
        "platform": "wechat",
        "rulebook": pin(rulebook),
        "directive": pin(directive),
        "run_contract": pin(run_contract),
        "strategy": pin(strategy),
        "skills": {"meta/content-preflight": pin(skill_file)},
        "parts": {"title": [pin(title_file)], "article_render": [pin(html_file)]},
        "required_checks": {"auto": ["channel_rule:css_inline"]},
    }
    material = runner.collect_material(FakeStore(), context)
    assert "article_render" in material["text_parts"]
    assert '<section style="font-size:16px;">' in material["text_parts"]["article_render"][0]["text"]

    prompt = runner.review_prompt(material, "auto")
    assert "公众号投前阶段边界（d104）" in prompt
    assert "text_parts.article_render" in prompt
