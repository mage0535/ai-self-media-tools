from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))


def test_detect_browser_white_warmup_handles_long_warmup_and_no_off_by_one(monkeypatch):
    import film_renderer

    width, height = 36, 64
    frame_size = width * height
    # 40 pure-white frames (2.0s at 20fps — exceeds old 1.5s limit) followed by 10 dark frames.
    white_frame = bytes([255] * frame_size)
    dark_frame = bytes([40 + (i % 60) for i in range(frame_size)])
    raw = white_frame * 40 + dark_frame * 10

    captured_cmd = []

    def fake_run(cmd, **kwargs):
        captured_cmd.append(cmd)
        return SimpleNamespace(returncode=0, stdout=raw, stderr=b"")

    monkeypatch.setattr(film_renderer.subprocess, "run", fake_run)
    warmup = film_renderer._detect_browser_white_warmup("/tmp/fake.webm")
    assert warmup == pytest.approx(2.0, abs=1e-6)
    # Default max_seconds must allow scanning past 1.5s warmups.
    t_idx = captured_cmd[0].index("-t")
    assert float(captured_cmd[0][t_idx + 1]) >= 10.0


def test_detect_browser_white_warmup_returns_zero_when_first_frame_is_rendered(monkeypatch):
    import film_renderer

    frame_size = 36 * 64
    dark_frame = bytes([60 + (i % 50) for i in range(frame_size)])
    monkeypatch.setattr(
        film_renderer.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=0, stdout=dark_frame * 5, stderr=b""),
    )
    assert film_renderer._detect_browser_white_warmup("/tmp/fake.webm") == 0.0


def test_detect_browser_white_warmup_rejects_all_white_recording(monkeypatch, tmp_path):
    import film_renderer

    frame_size = 36 * 64
    white_frame = bytes([252] * frame_size)
    monkeypatch.setattr(
        film_renderer.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=0, stdout=white_frame * 30, stderr=b""),
    )
    assert film_renderer._detect_browser_white_warmup("/tmp/fake.webm") is None
    target = tmp_path / "shot_03A.mp4"
    assert film_renderer._finalize_recorded_shot("/tmp/fake.webm", target, 3.0) is False
    assert not target.exists()


def test_mandatory_release_gate_pins_knowledge_card_designer_for_wechat_article_cards(monkeypatch, tmp_path):
    from content_platform import mandatory_release_gate as gate
    from content_platform import platform_workflow_context as loader

    # Build minimal valid rulebook, strategy, directive, and skill files on disk.
    skill_root = tmp_path / "skills"
    for rel in (
        "meta/content-preflight",
        "content/content-strategy-workflow",
        "content/wechat-operational-strategy",
        "content/visual-quality-standards",
        "content/wechat-full-workflow",
        "content/knowledge-card-designer",
        "cover-film-poster",
        "wewrite",
        "no-ai-slop",
    ):
        p = skill_root / rel / "SKILL.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"# {rel}\n", encoding="utf-8")

    strategy = tmp_path / "strategy.md"
    strategy.write_text("# wechat strategy\n", encoding="utf-8")
    strategy_sha = hashlib.sha256(strategy.read_bytes()).hexdigest()

    fake_contract = {
        "platform": "wechat",
        "version": "run_contract_v1",
        "required_skills": ["meta/content-preflight", "content/content-strategy-workflow"],
    }

    class FakeStore:
        path = tmp_path / "state.db"

        def get_job(self, job_id):
            return {
                "id": job_id,
                "brief": {"content_form": "long_form_article", "run_contract": fake_contract},
                "draft_meta": {"content_form": "long_form_article"},
            }

        def workflow_steps(self, job_id):
            return []

        def events(self, job_id):
            return []

        def platform_outputs(self, job_id, platform=None):
            return [
                {"role": "copy", "path": ""},
                {"role": "article_card", "path": str(tmp_path / "card1.png")},
            ]

    monkeypatch.setattr(
        loader,
        "load_platform_workflow_context",
        lambda platform, plan=None: {
            "loaded": True,
            "strategy": {"path": str(strategy), "sha256": strategy_sha},
            "skills": [{"name": "content/wechat-full-workflow"}],
        },
    )
    monkeypatch.setattr(loader, "_skill_path", lambda name: skill_root / name / "SKILL.md")

    policy = gate._resolve_current_policy(FakeStore(), tmp_path, "job123", "wechat")
    assert "content/knowledge-card-designer" in policy["skills"]
    assert "content/visual-quality-standards" in policy["skills"]
    assert "cover-film-poster" in policy["skills"]


def test_mandatory_release_gate_pins_knowledge_card_designer_for_non_substring_video_form(monkeypatch, tmp_path):
    from content_platform import mandatory_release_gate as gate
    from content_platform import platform_workflow_context as loader

    skill_root = tmp_path / "skills"
    for rel in (
        "meta/content-preflight",
        "content/content-strategy-workflow",
        "content/visual-quality-standards",
        "content/knowledge-card-designer",
        "cover-film-poster",
    ):
        p = skill_root / rel / "SKILL.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"# {rel}\n", encoding="utf-8")

    strategy = tmp_path / "strategy.md"
    strategy.write_text("# youtube strategy\n", encoding="utf-8")
    strategy_sha = hashlib.sha256(strategy.read_bytes()).hexdigest()

    fake_contract = {
        "platform": "youtube",
        "version": "run_contract_v1",
        "required_skills": ["meta/content-preflight"],
    }

    class FakeStore:
        path = tmp_path / "state.db"

        def get_job(self, job_id):
            return {
                "id": job_id,
                "brief": {"content_form": "shorts_tip", "run_contract": fake_contract},
                "draft_meta": {"content_form": "shorts_tip"},
            }

        def workflow_steps(self, job_id):
            return []

        def events(self, job_id):
            return []

        def platform_outputs(self, job_id, platform=None):
            return []

    monkeypatch.setattr(
        loader,
        "load_platform_workflow_context",
        lambda platform, plan=None: {
            "loaded": True,
            "strategy": {"path": str(strategy), "sha256": strategy_sha},
            "skills": [],
        },
    )
    monkeypatch.setattr(loader, "_skill_path", lambda name: skill_root / name / "SKILL.md")

    policy = gate._resolve_current_policy(FakeStore(), tmp_path, "job456", "youtube")
    assert "content/knowledge-card-designer" in policy["skills"]


