"""Studio video orchestration: gated editorial briefs, authentic scenery, editable manual handoff."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from . import budget, checkpoints, control, director, gpu_worker, production, progress, retention
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .accounts import VIDEO, decide, is_pet, pillar
from .cinema_render import remotion_complete, render, timeline, validate_recipe
from .cinema_review import (capture_outro, comment_starter, digest, disclosure_text, inventory,
                            paste_card, review)
from .cinema_script import ACCOUNTS, plan
from .config import StudioConfig
from .gates import EnterprisePIIGate, PlatformComplianceGate, run_all_gates
from .jianying import export_jianying_draft
from .media import synthesize_tts_segments
from .playbooks import check_lane, get_playbook, validate_script
from .recipes import director_guidance_note, resolve_recipe
from .runtime import assert_in_workspace, atomic_write_text, get_logger, slugify

_LOG = get_logger("video")
VIDEO_PLATFORMS = tuple(ACCOUNTS)


def _backgrounds(config, root, account, topic, scenes):
    from PIL import Image, ImageStat
    from .poster import background, review_relevance

    folder = root / "frames"
    folder.mkdir(exist_ok=True)

    def produce(scene, redraw=False):
        target = folder / f"scene_{scene['scene']:02d}.png"
        composition = scene.get("keyframe_prompt", scene["prompt"])
        layout = "Place the main subject in the middle third. "
        prompt = f"{composition}. {ACCOUNTS[account][3]}. {layout}No text."
        result = background(config, account, topic, prompt, target, storyboard=True,
                            skip_stock=redraw or account in ("douyin_pet", "douyin_ai"))
        if not result.get("path") or result.get("passed") is False or not result.get("source"):
            raise ValueError("background_rejected")
        src = Path(result["path"])
        if src.is_symlink() or assert_in_workspace(src, config) != target or not target.is_file():
            raise ValueError("background_location")
        with Image.open(target) as image:
            frame = image.convert("RGB")
            frame.thumbnail((160, 160))
            if min(image.size) < 512 or max(ImageStat.Stat(frame).stddev) < 12:
                raise ValueError("empty_background")
            from hashlib import sha256
            fingerprint = sha256(frame.tobytes()).hexdigest()
        if result.get("route") == "stock":
            relevance = review_relevance(config, target, topic, scene["prompt"])
            if not relevance.get("passed"):
                if not redraw:
                    return produce(scene, True)
                raise ValueError("unrelated_stock")
            scene["relevance"] = relevance["score"]
        scene["source"] = str(result["source"]).split("?")[0].split("/")[-1][:60]
        if scene.get("board", {}).get("media"):
            # Which route answered is only known now. Record the real asset and its rights.
            scene["board"]["media"].update(asset_kind=result.get("asset_kind", "generated_image"),
                                           **({"rights": result["rights"]} if result.get("rights") else {}))
        return target, fingerprint

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(produce, scenes))
    seen = set()
    for i, (_, fingerprint) in enumerate(results):
        if fingerprint in seen:
            results[i] = produce(scenes[i], True)
            if results[i][1] in seen:
                raise ValueError("duplicate_backgrounds")
        seen.add(results[i][1])
    return [path for path, _ in results]


_FRAME_FIXES = {
    "pose_matches": "Show the exact starting posture, camera angle and orientation.",
    "prop_matches": "Keep the specified prop fully visible in its exact starting position.",
    "room_to_move": "Leave clear space around the subject for the entire movement.",
    "target_pending": "Show only the resting start, before any movement toward the target.",
    "subject_matches": "Keep the approved subject alone in the foreground.",
    "prop_visible": "Show the entire object in sharp focus, separated from the background.",
    "no_pseudo_text": "Turn all printed surfaces away; use unmarked textures.",
    "anatomy_ok": "Separate hands and body, relaxed natural grip and visible joints.",
    "keyframe_relevance_low": "Emphasize the specified subject and activity; remove unrelated objects.",
    "duplicate_keyframe": "Make this specific starting pose distinct from the previous frame.",
}


# The public receipt retains prop_matches and prop_visible. In a subject shot
# these identify the approved appearance and the visibility of the moving region.
_SUBJECT_FIXES = {
    **_FRAME_FIXES,
    "prop_matches": "Match the approved subject's appearance, proportions and distinctive features.",
    "prop_visible": "Keep the moving body region fully visible, sharply focused and unobstructed.",
    "no_pseudo_text": "Use plain textures and an uncluttered, unmarked background.",
    "anatomy_ok": "Show natural facial structure and joints with a clear, undistorted outline.",
    "keyframe_relevance_low": "Emphasize the specified subject alone in the approved setting.",
}


_POSE_FIXES = {
    "camera_angle_mismatch": (
        "Place the lens at the subject's eye level with a level horizon.",
        "Recompose at eye height, optical axis horizontal. Keep the horizon straight and the starting prop in frame."),
    "hand_position_mismatch": (
        "Keep the hands naturally at rest in the requested starting pose.",
        "Expose the resting hand and prop together in clear focus before the gesture, with natural relaxed fingers."),
    "subject_orientation_mismatch": (
        "Align the head and shoulders with the specified starting direction.",
        "Make the starting orientation unmistakable through the silhouette of head and shoulders, clear of occlusion."),
    "other_pose_mismatch": (
        "Show a relaxed, stationary subject in the specified posture.",
        "Isolate the resting silhouette against a simple background, clearly showing the posture before the action."),
}


def _frame_review(path, original, phase, audit, event):
    """Retry only a transient read of the identical still within the protected shot budget."""
    from .poster import TransientVisionError

    for retry in range(2):
        control.check()
        if path.is_symlink() or path.resolve() != path or digest(path) != original:
            raise ValueError("unverified_keyframe")
        try:
            result = audit()
        except (TimeoutError, ConnectionError, TransientVisionError) as exc:
            reason = "timeout" if isinstance(exc, TimeoutError) else "connection"
            if isinstance(exc, TransientVisionError):
                reason = exc.reason
            code = f"keyframe_{phase}_{reason}"
            if retry:
                raise ValueError(code) from None
            progress.emit("keyframe", state="review_retry", error=code, **event)
            continue
        control.check()
        if path.is_symlink() or path.resolve() != path or digest(path) != original:
            raise ValueError("unverified_keyframe")
        return result


def _action_frame(config, root, platform, topic, scenes, gpu, index, attempt, frames, seed, *, feedback=None, defer_review=False):
    """Verify the real starting pose before admitting an expensive action."""
    from PIL import Image, ImageStat
    from .poster import review_relevance
    from .shoot import FrameRejected

    scene = scenes[index]
    folder = root / "keyframes"
    folder.mkdir(exist_ok=True)
    dst = folder / f"scene_{index+1:02d}_take_{attempt:02d}.png"
    reference = next(iter(frames.values()), None)
    brief = director.frame_brief(scene)
    prompt = brief["composition"]
    if feedback:
        # Generation-only fixed hints. No returned prose, no change to the frozen review brief.
        motion = scene.get("motion") or {}
        subject = motion.get("prop_id") in ("person", "pet")
        fixes = _SUBJECT_FIXES if subject else _FRAME_FIXES
        hints = [hint for k, hint in fixes.items()
                 if feedback.get(k) is False or feedback.get("reason") == k]
        if feedback.get("pose_matches") is False:
            reason = director.pose_reason(feedback.get("pose_reason"))
            corrections = _POSE_FIXES[reason]
            if subject and reason == "camera_angle_mismatch":
                corrections = (corrections[0], "Reframe at eye height with a level horizon and clear headroom.")
            if subject and reason == "hand_position_mismatch":
                corrections = ("Use a relaxed natural resting posture.",
                               "Keep the resting silhouette clearly separated from the background.")
            hints.insert(0, corrections[int(attempt >= 2)])
        elif attempt >= 2:
            hints.insert(0, "Simplify the background and separate the subject from distractions.")
        if subject and hints:
            region = ("arm and relaxed hand" if motion["action"] == "open_palm" else
                      "shoulders and torso" if motion["action"] == "lean_forward" else "head and neck")
            hints.append(f"Clearly frame the {region} in the resting pose: {motion['start_state']}.")
        elif motion and hints:
            hints.append("Show the " + motion["prop_id"].replace("_", " ") + " at " + motion["start_state"]
                         + ", still before the action with room to move.")
        prompt = " ".join([*hints, prompt])
    gpu.keyframe(prompt, dst, wide=VIDEO[platform].landscape, reference=reference, seed=seed + attempt)
    def review():
        if dst.resolve() != dst or dst.is_symlink():
            raise ValueError("keyframe_location")
        with Image.open(dst) as image:
            if min(image.size) < 720 or max(ImageStat.Stat(image.convert("RGB").resize((160,160))).stddev) < 12:
                raise ValueError("empty_keyframe")
        key = digest(dst)
        event = dict(platform=platform, scene=index + 1, shot=1 + sum(bool(s.get("i2v")) for s in scenes[:index]),
                     attempt=attempt + 1, keyframe_redraws_used=attempt, redraws_used=0)
        review = _frame_review(dst, key, "relevance", lambda: review_relevance(
            config, dst, topic, scene["narration"], keyframe=brief), event)
        if type(review.get("score")) not in (int, float) or not 0 <= review["score"] <= 1:
            raise ValueError("unverified_keyframe")
        if review.get("image_observed") is not True:
            raise ValueError("unverified_keyframe")
        checks = dict(relevance=review["score"], relevance_verified=review["score"] >= .72 and review.get("passed") is True)
        # The original image stays local even on a rejection. Store only verifiable
        # measurements and fingerprints, never untrusted VLM prose or narration.
        frozen = json.dumps([brief, topic, scene["narration"]], ensure_ascii=False, sort_keys=True)
        evidence = dict(image_sha256=key, brief_sha256=hashlib.sha256(frozen.encode()).hexdigest(),
                        prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(), seed=seed + attempt,
                        image_observed=True, model=review["model"])
        try:
            checks.update(review.get("defects", {}))
            if review["score"] < .72 or False in review.get("defects", {}).values():
                raise FrameRejected("keyframe_relevance_low", checks)
            if not checks["relevance_verified"]:
                raise ValueError("unverified_keyframe")
            if key in {digest(path) for path in frames.values()}:
                raise FrameRejected("duplicate_keyframe", checks)
            passed = _frame_review(dst, key, "pose", lambda: director.check_start_pose(
                config, scene, dst, evidence=checks), event)
            if passed is not True:
                raise FrameRejected("keyframe_pose_rejected", checks)
        finally:
            atomic_write_text(dst.with_suffix(".review.json"), json.dumps(dict(evidence, **checks)))
        scene.update(source="z_image_turbo", relevance=review["score"], start_pose_verified=True,
                     start_frame_sha256=key, start_frame_attempt=attempt)
        return dst
    if defer_review:
        from .shoot import PendingFrame
        return PendingFrame(review)
    return review()


def _music(config, account, spec, job_id, topic, script, *, avoid_ids=()):
    from .music import select_track, validate_match

    track = select_track(config, account, job_id, topic=topic, script=script, avoid_ids=avoid_ids)
    path = Path(track["path"])
    data = {k: track.get(k) for k in ("category", "style", "id", "sha256", "source", "license", "fit_reason")}
    if not all(data.values()) or digest(path) != data["sha256"] or data["category"] != spec["bgm"]:
        raise ValueError("bgm_contract_failed")
    data.update({k: track[k] for k in ("semantic_pool", "bgm_match_reason", "mood_tags", "energy", "avoid_topics")})
    if not validate_match(data, topic, script):
        raise ValueError("music_mood_mismatch")
    if any(str(v).startswith(("/", "\\")) or "?" in str(v) for v in data.values()):
        raise ValueError("unsafe_music_metadata")
    return path, data


def _mix_source(track_path, bgm, scratch):
    """Mix only a private snapshot matching the authorized recording selected before GPU work."""
    snapshot = scratch / "approved.mp3"
    shutil.copyfile(track_path, snapshot)
    if digest(snapshot) != bgm["sha256"]:
        raise ValueError("track_changed")
    return snapshot


def _attach_examples(config, platform, story, saved, *, proposed_rows=None):
    """Bind the independently checked examples to the same scene and checkpoint."""
    from . import exposition
    previous = (saved or {}).get("demonstrations")
    from .scene_media import tables
    film, scenes = story, tables(story["scenes"])
    if not scenes:
        return []
    if len(scenes) < len(film["scenes"]):
        story = dict(film, scenes=scenes)
    if proposed_rows is not None:
        if previous is not None:
            raise ValueError("demonstration_changed")
        examples = exposition.examples(config, platform, story, proposed_rows=proposed_rows, require_matrix=True)
    elif previous is None:
        examples = exposition.examples(config, platform, story, require_matrix=True)
    else:
        examples = [row["example"] for row in previous]
    if not isinstance(examples, list) or len(examples) != len(scenes):
        raise ValueError("incomplete_demonstrations")
    records = []
    legacy = False
    for scene, example in zip(scenes, examples, strict=True):
        signed = [platform, story["topic"], scene["scene"], scene["semantic_review"], example]
        def record(parts):
            stamp = hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            return dict(example=example, digest=stamp)

        current = record([*signed, "paired-citation-v1"])
        if previous is not None and previous[len(records)] != current:
            if previous[len(records)] != record(signed):
                raise ValueError("demonstration_changed")
            legacy = True
        exposition.validate_example(example, platform, scene)
        records.append(current)
    # Old seals prove the contents, not the kind of evidence that was cited.
    # Recheck the exact saved data only after every scene binding was verified.
    if legacy and exposition.examples(config, platform, story, proposed_rows=examples) != examples:
        raise ValueError("demonstration_changed")
    for scene, example in zip(scenes, examples, strict=True):
        if example["kind"] in exposition.MATRIX_KINDS and "matrix" not in example:
            raise ValueError("explicit_table_required")
        scene["board"]["example"] = dict(example, empty_rows=exposition.blank_rows(example["rows"]))
    film["director_digest"] = director._digest(film, platform)
    director.validate(film, platform)
    return records


def _ground_shots(config, platform, story, saved):
    """Replay reviewed cues, never a free-form prompt, on an explicit repair."""
    from . import visual_sync
    key = checkpoints.stage_key("motion-context-v1", platform, story["topic"], story["director_digest"],
                                os.environ.get("STUDIO_ART_AUTHORIZATION_REVISION", ""))
    previous = (saved or {}).get("grounding")
    shots = [(i, s) for i, s in enumerate(story["scenes"]) if s["i2v"]]
    if previous is None:
        visual_sync.ground_action(config, platform, story)
        return dict(key=key, digest=story["director_digest"], cues=[
            [s["motion"]["action"], s["board"].get("emotion"), s["board"].get("cause")] for _, s in shots])
    if previous["key"] != key or len(previous["cues"]) != len(shots):
        raise ValueError("checkpoint_motion_conflict")
    for (i, shot), (movement, emotion, cause) in zip(shots, previous["cues"], strict=True):
        visual_sync._safe_setting(platform, story["bible"], shot["prompt"], emotion, cause)
        for value in (emotion, cause):
            director.check_visual("prompt", value, "context")
        motion, action, errors = director.compile_motion(
            dict(prop_id=shot["motion"]["prop_id"], action=movement), shot["prompt"], platform, i)
        if errors:
            raise errors[0]
        shot.update(director._direction(dict(shot, motion=motion, action=action), shot["act"], story["bible"], i))
        for field in ("motion_prompt", "keyframe_prompt"):
            shot[field] += f" Emotional cue: {emotion}. Physical context: {cause}."
        shot["board"].update(emotion=emotion, cause=cause)
    story["director_digest"] = previous["digest"]
    director.validate(story, platform)
    return previous


def _gate(config, account, story):
    scenes = story["scenes"]
    disclosure = disclosure_text(account)
    script = "\n".join(s["narration"] for s in scenes)
    headline = story["title"]
    lines = [headline, story["subtitle"], *story["tags"]]
    for s in scenes:
        lines.extend([f"{s['scene']}. {s['headline']}", s["narration"]])
        if s.get("component"):
            lines.extend(s["component"]["items"])
            for pair in s.get("board", {}).get("example", {}).get("rows", []):
                lines.extend(pair)
        if "mistake" in s:
            lines.extend([s["mistake"], s["correction"]])
    report = run_all_gates(
        "\n".join([*lines, disclosure]), platform=account,
        pillar=pillar(account),
        blocklist_file=config.pii_blocklist_file, auto_redact_pii=False, auto_fix_disclosures=False, titles=[headline],
        opening=script,
    ).to_dict()
    report.pop("redacted_text", None)
    for g in report["gates"].values():
        g["findings"] = [{"kind": item["kind"]} for item in g["findings"]]
    return script, disclosure, report


def _recipe(config, platform, topic, spec, saved, **signals):
    """A repair keeps its approved look, so its approved cover is still the matching one."""
    stored = (saved or {}).get("recipe")
    if stored:
        try:
            validate_recipe(stored, spec)
            return stored
        except (ValueError, TypeError, KeyError):
            pass  # Written by an older release. Resolve a current recipe and draw a new cover.
    return resolve_recipe(config, platform, topic, **signals)


def _root(config, platform, day, topic):
    config.ensure_workspace()
    folder = assert_in_workspace(config.video_dir / platform, config)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{day}-{slugify(topic)}"
    if path.is_symlink():
        raise ValueError("invalid_pack_path")
    try:
        path.mkdir()
    except FileExistsError:
        path = Path(tempfile.mkdtemp(prefix=path.name+"-", dir=folder))
    return path


def _stop(pack, reason):
    pack.update(ok=False, status="blocked", error=reason, files=[], gate_passed=False)
    return pack


def _missing_motion(pack, root, reason, seconds=0, images=0):
    """Leave a local refusal receipt without presenting a fallback as a delivered film."""
    _stop(pack, reason or "wan_motion_required")
    pack.update(gpu_worker.metrics(seconds, reason=pack["error"]))
    pack["render_backend"] = None  # No film was rendered, including on the fallback backend.
    pack["gpu_images_count"] = images
    receipt = {key: pack[key] for key in ("platform", "status", "ok", "gate_passed", "error")}
    receipt.update(gpu_worker.telemetry(pack))
    pack["receipt_path"] = str(atomic_write_text(root / "receipt.json", json.dumps(receipt, indent=2)))
    return pack


def build_video_pack(config, *, _defer=False, **kwargs):
    """Preserve the single-video entry point while allowing one shared batch."""
    return production.produce(config, _video_stages(config, **kwargs), _defer)


def _video_stages(
    config: StudioConfig, *, topic: str, pet_profile_id: str = "tuanzi_orange_cat",
    render_video: bool = True, use_edge_tts: bool = True, fetch_stock: bool = False,
    export_jianying: bool = True, run_qc: bool = True, platform: str = "douyin_pet",
    use_llm: bool | None = None, offline_only: bool = False, guidance: str = "", previous_cover: Path | None = None,
    _strategy_snapshot: dict | None = None, _motion_mode="acceptance", evidence_sources=(), topic_version="",
    compute: str | None = None,
) -> dict:
    """Build manual assets only. No network publishers. A preview cannot cross the delivery gate."""
    if platform not in VIDEO_PLATFORMS:
        raise ValueError("unknown video account")
    topic = " ".join(topic.split())
    if not topic:
        raise ValueError("topic is required")
    config = budget.for_item(config, platform, topic, topic_version)
    pack = dict(platform=platform, mode="manual-handoff", ok=False, status="blocked", gate_passed=False,
                gate_score=0, finops={}, qc={}, files=[], offline_only=offline_only)
    preview = offline_only or not all((render_video, use_edge_tts, export_jianying, run_qc))
    if not preview:
        # Packaged examples have no current semantic approval. Never spend a
        # voice or GPU request on a script the final export must reject.
        if use_llm is None:
            use_llm = True
        if use_llm is not True:
            return _stop(pack, "production_llm_required")
    spec = get_playbook(platform)
    private = EnterprisePIIGate(config.pii_blocklist_file)
    prompt = "\n".join((topic, guidance))
    if not private.audit(prompt).passed or not PlatformComplianceGate().audit(prompt).passed:
        return _stop(pack, "input_rejected")
    stage = "account_lane"
    try:
        check_lane(platform, topic)
        saved = checkpoints.restore()
        stage = "scene_media"
        from . import scene_media
        media = scene_media.load(config, platform, topic)
        if is_pet(platform) and not preview:
            if not media and saved is None:
                media = scene_media.source(config, platform, topic)
            # A story that needs a moving animal waits for real footage when the GPU is off. A pilot always waits.
            # A checklist topic needs neither and keeps its native tables.
            filmed = (compute or decide(platform, topic, guidance).compute) == "gpu"
            if not {1, 2, 3, 4, 5} <= media.keys() and (
                    media or budget.enabled(config) or filmed and config.gpu_mode != "auto"):
                return _stop(pack, "blocked_missing_continuous_footage")
        if media:
            # Supplied pictures replace the film's own motion, so nothing is left for the GPU to make.
            compute = "cpu"
            guidance = "\n".join(part for part in (guidance.strip(), scene_media.note(media)) if part)
        stage = "visual_recipe"
        # Choose the narrative once, before the look. The director preset then supports it instead of
        # adding a second, contradictory structure to the same brief.
        choice = ((saved or {}).get("story") or {}).get("retention") or retention.choose(
            config, platform, topic,
            compute or decide(platform, topic, guidance, gpu_available=config.gpu_mode == "auto").compute)
        # A cheap look before any text or voice is bought. The binding claim happens at the camera.
        from . import nightly, visual_sync
        if visual_sync.route(platform, choice) != visual_sync.DEMO and not preview and not nightly.claim_film(
                config, platform, topic, commit=False):
            return _stop(pack, "gpu_film_cap")
        recipe = _recipe(config, platform, topic, spec, saved, _strategy_snapshot=_strategy_snapshot,
                         script_copy=guidance, archetype=choice["archetype"])
        if _strategy_snapshot is not None:
            pack["strategy_version"] = _strategy_snapshot["version"]
        pack["visual_recipe"] = recipe
        director_note = director_guidance_note(recipe, english=spec["language"] == "en")
        merged_guidance = "\n".join(part for part in (guidance.strip(), director_note.strip()) if part)
        if merged_guidance and (not private.audit(merged_guidance).passed or not PlatformComplianceGate().audit(merged_guidance).passed):
            return _stop(pack, "input_rejected")
        stage = "storyboard"
        control.check()
        refs = dict(evidence_sources=evidence_sources, topic_version=topic_version,
                    **({"offline_only": True} if offline_only else {})) if evidence_sources else {}
        if saved is None:
            story = plan(
                config, platform, topic, spec, False if offline_only else use_llm, pack["finops"], merged_guidance,
                lighting_mood=recipe.get("lighting_mood", ""), camera_style=recipe.get("camera_style", ""),
                choice=choice, **refs,
            )
        else:
            from .cinema_script import revalidate
            story = revalidate(config, platform, topic, spec, saved["story"], **refs)
        if not preview and (story.get("mode") != "llm" or not story.get("retention")
                            or not all(s.get("component") and s.get("semantic_review") for s in story["scenes"])):
            return _stop(pack, "reviewed_storyboard_required")
        approved_story = story
        if not preview and saved is None:
            checkpoints.partial("story", approved_story, recipe=recipe)
        story = director.for_render(story, platform, _motion_mode)
        from . import visual_sync
        demo = False
        demonstrations = grounding = None
        if story.get("retention"):
            pack["retention"] = story["retention"]
            demo = visual_sync.route(platform, story["retention"]) == visual_sync.DEMO
            if not preview:
                stage = "scene_media"
                scene_media.attach(story, platform, media, recipe)
            if demo and not preview:
                stage = "demonstrations"
                demonstrations = _attach_examples(config, platform, story, saved)
            if not demo and not preview:
                grounding = _ground_shots(config, platform, story, saved)
        pack["motion_mode"] = _motion_mode
        pack.update(bible=story["bible"], director_digest=story["director_digest"])
        if story.get("storyboard_issues"):
            pack["storyboard_issues"] = story["storyboard_issues"]
        scenes = story["scenes"]
        if not private.audit("\n".join(s[k] for s in scenes for k in ("prompt", "keyframe_prompt", "motion_prompt"))).passed:
            return _stop(pack, "visual_prompt_rejected")
        if is_pet(platform) and pet_profile_id == "doubao_corgi" and "猫" in topic:
            return _stop(pack, "pet_profile_mismatch")
        stage = "script"
        script, disclosure, report = _gate(config, platform, story)
        pack.update(gates=report, gate_score=report["overall_score"])
        if not report["passed"]:
            return _stop(pack, "script_gates_failed")
        contract = validate_script(platform, topic, [s["narration"] for s in scenes], scenes=scenes,
                                   title=story["title"], subtitle=story["subtitle"])
        if not contract.get("passed"):
            return _stop(pack, "script_contract_failed")
        day = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
        stage = "workspace"
        root = _root(config, platform, day, topic)
        title = story["title"]
        script_path = atomic_write_text(root / "script.md", f"# {title}\n\n{script}\n\n{disclosure}\n")
        body = story["subtitle"] + "\n" + disclosure
        if is_pet(platform):
            body += "\n仅供日常观察参考，持续异常请咨询执业兽医。"
        paste = dict(title=title, body=body, tags=story["tags"], comment=comment_starter(platform, title))
        card = atomic_write_text(root / "发布粘贴卡.md", paste_card(platform, paste))
        pack.update(topic=topic, date=day, pack_dir=str(root), voice=spec["voice"], script=script,
                    generation_mode=story["mode"], script_path=str(script_path), paste_card_path=str(card),
                    paste_summary=paste, scenes=scenes,
                    disclosure=disclosure, aspect="16:9" if spec["width"] > spec["height"] else "9:16")
        if preview:
            return _stop(pack, "preview_only")

        from .comfy_client import wan_steps
        from .draft_media import official_target
        from .poster import create_poster

        stage = "preflight"
        if not demo and config.gpu_mode != "auto":
            return _stop(pack, "wan_motion_required")
        if any(s.get("i2v") and not director._subject(s.get("motion")) for s in scenes):
            return _stop(pack, "natural_subject_required")
        if not demo:
            wan_steps(production=True)
        if platform == "shipinhao":
            try:
                if not official_target(config):
                    return _stop(pack, "official_code_unreadable")
            except Exception:
                return _stop(pack, "official_code_unreadable")
        if grounding is not None:
            checkpoints.save(dict(stage="demonstrations", passed=False, story=approved_story, grounding=grounding,
                                  recipe=recipe),
                             assets=(script_path, card))
        elif not saved or not saved.get("demonstrations"):
            checkpoints.partial("demonstrations", approved_story, demonstrations=demonstrations,
                                recipe=recipe, assets=(script_path, card))
        stage = "review_brief"
        visual_sync.check_briefs(scenes, topic, demo=demo)
        stage = "narration"
        from . import voice
        pace = VIDEO[platform].pace
        with tempfile.TemporaryDirectory(dir=root) as temp:
            for take in range(2):
                control.check()
                speech, cues = voice.synthesize(config, synthesize_tts_segments,
                    [(s["narration"], spec["voice"], 0.0) for s in scenes],
                    Path(temp) / ("voice-retake.mp3" if take else "voice.mp3"),
                    rate=pace, platform=platform,
                )
                pieces = [Path(p) for p in speech.get("segments", [])]
                if len(pieces) != len(scenes) or speech.get("engine") not in voice.ENGINES:
                    issue = speech.get("tts_issue") or {"error": "tts_incomplete"}
                    pack["segment_cache"] = speech.get("segment_cache", {})
                    pack["tts_issue"] = issue
                    progress.emit("tts", state="blocked", platform=platform, **issue)
                    return _stop(pack, "speech_failed")
                label = spec["voice"] if speech["engine"] == "edge-tts-concurrent" else "approved-local"
                pack["voice"] = label
                pack["tts"] = {"engine": speech["engine"], "voice": label, "rate": pace,
                               "seconds": [round(c["duration_s"], 3) for c in cues],
                               "pause_cut_ms": sum(c.get("pause_cut_ms", 0) for c in cues),
                               "segment_cache": speech.get("segment_cache", {}),
                               "fallback": speech.get("fallback", "")}
                for scene in scenes:
                    scene["voice_engine"] = speech["engine"]
                try:
                    captions = timeline(spec, scenes, cues, platform, recipe=recipe)
                    break
                except ValueError as exc:
                    if (take or not getattr(config, "require_wan_motion", False)
                            or str(exc) != "speech_duration_out_of_range"):
                        raise
                    # Re-synthesize once at a natural speaking rate. Use only this
                    # take's measured timings and word boundaries for the final mix.
                    raw = sum(c["duration_s"] for c in cues)
                    pace = "-12%" if raw < spec["min_seconds"] else "+12%"
            if story.get("retention"):
                visual_sync.bind_cues(scenes, captions)
            scene_media.check_lengths(scenes)
            from .shoot import Film
            stage = "preflight"
            director.validate(story, platform)
            cover_key = checkpoints.cover_key(platform, script_path, card, recipe, demonstrations)
            if not previous_cover:
                previous_cover = checkpoints.previous_cover(saved, cover_key, root)
            if previous_cover:
                old = assert_in_workspace(previous_cover, config)
                if (old.parent.parent != root.parent or old.name != "cover.png"
                        or (old.parent / "script.md").read_bytes() != script_path.read_bytes()):
                    raise ValueError("different_video_brief")
            track_path, bgm = _music(config, platform, spec, uuid.uuid4().hex, topic, script, avoid_ids=recipe.get("bgm_avoid_ids", ()))
            if bgm["category"] != recipe["bgm_mood"]:
                raise ValueError("music_recipe_mismatch")
            pack.update(bgm=bgm, bgm_match_reason=bgm["bgm_match_reason"])
            seed = int(uuid.uuid4().hex[:8], 16)

            def draw(session, index, attempt, frames, *, feedback=None):
                return _action_frame(config, root, platform, topic, scenes, session, index, attempt, frames, seed,
                                     feedback=feedback, defer_review=True)

            control.check()
            checkpoints.save(dict(story=approved_story, recipe=recipe, gate_score=report["overall_score"], passed=True,
                                  demonstrations=demonstrations, grounding=grounding,
                                  speech_signature=voice.cache_signature(config)),
                             assets=(script_path, card))
            if demo:
                yield None
                pack.update(dict(gpu_worker.metrics(), render_backend=visual_sync.DEMO))
            else:
                if not preview and not nightly.claim_film(config, platform, topic):
                    return _stop(pack, "gpu_film_cap")
                film = Film(pack, draw)
                from .wave_receipts import bind
                bind(film)
                gpu = yield film
                shots, score = 0, None
                reason = film.error or (gpu.reason if len(film.accepted) != len(film.actions) else "")
                if not reason:
                    shots, score = film.result()
                if shots != len(film.actions):
                    return _missing_motion(pack, root, reason, film.seconds, film.images)
                pack.update(gpu_worker.metrics(film.seconds, shots=shots, score=score, reason=reason, images=film.images))
            yield
            # The lease has ended. Covers and demonstrations must not consume
            # time reserved for other accounts' mandatory actions.
            stage = "poster"
            cover = root / "cover.png"
            poster = create_poster(config, platform, title, story["subtitle"], topic, cover,
                                   recipe=recipe,
                                   **({"cover_scenes": scene_media.tables(scenes)}
                                      if demo and scene_media.tables(scenes[:1]) else {}),
                                   **({"previous": previous_cover} if previous_cover else {}))
            pack.update(poster=poster, cover_path=str(cover))
            if (not poster.get("passed") or not float(poster["score"]) >= 8.5 or not cover.is_file()
                    or cover.is_symlink() or Path(poster["path"]).resolve() != cover):
                return _stop(pack, "poster_rejected")
            checkpoints.remember_cover(platform, cover_key, cover)
            stage = "backgrounds"
            chosen = {} if demo else dict(film.frames)
            other = [i for i in range(len(scenes)) if i not in chosen]
            if demo:
                from .cinema_render import render_plates
                stills = render_plates(root, scenes, platform, spec, recipe)
            else:
                stills = _backgrounds(config, root, platform, topic, [scenes[i] for i in other])
                if any(s.get("board", {}).get("media") for s in scenes):
                    pack["director_digest"] = story["director_digest"] = director._digest(story, platform)
            chosen.update(zip(other, stills, strict=True))
            visuals = [chosen[i] for i in range(len(scenes))]
            if len({digest(p) for p in visuals}) != len(visuals):
                raise ValueError("duplicate_backgrounds")
            pack["frame_paths"] = [str(p) for p in visuals]
            from .recipes import choose_scene_mediums
            pack["scene_mediums"] = choose_scene_mediums(scenes, topic=topic, platform=platform)
            stage = "render"
            progress.emit("compose", state="started", platform=platform)
            source = _mix_source(track_path, bgm, Path(temp))
            movie = render(root, spec, platform, scenes, visuals, pieces, source, captions,
                           recipe=recipe, qr_file=config.wechat_mp_qr_file, presenter_config=config)
            srt = root/"captions.srt"
            mix = root/"mix.wav"
            pack["tts"]["path"] = str(mix)
            pack.update(video=movie, transitions=movie["transitions"], renderer=movie["renderer"],
                        captions_path=str(srt), srt_path=str(srt))
            stage = "video_review"
            progress.emit("compose", state="rendered" if remotion_complete(movie) else "preview", platform=platform)
            progress.emit("video_review", state="started", platform=platform)
            result = _finish_pack(pack, len(captions), config=config)
            for _repair_pass in range(2):
                if not (demo and not result.get("gate_passed")
                        and result.get("error") == "failed:visual_verbal_sync"
                        and isinstance(pack.get("visual_sync"), dict)):
                    break
                sync_rows = pack["visual_sync"].get("rows") or []
                worked = scene_media.tables(scenes)
                failed_idx = [i for i, row in enumerate(sync_rows)
                              if i < len(scenes) and (row.get("passed") is False or row.get("diagnostic"))]
                if (not 1 <= len(failed_idx) <= 3
                        # Only a worked example can be rewritten. Supplied footage needs a person.
                        or any(scenes[i] not in worked for i in failed_idx)
                        # A self-contradicting review says nothing about the picture to repair.
                        or any(sync_rows[i].get("subcause") == "contradictory_verdict" for i in failed_idx)):
                    break
                try:
                    from . import exposition
                    existing_examples = [
                        (s.get("board") or {}).get("example") for s in worked
                    ]
                    place = {i: worked.index(scenes[i]) for i in failed_idx}
                    repair_feedback = {
                        place[i]: (sync_rows[i].get("diagnostic") or "evidence")
                        for i in failed_idx
                    }
                    numbers = {s["scene"] for s in worked}
                    rebuilt = exposition.examples(
                        config, platform,
                        dict(approved_story, scenes=[s for s in approved_story["scenes"] if s["scene"] in numbers]),
                        require_matrix=True,
                        repair_feedback=repair_feedback,
                        existing_examples=existing_examples if all(isinstance(x, dict) for x in existing_examples) else None,
                    )
                    changed_any = False
                    for i in failed_idx:
                        if place[i] < len(rebuilt) and isinstance(scenes[i].get("board"), dict):
                            ex = rebuilt[place[i]]
                            old_ex = scenes[i]["board"].get("example")
                            new_ex = dict(ex, empty_rows=exposition.blank_rows(ex["rows"]))
                            if old_ex != new_ex:
                                scenes[i]["board"] = dict(scenes[i]["board"], example=new_ex)
                                changed_any = True
                    if not changed_any:
                        break
                    visual_sync.check_briefs(scenes, topic, demo=demo)
                    story["director_digest"] = director._digest(story, platform)
                    if "director_digest" in pack:
                        pack["director_digest"] = director._digest(pack, platform)
                    progress.emit("video_review", state="retry", platform=platform)
                    movie = render(root, spec, platform, scenes, visuals, pieces, source, captions,
                                   recipe=recipe, qr_file=config.wechat_mp_qr_file, presenter_config=config)
                    pack.update(video=movie, transitions=movie["transitions"], renderer=movie["renderer"])
                    result = _finish_pack(pack, len(captions), config=config)
                except Exception as repair_exc:
                    _LOG.warning("visual_verbal_sync single-scene repair failed account=%s type=%s err=%s",
                                 platform, type(repair_exc).__name__, str(repair_exc)[:120])
                    break
        progress.emit("video_review", state="local_passed" if result.get("gate_passed") else "rejected",
                      platform=platform)
        return result
    except Exception as exc:
        # Fixed codes only. Per-scene example codes carry an index and a reason, never model text.
        code = str(exc) if isinstance(exc, budget.BudgetBlocked) or isinstance(exc, ValueError) and re.fullmatch(
            r"[a-z_]{4,48}|example_(?:rejected|count):[a-z0-9_:,;=+]{1,240}", str(exc)) else type(exc).__name__
        if isinstance(exc, director.StoryboardError):
            code = str(exc)
            pack["storyboard_issues"] = exc.storyboard_issues
        if stage in ("render", "video_review"):
            progress.emit("compose" if stage == "render" else stage, state="failed", platform=platform)
        _LOG.warning("Video pack blocked account=%s stage=%s type=%s", platform, stage, type(exc).__name__)
        return _stop(pack, f"{stage}:{code}")


def _finish_pack(pack, caption_count, *, config=None):
    """Run the same export and final review after initial rendering or mastering corrections."""
    if not remotion_complete(pack["video"]):
        return _stop(pack, "remotion_preview_only")
    if (pack["video"]["visual_recipe"] != pack["visual_recipe"]
            or pack["renderer"] != pack["video"]["renderer"]):
        return _stop(pack, "visual_recipe_mismatch")
    platform = pack["platform"]
    spec, root = get_playbook(platform), Path(pack["pack_dir"])
    movie, report, poster, bgm = (pack[k] for k in ("video", "gates", "poster", "bgm"))
    scenes = pack["scenes"]
    visuals = [Path(p) for p in pack["frame_paths"]]
    title = pack["paste_summary"]["title"]
    mix, srt = root / "mix.wav", root / "captions.srt"
    cover, card = root / "cover.png", root / "发布粘贴卡.md"
    if not report["passed"] or not all(v["passed"] for v in report["gates"].values()):
        return _stop(pack, "script_gates_failed")
    pack.pop("error", None)
    durations = [s["duration_s"] for s in scenes]
    outro = capture_outro(movie) if platform == "shipinhao" else {}
    if "director_digest" in pack:
        director.validate(pack, platform)
    editable = [Path(s.get("motion_edit") or s.get("media_edit") or p)
                for s, p in zip(scenes, visuals, strict=True)]
    if outro:
        editable.append(root / outro["outro_evidence"])
        durations[-1] -= outro["outro_duration_s"]
        durations.append(outro["outro_duration_s"])
    layered = "retention" in pack
    from . import scene_media
    if layered:
        media = [(s.get("board") or {}).get("media") for s in scenes]
        if not all(media):
            # The old rules exist to re-read old films, never to finish a new one.
            return _stop(pack, "scene_evidence_required")
        pack.update(schema_version=scene_media.SCHEMA, scene_media=media)
    draft = export_jianying_draft(
        root/"jianying_draft", draft_name=title, visual_paths=editable,
        durations_s=durations, audio_path=None if layered else mix,
        clean_video=root/"clean.mp4" if layered else None,
        srt_text=srt.read_text(encoding="utf-8"), width=spec["width"], height=spec["height"], fps=movie["fps"],
    )
    pack["jianying_draft"] = draft
    pack.update(review(platform, spec, scenes, visuals, movie, bgm, title))
    pack["qc"]["three_tracks"] = (
        draft["video_tracks"] == len(editable) and draft["audio_tracks"] == (3 if layered else 1)
        and draft["subtitle_cues"] == caption_count
    )
    evidence = {k: pack[k] for k in ("platform", "voice", "renderer", "transitions", "visual_recipe",
                                     "bgm", "cinema", "body_visual",
                                     "probe", "scene_manifest", "evidence", "qc")}
    if "retention" in pack:
        from . import visual_sync
        from .jianying import verify_timeline
        project = json.loads(Path(draft["draft_content_path"]).read_bytes())
        draft["roundtrip"] = verify_timeline(root, project, scenes, Path(movie["path"]),
                                              srt.read_text(encoding="utf-8"), outro=bool(outro))
        evidence["draft_roundtrip"] = draft["roundtrip"]
        proof = visual_sync.audit(config, pack)
        pack["visual_sync"] = proof
        # The public pack's files list is for the UI. Bind validation to actual file digests.
        pack["visual_inventory"] = inventory(root, Path(movie["path"]))
        pack["qc"]["visual_verbal_sync"] = visual_sync.verified(platform, pack, initial=True)
        evidence.update(visual_sync=proof, retention=pack["retention"], presenter=movie["presenter"],
                        scene_media=pack["scene_media"])
    evidence.update(outro)
    evidence.update(gpu_worker.telemetry(pack))
    if pack.get("bible"):
        evidence.update(bible=pack["bible"], director_digest=pack["director_digest"])
    evidence["files"] = pack.get("visual_inventory") or inventory(root, Path(movie["path"]))
    evidence.update(poster_score=poster["score"], audio=movie["audio"], fallback_reason=movie["fallback_reason"])
    pack["evidence_path"] = str(atomic_write_text(root/"cinema_evidence.json",
                                                   json.dumps(evidence, ensure_ascii=False, indent=2)))
    pack["evidence_sha256"] = digest(pack["evidence_path"])
    rejected = [k for k, passed in pack["qc"].items() if passed is not True]
    if rejected:
        return _stop(pack, "failed:" + ",".join(rejected))
    receipt = dict(platform=platform, status="manual_pack_ready", mode="manual-handoff",
                   gate_passed=True, ok=True, gate_score=report["overall_score"], qc=pack["qc"],
                   visual_recipe=pack["visual_recipe"], renderer=pack["renderer"], bgm=bgm,
                   files=[Path(movie["path"]).name, cover.name, card.name, srt.name, "script.md", "evidence/", "jianying_draft/", "cinema_evidence.json"])
    receipt.update(gpu_worker.telemetry(pack))
    receipt.update(outro, bgm_match_reason=bgm["bgm_match_reason"])
    if "strategy_version" in pack:
        receipt["strategy_version"] = pack["strategy_version"]
    receipt_path = atomic_write_text(root/"receipt.json", json.dumps(receipt, ensure_ascii=False, indent=2))
    pack.update(receipt, receipt_path=str(receipt_path))
    pack["storyboard_path"] = str(atomic_write_text(root/"storyboard.json", json.dumps(pack, ensure_ascii=False, indent=2)))
    return pack
