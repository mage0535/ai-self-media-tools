"""A brief that the reviewer could not read in full stops the work before anything is bought."""
from unittest.mock import patch

import pytest

from content_platform.studio import poster, visual_sync


def scenes(length):
    board = dict(kind="compare", items=["a", "b"], excerpts=["a", "b"], lines=["a", "b"], check="c", speech="s")
    return [dict(narration="一" * length, board=dict(board), i2v=False, prompt="desk") for _ in range(5)]


def test_precheck_uses_the_reviewers_own_serializer_and_limit():
    rows = scenes(10)
    spare = poster.MAX_CONTEXT - len(visual_sync.review_context(rows, 4))
    rows[0]["narration"] += "一" * spare
    assert len(visual_sync.review_context(rows, 4)) == 1800
    visual_sync.check_briefs(rows, "topic", demo=True)
    rows[0]["narration"] += "一"
    with pytest.raises(ValueError, match="incomplete_sync_context"):
        visual_sync.check_briefs(rows, "topic", demo=True)


def test_nothing_is_cut_silently(tmp_path):
    picture = tmp_path / "a.png"
    picture.write_bytes(b"x")
    with patch.object(poster, "http_fetch") as send, pytest.raises(ValueError, match="incomplete_sync_context"):
        poster._visual(None, picture, "look", "x" * 1801)
    send.assert_not_called()


def test_an_oversize_plan_never_reaches_the_voice_service():
    import inspect
    from content_platform.studio import video
    body = inspect.getsource(video._video_stages)
    assert body.index("check_briefs(") < body.index("voice.synthesize(") < body.index("render(root, spec")