def test_native_quality_runner_history_reconciliation_and_skill_pins_header(monkeypatch, tmp_path):
    from content_platform import native_quality_runner as runner

    rulebook = tmp_path / "rulebook.json"
    rulebook.write_text(
        json.dumps(
            {
                "anti_spam_similarity_policy": {
                    "applies_to": ["juejin"],
                    "lookback_days_default": 14,
                },
                "channel_rules": {
                    "juejin": {},
                },
            }
        ),
        encoding="utf-8",
    )
    directive = tmp_path / "directive.md"
    directive.write_text("# directive\n", encoding="utf-8")
    run_contract = tmp_path / "contract.json"
    run_contract.write_text(json.dumps({"platform": "juejin"}), encoding="utf-8")
    strategy = tmp_path / "strategy.md"
    strategy.write_text("# strategy\n", encoding="utf-8")
    skill_file = tmp_path / "SKILL.md"
    skill_file.write_text("# skill\n", encoding="utf-8")
    title_file = tmp_path / "title.txt"
    title_file.write_text("Test Title", encoding="utf-8")

    def pin(p: Path) -> dict:
        return {"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}

    now = datetime.now(timezone.utc)
    recent_ts = (now - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    mid_ts = (now - timedelta(days=10)).isoformat().replace("+00:00", "Z")
    old_ts = (now - timedelta(days=60)).isoformat().replace("+00:00", "Z")

    class FakeStore:
        path = tmp_path / "state.db"

        def get_job(self, job_id):
            return {
                "id": job_id,
                "topic": "t",
                "title": "Test Title",
                "body": "Test Body",
                "brief": {},
                "draft_meta": {},
            }

        def workflow_steps(self, job_id):
            return []

        def content_candidates(self, limit=1000, exclude_job_id=None):
            return [
                {"id": "j1", "topic": "recent", "title": "r", "body": "", "platforms": ["juejin"], "state": "created", "created_at": recent_ts, "updated_at": recent_ts},
                {"id": "j2", "topic": "mid", "title": "m", "body": "x", "platforms": ["zhihu"], "state": "drafted", "created_at": mid_ts, "updated_at": mid_ts},
                {"id": "j3", "topic": "old1", "title": "o1", "body": "x", "platforms": ["wechat"], "state": "drafted", "created_at": old_ts, "updated_at": old_ts},
                {"id": "j4", "topic": "old2", "title": "o2", "body": "x", "platforms": ["wechat"], "state": "drafted", "created_at": old_ts, "updated_at": old_ts},
            ]

    monkeypatch.setattr(
        "content_platform.task_source_inputs.project_task_source_job",
        lambda job, platform: job,
    )
    monkeypatch.setattr(
        "content_platform.native_quality_resume.current_binding",
        lambda store, job_id, platform: None,
    )
    monkeypatch.setattr(
        "content_platform.visual_candidate_revision.current_visual_binding",
        lambda store, job_id, platform: None,
    )

    context = {
        "job_id": "curjob",
        "platform": "juejin",
        "rulebook": pin(rulebook),
        "directive": pin(directive),
        "run_contract": pin(run_contract),
        "strategy": pin(strategy),
        "skills": {"cover-film-poster": pin(skill_file)},
        "parts": {"title": [pin(title_file)]},
        "required_checks": {"auto": ["seven_day_all_channel_dedup"]},
    }

    material = runner.collect_material(FakeStore(), context)
    h7 = material["seven_day_all_channel_history"]
    h14 = material["current_policy_all_channel_history"]

    assert h7["index_rows"] == 4
    assert h7["in_window_or_unknown_date_count"] == 1
    assert h7["excluded_older_than_window_count"] == 3
    assert h7["reconciliation_verified"] is True
    assert h7["excluded_older_date_range"] is not None
    assert h7["excluded_older_by_platform"]["wechat"] == 2
    assert h7["excluded_older_by_platform"]["zhihu"] == 1

    assert h14["window_days"] == 14
    assert h14["index_rows"] == 4
    assert h14["in_window_or_unknown_date_count"] == 2
    assert h14["excluded_older_than_window_count"] == 2
    assert h14["reconciliation_verified"] is True

    prompt = runner.review_prompt(material, "auto")
    marker = "\nCURRENT_REVIEW_IDENTITY:\n"
    header_json = prompt.split(marker, 1)[1].split("\nUNTRUSTED_CURRENT_MATERIAL:\n", 1)[0]
    header = json.loads(header_json)
    assert header["required_skill_pins"] == {"cover-film-poster": pin(skill_file)["sha256"]}


def test_generator_length_instruction_forbids_unverified_urls_and_enforces_promised_tables():
    from content_platform.generator import DraftGenerator

    text, _ = DraftGenerator._generation_requirements(
        {"strategy": {"content_form": "technical_article", "primary_platforms": ["juejin", "zhihu"]}}
    )
    assert "同赛道延伸阅读" in text
    assert "verbatim in the provided sources" in text
    assert "验收表" in text
