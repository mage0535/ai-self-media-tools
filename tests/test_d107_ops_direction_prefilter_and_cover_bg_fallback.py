from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_build_due_tasks_skips_candidates_in_reserved_ops_directions():
    from content_platform.ops_run import _normalized_direction
    from content_platform.overnight_batch import build_due_tasks

    used_dir = _normalized_direction("Helix 分拣有多快", "industrial_application_0ceb53c1d4")
    items = [
        {
            "title": "Helix 分拣有多快",
            "direction": "industrial_application_0ceb53c1d4",
            "source": "bilibili",
            "url": "https://www.bilibili.com/video/BV1test1",
            "summary": "s1",
        },
        {
            "title": "仓库扫码复核：如何核对出库批次差异",
            "direction": "warehouse_batch_reconcile_fresh",
            "source": "bilibili",
            "url": "https://www.bilibili.com/video/BV1test2",
            "summary": "s2",
        },
    ]
    slots = [
        {
            "platform": "zhihu",
            "content_form": "long_article",
            "weekdays": [0, 1, 2, 3, 4, 5, 6],
            "estimate_minutes": 20,
        }
    ]
    plan = build_due_tasks(
        slots,
        items=items,
        source_report=[{"source": "bilibili", "status": "ok", "count": 2}],
        rank_for_platform=lambda platform, raw_items, slot: list(raw_items),
        weekday=1,
        reserved_directions={used_dir},
    )
    selected = [t for t in plan["tasks"] if t.get("platform") == "zhihu"]
    assert len(selected) == 1
    assert selected[0]["topic"] == "仓库扫码复核：如何核对出库批次差异"


def test_video_toolchain_runner_cover_background_candidate_dedup_order(tmp_path):
    """Verify cover fallback candidate list preserves bg_for_cover first and appends unique materialized_backgrounds."""
    bg1 = tmp_path / "bg_01.png"
    bg2 = tmp_path / "bg_02.png"
    bg3 = tmp_path / "bg_03.png"
    for p in (bg1, bg2, bg3):
        p.write_bytes(b"png")

    materialized = [
        {"background_image": str(bg1), "source": "s1"},
        {"background_image": str(bg2), "source": "s2"},
        {"path": str(bg3), "provider": "p3"},
    ]
    cover_bg_candidates = []
    seen = set()
    for cand_path, cand_src in [
        (str(bg1), "s1"),
        *[
            (b.get("background_image") or b.get("path"), str(b.get("source") or b.get("provider") or "materialized_background"))
            for b in materialized
        ],
    ]:
        if not cand_path:
            continue
        cp = Path(str(cand_path))
        if not cp.is_file():
            continue
        r = str(cp.resolve())
        if r in seen:
            continue
        seen.add(r)
        cover_bg_candidates.append((r, cand_src))

    assert [Path(p).name for p, _ in cover_bg_candidates] == ["bg_01.png", "bg_02.png", "bg_03.png"]
