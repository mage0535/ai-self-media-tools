"""实际 sqlite、分镜指纹与文件校验，无网络和真实显卡操作。"""

import json
import os
import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from content_platform.studio import (
    jobs,
    motion_review,
    poster,
    production,
    progress,
    shoot,
    wave_receipts,
)


def _film(root, brief="一二三"):
    root.mkdir()
    scenes = [
        {"scene": i + 1, "motion_mode": "daily", "i2v": not i, "narration": brief, "motion_prompt": "turn"}
        for i in range(5)
    ]
    return shoot.Film(
        {
            "pack_dir": str(root),
            "scenes": scenes,
            "platform": "tiktok",
            "aspect": "9:16",
            "topic": brief,
            "director_digest": "snapshot",
            "motion_mode": "daily",
        },
        None,
    )


@pytest.fixture
def earlier(tmp_path):
    path = tmp_path / "ops.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        jobs._prepare(db)
        for wid, parent in (("one", None), ("two", "one")):
            db.execute(
                """INSERT INTO studio_workflow_jobs
               (job_id,action,request_hash,status,owner,created_at,updated_at,resume_from)
               VALUES(?,'all','hash','running',?,'now','now',?)""",
                (wid, os.getpid(), parent),
            )
    film = _film(tmp_path / "old")
    with progress.bind(path, "one"):
        wave_receipts.bind(film)
        frame = film.root.parent / "keyframes" / "first.png"
        frame.parent.mkdir()
        frame.write_bytes(b"pixels")
        frame.with_suffix(".review.json").write_text(json.dumps({"verified": True}))
        source = film.root / "scene.mp4"
        source.write_bytes(b"motion")
        strip = source.with_suffix(".triptych.png")
        strip.write_bytes(b"strip")
        film.frames[0] = frame
        scene = film.pack["scenes"][0]
        scene.update(
            start_pose_verified=True,
            start_frame_sha256=motion_review._digest(frame),
            start_frame_attempt=0,
            source="fixture",
            relevance=0.95,
        )
        proof = {
            "width": 480,
            "height": 832,
            "indices": [0, 24, 48],
            "fps": 16,
            "frames": 49,
            "duration_s": 49 / 16,
            "passed": True,
            "score": 9,
            "model": poster._MODEL,
            "sha256": motion_review._digest(source),
            "scene_sha256": motion_review._scene_hash(scene),
            "strip_sha256": motion_review._digest(strip),
            "start_pose_verified": True,
            "start_frame_sha256": scene["start_frame_sha256"],
            "image_observed": True,
            "natural_anatomy": True,
            "matches_action": True,
            "consistent_identity": True,
            "dimensions": {"anatomy": 9, "action": 9, "continuity": 9},
            "uniform_indices": list(range(0, 49, 6)),
            "uniform_delta": [2] * 8,
        }
        shoot._decide(None, film, 0, 0, None, source, proof)
    return path


def test_verified_retry_uses_no_gpu(earlier, tmp_path):
    film = _film(tmp_path / "new")
    with progress.bind(earlier, "two"):
        wave_receipts.bind(film)
        assert film.complete and film.result() == (1, 9)

        def stages():
            yield film
            yield
            return "ok"

        with patch.object(production, "batch_session") as wake:
            assert production.run_batch(
                SimpleNamespace(max_concurrent=2), [production.Production(stages())]
            ) == ["ok"]
            wake.assert_not_called()


def test_changed_approval_blocks_before_wake(earlier, tmp_path):
    with progress.bind(earlier, "two"), pytest.raises(ValueError, match="checkpoint_motion_conflict"):
        wave_receipts.bind(_film(tmp_path / "new", "新稿"))


def test_changed_media_blocks_before_wake(earlier, tmp_path):
    (tmp_path / "old/motion/scene.mp4").write_bytes(b"changed")
    with progress.bind(earlier, "two"), pytest.raises(ValueError, match="checkpoint_motion_digest"):
        wave_receipts.bind(_film(tmp_path / "new"))


