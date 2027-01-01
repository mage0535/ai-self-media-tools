"""What each scene shows as its evidence, and the right to show it.

`compute` and `render_backend` keep their meaning: who renders the film. This module says what is
on screen. Without supplied media a knowledge scene shows a native table and a story scene a clip.

An operator supplies media in `<workspace>/scene_media/<account>/<topic slug>/media.json`:

    {"schema_version": 2, "scenes": {"2": {"evidence_kind": "screen_recording",
      "asset_kind": "screen_capture", "file": "export.mp4", "shows": "导出前后的文件大小",
      "action_box": [x, y, w, h], "result_box": [x, y, w, h], "action_at": 1.2, "result_at": 3.0,
      "rights": {"source_url": "https://...", "license": "...", "retrieved_at": "2026-12-31T10:00:00+08:00"}}}}

Without a manifest, `source` can fill a pet film from Pexels or Pixabay and writes the same file.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

from .. import image_provider
from ..image_provider import ai_tagged
from . import framing as framings
from .accounts import VIDEO, is_pet
from .runtime import assert_in_workspace, atomic_write_text, get_logger, slugify

_LOG = get_logger("studio.scene_media")

SCHEMA = 2
MAX_STILL_S = 3.5
TABLE, SCREEN, LIVE, ART, WAN = ("worked_example", "screen_recording", "live_observation",
                                 "illustration", "story_motion")
ASSETS = {TABLE: {"native_table"}, SCREEN: {"screen_capture"}, LIVE: {"real_video"},
          ART: {"real_photo", "generated_image"}, WAN: {"wan_clip", "generated_video"}}
SUPPLIED = (SCREEN, LIVE, ART, WAN)
_RIGHTS = {"real_photo": ("author", "asset_id", "source_url", "license", "retrieved_at"),
           "real_video": ("author", "asset_id", "source_url", "license", "retrieved_at"),
           "screen_capture": ("source_url", "license", "retrieved_at"),
           "generated_image": ("license", "retrieved_at"),
           "generated_video": ("license", "retrieved_at"),
           "wan_clip": ("license", "retrieved_at")}
_SUFFIX = {SCREEN: (".mp4",), LIVE: (".mp4", ".mov"), ART: (".png", ".jpg", ".jpeg"), WAN: (".mp4", ".mov")}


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
        fits = row.get("framings")
        if fits is not None and (not isinstance(fits, list) or not fits or not set(fits) <= set(framings.FRAMINGS)):
            raise ValueError("scene_media_invalid")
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
            item["size"] = _textless(path)
        else:
            width, height, duration, _ = _stream(path)
            start = row.get("start_s", 0)
            if type(start) not in (int, float) or not 0 <= start < duration or min(width, height) < 360:
                raise ValueError("scene_media_invalid")
            item.update(start_s=start, duration_s=round(duration, 3), size=[width, height])
            if kind == LIVE:
                sha = item["source_sha256"]
                item["continuity"] = proofs[sha] = proofs.get(sha) or continuity(path)
            elif kind == WAN:
                pass
            else:
                acted, shown = row.get("action_at"), row.get("result_at")
                if (not all(type(v) in (int, float) for v in (acted, shown)) or not start <= acted < shown <= duration):
                    raise ValueError("screen_action_result_required")
                box = union_box(row.get("action_box"), row.get("result_box"), (width, height))
                _, _, w, h = aperture(1920, 1080) if VIDEO[platform].landscape else aperture(1080, 1920)
                crop_for(box, (width, height), w / h)
                item.update(union_box=box, action_at=acted, result_at=shown)
        # Notes for choosing a framing. They are not part of the sealed evidence.
        item.update(**({"framings": fits} if fits else {}), **({"optional": True} if row.get("optional") is True else {}))
        found[int(number)] = dict(item, path=str(path))
    return found


def supplied(config, platform, topic):
    return (config.workspace_dir / "scene_media" / platform / slugify(" ".join(topic.split())) / "media.json").is_file()


def obtainable(config, platform, topic):
    """Real footage exists or can be searched for, so the film may not need the GPU."""
    return is_pet(platform) and (supplied(config, platform, topic) or bool(image_provider.stock_video_providers()))


# Closed vocabulary. Remote words are only matched against it and never reach a prompt.
_ANIMALS = (("猫", "cat", r"cats?|kittens?|kitty", "猫"), ("狗|犬", "dog", r"dogs?|pupp(?:y|ies)|canine", "狗"),
            ("兔", "rabbit", r"rabbits?|bunn(?:y|ies)", "兔子"), ("仓鼠", "hamster", r"hamsters?", "仓鼠"),
            ("鹦鹉", "parrot", r"parrots?|budgies?", "鹦鹉"))
_ACTIONS = (("猫砂", "litter box", r"litter", "在猫砂盆旁"), ("纸袋|袋子", "paper bag", r"bags?", "靠近袋子"),
            ("纸箱|盒", "box", r"box(?:es)?", "在纸箱旁活动"), ("玩", "playing", r"play(?:s|ing|ful)?|toys?", "玩耍"),
            ("喝水|饮水", "drinking water", r"drink(?:s|ing)?", "喝水"), ("吃|喂|粮", "eating", r"eat(?:s|ing)?|feeding", "吃东西"),
            ("牵引|遛|散步", "walking leash", r"walk(?:s|ing)?|leash", "走动"), ("跑", "running", r"run(?:s|ning)?", "奔跑"),
            ("梳毛|掉毛|毛发", "grooming", r"groom(?:s|ing)?|lick(?:s|ing)?", "整理毛发"),
            ("闻|嗅", "sniffing", r"sniff(?:s|ing)?|smell(?:s|ing)?", "嗅闻"),
            ("抓板|抓挠|猫抓|抓沙发", "scratching", r"scratch(?:es|ing)?", "抓挠"),
            ("窗|张望", "looking window", r"look(?:s|ing)?|watch(?:es|ing)?|star(?:es|ing)", "张望"),
            ("睡|窝|休息|角落", "resting", r"sleep(?:s|ing|y)?|rest(?:s|ing)?|ly(?:ing|es)|nap(?:s|ping)?", "休息"))
_PLACES = ((r"grass|parks?|gardens?|outdoors?|beach|street|field|forest|snow", "户外"),
           (r"sofa|couch|bed|home|house|indoors?|room|floor|kitchen|carpet|rug", "室内"))
_UNFIT = r"cartoon|animation|animated|3d|render(?:ed|ing)?|cgi|drawing|illustration|injured|sick|dead|cruelty|surgery|collage|compilation"
LISTED_NOTE = " A scene that only lists items or amounts shows its own table instead."
SOURCE_SECONDS = 240
SOURCE_DOWNLOADS = 8


def _says(pattern, words):
    return re.search(rf"(?<![a-z])(?:{pattern})(?![a-z])", words)


def source(config, platform, topic):
    """Fill a pet film with free stock footage. Returns {} unless all five scenes pass every check."""
    animals = [row for row in _ANIMALS if re.search(row[0], topic)]
    folder = config.workspace_dir / "scene_media" / platform / slugify(topic)
    providers = image_provider.stock_video_providers()
    # A folder without a manifest may be an operator's unfinished upload. Leave it alone.
    if not is_pet(platform) or not providers or folder.exists() or folder.is_symlink() or len(animals) > 1:
        return {}
    _, animal, mark, name = subject = animals[0] if animals else _ANIMALS[0]
    others = "|".join(row[2] for row in _ANIMALS if row != subject)
    action = next((query for zh, query, _, _ in _ACTIONS if re.search(zh, topic)), "")
    queries = [f"{animal} {action}", f"{animal} at home"] if action else [f"{animal} at home"]
    account = VIDEO[platform]
    # Planned scene length with 40% in reserve. Libraries round up, so a "10 s" clip often lasts 9.8 s and
    # still has to fit once. `check_lengths` measures the real narration.
    slot = round(1.4 * (account.seconds[0] + 4) / 5, 1)
    end, used, chosen, tried = time.monotonic() + SOURCE_SECONDS, _used(config), [], 0
    parent = assert_in_workspace(folder.parent, config)
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".stock-", dir=parent) as scratch:
        tmp = Path(scratch) / "takes"
        tmp.mkdir()
        for provider in providers:
            if len(chosen) == 5:
                break
            pool = {}
            for query in queries:
                try:
                    for row in _search(config, provider, query, account.landscape):
                        pool.setdefault(row["rights"]["asset_id"], row)
                except image_provider.ImageProviderError as exc:
                    _LOG.warning("stock search failed provider=%s reason=%s", provider, exc)
            pool = [r for r in pool.values() if r["rights"]["source_url"] not in used and r["duration"] >= slot
                    and _says(mark, r["words"]) and not _says(others, r["words"]) and not _says(_UNFIT, r["words"])]
            for row in pool:
                row["scenes"] = min(5, int(row["duration"] // slot))
            owned = {}
            for row in pool:
                owned[row["rights"]["author"]] = owned.get(row["rights"]["author"], 0) + row["scenes"]
            # Few takes by one author look like one animal. Mixed animals are the last choice.
            pool.sort(key=lambda r: (-min(5, owned[r["rights"]["author"]]), r["rights"]["author"], -r["scenes"],
                                     (r["width"] > r["height"]) != account.landscape, min(r["width"], r["height"]) < 720))
            for row in pool:
                _running()
                if len(chosen) == 5 or tried == SOURCE_DOWNLOADS or time.monotonic() >= end:
                    break
                tried += 1
                path = tmp / f"take_{tried}.mp4"
                try:
                    found = _stretches(row, path, slot, 5 - len(chosen), platform, end, name)
                except (image_provider.ImageProviderError, ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
                    _LOG.warning("stock take refused asset=%s reason=%s", row["rights"]["asset_id"],
                                 exc if isinstance(exc, (image_provider.ImageProviderError, ValueError)) else type(exc).__name__)
                    found = []
                if not found:
                    path.unlink(missing_ok=True)
                chosen += found
        if len(chosen) < 5:
            return {}
        atomic_write_text(tmp / "media.json", json.dumps(dict(
            schema_version=SCHEMA, scenes={str(i): row for i, row in enumerate(chosen, 1)}), ensure_ascii=False, indent=2))
        try:
            tmp.rename(folder)     # Fails if an operator's files appeared meanwhile.
        except OSError:
            return {}
    try:
        return load(config, platform, topic)
    except BaseException:
        shutil.rmtree(folder)
        raise


def _search(config, provider, query, landscape):
    """Pixabay asks that the same search is kept for 24 hours. A saved answer holds no key."""
    name = hashlib.sha256(json.dumps([provider, query, landscape]).encode()).hexdigest()[:24] + ".json"
    path = assert_in_workspace(config.workspace_dir / ".stock-search" / name, config)
    try:
        if not path.is_symlink() and 0 <= time.time() - path.stat().st_mtime < 86_400:
            return json.loads(path.read_bytes())
    except (OSError, ValueError):
        pass
    rows = image_provider.search_stock_videos(provider, query, landscape=landscape)
    atomic_write_text(path, json.dumps(rows, ensure_ascii=False))
    return rows


def _running():
    from . import control
    control.check()


def _used(config):
    """Stock takes already shown in another film."""
    seen = set()
    for path in (config.workspace_dir / "scene_media").glob("*/*/media.json"):
        try:
            seen.update(row["rights"].get("source_url") for row in json.loads(path.read_bytes())["scenes"].values())
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return seen


def _stretches(row, path, slot, wanted, platform, end, name):
    """Download one take, prove it is unbroken and cut each stretch exactly as the film will."""
    from PIL import Image

    from .cinema_review import digest
    record = rights("real_video", dict(row["rights"], retrieved_at=datetime.now(timezone.utc).isoformat(timespec="seconds")))
    image_provider.download_stock_video(row, path, seconds=max(1, min(60, end - time.monotonic())))
    width, height, duration, _ = _stream(path)
    if min(width, height) < 360:
        raise ValueError("scene_media_invalid")
    continuity(path)
    place = next((zh for pattern, zh in _PLACES if _says(pattern, row["words"])), "")
    doing = next((zh for _, _, pattern, zh in _ACTIONS if _says(pattern, row["words"])), "的日常活动")
    shows = f"{name}{doing}" + (f"，地点在{place}" if place else "") + "，网络图库实拍"
    shape = (1920, 1080) if VIDEO[platform].landscape else (1080, 1920)
    found, sha = [], digest(path)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        plate = Path(tmp) / "plate.png"
        Image.new("RGB", shape, "#808080").save(plate)
        for n in range(int(duration // slot)):
            if len(found) == wanted or time.monotonic() >= end:
                break
            item = dict(evidence_kind=LIVE, start_s=round(n * slot, 3), duration_s=duration, source_sha256=sha, asset_kind="real_video")
            fits = []
            for framing in framings.FRAMINGS:
                try:
                    prepare(Path(tmp), [dict(media_file=str(path), duration_s=slot, board=dict(media=dict(item, framing=framing)))],
                            dict(width=shape[0], height=shape[1]), dict(pacing="steady"), [plate])
                    fits.append(framing)
                except ValueError:
                    continue     # Too still when cut this way. Another framing or stretch may move enough.
            if fits:
                found.append(dict(evidence_kind=LIVE, asset_kind="real_video", file=path.name, start_s=item["start_s"],
                                  shows=shows, rights=record, framings=fits, optional=True))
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
    return list(picture.size)


def note(media):
    """What the writer must describe. Only the operator's own short description goes in."""
    return "\n".join(f"Scene {n} shows this real picture: {row['shows']}" + (
        LISTED_NOTE if row.get("optional") and n > 1 else "")
        for n, row in sorted(media.items()))


