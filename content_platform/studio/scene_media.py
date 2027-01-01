"""What each scene shows as its evidence, and the right to show it.

`compute` and `render_backend` keep their meaning: who renders the film. This module says what is
on screen. Without supplied media a knowledge scene shows a native table and a story scene a clip.

An operator supplies media in `<workspace>/scene_media/<account>/<topic slug>/media.json`:

    {"schema_version": 2, "scenes": {"2": {"evidence_kind": "screen_recording",
      "asset_kind": "screen_capture", "file": "export.mp4", "shows": "导出前后的文件大小",
      "action_box": [x, y, w, h], "result_box": [x, y, w, h], "action_at": 1.2, "result_at": 3.0,
      "rights": {"source_url": "https://...", "license": "...", "retrieved_at": "2026-12-31T10:00:00+08:00"}}}}
"""
from __future__ import annotations

import json
import math
import re
import subprocess
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

from ..image_provider import ai_tagged
from .accounts import VIDEO
from .runtime import assert_in_workspace, slugify

SCHEMA = 2
MAX_STILL_S = 3.5
TABLE, SCREEN, LIVE, ART, WAN = ("worked_example", "screen_recording", "live_observation",
                                 "illustration", "story_motion")
ASSETS = {TABLE: {"native_table"}, SCREEN: {"screen_capture"}, LIVE: {"real_video"},
          ART: {"real_photo", "generated_image"}, WAN: {"wan_clip"}}
SUPPLIED = (SCREEN, LIVE, ART)
_RIGHTS = {"real_photo": ("author", "asset_id", "source_url", "license", "retrieved_at"),
           "real_video": ("author", "asset_id", "source_url", "license", "retrieved_at"),
           "screen_capture": ("source_url", "license", "retrieved_at"),
           "generated_image": ("license", "retrieved_at")}
_SUFFIX = {SCREEN: (".mp4",), LIVE: (".mp4", ".mov"), ART: (".png", ".jpg", ".jpeg")}


def rights(asset_kind, record):
    """Author, asset, address, licence and time travel together or the asset is not usable."""
    if not isinstance(record, dict):
        raise ValueError("scene_media_rights")
    own = record.get("license") == "own"
    for key in _RIGHTS[asset_kind]:
        value = record.get(key)
        if key == "source_url":
            if not (own and not value or isinstance(value, str) and re.match(r"https://[^\s/@]+/?\S*$", value)):
                raise ValueError("scene_media_rights")
        elif not isinstance(value, str) or not value.strip():
            raise ValueError("scene_media_rights")
    try:
        if datetime.fromisoformat(record["retrieved_at"]) > datetime.now(timezone.utc):
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("scene_media_rights") from None
    if asset_kind.startswith("real_") and ai_tagged(record):
        raise ValueError("ai_tagged_as_real")
    return {k: record[k] for k in (*_RIGHTS[asset_kind], "tags") if record.get(k)}


def _stream(path):
    found = subprocess.run(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-select_streams", "v", "-show_entries",
         "stream=width,height,duration,avg_frame_rate", "-of", "json", str(path)],
        capture_output=True, timeout=20, check=True)
    stream, = json.loads(found.stdout)["streams"]
    return stream["width"], stream["height"], float(stream["duration"]), float(Fraction(stream["avg_frame_rate"]))


