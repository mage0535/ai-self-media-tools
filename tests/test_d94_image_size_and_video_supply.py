"""Tests for d94: web-ready image compression, fast YouTube benchmarking, and English scenario supply."""

from __future__ import annotations

import json
import random
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from content_platform import image_provider as ip
from content_platform import trends
from content_platform import video_sample_collector as videos


def _write_noisy_png(path: Path, size: tuple[int, int] = (1024, 1024), mode: str = "RGB") -> int:
    rng = random.Random(42)
    channels = 4 if mode == "RGBA" else 3
    w, h = size
    # Photographic-like high-entropy blocks + gradients so uncompressed PNG exceeds 1 MB.
    buf = bytearray(w * h * channels)
    for y in range(h):
        row_off = y * w * channels
        for x in range(w):
            i = row_off + x * channels
            buf[i] = (x * 7 + y * 3 + rng.randint(0, 60)) % 256
            buf[i + 1] = (x * 3 + y * 5 + rng.randint(0, 60)) % 256
            buf[i + 2] = (x * 5 + y * 7 + rng.randint(0, 60)) % 256
            if channels == 4:
                buf[i + 3] = 200 if (x < 64 and y < 64) else 255
    img = Image.frombytes(mode, size, bytes(buf))
    img.save(path, format="PNG")
    return path.stat().st_size


def test_optimize_web_image_shrinks_oversized_png_and_preserves_valid_png_magic(tmp_path: Path):
    out = tmp_path / "cover.png"
    orig_size = _write_noisy_png(out, (1024, 1024))
    assert orig_size > ip.WEB_IMAGE_MAX_BYTES

    ip.optimize_web_image(out, max_bytes=495_000, preserve_dimensions=False)

    raw = out.read_bytes()
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(raw) <= 495_000
    with Image.open(out) as checked:
        assert checked.format == "PNG"
        assert checked.width >= 512 and checked.height >= 512


def test_optimize_web_image_preserve_dimensions_keeps_exact_size_for_covers(tmp_path: Path):
    out = tmp_path / "cover-titled.png"
    orig_size = _write_noisy_png(out, (1200, 675))
    assert orig_size > 495_000

    ip.optimize_web_image(out, max_bytes=495_000, preserve_dimensions=True)

    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert out.stat().st_size < orig_size
    with Image.open(out) as checked:
        assert checked.size == (1200, 675)


def test_optimize_web_image_converts_disguised_jpeg_saved_as_png(tmp_path: Path):
    out = tmp_path / "section-01.png"
    Image.new("RGB", (640, 480), (40, 100, 180)).save(out, format="JPEG", quality=90)
    assert out.read_bytes()[:3] == b"\xff\xd8\xff"

    ip._match_suffix(out)

    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_optimize_web_image_preserves_rgba_transparency(tmp_path: Path):
    out = tmp_path / "overlay.png"
    orig_size = _write_noisy_png(out, (1024, 1024), mode="RGBA")
    assert orig_size > 495_000

    ip.optimize_web_image(out, max_bytes=495_000, preserve_dimensions=True)

    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert out.stat().st_size < orig_size
    with Image.open(out) as checked:
        rgba = checked.convert("RGBA")
        assert rgba.getchannel("A").getextrema()[0] < 255


def test_collect_samples_prioritizes_concise_videos_and_skips_multihour_courses(tmp_path: Path):
    seen_order = []

    def observe(candidate, out_dir):
        seen_order.append(candidate["id"])
        return {"content_id": candidate["id"]}

    candidates = [
        {"id": "ten_hour", "duration": 36035},
        {"id": "long_40m", "duration": 2400},
        {"id": "short_5m", "duration": 300},
        {"id": "short_8m", "duration": 480},
        {"id": "unknown_dur", "duration": None},
    ]
    rows = videos.collect_samples(candidates, tmp_path, limit=3, observe=observe)
    assert [r["content_id"] for r in rows] == ["short_5m", "short_8m", "unknown_dur"]
    assert seen_order == ["short_5m", "short_8m", "unknown_dur"]

    rows_only_huge = videos.collect_samples([{"id": "huge_2h", "duration": 7200}], tmp_path, limit=1, observe=observe)
    assert rows_only_huge == []
    assert "video_too_long_for_benchmark:7200s" in (tmp_path / "skipped-huge_2h.txt").read_text()


def test_download_section_cut_uses_fragmented_moov_args(tmp_path: Path):
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        (tmp_path / "clip.mp4").write_bytes(b"x")
        return __import__("types").SimpleNamespace(returncode=0, stderr="")

    videos._download("youtube", "https://www.youtube.com/watch?v=abc", 600, tmp_path, run)
    assert "--download-sections" in commands[0]
    assert "--downloader-args" in commands[0]
    assert any("empty_moov" in arg for arg in commands[0])


def test_youtube_scenario_candidates_interleave_and_pass_summary_to_trends():
    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).timestamp()
    call_idx = {"n": 0}

    def fake_run(cmd, **kwargs):
        call_idx["n"] += 1
        n = call_idx["n"]
        payload = json.dumps({
            "entries": [
                {
                    "id": f"q{n}_1",
                    "title": f"AI workflow automation case {n}-1",
                    "description": f"Step-by-step invoice triage automation for ops team {n}",
                    "channel": f"Builder{n}",
                    "duration": 420,
                    "timestamp": now,
                    "view_count": 5000,
                },
                {
                    "id": f"q{n}_2",
                    "title": f"AI agent factory inspection {n}-2",
                    "description": f"Vision camera checks PCB solder defects {n}",
                    "channel": f"Factory{n}",
                    "duration": 360,
                    "timestamp": now,
                    "view_count": 3000,
                },
            ]
        })
        return __import__("types").SimpleNamespace(returncode=0, stdout=payload, stderr="")

    rows = videos.youtube_candidates(run=fake_run, scenario=True)
    # Must query 2 rotated rounds (>= 4 queries) and round-robin interleave distinct query results up front.
    assert call_idx["n"] >= 4
    first_four_queries = [row["id"].split("_")[0] for row in rows[:4]]
    assert len(set(first_four_queries)) == 4
    assert rows[0]["duration"] == 420
    assert "invoice triage" in rows[0]["summary"]
    assert rows[0]["author"] == "Builder1"

    src = trends.DirectTrendSource("youtube", {"limit": 20})
    with patch("content_platform.video_sample_collector.youtube_candidates", return_value=rows):
        items = src._native_video_feed()
    assert len(items) == len(rows)  # > 20 allowed up to 60 for youtube scenario feed
    assert items[0]["summary"] == rows[0]["summary"]
    assert items[0]["author"] == rows[0]["author"]