@pytest.mark.parametrize("mode,count", [("daily", 1), ("acceptance", 2)])
def test_grounded_motion_survives_checkpoint_without_reprompting(mode, count):
    from content_platform.studio import cinema_script, director, video
    from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook

    platform = "douyin_pet"
    original = cinema_script.plan(None, platform, ACCOUNT_SEEDS[platform][0], get_playbook(platform), False, {})

    def prepared():
        return director.for_render(original, platform, mode)

    def fingerprint(story):
        film = SimpleNamespace(pack=dict(story, platform=platform, aspect="9:16"))
        fingerprints = [wave_receipts._fingerprint(film, i) for i, s in enumerate(story["scenes"]) if s["i2v"]]
        assert len(fingerprints) == count
        return fingerprints

    initial = prepared()
    proposal = dict(action="look_down", emotion="relaxed whiskers and alert ears",
                    cause="a plain open cloth tunnel near the front paws", illustrates_line=True)
    approval = dict(illustrates_line=True, safe=True, meaningful_action=True)
    with patch("content_platform.studio.llm.StudioLLMClient") as model:
        model.return_value.complete.side_effect = [
            SimpleNamespace(text=json.dumps(item))
            for action in ("look_down", "raise_head")[:count]
            for item in (dict(proposal, action=action), {"checks": [approval]})
        ]
        record = video._ground_shots(None, platform, initial, None)
        saved = json.loads(json.dumps(dict(grounding=record)))
        resumed = prepared()
        video._ground_shots(None, platform, resumed, saved)
        assert model.return_value.complete.call_count == 2 * count
        assert fingerprint(resumed) == fingerprint(initial)
        assert resumed["scenes"][0]["board"]["cause"] == proposal["cause"]
        with patch.dict(os.environ, {"STUDIO_ART_AUTHORIZATION_REVISION": "changed"}):
            with pytest.raises(ValueError, match="checkpoint_motion_conflict"):
                video._ground_shots(None, platform, prepared(), saved)
        saved["grounding"]["cues"][0][2] = "an unrelated soft cloth blanket"
        with pytest.raises(ValueError, match="director_plan_changed"):
            video._ground_shots(None, platform, prepared(), saved)
        saved["grounding"]["cues"][0][2] = "salt on the floor"
        with pytest.raises(ValueError, match="unsafe_exposure"):
            video._ground_shots(None, platform, prepared(), saved)


def test_mixed_wave_only_finishes_after_release(earlier, tmp_path):
    cached = _film(tmp_path / "cached")
    fresh = _film(tmp_path / "fresh")
    fresh.pack["platform"] = "douyin_pet"
    with progress.bind(earlier, "two"):
        wave_receipts.bind(cached)
    assert cached.complete

    with patch.object(production, "batch_session") as wake, patch.object(production, "run_rounds") as render:
        lease = wake.return_value

        def stages(film):
            yield film
            yield
            assert lease.__exit__.called
            return film.pack["platform"]

        def render_new(session, films):
            assert films == [fresh]
            fresh.complete = True

        render.side_effect = render_new
        tasks = [production.Production(stages(f)) for f in (cached, fresh)]
        assert production.run_batch(SimpleNamespace(max_concurrent=2), tasks) == ["tiktok", "douyin_pet"]
        render.assert_called_once()
        wake.assert_called_once()


def test_restored_shot_included_in_progress_total(tmp_path):
    film = _film(tmp_path / "partial")
    film.actions = [0, 1]
    film.pack.pop("motion_mode")
    film.frames[0] = tmp_path / "old.png"
    film.accepted[0] = tmp_path / "old.mp4", {"score": 9}
    film.draw = lambda *_: tmp_path / "new.png"
    gpu = SimpleNamespace(client=True, images=0)
    clip = tmp_path / "new.mp4", {"passed": True, "score": 9}
    with patch.object(shoot.gpu_worker, "RenderBudget"), patch.object(
        shoot, "_attempt", return_value=clip
    ) as render, patch.object(progress, "emit") as emit:
        shoot.run_rounds(gpu, [film])
    render.assert_called_once()
    assert render.call_args.args[2] == 1
    passed = [call.kwargs for call in emit.call_args_list if call.kwargs.get("state") == "passed"]
    assert [(event["completed"], event["total"]) for event in passed] == [(2, 2), (2, 2)]