def continuity(path):
    """One unbroken take: no hard cut, no repeated or backward timestamp, no missing stretch."""
    import cv2
    import numpy as np

    stamps = subprocess.run(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-select_streams", "v:0", "-show_entries",
         "frame=best_effort_timestamp_time", "-of", "csv=p=0", str(path)], capture_output=True, timeout=120, check=True)
    times = [float(x.strip().rstrip(b",")) for x in stamps.stdout.splitlines() if x.strip()]
    gaps = np.diff(times)
    if len(times) < 24 or gaps.min() <= 0 or gaps.max() > max(.1, 2.5 * float(np.median(gaps))):
        raise ValueError("live_footage_not_continuous")
    capture, changes, previous = cv2.VideoCapture(str(path)), [], None
    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            small = cv2.resize(frame, (96, 96), interpolation=cv2.INTER_AREA).astype(np.int16)
            if previous is not None:
                changes.append(float(np.abs(small - previous).mean()))
            previous = small
    finally:
        capture.release()
    if abs(len(changes) + 1 - len(times)) > 1:
        raise ValueError("live_footage_not_continuous")
    cuts = []
    for i, change in enumerate(changes):
        # A cut is one isolated jump. Fast movement also raises its neighbours.
        near = changes[max(0, i - 6):i] + changes[i + 1:i + 7]
        if change >= 8 and change > 4 * max(.5, float(np.percentile(near, 75))):
            cuts.append(i + 1)
    if cuts:
        raise ValueError("live_footage_hard_cut")
    return dict(frames=len(times), hard_cuts=0, monotonic=True, max_gap_s=round(float(gaps.max()), 4))


def union_box(action, result, size):
    """The smallest area holding both the action and its result, from real element boxes."""
    for box in (action, result):
        if (not isinstance(box, (list, tuple)) or len(box) != 4
                or not all(type(v) in (int, float) and math.isfinite(v) for v in box)
                or box[0] < 0 or box[1] < 0 or min(box[2:]) < 4
                or box[0] + box[2] > size[0] + 1 or box[1] + box[3] > size[1] + 1):
            raise ValueError("screen_box_invalid")
    x, y = min(action[0], result[0]), min(action[1], result[1])
    right = max(action[0] + action[2], result[0] + result[2])
    bottom = max(action[1] + action[3], result[1] + result[3])
    return [x, y, right - x, bottom - y]