def attach(story, platform, media, recipe=None):
    """Give every scene an explicit kind of evidence and framing, sealed with the director's digest."""
    from . import director
    from .visual_sync import DEMO
    if set(media) - {s["scene"] for s in story["scenes"]}:
        raise ValueError("scene_media_invalid")
    size = (1920, 1080) if VIDEO[platform].landscape else (1080, 1920)
    shown = framings.plan([s for s in story["scenes"] if s.get("board")], media, recipe or {}, size)
    for scene in story["scenes"]:
        if not scene.get("board"):
            continue
        item = media.get(scene["scene"]) if shown.get(scene["scene"]) else None
        if item and scene["i2v"]:
            raise ValueError("scene_media_conflict")
        if item:
            scene["media_file"] = item["path"]
            scene["board"]["media"] = dict({k: v for k, v in item.items() if k not in ("path", "framings", "optional")},
                                           framing=shown[scene["scene"]])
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


def aperture(width, height, framing=None):
    """Left, top, width and height of the picture window. The renderer composes the scene around this."""
    return framings.window(width, height, framing)


def picture_window(scene, width, height):
    return aperture(width, height, scene["board"]["media"].get("framing"))


def check_lengths(scenes):
    """Compare footage with the real narration, before covers and pictures are bought."""
    shown = []
    for scene in scenes:
        if not scene.get("media_file"):
            continue
        item = scene["board"]["media"]
        if item["evidence_kind"] == ART:
            continue
        need = scene["duration_s"] - scene.get("outro_duration_s", 0)
        # A live observation is never frozen. A recording may hold its final result briefly.
        if item["duration_s"] - item["start_s"] < need - (0 if item["evidence_kind"] == LIVE else 3):
            raise ValueError("scene_media_too_short")
        first, last = item["start_s"], item["start_s"] + need
        if any(sha == item["source_sha256"] and first < b and a < last for sha, a, b in shown):
            raise ValueError("scene_media_repeated")
        shown.append((item["source_sha256"], first, last))


