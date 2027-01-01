"""Frame-accurate timed subtitles, transparent Remotion overlays, FFmpeg motion and stereo ducking."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from .accounts import VIDEO
from .cinema_script import ACCOUNTS
from .comfy_client import WAN_FPS, WAN_FRAMES
from .gates import AIComplianceGate, PlatformComplianceGate, WECHAT_ECOSYSTEM_CTA, WECHAT_ECOSYSTEM_TEXT
from .recipes import (
    BACKDROP_MODES,
    CAMERA_STYLES,
    CAPTION_THEMES,
    LIGHTING_MOODS,
    MOTION_STYLES,
    NARRATIVE_ARCS,
    PLATFORM_SKIN_POOLS,
    TEMPLATES,
    TONE_STYLES,
    VISUAL_MEDIUMS,
    VISUAL_SKINS,
    resolve_recipe,
)

from ..video_recipe import platform_safe_zone
from .runtime import atomic_write_text

_GLYPH_SAFE_MAP = str.maketrans({"✓": "√", "✔": "√", "−": "-", "→": "->", "←": "<-"})


def sanitize_glyphs(text: str) -> str:
    """Replace rare punctuation glyphs that may render as tofu boxes on minimal Linux fonts."""
    return str(text or "").translate(_GLYPH_SAFE_MAP)

FPS = 24
# The last sample starts at 3 s, but its display interval ends at 49/16 s.
# Match fps=24:round=up for both the sample and the exclusive window end.
_ACTION_TAIL = math.ceil((WAN_FRAMES - 1) * FPS / WAN_FPS)
_ACTION_FRAMES = math.ceil(WAN_FRAMES * FPS / WAN_FPS)
OUTRO_SECONDS = 2.75
QR_SIDE = 640
_MOVES = ("push_in", "pan_right", "pull_out", "pan_left", "drift_up", "push_in")
_CUTS = {"fade", "fadegrays", "dissolve", "wipeleft", "wipeup", "slideleft", "smoothleft", "zoomin", "smoothright", "slideright"}
_PACE = {"fast": (.25, .22), "steady": (.5, .17), "gentle": (.75, .14)}


def remotion_complete(result):
    """The generic FFmpeg overlay is useful for preview but never fulfills a selected layout."""
    return result.get("renderer") == "remotion+ffmpeg" and result.get("fallback_reason") == ""


def validate_recipe(recipe, spec):
    """Only known layout IDs, whitelisted director presets, and filter names may reach Chromium and FFmpeg."""
    if not isinstance(recipe, dict):
        raise ValueError("invalid_visual_recipe")
    try:
        cuts, moves = recipe["transitions"], recipe["camera_moves"]
    except KeyError:
        raise ValueError("invalid_visual_recipe") from None
    if any(not isinstance(seq, list) or len(seq) > 12 or any(not isinstance(v, str) for v in seq) for seq in (cuts, moves)):
        raise ValueError("invalid_visual_recipe")
    platform = spec["platform"]
    if (recipe.get("template_id") != TEMPLATES.get(platform) or recipe.get("pacing") not in _PACE
            or recipe.get("highlight") not in {"word", "phrase", "number"}
            or recipe.get("bgm_mood") != spec["bgm"] or not str(recipe.get("reason") or "").strip()
            or not re.fullmatch(r"#[0-9a-fA-F]{6}", str(recipe.get("accent") or ""))
            or not isinstance(cuts, list) or len(set(cuts[:3])) < 3 or not set(cuts) <= _CUTS
            or not isinstance(moves, list) or len(set(moves)) < 3 or not set(moves) <= set(_MOVES)):
        raise ValueError("invalid_visual_recipe")
    if "visual_skin" in recipe:
        skin = recipe["visual_skin"]
        if not isinstance(skin, str) or skin not in VISUAL_SKINS or skin not in PLATFORM_SKIN_POOLS.get(platform, ()):
            raise ValueError("invalid_visual_recipe")
    for field in ("spatial_layout", "partner_layout"):
        if field in recipe and recipe[field] not in VIDEO[platform].layouts:
            raise ValueError("invalid_visual_recipe")
    for field, allowed in (
        ("caption_theme", CAPTION_THEMES),
        ("motion_style", MOTION_STYLES),
        ("primary_medium", VISUAL_MEDIUMS),
        ("backdrop_mode", BACKDROP_MODES),
        ("narrative_arc", NARRATIVE_ARCS),
        ("tone_style", TONE_STYLES),
        ("lighting_mood", LIGHTING_MOODS),
        ("camera_style", CAMERA_STYLES),
    ):
        if field in recipe:
            val = recipe[field]
            if not isinstance(val, str) or val not in allowed:
                raise ValueError("invalid_visual_recipe")
    for list_field in ("bgm_avoid_ids", "avoided_recent_skins", "recent_openings"):
        if list_field in recipe:
            items = recipe[list_field]
            if not isinstance(items, list) or len(items) > 400 or any(
                    not isinstance(x, str) or not re.fullmatch(r"[\w.:\-]{1,128}", x) for x in items):
                raise ValueError("invalid_visual_recipe")
    if "director_preset_id" in recipe and recipe["director_preset_id"] != ":".join(
            (platform, str(recipe.get("visual_skin")), str(recipe.get("narrative_arc")))):
        raise ValueError("invalid_visual_recipe")


def _karaoke(phrase, start, end, offsets, offset, speech_start, english):
    """Retain punctuation and line breaks. Use word marks when aligned, then interpolate within gaps."""
    pattern = r"[a-zA-Z0-9]+(?:['’\-][a-zA-Z0-9]+)*" if english else r"[a-zA-Z0-9]+|[\u3400-\u9fff]{1,2}"
    spans = list(re.finditer(pattern, phrase))
    if offsets and not english:
        # Split CJK groups on real word starts, even when the boundary is
        # inside a fixed-width pair. Punctuation still belongs to the phrase.
        spans = list(re.finditer(r"[a-zA-Z0-9]+|[\u3400-\u9fff]", phrase))
    if not spans:
        return [dict(leading="", word=phrase, tail="", start=start)]
    tokens, anchors = [], {0: start, len(spans): end}
    for i, match in enumerate(spans):
        boundary = spans[i+1].start() if i+1 < len(spans) else len(phrase)
        tokens.append(dict(leading=phrase[:match.start()] if not i else "", word=match.group(),
                           tail=phrase[match.end():boundary]))
        if i and offset in offsets:
            stamp = speech_start + offsets[offset]
            if max(anchors[j] for j in anchors if j < i) < stamp < end:
                anchors[i] = stamp
        offset += len(re.sub(r"\W+", "", match.group()))
    markers = sorted(anchors)
    for a, b in zip(markers, markers[1:]):
        for i in range(a, b):
            tokens[i]["start"] = anchors[a] + (anchors[b] - anchors[a]) * (i - a) / (b - a)
    if offsets and not english:
        # Keep each timed Chinese word highlighted as one unit, without
        # combining across punctuation or a wrapped subtitle line.
        groups = []
        for i, current in enumerate(tokens):
            if i not in anchors and not groups[-1]["tail"]:
                groups[-1]["word"] += current["word"]
                groups[-1]["tail"] = current["tail"]
            else:
                groups.append(current)
        return groups
    return tokens


def _beats(tokens, end):
    """Split long captions at word boundaries, preferring balanced phrase lengths."""
    first = tokens[0]["start"]
    if end - first > 3.5 and len(tokens) > 1:
        mid = (first + end) / 2
        def distance(i):
            punctuation = tokens[i-1]["tail"].strip()
            return abs(tokens[i]["start"] - mid) - (.35 if punctuation else 0)
        split = min(range(1, len(tokens)), key=distance)
        yield from _beats(tokens[:split], tokens[split]["start"])
        yield from _beats(tokens[split:], end)
        return
    text = "".join(t["leading"] + t["word"] + t["tail"] for t in tokens).strip()
    yield dict(text=text, start=first, end=end, tokens=tokens)


def split_caption(text: str, english: bool, wide: bool) -> list[str]:
    """Caption changes follow phrases and whole words, with at most two lines per beat."""
    if not english:
        # Prefer real punctuation to character counts. Never wrap across a sentence boundary.
        phrases = re.findall(r"[^，。！？；：,!?;:]+[，。！？；：,!?;:]*", text)
        if phrases and "".join(phrases) == text:
            lines = []
            for raw in phrases:
                part = raw.strip()
                if not part:
                    continue
                if lines and len(lines[-1]) <= 4 and len(lines[-1]+part) <= 12 and lines[-1][-1] not in "。！？!?":
                    lines[-1] += part
                elif len(part) <= (21 if wide else 12):
                    lines.append(part)
                else:
                    mid = len(part)//2
                    options = [j for j in range(4, len(part)-3) if part[j:j+1] in "让再把从和用按给在或最去到还那你" or part[j-1] in "、的"]
                    cut = min(options, key=lambda j: abs(mid-j), default=mid)
                    if max(cut,len(part)-cut) > 12:
                        break
                    lines.append(part[:cut]+"\n"+part[cut:])
            else:
                if lines:
                    return lines
    units = text.split() if english else re.findall(r"[a-zA-Z0-9_]+|[^\s]", text)
    limit = 20 if english else (21 if wide else 11)
    lines, line = [], ""
    for word in units:
        phrase_end = bool(line and line[-1] in "。！？.?！!,，；;：:")
        if line and word not in "。？！：；，、”）" and (
            len(line) + len(word) + int(english) > limit or (phrase_end and len(line) >= limit / 2)
        ):
            lines.append(line)
            line = ""
        line += (" " if line and english else "") + word
    if line:
        lines.append(line)
    captions = []
    while lines:
        chunk = lines.pop(0)
        if lines and (english or not wide) and chunk[-1] not in "。！？.!?":
            chunk += "\n" + lines.pop(0)
        captions.append(chunk)
    return captions


def timeline(spec, scenes, voice_cues, platform, *, recipe=None):
    recipe = resolve_recipe(None, platform) if recipe is None else recipe
    validate_recipe(recipe, spec)
    moves = recipe["camera_moves"]
    if len(voice_cues) != len(scenes) or not all(c["duration_s"] > 0 for c in voice_cues):
        raise ValueError("missing_voice_timing")
    english = spec["language"] == "en"
    raw = sum(c["duration_s"] for c in voice_cues)
    lead = 0.45 if platform == "tiktok" else 0.70
    gap = {"fast": .25, "steady": .4, "gentle": .5}[recipe["pacing"]]
    tail = 1.1 + (OUTRO_SECONDS if platform == "shipinhao" else 0)
    silence = lead + gap * (len(scenes) - 1) + tail
    target = max(spec["min_seconds"] + 0.8, min(raw + silence, spec["max_seconds"] - 0.8))
    speed = raw / (target - silence)
    if not 0.82 <= speed <= 1.24:
        raise ValueError("speech_duration_out_of_range")
    # A short narration may leave less than one action. Keep the planned shots out of
    # incoming transitions and reserve every decoded frame before GPU admission.
    action = {i for i, scene in enumerate(scenes) if scene.get("i2v")}
    from .motion_review import planned_indices
    if action and action != planned_indices(platform, scenes):
        raise ValueError("motion_plan_incomplete")
    minimums = {i: (_ACTION_FRAMES / FPS + (_PACE[recipe["pacing"]][0] if i else 0)) for i in action}

    def length_at(rate):
        return sum(max(minimums.get(i, 0), cue["duration_s"] / rate
                       + (0 if i else lead) + (tail if i == len(scenes)-1 else gap))
                   for i, cue in enumerate(voice_cues))

    if length_at(speed) > spec["max_seconds"] - .8:
        lo, hi = speed, 1.24
        if length_at(hi) > spec["max_seconds"] - .8 + 1e-6:
            raise ValueError("speech_duration_out_of_range")
        for _ in range(20):
            mid = (lo + hi) / 2
            if length_at(mid) > spec["max_seconds"] - .8:
                lo = mid
            else:
                hi = mid
        speed = hi
    captions, cursor = [], 0
    for i, (scene, cue) in enumerate(zip(scenes, voice_cues)):
        start = cursor + (lead if not i else 0)
        length = cue["duration_s"] / speed
        stop = start + length
        end = math.ceil((stop + (tail if i == len(scenes)-1 else gap)) * FPS) / FPS
        if i in minimums:
            end = max(end, round((cursor + minimums[i]) * FPS) / FPS)
        if platform == "shipinhao" and i == len(scenes) - 1:
            # Both 12 fps graphics and the 24 fps master switch on the same exact frame.
            end = math.ceil(end * 12) / 12
            scene["outro_duration_s"] = OUTRO_SECONDS
        scene.update(start_s=cursor, end_s=end, duration_s=end - cursor, speech_start=start,
                     speech_end=stop, movement=moves[i % len(moves)], speed=speed)
        if i in minimums:
            scene["motion_window"] = motion_window(scene, recipe, i)
        phrases = split_caption(scene["narration"], english, spec["width"] > spec["height"])
        weights = [max(1, len(re.sub(r"\W+", "", p))) for p in phrases]
        measured = bool(cue.get("words"))
        anchors = cue.get("words") or cue.get("pause_estimates", [])
        words = [(float(t), re.sub(r"\W+", "", word)) for t, word in anchors]
        # Match lexical offsets, otherwise apportion only within this measured utterance.
        aligned = "".join(w for _, w in words).casefold() == re.sub(r"\W+", "", scene["narration"]).casefold()
        offsets, n = {}, 0
        for t, word in words:
            if word:
                offsets[n] = t / speed
                n += len(word)
        scene["speech_timing"] = dict(engine=scene.get("voice_engine"), pause_cut_ms=cue.get("pause_cut_ms", 0),
                                      alignment="word" if measured and aligned else "phrase",
                                      word_marks=len(offsets) if measured and aligned else 0)
        if "compilation" in cue:
            scene["speech_timing"].update(cue["compilation"])
            if not aligned:
                scene["speech_timing"]["timing_source"] = "phrase_allocation"
        # A wrapped line may divide a word. Interpolate only between the
        # nearest observed boundaries rather than across the whole sentence.
        boundaries = {**offsets, 0: 0, sum(weights): length} if aligned else {0: 0, sum(weights): length}
        prev = start
        for j, phrase in enumerate(phrases):
            count = sum(weights[:j+1])
            if count in boundaries:
                until = start + boundaries[count]
            else:
                a = max(n for n in boundaries if n < count)
                b = min(n for n in boundaries if n > count)
                until = start + boundaries[a] + (boundaries[b] - boundaries[a]) * (count - a) / (b - a)
            if j == len(phrases) - 1:
                until = stop
            if until <= prev or until > stop + 0.001:
                raise ValueError("invalid_caption_boundaries")
            tokens = _karaoke(phrase, prev, until, offsets if aligned else {}, count-weights[j], start, english)
            captions.extend(_beats(tokens, until))
            prev = until
        cursor = end
    return captions


def _stamp(t, srt=False):
    scale = 1000 if srt else 100
    seconds, sub = divmod(round(t * scale), scale)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02}:{m:02}:{s:02},{sub:03}" if srt else f"{h}:{m:02}:{s:02}.{sub:02}"


def write_subtitles(root, data, enhanced):
    width, height = data["width"], data["height"]
    wide = width > height
    english = data["english"]
    font = "DejaVu Sans" if english else "Noto Sans CJK SC"
    size = 80 if english else 78 if wide else 96
    caption_y = round(height * (0.784 if wide else 0.74))
    events = []
    def add(a, b, text):
        events.append(f"Dialogue: 0,{_stamp(a)},{_stamp(b)},Body,,0,0,0,,{text}\n")

    srt = []
    for i, cue in enumerate(data["cues"], 1):
        start, end, text = cue["start"], cue["end"], sanitize_glyphs(cue["text"])
        srt.append(f"{i}\n{_stamp(start, True)} --> {_stamp(end, True)}\n{text}\n")
        # Keep a single caption compositor. The AI disclosure is always burned on the master.
        if enhanced:
            continue
        label = text.replace("\n", r"\N")
        add(start, end, rf"{{\an5\pos({width//2},{caption_y})\fscx97\fscy97\t(0,120,\fscx100\fscy100)}}{label}")
    last = data["scenes"][-1]["end_s"]
    mark = "AI-assisted visuals & narration" if english else "AI 辅助画面与配音"
    add(0, last, rf"{{\an7\pos({round(width * .08)},{round(height * .014)})\fs33\bord2}}{mark}   /   GB 45438-2025")
    if not enhanced:
        accent = data["accent"].lstrip("#")
        color = f"&H{accent[4:]}{accent[2:4]}{accent[:2]}&"
        x, y = round(width*.08), round(height*.13)
        for s in data["scenes"]:
            a, b = s["start_s"], s["end_s"]
            header = f"{data['brand']}   /   {s['scene']:02}"
            add(a, b, rf"{{\an7\move({x-24},{y},{x},{y},0,350)\fad(140,180)\fs42\c{color}}}{header}")
            headline_clean = sanitize_glyphs(s["headline"])
            fs = min(84, int(width*.84 / max(1, sum(.61 if ord(c)<256 else 1 for c in headline_clean))))
            add(a, b, rf"{{\an7\move({x},{y+94},{x},{y+62},0,280)\fad(230,180)\fs{fs}}}" + headline_clean)
            if s.get("detail"):
                add(a, b, rf"{{\an7\pos({x},{y+176})\fs48\c{color}}}" + sanitize_glyphs(s["detail"]))
    script = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Body,{font},{size},&H00FFFFFF,&H00FFFFFF,&H000E0906,&H70030201,-1,0,0,0,100,100,0,0,1,5,1,5,0,0,0,1
[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    atomic_write_text(root/"overlay.ass", script+"".join(events))
    atomic_write_text(root/"captions.srt", "\n".join(srt))


def render_plates(root, scenes, platform, spec, recipe):
    """Render editable, narration-specific source plates in one short local pass."""
    from .visual_sync import DEMO
    validate_recipe(recipe, spec)
    folder = root / "frames"
    folder.mkdir(exist_ok=True)
    outputs = []
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        scratch = Path(tmp)
        plate_props = dict(plates=True, width=spec["width"], height=spec["height"],
                           frames=len(scenes), scenes=scenes, account=platform,
                           english=spec["language"] == "en", recipe=recipe)
        if recipe.get("visual_skin"):
            plate_props["visual_skin"] = recipe["visual_skin"]
        if recipe.get("caption_theme"):
            plate_props["caption_theme"] = recipe["caption_theme"]
        result, reason = _overlay(scratch, plate_props)
        if not result:
            raise ValueError(reason)
        for scene, source in zip(scenes, sorted(result.parent.glob("*.png")), strict=True):
            dest = folder / f"scene_{scene['scene']:02d}.png"
            if dest.is_symlink() or folder.is_symlink():
                raise ValueError("unsafe_plate")
            shutil.copyfile(source, dest)
            scene["source"] = DEMO
            outputs.append(dest)
    return outputs


# Only one render at a time takes the higher tab count, so parallel requests cannot multiply it.
_WIDE = threading.Lock()


def overlay_workers():
    """Half the usable cores, from 4 to 8 browser tabs. Frames are identical; more than 8 is no faster."""
    return max(4, min(8, len(os.sched_getaffinity(0)) // 2 if hasattr(os, "sched_getaffinity") else 4))


def _overlay(scratch, data):
    package = Path(os.getenv("STUDIO_REMOTION_DIR") or Path(__file__).resolve().parents[2] / "remotion_studio")
    cli = package / "node_modules/.bin/remotion"
    browser = shutil.which("chromium") or shutil.which("google-chrome") or os.getenv("STUDIO_CHROMIUM")
    if not cli.is_file() or not browser:
        return None, "remotion_unavailable"
    props = atomic_write_text(scratch / "props.json", json.dumps(data, ensure_ascii=False))
    dest = scratch / "motion"
    wide = _WIDE.acquire(blocking=False)
    try:
        proc = subprocess.run(
            [str(cli), "render", "index.jsx", "Studio", str(dest), "--sequence", "--image-format=png",
             f"--concurrency={overlay_workers() if wide else 4}", "--log=error", f"--browser-executable={browser}", f"--props={props}"],
            cwd=package, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=max(210, math.ceil(data["frames"] * .45)), check=False,
        )
        if proc.returncode or len(list(dest.glob("*.png"))) != data["frames"]:
            return None, "remotion_incomplete"
        from PIL import Image
        with Image.open(sorted(dest.glob("*.png"))[data["frames"] // 3]) as check:
            if check.size != (data["width"], data["height"] + data.get("caption_band", 0)):
                return None, "overlay_size_invalid"
            if data.get("plates"):
                from PIL import ImageStat
                if max(ImageStat.Stat(check.convert("RGB")).stddev) < 12:
                    return None, "empty_background"
            elif "A" not in check.getbands() or check.getextrema()[3] != (0, 255):
                return None, "overlay_alpha_invalid"
        return dest / "*.png", ""
    except (OSError, subprocess.SubprocessError):
        return None, "remotion_failed"
    finally:
        if wide:
            _WIDE.release()


def master_mix(path):
    """Correct measured integrated loudness on the ducked PCM, retaining headroom for AAC."""
    import wave

    with wave.open(str(path), "rb") as audio:
        frames = audio.getnframes()
    measurement = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-i", str(path), "-af",
         "loudnorm=I=-14:TP=-1.5:LRA=9:print_format=json", "-f", "null", "-"],
        check=True, capture_output=True, timeout=90)
    match = re.search(rb'\{\s*"input_i".*?\}', measurement.stderr, re.S)
    if not match:
        raise ValueError("loudness_unavailable")
    value = float(json.loads(match[0])["input_i"])
    gain = -14.0 - value
    if not math.isfinite(gain) or abs(gain) > 6:
        raise ValueError("invalid_master_gain")
    filters = (f"volume={gain:.4f}dB,aresample=176400,alimiter=limit=0.82:level=0:latency=1,"
               f"aresample=44100,apad,atrim=end_sample={frames}")
    adjusted = path.with_suffix(".master.wav")
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(path), "-af", filters,
                    "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", str(adjusted)],
                   check=True, capture_output=True, timeout=100)
    with wave.open(str(adjusted), "rb") as audio:
        if audio.getnframes() != frames:
            raise ValueError("master_timing_changed")
    os.replace(adjusted, path)
    return dict(before_lufs=value, applied_db=round(gain, 4))


def _mix(scenes, speech, music, scratch):
    args = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y"]
    filters = []
    for i, (s, path) in enumerate(zip(scenes, speech)):
        args.extend(["-threads", "1", "-i", str(path)])
        samples = round(s["end_s"] * 44100) - round(s["start_s"] * 44100)
        delay = round((s["speech_start"] - s["start_s"]) * 44100)
        filters.append(
            f"[{i}:a]aresample=44100,aformat=channel_layouts=stereo,atempo={s['speed']:.8f},"
            f"adelay={delay}S:all=1,apad,atrim=end_sample={samples},asetpts=N/SR/TB[voice{i}]"
        )
    n = len(scenes)
    total = round(scenes[-1]["end_s"] * 44100)
    fade_out = scenes[-1].get("outro_duration_s", .85)
    has_music = bool(music and Path(str(music)).is_file())
    if has_music:
        args.extend(["-threads", "1", "-stream_loop", "-1", "-i", str(music)])
    from .voice import transition_track
    ui = transition_track(scenes, scratch / "ui.wav", total)
    args.extend(["-threads", "1", "-i", str(scratch / "ui.wav")])
    voices = "".join(f"[voice{i}]" for i in range(n))
    if has_music:
        filters += [
            f"{voices}concat=n={n}:v=0:a=1,loudnorm=I=-16:TP=-2:LRA=9,aresample=44100,"
            f"apad,atrim=end_sample={total},asetpts=N/SR/TB,asplit=3[voice][key][voice_check]",
            f"[{n}:a]aresample=44100,aformat=channel_layouts=stereo,atrim=end_sample={total},asetpts=N/SR/TB,"
            f"loudnorm=I=-23:TP=-4:LRA=8,aresample=44100,afade=t=in:d=0.35,"
            f"afade=t=out:st={total/44100-fade_out:.4f}:d={fade_out},apad,atrim=end_sample={total},asetpts=N/SR/TB[bed]",
            "[bed][key]sidechaincompress=threshold=0.022:ratio=7:attack=10:release=350:link=maximum,"
            "asplit=2[ducked][music_check]",
            f"[voice][ducked][{n+1}:a]amix=inputs=3:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=9,"
            f"aresample=44100,apad,atrim=end_sample={total},asetpts=N/SR/TB[mix]",
        ]
        channels = ("mix", "voice_check", "music_check")
    else:
        filters += [
            f"{voices}concat=n={n}:v=0:a=1,loudnorm=I=-16:TP=-2:LRA=9,aresample=44100,"
            f"apad,atrim=end_sample={total},asetpts=N/SR/TB,asplit=2[voice][voice_check]",
            f"[voice][{n}:a]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=9,"
            f"aresample=44100,apad,atrim=end_sample={total},asetpts=N/SR/TB[mix]",
        ]
        channels = ("mix", "voice_check")
    args += ["-filter_complex_threads", "2", "-filter_complex", ";".join(filters)]
    for channel in channels:
        args += ["-map", f"[{channel}]", "-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2", str(scratch/f"{channel}.wav")]
    if subprocess.run(args, capture_output=True, timeout=120, check=False).returncode:
        raise RuntimeError("audio_mix_failed")
    # Measure the actual isolated outputs, not the requested filter settings.
    import wave
    import numpy as np
    levels = {}
    stems = ("voice_check", "music_check") if has_music else ("voice_check",)
    for stem in stems:
        with wave.open(str(scratch/f"{stem}.wav"), "rb") as wav:
            signal = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").reshape(-1, 2)
        values = []
        for s in scenes:
            samples = signal[round(s["speech_start"]*44100):round(s["speech_end"]*44100)].astype("float32")
            if not samples.size:
                raise ValueError("empty_stem")
            values.append(round(20 * math.log10(max(1e-8, float(np.sqrt((samples**2).mean())) / 32768)), 2))
        levels[stem] = values
    if min(levels["voice_check"]) < -40 or (has_music and min(levels["music_check"]) < -65):
        raise ValueError("inaudible_stem")
    levels["mastering"] = master_mix(scratch / "mix.wav")
    levels["sidechaincompress"] = has_music
    levels["voice_only"] = not has_music
    levels["ui_sfx"] = ui
    levels["speech"] = [s.get("speech_timing", {}) for s in scenes]
    return levels


def _outro(account, scenes, qr_file):
    if account != "shipinhao":
        return None
    start = scenes[-1]["end_s"] - OUTRO_SECONDS
    if start < scenes[-1]["speech_end"] or scenes[-1].get("outro_duration_s") != OUTRO_SECONDS:
        raise ValueError("outro_timing")
    has_qr = bool(qr_file and qr_file.is_file())
    text = (WECHAT_ECOSYSTEM_CTA if has_qr else WECHAT_ECOSYSTEM_TEXT)[account]
    if not PlatformComplianceGate().audit(text, platform=account, ecosystem_cta=True).passed:
        raise ValueError("outro_copy_not_allowed")
    return dict(start=start, side=QR_SIDE if has_qr else 0, text=text)


def official_qr(qr_file):
    """Only the configured original is eligible. No URL, path or QR bytes go into browser props."""
    from PIL import Image, ImageStat

    if qr_file.is_symlink() or qr_file.stat().st_size > 4_000_000:
        raise ValueError("invalid_qr_file")
    with Image.open(qr_file, formats=("JPEG", "PNG")) as image:
        if image.width != image.height or not 320 <= image.width <= 4096:
            raise ValueError("invalid_qr_dimensions")
        if ImageStat.Stat(image.convert("L")).stddev[0] < 32:
            raise ValueError("invalid_qr_contrast")
        return image.convert("RGB").resize((QR_SIDE, QR_SIDE), Image.Resampling.NEAREST)


def _seal_outro(pattern, outro, qr_file, band=0):
    """Keep the full PNG sequence RGBA. An opaque RGB outro would reset FFmpeg's filter graph."""
    from io import BytesIO
    from PIL import Image

    frames = sorted(pattern.parent.glob(pattern.name))[round(outro["start"] * 12):]
    if len(frames) != round(OUTRO_SECONDS * 12):
        raise ValueError("incomplete_outro")
    with Image.open(frames[-1]) as original:
        card = original.convert("RGBA")
    h = card.height - band
    if card.crop((0, 0, card.width, h)).getextrema()[3] != (255, 255):
        raise ValueError("transparent_outro")
    if outro["side"]:
        qr = official_qr(qr_file)
        card.paste(qr, ((card.width - QR_SIDE)//2, (h - QR_SIDE)//2))
    # The end card is a still. Decode once and repeat identically, without browser access to the source.
    encoded = BytesIO()
    card.save(encoded, "PNG", compress_level=1)
    for file in frames:
        file.write_bytes(encoded.getvalue())


# Reframe the demonstration inside its own aperture. Never dim all seven media alike.
_GRADES = {
    "douyin_ai": "eq=contrast=1.12:saturation=1.12,colorbalance=bs=.06:gs=.025,vignette=PI/6",
    "douyin_pet": "eq=brightness=.035:saturation=1.025,colorbalance=rs=.045:bs=-.03,"
                  "crop=1080:920:0:500,pad=1080:1920:0:290:color=0xF8E8CF",
    "shipinhao": "eq=brightness=.035:saturation=.9,crop=1080:688:0:616,pad=1080:1920:0:284:color=0xF7F3E9",
    "kuaishou": "eq=contrast=1.08:saturation=1.32,colorbalance=rs=.04",
    "bilibili": "eq=contrast=1.04:saturation=1.1,scale=1168:657,pad=1920:1080:630:162:color=0x091C2E",
    "youtube_shorts": "eq=brightness=.025:saturation=.93,colorbalance=gs=.012:bs=.015",
    "tiktok": "eq=contrast=1.1:saturation=1.2,colorbalance=rs=.04:bs=.045",
}


def motion_seconds(scenes, recipe, index):
    """Editable scene length including cut handles, never the number of Wan requests."""
    scene = scenes[index]
    fade = _PACE[recipe["pacing"]][0] if index+1 < len(scenes) else 0
    seconds = scene["duration_s"] - scene.get("outro_duration_s", 0) + fade
    if not 0 < seconds <= 120:
        raise ValueError("invalid_motion_duration")
    return round(seconds * FPS) / FPS


def motion_window(scene, recipe, index):
    """Place the complete action inside the visible scene, leaving xfade handles outside."""
    first = round(_PACE[recipe["pacing"]][0] * FPS) if index else 0
    last = round((scene["duration_s"] - scene.get("outro_duration_s", 0)) * FPS) - _ACTION_FRAMES
    if last < first:
        raise ValueError("motion_coverage")
    offset = first
    cue = scene.get("anchor")
    if index and cue and cue in scene["narration"]:
        centre = (scene["narration"].index(cue) + len(cue)/2) / len(scene["narration"])
        local = scene["speech_start"] - scene["start_s"] + centre * (scene["speech_end"] - scene["speech_start"])
        offset = max(first, min(last, round(local * FPS - _ACTION_FRAMES/2)))
    return {"start_frame": offset, "frames": _ACTION_FRAMES, "fps": FPS,
            "tail_frame": offset + _ACTION_TAIL}


def _fit_action(width, height):
    return (f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={width}:{height}:(iw-ow)/2:(ih-oh)/2,setsar=1,format=yuv420p")


def _join_motion(paths, seconds, width, height, dest, *, offset=0):
    """Conform one reviewed source to the master. Extra narration uses separate detail pans."""
    frames = round(seconds * FPS)
    after = frames - offset - _ACTION_FRAMES
    if len(paths) != 1 or offset < 0 or after < 0:
        raise ValueError("motion_coverage")
    args = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-xerror",
            "-protocol_whitelist", "file", "-f", "mov", "-threads", "1", "-i", str(paths[0])]
    # The optional lead and detail are stills from the inspected first/last frames,
    # never loops, slowed-down clips or additional actions. All type is drawn later.
    tracks = []
    if offset:
        tracks.append(("lead", f"trim=end_frame=1,setpts=PTS-STARTPTS,"
                       f"zoompan=z='1+0.06*(1-on/{max(1, offset-1)})':x='iw/2-iw/zoom/2':"
                       f"y='ih/2-ih/zoom/2':d={offset}:s={width}x{height}:fps={FPS}"))
    tracks.append(("action", f"setpts=PTS-STARTPTS,fps={FPS}:round=up"))
    if after:
        tracks.append(("detail", f"trim=start_frame={WAN_FRAMES-1}:end_frame={WAN_FRAMES},setpts=PTS-STARTPTS,"
                       f"zoompan=z='1+0.10*on/{after}':x='iw/2-iw/zoom/2':"
                       f"y='ih/2-ih/zoom/2':d={after}:s={width}x{height}:fps={FPS}"))
    branches = "".join(f"[{name}]" for name, _ in tracks)
    filters = [f"[0:v]{_fit_action(width, height)},split={len(tracks)}{branches}"]
    filters += [f"[{name}]{graph},setsar=1[{name}_out]" for name, graph in tracks]
    labels = "".join(f"[{name}_out]" for name, _ in tracks)
    filters.append(f"{labels}concat=n={len(tracks)}:v=1:a=0[out]")
    args.extend(["-filter_complex_threads", "2", "-filter_complex", ";".join(filters), "-map", "[out]",
                 "-an", "-c:v", "libx264", "-crf", "15", "-preset", "veryfast", "-threads:v", "3",
                 "-r", str(FPS), str(dest)])
    subprocess.run(args, check=True, capture_output=True, timeout=240)
    measured = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                               "stream=nb_frames", "-of", "csv=p=0", str(dest)],
                              check=True, capture_output=True, timeout=20)
    if int(measured.stdout) != frames:
        raise ValueError("motion_coverage")