def crop_for(box, size, aspect, margin=.06):
    """Grow the union box to the frame's shape without cutting either element."""
    pad = margin * max(box[2], box[3])
    w, h = box[2] + 2 * pad, box[3] + 2 * pad
    w, h = max(w, h * aspect), max(h, w / aspect)
    scale = min(1, size[0] / w, size[1] / h)
    w, h = w * scale, h * scale
    if w < box[2] or h < box[3]:
        raise ValueError("screen_box_too_wide")
    x = min(max(0, box[0] + box[2] / 2 - w / 2), size[0] - w)
    y = min(max(0, box[1] + box[3] / 2 - h / 2), size[1] - h)
    return [int(x // 2 * 2), int(y // 2 * 2), int(w // 2 * 2), int(h // 2 * 2)]


def load(config, platform, topic):
    """The supplied media of this film by scene number, fully checked. Empty when there is none."""
    from .cinema_review import digest

    folder = config.workspace_dir / "scene_media" / platform / slugify(topic)
    manifest = folder / "media.json"
    if not manifest.exists():
        return {}
    if manifest.is_symlink() or folder.is_symlink() or assert_in_workspace(manifest, config).stat().st_size > 200_000:
        raise ValueError("scene_media_invalid")
    try:
        data = json.loads(manifest.read_bytes())
        rows = data["scenes"]
        if data["schema_version"] != SCHEMA or not isinstance(rows, dict) or not rows:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise ValueError("scene_media_invalid") from None
    found, seen, proofs = {}, set(), {}
    for number, row in rows.items():
        kind, asset, name = (row.get(k) for k in ("evidence_kind", "asset_kind", "file"))
        if (not re.fullmatch("[1-6]", number) or kind not in SUPPLIED or asset not in ASSETS[kind]
                or not isinstance(name, str) or Path(name).name != name
                or Path(name).suffix.lower() not in _SUFFIX[kind]
                or not isinstance(row.get("shows"), str) or not 4 <= len(row["shows"].strip()) <= 120):
            raise ValueError("scene_media_invalid")
        path = folder / name
        if path.is_symlink() or not assert_in_workspace(path, config).is_file():
            raise ValueError("scene_media_missing")
        item = dict(schema_version=SCHEMA, evidence_kind=kind, asset_kind=asset, shows=row["shows"].strip(),
                    source_sha256=digest(path), rights=rights(asset, row.get("rights")))
        # One uncut take may serve several scenes. `prepare` refuses any stretch shown twice.
        if item["source_sha256"] in seen and item["source_sha256"] not in proofs:
            raise ValueError("scene_media_repeated")
        seen.add(item["source_sha256"])
        if kind == ART:
            _textless(path)
        else:
            width, height, duration, _ = _stream(path)
            start = row.get("start_s", 0)
            if type(start) not in (int, float) or not 0 <= start < duration or min(width, height) < 360:
                raise ValueError("scene_media_invalid")
            item.update(start_s=start, duration_s=round(duration, 3), size=[width, height])
            if kind == LIVE:
                sha = item["source_sha256"]
                item["continuity"] = proofs[sha] = proofs.get(sha) or continuity(path)
            else:
                acted, shown = row.get("action_at"), row.get("result_at")
                if (not all(type(v) in (int, float) for v in (acted, shown)) or not start <= acted < shown <= duration):
                    raise ValueError("screen_action_result_required")
                box = union_box(row.get("action_box"), row.get("result_box"), (width, height))
                _, _, w, h = aperture(1920, 1080) if VIDEO[platform].landscape else aperture(1080, 1920)
                crop_for(box, (width, height), w / h)
                item.update(union_box=box, action_at=acted, result_at=shown)
        found[int(number)] = dict(item, path=str(path))
    return found


def _textless(path):
    from PIL import Image, ImageOps

    from .. import cover_quality
    from .art_pixels import photo
    with Image.open(path) as source:
        picture = ImageOps.exif_transpose(source)
        photo(picture)
        seen = cover_quality._run_ocr(picture.convert("RGB"))
    if seen["available"] and any(w["confidence"] >= 60 and len(re.sub(r"\W", "", w["text"])) >= 2 for w in seen["words"]):
        raise ValueError("illustration_contains_text")


def note(media):
    """What the writer must describe. Only the operator's own short description goes in."""
    return "\n".join(f"Scene {n} shows this real picture: {row['shows']}" for n, row in sorted(media.items()))


def attach(story, platform, media):
    """Give every scene an explicit kind of evidence, sealed with the director's digest."""
    from . import director
    from .visual_sync import DEMO
    if set(media) - {s["scene"] for s in story["scenes"]}:
        raise ValueError("scene_media_invalid")
    for scene in story["scenes"]:
        if not scene.get("board"):
            continue
        item = media.get(scene["scene"])
        if item and scene["i2v"]:
            raise ValueError("scene_media_conflict")
        if item:
            scene["media_file"] = item["path"]
            scene["board"]["media"] = {k: v for k, v in item.items() if k != "path"}
        elif scene["board"]["route"] == DEMO:
            scene["board"]["media"] = dict(schema_version=SCHEMA, evidence_kind=TABLE, asset_kind="native_table")
        else:
            kind, asset = (WAN, "wan_clip") if scene["i2v"] else (ART, "generated_image")
            scene["board"]["media"] = dict(schema_version=SCHEMA, evidence_kind=kind, asset_kind=asset)
    story["director_digest"] = director._digest(story, platform)
    director.validate(story, platform)


def kind(scene):
    return ((scene.get("board") or {}).get("media") or {}).get("evidence_kind", "")


def tables(scenes):
    """Scenes that need a worked example. Older scenes carry no kind and always needed one."""
    return [s for s in scenes if kind(s) in ("", TABLE)]


def framed(scenes):
    """Indices of scenes showing supplied media inside the film's own frame."""
    return {i for i, s in enumerate(scenes) if s.get("media_edit")}


def aperture(width, height):
    """Left, top, width and height of the picture window. The renderer draws its border around this."""
    return (480, 176, 960, 540) if width > height else (91, 408, 898, 838)


def prepare(root, scenes, spec, recipe, plates):
    """Cut each supplied asset to its scene, inside the frame, over the film's own background."""
    from .cinema_render import FPS, motion_seconds
    from .cinema_review import digest
    from .visual_sync import _cadence

    width, height = spec["width"], spec["height"]
    x, y, w, h = aperture(width, height)
    shown = []
    for i, scene in enumerate(scenes):
        if not scene.get("media_file"):
            continue
        plate = plates[i]
        item, source = scene["board"]["media"], Path(scene["media_file"])
        if source.is_symlink() or digest(source) != item["source_sha256"]:
            raise ValueError("scene_media_changed")
        frames = round(motion_seconds(scenes, recipe, i) * FPS)
        args = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-xerror", "-protocol_whitelist", "file",
                "-loop", "1", "-framerate", str(FPS), "-i", str(plate)]
        fill = f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},setsar=1"
        if item["evidence_kind"] == ART:
            args += ["-i", str(source)]
            # Zoom from an oversized picture, so the slow move has no pixel steps.
            look = (f"scale={w*2}:{h*2}:force_original_aspect_ratio=increase:flags=lanczos,crop={w*2}:{h*2},"
                    f"zoompan=z='1+0.16*on/{frames}':x='(iw-iw/zoom)*on/{frames}':y='ih/2-ih/zoom/2':"
                    f"d={frames}:s={w}x{h}:fps={FPS},setsar=1")
        else:
            used = item["duration_s"] - item["start_s"]
            need = scene["duration_s"] - scene.get("outro_duration_s", 0)
            # A live observation is never frozen. A recording may hold its final result briefly.
            if used < need - (0 if item["evidence_kind"] == LIVE else 3):
                raise ValueError("scene_media_too_short")
            first, last = item["start_s"], item["start_s"] + need
            if any(sha == item["source_sha256"] and first < b and a < last for sha, a, b in shown):
                raise ValueError("scene_media_repeated")
            shown.append((item["source_sha256"], first, last))
            if item["evidence_kind"] == SCREEN:
                if item["result_at"] - item["start_s"] > need:
                    raise ValueError("screen_result_not_shown")
                cx, cy, cw, ch = crop_for(item["union_box"], item["size"], w / h)
                # Push in slowly while the page rests, never past the edge of the action or the result.
                bx, by, bw, bh = item["union_box"]
                reach = 2 * max(abs(bx - cx - cw / 2), abs(bx + bw - cx - cw / 2)) / cw
                reach = max(reach, 2 * max(abs(by - cy - ch / 2), abs(by + bh - cy - ch / 2)) / ch)
                push = min(.16, max(0, 1 / reach - 1))
                fill = (f"crop={cw}:{ch}:{cx}:{cy},scale={w*2}:{h*2}:flags=lanczos,zoompan=z='1+{push:.4f}*on/{frames}':"
                        f"x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s={w}x{h}:fps={FPS},setsar=1")
            args += ["-ss", f"{item['start_s']:.3f}", "-i", str(source)]
            look = f"fps={FPS},tpad=stop=-1:stop_mode=clone,{fill}"
        dest = root / "media" / f"edit_{i+1:02d}.mp4"
        if dest.parent.is_symlink() or dest.is_symlink():
            raise ValueError("unsafe_media_folder")
        dest.parent.mkdir(exist_ok=True)
        args += ["-filter_complex", f"[0:v]scale={width}:{height},setsar=1[bg];[1:v]{look}[in];"
                 f"[bg][in]overlay={x}:{y}:shortest=0,format=yuv420p[out]", "-map", "[out]", "-an",
                 "-frames:v", str(frames), "-r", str(FPS), "-c:v", "libx264", "-crf", "15", "-preset", "veryfast",
                 "-threads:v", "3", str(dest)]
        subprocess.run(args, check=True, capture_output=True, timeout=240)
        # The finished film must not rest longer than this. Say so now, not after the full render.
        if _cadence(dest, [dict(end_s=min(frames / FPS, scene["duration_s"] - scene.get("outro_duration_s", 0)))]) > MAX_STILL_S:
            raise ValueError("scene_media_too_still")
        scene["media_edit"] = str(dest)
        scene["source"] = item["asset_kind"]


