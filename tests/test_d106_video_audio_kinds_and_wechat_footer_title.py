from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_execution_media_kinds_discards_standalone_image_and_audio_for_pure_short_video():
    from content_platform.pipeline import Pipeline

    draft = {
        "platforms": ["douyin_ai"],
        "title": "抖店退款对账的坑",
        "body": "旁白正文",
        "draft_meta": {"content_form": "short_video"},
    }
    kinds = Pipeline._execution_media_kinds(("audio", "cover", "image", "video"), draft, {"media": {"audio": {"required": False}}})
    assert kinds == {"cover", "video"}

    # If audio is explicitly required by config, keep it.
    kinds_req = Pipeline._execution_media_kinds(("audio", "cover", "image", "video"), draft, {"media": {"audio": {"required": True}}})
    assert kinds_req == {"audio", "cover", "video"}


def test_gzh_design_no_placeholder_author_footer_or_triple_cta():
    from content_platform.gzh_design import THEME_COLORS, _md_to_html

    html = _md_to_html("# 测试标题\n\n## 第一节\n\n正文内容。\n", "测试标题", THEME_COLORS["石墨极简风"], "石墨极简风")
    assert "{作者名}" not in html
    assert "{一句话简介}" not in html
    assert "点赞、在看、转发" not in html
    assert "正文内容" in html


def test_fit_wechat_title_respects_24_char_cap():
    from content_platform.wechat_toolchain import _fit_wechat_title

    t1 = _fit_wechat_title("AI 内容标识新规下，个人创作者每天怎么写口播稿（附提示词）")
    assert len(re.sub(r"\s+", "", t1)) <= 24
    assert "附提示词" not in t1

    t2 = _fit_wechat_title("工业 AI 调度：为什么不能直接放行")
    assert t2 == "工业 AI 调度：为什么不能直接放行"