def _prepare_motion(root, scenes, spec, recipe):
    from .motion_review import approved_clips, motion_indices

    used = set()
    for i in sorted(motion_indices(spec["platform"], scenes)):
        scene = scenes[i]
        paths = approved_clips(root, scene, spec["width"] > spec["height"])
        dest = root / "motion" / f"edit_{i+1:02d}.mp4"
        if dest.is_symlink() or dest in paths:
            raise ValueError("motion_edit_path")
        for j, (src, proof) in enumerate(zip(paths, scene["motion_reviews"], strict=True)):
            if proof["sha256"] in used:
                raise ValueError("duplicate_action_clip")
            used.add(proof["sha256"])
            evidence = root / "evidence" / f"shot_{i+1:02d}_{j+1:02d}.triptych.png"
            if evidence.parent.is_symlink() or evidence.is_symlink():
                raise ValueError("motion_evidence_path")
            evidence.parent.mkdir(exist_ok=True)
            shutil.copyfile(src.with_suffix(".triptych.png"), evidence)
        window = motion_window(scene, recipe, i)
        if window != scene.get("motion_window", window):
            raise ValueError("motion_window_changed")
        scene["motion_window"] = window
        _join_motion(paths, motion_seconds(scenes, recipe, i), spec["width"], spec["height"], dest,
                     offset=window["start_frame"])
        scene["motion_edit"] = str(dest)