def has_contract(evidence):
    """Any one trace of the current schema means every part of it must be present."""
    rows = (evidence.get("visual_sync") or {}).get("rows") or []
    return ("schema_version" in evidence or "scene_media" in evidence
            or any("media" in (r.get("board") or {}) for r in rows)
            or any(s.get("media_file") or s.get("media_edit") or "media" in (s.get("board") or {})
                   for s in evidence.get("scenes") or [] if isinstance(s, dict)))


def valid_row(media, provider, *, demo):
    """One sealed scene: right kind, right asset, rights attached, provider telling the same story."""
    evidence, asset = media["evidence_kind"], media["asset_kind"]
    if media["schema_version"] != SCHEMA or asset not in ASSETS[evidence]:
        return False
    if evidence == TABLE:
        return demo and provider == "remotion_demo"
    if evidence == WAN:
        return not demo
    if "source_sha256" not in media:       # A story still from the picture routes.
        return not demo and evidence == ART and (asset != "real_photo" or bool(rights(asset, media["rights"])))
    if (not re.fullmatch("[a-f0-9]{64}", media["source_sha256"]) or provider != asset or not demo
            or not rights(asset, media["rights"])):
        return False
    if evidence == LIVE:
        proof = media["continuity"]
        return proof["hard_cuts"] == 0 and proof["monotonic"] is True and proof["frames"] >= 24
    return evidence != SCREEN or media["start_s"] <= media["action_at"] < media["result_at"]