def prepare(root, scenes, spec, recipe, plates):
    """Cut each supplied asset to its scene and framing, over the film's own background."""
    from .cinema_render import FPS, motion_seconds
    from .cinema_review import digest
    from .visual_sync import _cadence

    width, height = spec["width"], spec["height"]
    check_lengths(scenes)
    for i, scene in enumerate(scenes):
        if not scene.get("media_file"):
            continue
        plate = plates[i]
        x, y, w, h = picture_window(scene, width, height)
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
            need = scene["duration_s"] - scene.get("outro_duration_s", 0)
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
                 # A header in whole milliseconds misstates some lengths, and the editing draft then refuses them.
                 "-movie_timescale", str(1000 * FPS), "-threads:v", "3", str(dest)]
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
    if evidence == WAN and "source_sha256" not in media:
        return not demo
    if "source_sha256" not in media:       # A story still from the picture routes.
        return not demo and evidence == ART and (asset != "real_photo" or bool(rights(asset, media["rights"])))
    if (not re.fullmatch("[a-f0-9]{64}", media["source_sha256"]) or provider != asset or not demo
            or not rights(asset, media["rights"])):
        return False
    # Older films carry no framing. A present one must be known, and nothing may be written over an interface.
    if "framing" in media and (media["framing"] not in framings.FRAMINGS
                               or evidence == SCREEN and media["framing"] == framings.FULL):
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
