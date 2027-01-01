"""High-risk claims need an approved excerpt, in every field a reader sees or hears."""
from unittest import TestCase

import pytest

from content_platform import claim_facts, claim_ledger
from content_platform.studio import exposition, gates, poster

VERSION, URL = "topic-8-v1", "https://docs.example.org/quota"
QUOTE = "免费用户每天最多请求10次。"


def source(quote=QUOTE, **changes):
    row = dict(url=URL, quote=quote, topic_version=VERSION, quote_id=claim_facts.quote_id(VERSION, URL, quote))
    return {**row, **changes}


def scene(narration, headline="额度先看清", items=("打开额度页", "核对当天次数"), basis="fact", quote=QUOTE, **extra):
    component = dict(kind="compare", items=list(items), basis=basis, check="对照官方页面核对", **extra)
    if basis == "fact":
        component.update(source=1, quote=quote)
    return dict(headline=headline, narration=narration, component=component)


def issue(row, sources=None):
    platform = "bilibili" if "三连" in row["narration"] else "douyin_ai"
    return exposition.issue(row, platform, "AI 额度", [source()] if sources is None else sources)


@pytest.mark.parametrize("line,ok", [
    (QUOTE, True),
    (f"额度总不够用？官方写着“{QUOTE}”记得先看这页。", True),
    (f"额度总不够用？官方写着“{QUOTE}”弹幕聊聊，记得三连。", True),
    ("官方写着“免费用户每天请求10次。”记得先看这页。", False),
    (f"官方没有说“{QUOTE}”记得先看这页。", False),
    (f"官方写着“{QUOTE}”这是假的。", False),
    (f"官方写着“{QUOTE}”省下50%的时间。", False),
    ("免费用户每天最多请求10次，记得先看这页。", False),
])
def test_narration_embeds_one_exact_quotation(line, ok):
    assert (issue(scene(line)) == "") is ok, issue(scene(line))


@pytest.mark.parametrize("label,ok", [
    ("免费用户每天最多10次", True), ("每天最多十次", True), ("每天10次", False), ("每天最多100次", False),
    ("每天最多10元", False), ("每天不是最多10次", False), ("付费用户每天最多10次", False),
])
def test_labels_keep_number_unit_polarity_and_scope(label, ok):
    row = scene(QUOTE, items=(label, "打开额度页"))
    assert (issue(row) == "") is ok, issue(row)


@pytest.mark.parametrize("claim,quote,ok", [
    ("耗时90秒", "耗时1.5分钟", True), ("耗时2小时", "耗时120分钟", True), ("准确率80%", "准确率0.8", True),
    ("大小1MB", "大小1024KB", False), ("收入增长50%", "收入没有增长50%", False),
    ("部分用户节省30%", "最高节省30%", False), ("平均节省30%", "节省30%", False),
    ("通常节省30%", "节省30%", False), ("旧版20次新版10次", "旧版10次新版20次", False),
])
def test_closed_unit_table_and_scope_words(claim, quote, ok):
    assert claim_facts.supported(claim, quote) is ok


def test_source_address_version_and_quotation_are_one_identity():
    for broken in (dict(quote_id=""), dict(url=URL + "/other"), dict(topic_version="topic-8-v2")):
        assert issue(scene(QUOTE), [source(**broken)]) == "approved_verbatim_fact_required"
        assert exposition.unsupported_label("免费用户每天最多10次", "douyin_ai", [source(**broken)])
    compiled = exposition.compile_component(scene(QUOTE)["component"], [source()])
    assert compiled["quote_id"] == source()["quote_id"] and compiled["topic_version"] == VERSION


def test_an_example_is_fictional():
    line = "比如把两份虚构清单放在一起，逐行看差别。"
    ok = scene(line, basis="example")
    assert issue(ok) == ""
    assert issue(dict(ok, narration=line.replace("虚构清单", "微信账单"))) == "fictional_example_required"


class ArticleClaims(TestCase):
    def claims(self, text, sources=()):
        return gates.unsourced_claims(text, sources)

    def test_invented_statistics_fail_and_quoted_ones_pass(self):
        self.assertTrue(self.claims("使用后效率增长50%。"))
        self.assertTrue(self.claims("研究表明这种方法有效。"))
        self.assertTrue(self.claims(QUOTE))
        self.assertFalse(self.claims(f"官方写着“{QUOTE}”", [source()]))
        self.assertTrue(self.claims(f"官方写着“{QUOTE}”效率增长50%。", [source()]))

    def test_ordinary_steps_and_marked_hypotheticals_pass(self):
        self.assertFalse(self.claims("先打开原文，再逐行核对日期。第3步保存结果。"))
        self.assertFalse(self.claims("假设一家虚构小店的收入增长50%，先核对两期口径。"))
        self.assertTrue(self.claims("假设官方统计显示收入增长50%。"))

    def test_a_cover_cannot_add_a_claim(self):
        poster.check_cover_claims("wechat", ["先看额度页"], ["额度"])
        with self.assertRaisesRegex(ValueError, "unsupported_cover_claim"):
            poster.check_cover_claims("wechat", ["效率提升50%"], ["怎样核对周报"])

    def test_legacy_ledger_checks_polarity_and_numbers(self):
        def covered(text, claim):
            row = dict(claim=claim, source_url=URL, evidence_type="official", status="verified", verified=True)
            return claim_ledger._covered(text, [row], first_person=False)
        same = covered("收入增长50%", "收入增长50%")
        self.assertFalse(covered("收入增长50%", "没有证据说收入增长50%"))
        self.assertFalse(covered("收入增长50%，成本下降20%", "收入增长50%"))
        self.assertTrue(same)
