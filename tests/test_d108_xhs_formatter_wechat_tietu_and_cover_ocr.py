from pathlib import Path

from content_platform.formatters import XHS_TEXT_LIMIT, _note_text, _plain
from content_platform.generator import DraftGenerator
from content_platform.media import MediaBridge
from content_platform.wechat_toolchain import _build_packet_fields


REAL_XHS_BODY = """**假设情境（待现场验证）**：机器人已经松手，班组长先别勾「分拣完成」。指定接收位还没确认收到这件货，光凭镜头里的松手动作不能销账。

## 回看 Helix，别在松手那一帧判完成

回看演示时，挑一件包裹从头跟到尾。先看它从哪儿进入抓取范围，再看机器人在哪儿抓起、在哪儿松手。最后看画面能不能交代清楚：这件货进了哪个接收位？中途跟丢了，就标个问号，别替镜头补上。

## 同一批包裹，先把人工与机器人放上同一条起跑线

试跑的任务先定下来：**抓起进入工位的包裹，放到这件货指定的接收位。** 同一批包裹用一张逐件清单，按编号定好目标位和判定规则。人工和机器人各做一遍，复核人用同一套规则查实物落点。

## 逐件对照表：填实际落点，不抄目标位

**拟议方案（待现场验证）｜下列为空白模板，非实测记录。**

| 包裹编号／指定接收位 | 人工侧记录 | 机器人侧记录 |
| --- | --- | --- |
| 编号：____；目标位：____ | 状态：____；实际落点：____；异常或转交原因：____ | 状态：____；实际落点：____；接管原因、接管人及最终去向：____ |

状态建议只用下面四种。有异常就按实际情况记，别归到「完成」里。

- **独立完成**：实物已到指定接收位。人工侧没有转交；机器人侧没有人工接管。
- **异常待复核**：放错位、掉件，或者落点没法确认，交给复核人追查。查不到就留在待查状态。
- **人工接管**：把接管原因、接管人和包裹去向记下来。后来由人放对了，也不改记为机器人独立完成。
- **暂停升级**：出现安全风险，或已经没法继续追踪包裹，按现场规程暂停。什么时候能恢复，由负责人确认。

## 接管要接走包裹，也要接走后续责任

按拟议流程，接管人先依现场规程确认可以介入。机器人还有可能动作时，别伸手抢件。原记录里留下触发接管的原因，人工处理完再补货的实际去向和复核凭证。

## 要比高速，先统一什么时刻算完成

现场要比节拍，就在试跑前说好怎么计时：包裹进入约定工位时开始，指定接收位确认收到该件时结束。抓取重试、等接收位、人工接管，这些时间都留在记录里。

保存这张逐件对照表。你们交班时，最难查的是实际落点、接管原因，还是接管后货到底去了哪儿？
"""


def test_xhs_plain_and_note_text_preserve_blanks_and_all_four_states():
    assert "编号：（待填）；目标位：（待填）" in _plain("编号：____；目标位：____")
    assert "编号：；" not in _plain("编号：____；目标位：____")

    rendered = _note_text("", REAL_XHS_BODY)
    assert len(rendered) <= XHS_TEXT_LIMIT
    assert "编号：；" not in rendered
    assert "（待填）" in rendered
    for state_name in ("独立完成", "异常待复核", "人工接管", "暂停升级"):
        assert state_name in rendered, f"missing state {state_name!r} in:\n{rendered}"


def test_media_bridge_does_not_force_twitter_visual_plan_on_wechat_image_text_post(tmp_path):
    class _FakeRegistry:
        def choose_provider(self, kind):
            return None

    bridge = MediaBridge({}, tmp_path)
    bridge.registry = _FakeRegistry()
    job = {
        "id": "wx-tietu-1",
        "platforms": ["wechat"],
        "draft_meta": {"content_form": "image_text_post"},
        "brief": {"content_form": "image_text_post"},
    }
    try:
        bridge._generate_image(job, tmp_path, {})
    except FileNotFoundError as exc:
        assert "image script not configured" in str(exc)
    else:
        raise AssertionError("expected standard image provider lookup, not _render_current_image_text")

    twitter_job = {
        "id": "tw-img-1",
        "platforms": ["twitter"],
        "draft_meta": {"content_form": "image_text_post"},
        "brief": {"content_form": "image_text_post"},
    }
    try:
        bridge._generate_image(twitter_job, tmp_path, {})
    except ValueError as exc:
        assert str(exc) == "current_image_text_visual_plan_required"
    else:
        raise AssertionError("twitter image_text_post must still require current_image_text_visual_plan_v1")


def test_wechat_toolchain_sets_image_post_plan_required_by_slot_form(tmp_path):
    base_job = {
        "topic": "AI客服搭建规范",
        "title": "AI客服怎么搭？知识库到转人工规范",
        "body": "## 痛点\n正文一。\n\n## 做法\n正文二。\n\n## 复核\n正文三。",
        "brief": {"content_form": "long_article"},
        "draft_meta": {"content_form": "long_article"},
    }
    long_meta = _build_packet_fields(
        base_job,
        {"title": base_job["title"], "draft_meta": {"content_form": "long_article"}},
        base_job["body"],
        {"status": "ok", "tool": "hermes_writer"},
        tmp_path / "long",
    )
    assert long_meta["wechat_image_post_plan"]["required"] is False
    assert long_meta["preflight_manifest"]["content_type"] == "long_article"

    tietu_job = {
        **base_job,
        "brief": {"content_form": "image_text_post"},
        "draft_meta": {"content_form": "image_text_post"},
    }
    tietu_meta = _build_packet_fields(
        tietu_job,
        {"title": tietu_job["title"], "draft_meta": {"content_form": "image_text_post"}},
        tietu_job["body"],
        {"status": "ok", "tool": "hermes_writer"},
        tmp_path / "tietu",
    )
    assert tietu_meta["wechat_image_post_plan"]["required"] is True
    assert tietu_meta["preflight_manifest"]["content_type"] == "wechat_image_post"


def test_generator_xhs_requirements_use_compact_length_and_clean_placeholder():
    req, _ = DraftGenerator._generation_requirements(
        {"strategy": {"primary_platforms": ["xiaohongshu"], "content_form": "manual_carousel"}}
    )
    assert "720-860 Chinese characters" in req  # updated in d113 to fit verbatim inside XHS_TEXT_LIMIT=950
    assert "（待填）" in req


def test_gen_cover_vertical_fintech_uses_ocr_sweet_spot_font_and_safe_margin():
    src = Path(__file__).resolve().parents[1] / "scripts" / "gen_cover.py"
    text = src.read_text(encoding="utf-8")
    assert "fintech_width = 888 if orientation == \"vertical\"" in text
    assert "min(88, max(72," in text
    assert "left:96px; top:260px;" in text