def capture_screen(url, steps, dest: Path, *, action, result, size=(1080, 1010), hold_s=3.0, browser_path=None):
    """Record a real page doing one thing. Returns the manifest fields that describe the recording.

    `steps` run first, as (method, selector, *arguments), for example ("fill", "#name", "demo").
    `action` is clicked on camera and `result` must become visible because of it.
    """
    import tempfile
    import time

    from playwright.sync_api import sync_playwright

    from .runtime import assert_public_http_url
    from .sources import is_broad_list
    address = assert_public_http_url(url, allow_loopback=True)
    if is_broad_list(address):
        raise ValueError("broad_trending_blocked")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp, sync_playwright() as tools:
        browser = tools.chromium.launch(headless=True, executable_path=browser_path)
        try:
            shape = dict(width=size[0], height=size[1])
            context = browser.new_context(viewport=shape, record_video_dir=tmp, record_video_size=shape)
            page = context.new_page()
            began = time.monotonic()
            page.goto(address, wait_until="networkidle", timeout=20_000)
            for method, selector, *values in steps:
                if method not in ("fill", "click", "check", "select_option", "hover"):
                    raise ValueError("screen_step_not_allowed")
                getattr(page.locator(selector), method)(*values, timeout=8000)
            if page.locator(result).is_visible():
                raise ValueError("screen_result_before_action")
            page.wait_for_timeout(700)
            target = page.locator(action)
            first = target.bounding_box()
            acted = time.monotonic() - began
            target.click(timeout=8000)
            page.locator(result).wait_for(state="visible", timeout=15_000)
            shown = time.monotonic() - began
            second = page.locator(result).bounding_box()
            page.wait_for_timeout(int(hold_s * 1000))
            film = page.video.path()
            context.close()
        finally:
            browser.close()
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(film), "-an", "-r", "24", "-c:v", "libx264",
                        "-crf", "16", "-pix_fmt", "yuv420p", str(dest)], check=True, capture_output=True, timeout=120)
    boxes = [[b[k] for k in ("x", "y", "width", "height")] for b in (first, second)]
    union_box(*boxes, size)
    return dict(evidence_kind=SCREEN, asset_kind="screen_capture", file=dest.name, action_box=boxes[0],
                result_box=boxes[1], action_at=round(acted, 2), result_at=round(max(shown, acted + .05), 2))