def _picture(inputs, scenes, transitions, data, enhanced, root, scratch, target):
    width, height = data["width"], data["height"]
    args = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
    filters = []
    fade, zoom = _PACE[data["recipe"]["pacing"]]
    # Keep each xfade on integer frame ticks. A 24 fps boundary rounded to
    # microseconds can miss the next transition and delay the 12 fps QR layer.
    for i, (scene, src) in enumerate(zip(scenes, inputs)):
        if scene.get("motion_edit") or scene.get("media_edit"):
            args += ["-threads", "1", "-i", scene.get("motion_edit") or scene["media_edit"]]
            filters.append(f"[{i}:v]format=yuv444p,setsar=1,settb=1/{FPS},setpts=PTS-STARTPTS[v{i}]")
            continue
        args += ["-threads", "1", "-i", str(src)]
        frames = round((scene["duration_s"] + (fade if i+1 < len(inputs) else 0)) * FPS)
        p = f"on/{frames}"
        z, x, y = {
            "push_in": (f"1+{zoom}*{p}", "0.5", "0.5"),
            "pull_out": (f"1+{zoom}*(1-{p})", "0.5", "0.5"),
            "pan_right": (str(1+zoom), p, "0.5"),
            "pan_left": (str(1+zoom), f"1-{p}", "0.5"),
            "drift_up": (str(1+zoom), "0.5", f"1-{p}"),
        }[scene["movement"]]
        filters.append(
            f"[{i}:v]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
            f"format=yuv444p,zoompan=z='{z}':x='(iw-iw/zoom)*({x})':y='(ih-ih/zoom)*({y})':"
            f"d={frames}:s={width}x{height}:fps={FPS},setsar=1,settb=1/{FPS},setpts=PTS-STARTPTS[v{i}]"
        )
    prev = "v0"
    for i, transition in enumerate(transitions, 1):
        filters.append(f"[{prev}][v{i}]xfade=transition={transition}:duration={fade}:offset={scenes[i]['start_s']:.6f}[m{i}]")
        prev = f"m{i}"
    n = len(inputs)
    args += ["-i", str(scratch / "mix.wav")]
    grade = "null" if all(s.get("board", {}).get("route") == "remotion_demo" for s in scenes) else _GRADES[data["account"]]
    filters.append(f"[{prev}]{grade}[base]")
    prev = "base"
    band = data.get("caption_band", 0) if enhanced else 0
    if enhanced:
        args.extend(["-threads", "1", "-framerate", "12", "-pattern_type", "glob", "-i", str(enhanced)])
        # A single browser pass produces two independent transparent layers.
        # The bottom strip contains only the live karaoke graphics. It never
        # enters the editable video. Both outputs share the AI disclosure.
        layer = f"{n+1}:v"
        if band:
            filters += [f"[{layer}]split[board][strip]", f"[board]crop={width}:{height}:0:0[ink]",
                        f"[strip]crop={width}:{band}:0:{height}[karaoke]"]
            layer = "ink"
        filters.append(f"[base][{layer}]overlay=eof_action=repeat[enhanced]")
        from .presenter import composite
        prev = composite(args, filters, data, scratch, n+2, "enhanced")
    if band:
        y = caption_origin(height, width, band)
        filters += [f"[{prev}]ass=overlay.ass,format=yuv420p,split[clean][content]",
                    f"[content][karaoke]overlay=y={y}:eof_action=repeat,format=yuv420p[final]"]
    else:
        filters.append(f"[{prev}]ass=overlay.ass,format=yuv420p[final]")
    args += ["-filter_complex_threads", "3", "-filter_complex", ";".join(filters),
             "-map", "[final]", "-map", f"{n}:a", "-c:v", "libx264", "-threads:v", "4",
             "-preset", "veryfast", "-crf", "18", "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k",
             *AIComplianceGate.preserve_metadata_ffmpeg_args(ai_tag="AI-Assisted visuals and narration (GB 45438-2025)"),
             str(target)]
    if band:
        args += ["-map", "[clean]", "-an", "-c:v", "libx264", "-threads:v", "3",
                 "-preset", "veryfast", "-crf", "16",
                 *AIComplianceGate.preserve_metadata_ffmpeg_args(ai_tag="AI-Assisted visuals (GB 45438-2025)"),
                 str(scratch / "clean.mp4")]
    return subprocess.run(args, cwd=root, capture_output=True, timeout=480, check=False).returncode == 0


