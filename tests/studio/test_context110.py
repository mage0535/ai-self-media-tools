"""Context-aware checks on spoken scripts, screen evidence and EDL openings, offline."""

import pytest

from content_platform.studio import director, exposition, gates, playbooks


def _row(line):
    return dict(headline="核对明细", narration=line, anchor=line[:4],
                component=dict(kind="steps", items=["记录编号", "逐项核对"], basis="demo",
                               check="对照原始清单，确认每个编号都有对应的照片。"))


_CTA = "把实测结果发到弹幕里，三连收藏这套核对法。"
_HOOK = "漏拍杯底，封箱后就得拆开补拍"


def test_context_in_complete_bilibili_script():
    lines = [_HOOK + "。先按箱号给照片分组。", "先翻两条对话的原话，核实买家指定拍摄的位置。",
             "看两条记录，核对每件商品的编号。", "打开相册，检查这2条清单对应的照片是否齐全。", _CTA]
    title, topic = "装箱前核对照片", "杯子发货如何避免漏拍"
    assert not director.speech_issues("bilibili", title, lines)
    assert gates.run_all_gates("\n".join(lines), platform="bilibili", opening=lines[0]).passed
    assert not gates.article_opening_issue(_HOOK)
    scenes = [_row(line) for line in lines]
    for row in scenes:
        assert not exposition.issue(row, "bilibili", topic, ())
        row["semantic_review"] = exposition.seal("bilibili", topic, row, title)
    assert playbooks.validate_script("bilibili", topic, lines, scenes=scenes, title=title)["passed"]


@pytest.mark.parametrize("phrase", ["先翻两条对话的原话", "翻了两条记录", "看两条记录", "翻3条消息"])
def test_lookup_has_an_explicit_object_and_is_not_itself_a_hook(phrase):
    assert not exposition.unsupported_label(phrase, "douyin_ai", ())
    assert not exposition.issue(_row(phrase), "douyin_ai", "核对记录", ())
    assert not gates.PlainLanguageGate.has_hook(phrase)


@pytest.mark.parametrize("claim", ["翻倍", "两倍", "翻了两番", "翻两条", "收入增加三百元", "可治疗疾病"])
def test_lookup_and_invitation_do_not_hide_claims(claim):
    for phrase in ("先翻两条对话的原话，" + claim, _CTA + claim, claim + "，" + _CTA):
        assert exposition.issue(_row(phrase), "bilibili", "复核", ())
    assert exposition.unsupported_label(claim, "bilibili", ())


@pytest.mark.parametrize("line", ["我实测省了半小时，请把实测结果发到弹幕里。",
                                  "我亲测有效，欢迎大家留言。", "实测结果显示有效，欢迎发弹幕。",
                                  "我把实测结果发到弹幕里。", "把实测结果发到弹幕里，收入翻倍。",
                                  "把实测结果发到弹幕里，能缓解症状。"])
def test_no_invitation_can_vouch_for_an_actual_measurement(line):
    assert exposition.issue(_row(line), "bilibili", "核对方法", ())


def test_invitation_is_not_evidence_or_a_platform_exemption():
    assert not exposition.issue(_row(_CTA), "bilibili", "对照练习", ())
    row = _row(_CTA)
    row["component"]["check"] = "实测可行，请留言。"
    assert exposition.issue(row, "bilibili", "对照练习", ())
    with pytest.raises(ValueError, match="platform_cta_mismatch"):
        playbooks.check_invitation("douyin_ai", [_CTA])


@pytest.mark.parametrize("line", ["没有漏拍杯底，封箱后就得拆开补拍", "并非漏拍杯底，封箱后就得拆开补拍",
                                  "漏拍杯底，封箱后不需返工", "漏拍杯底，无需拆开补拍",
                                  "漏拍杯底", "封箱后就得拆开补拍", "不需返工"])
def test_rework_must_be_concrete_and_not_negated(line):
    assert not gates.PlainLanguageGate.has_hook(line)
    assert gates.article_opening_issue(line)


def test_a_request_cannot_hide_a_medical_claim_or_cross_account():
    assert exposition.issue(_row(_CTA), "douyin_ai", "核对", ()) == "platform_cta_mismatch"
    assert exposition.issue(_row("能改善健康，请把实测结果发到弹幕里。"), "bilibili", "方法", ())
    assert exposition.issue(_row("我亲测了三次，把实测结果发到弹幕里。"), "bilibili", "方法", ())
    assert not gates.PlainLanguageGate.has_hook("漏拍了，封箱后就得拆开补拍")
