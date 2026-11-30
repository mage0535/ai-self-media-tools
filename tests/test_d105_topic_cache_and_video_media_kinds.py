from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_execution_media_kinds_discards_article_image_for_pure_short_video_jobs():
    from content_platform.pipeline import Pipeline

    draft = {
        "platforms": ["douyin_ai"],
        "title": "财务报销录入避坑",
        "body": "旁白正文",
        "draft_meta": {"content_form": "short_video"},
    }
    kinds = Pipeline._execution_media_kinds(("cover", "image", "video"), draft, {})
    assert kinds == {"cover", "video"}

    # Article jobs keep image required.
    article_draft = {
        "platforms": ["wechat"],
        "title": "文章标题",
        "body": "文章正文",
        "draft_meta": {"content_form": "long_article"},
    }
    article_kinds = Pipeline._execution_media_kinds(("cover", "image"), article_draft, {})
    assert article_kinds == {"cover", "image"}

    # Mixed video + article jobs keep image required.
    mixed_draft = {
        "platforms": ["douyin_ai", "wechat"],
        "title": "标题",
        "body": "正文",
        "draft_meta": {"content_form": "short_video"},
    }
    mixed_kinds = Pipeline._execution_media_kinds(("cover", "image", "video"), mixed_draft, {})
    assert mixed_kinds == {"cover", "image", "video"}


def test_topic_analysis_cache_separates_xiaohongshu_real_photo_from_wechat():
    """Verify xiaohongshu's REAL_PHOTO_TOPIC_PLATFORMS rejection does not poison wechat's zh cache."""
    from content_platform.overnight_topic_analysis import ENGLISH_PLATFORMS, REAL_PHOTO_TOPIC_PLATFORMS

    assert "xiaohongshu" in REAL_PHOTO_TOPIC_PLATFORMS
    assert "wechat" not in REAL_PHOTO_TOPIC_PLATFORMS
    assert "douyin_ai" not in REAL_PHOTO_TOPIC_PLATFORMS

    def family_for(platform: str) -> str:
        return (
            "pet" if platform == "douyin_pet"
            else ("en" if platform in ENGLISH_PLATFORMS
                  else ("zh_real_photo" if platform in REAL_PHOTO_TOPIC_PLATFORMS else "zh"))
        )

    assert family_for("xiaohongshu") == "zh_real_photo"
    assert family_for("rednote") == "zh_real_photo"
    assert family_for("wechat") == "zh"
    assert family_for("juejin") == "zh"
    assert family_for("douyin_ai") == "zh"
    assert family_for("douyin_pet") == "pet"
    assert family_for("twitter") == "en"
    assert family_for("xiaohongshu") != family_for("wechat")