def caption_origin(height, width, band):
    return 2 * round(((.81 if width > height else .755) * height - band / 2) / 2)


def caption_band(width, height):
    return 312 if width > height else 372


def render(root, spec, account, scenes, inputs, speech, music, cues, *, recipe=None, qr_file=None, presenter_config=None, adaptive_blocks=None):
    recipe = resolve_recipe(None, account) if recipe is None else recipe
    validate_recipe(recipe, spec)
    if account != spec["platform"]:
        raise ValueError("platform_layout_mismatch")
    # Experimental, opt-in overlays. The registry is the only source of safe-zone geometry.
    blocks = adaptive_blocks if adaptive_blocks is not None else recipe.get("adaptive_blocks")
    blocks = blocks if isinstance(blocks, dict) else None
    safe_zone = platform_safe_zone(account) if blocks else None
    if blocks and not safe_zone:
        raise ValueError("adaptive_blocks_unsupported_platform")
    wide = spec["width"] > spec["height"]
    dest = root / ("feature_16x9.mp4" if wide else "short_9x16.mp4")
    frames = math.ceil(scenes[-1]["end_s"] * 12)
    english = spec["language"] == "en"
    # An existing edit may only have sentence-level cues.
    cues = [cue if cue.get("tokens") else dict(cue, tokens=_karaoke(
        cue["text"], cue["start"], cue["end"], {}, 0, cue["start"], english)) for cue in cues]
    moves = recipe["camera_moves"]
    for i, scene in enumerate(scenes):
        scene["movement"] = moves[i % len(moves)]
    transitions = recipe["transitions"]
    transitions = [transitions[i % len(transitions)] for i in range(len(scenes)-1)]
    _prepare_motion(root, scenes, spec, recipe)
    from . import scene_media
    scene_media.prepare(root, scenes, spec, recipe, inputs)
    overlay_scenes = [{k: v for k, v in scene.items() if not k.startswith(("motion_", "media_"))} for scene in scenes]
    recipe_backdrop = str(recipe.get("backdrop_mode") or "solid_atmosphere")
    scrim_requested = recipe_backdrop in ("photo_scrim", "motion_broll", "gpu_wan22_hero")
    in_list = list(inputs or ())
    any_scene_media = False
    for idx, (scene, shown) in enumerate(zip(scenes, overlay_scenes)):
        if "headline" in shown:
            shown["headline"] = sanitize_glyphs(shown["headline"])
        if "anchor" in shown:
            shown["anchor"] = sanitize_glyphs(shown["anchor"])
        if scene.get("media_file"):
            shown["picture_window"] = scene_media.picture_window(scene, spec["width"], spec["height"])
        inp = in_list[idx] if idx < len(in_list) else None
        scene_has_media = bool(
            scene.get("motion_file") or scene.get("media_file") or scene.get("i2v")
            or (inp and Path(str(inp)).is_file() and not Path(str(inp)).name.startswith("plate_"))
        )
        if scene_has_media:
            any_scene_media = True
        shown["backdrop_mode"] = recipe_backdrop if (scrim_requested and scene_has_media) else "solid_atmosphere"
    effective_recipe = dict(recipe)
    if scrim_requested and not any_scene_media:
        effective_recipe["backdrop_mode"] = "solid_atmosphere"
    data = {"width": spec["width"], "height": spec["height"], "english": english, "frames": frames,
            "brand": ACCOUNTS[account][int(english)], "accent": effective_recipe["accent"], "account": account, "recipe": effective_recipe,
            "scenes": overlay_scenes, "cues": cues, "fade_s": _PACE[effective_recipe.get("pacing", "steady")][0]}
    if recipe.get("visual_skin"):
        data["visual_skin"] = recipe["visual_skin"]
    if recipe.get("caption_theme"):
        data["caption_theme"] = recipe["caption_theme"]
    if blocks:
        data.update(adaptive_blocks=blocks, safe_zone=safe_zone)
    if all(s.get("board") for s in scenes):
        data["caption_band"] = caption_band(spec["width"], spec["height"])
    outro = _outro(account, scenes, qr_file)
    if outro:
        if any(cue["end"] > outro["start"] for cue in cues):
            raise ValueError("outro_caption_overlap")
        data["outro"] = outro
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        scratch = Path(tmp)
        audio = _mix(scenes, speech, music, scratch)
        from . import presenter
        presentation = presenter.prepare(data, scratch, FPS, config=presenter_config)
        overlay, reason = _overlay(scratch, data)
        if overlay and outro:
            _seal_outro(overlay, outro, qr_file, data.get("caption_band", 0))
        write_subtitles(root, data, bool(overlay))
        rendered = False
        if data.get("presenter") and overlay:
            try:
                rendered = _picture(inputs, scenes, transitions, data, overlay, root, scratch, dest)
            except subprocess.TimeoutExpired:
                pass
            if not rendered:
                data.pop("presenter")
                presentation = dict(state="composition_failed")
                # The earlier graphics left space for the inset. Recompute
                # rather than ship a vacant hole in the teaching material.
                clean_layout = scratch / "without_host"
                clean_layout.mkdir()
                overlay, reason = _overlay(clean_layout, data)
                if overlay and outro:
                    _seal_outro(overlay, outro, qr_file, data.get("caption_band", 0))
                write_subtitles(root, data, bool(overlay))
        if not rendered:
            rendered = _picture(inputs, scenes, transitions, data, overlay, root, scratch, dest)
        if not rendered and overlay:
            overlay, reason = None, "overlay_composition_failed"
            write_subtitles(root, data, False)
            rendered = _picture(inputs, scenes, transitions, data, None, root, scratch, dest)
        if not rendered:
            raise RuntimeError("video_encode_failed")
        if overlay and data.get("caption_band"):
            for name in ("clean.mp4", "voice_check.wav", "music_check.wav", "ui.wav"):
                if name == "music_check.wav" and audio.get("voice_only"):
                    continue
                os.replace(scratch / name, root / name)
        os.replace(scratch / "mix.wav", root / "mix.wav")
    return {"path": str(dest), "width": spec["width"], "height": spec["height"], "duration_s": scenes[-1]["end_s"],
            "rendered": True, "burned_subtitles": True, "fps": FPS, "transitions": transitions, "audio": audio,
            "presenter": presentation if overlay else dict(state="renderer_unavailable"),
            "visual_recipe": recipe if overlay else None,
            "outro": outro if overlay else None,
            "renderer": "remotion+ffmpeg" if overlay else "ffmpeg_enhanced",
            "fallback_reason": reason}
