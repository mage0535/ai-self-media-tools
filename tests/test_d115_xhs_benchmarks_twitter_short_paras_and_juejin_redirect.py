"""Regression tests for d115:
1. mediacrawler_collector.zhihu_samples deprioritizes generic concept overviews & free-API resource lists below concrete workflow/case answers.
2. generator.DraftGenerator._split_long_shortform_paragraphs breaks >3-sentence English/Chinese prose lines cleanly so Twitter/short_post drafts pass seo.geo_check()['checks']['short_paragraphs'].
3. performance_collectors._probe_browser_backend_route catches client-side redirects to public homepage root (including with query params or after inner_text).
"""
from content_platform.generator import DraftGenerator
from content_platform.mediacrawler_collector import zhihu_samples
from content_platform.performance_collectors import _probe_browser_backend_route
from content_platform.seo import geo_check


def test_zhihu_samples_prefers_practical_workflow_over_overview_and_free_api_list():
    base = "我们在工厂质检与企业业务流程中落地了AI工作流，先做规则校验再由人工签字确认，避免误放行，同时记录全链路日志与复盘细节。" * 8
    rows = [
        {
            "content_id": "657937696",
            "content_url": "https://zhuanlan.zhihu.com/p/657937696",
            "title": "读懂AI Agent：基于大模型的智能体（框架通解）——含免费API及应用",
            "content_text": "样本零概念框架通解与免费API目录介绍：" + base,
            "voteup_count": 9000,
            "comment_count": 100,
            "raw_response_path": "/tmp/a.json",
            "raw_response_hash": "a",
        },
        {
            "content_id": "2103169175145427530",
            "content_url": "https://zhuanlan.zhihu.com/p/2103169175145427530",
            "title": "企业本地知识库检索踩坑复盘：权限隔离与溯源方案",
            "content_text": "案例一企业本地知识库检索权限隔离实操：" + base,
            "voteup_count": 500,
            "comment_count": 20,
            "raw_response_path": "/tmp/b.json",
            "raw_response_hash": "b",
        },
        {
            "content_id": "2078500645045265647",
            "content_url": "https://zhuanlan.zhihu.com/p/2078500645045265647",
            "title": "企业财务对账自动化 AI 落地实操：异常单据拦截与人工接管边界",
            "content_text": "案例二中小企业财务订单对账自动化与人工复核清单：" + base,
            "voteup_count": 400,
            "comment_count": 15,
            "raw_response_path": "/tmp/c.json",
            "raw_response_hash": "c",
        },
        {
            "content_id": "2099999999999999999",
            "content_url": "https://zhuanlan.zhihu.com/p/2099999999999999999",
            "title": "工厂视觉质检 AI 落地案例：影子试跑与漏检验收表",
            "content_text": "案例三汽车产线视觉质检影子试跑与验收表：" + base,
            "voteup_count": 300,
            "comment_count": 12,
            "raw_response_path": "/tmp/d.json",
            "raw_response_hash": "d",
        },
    ]
    picked = zhihu_samples(rows, limit=3)
    ids = [p["content_id"] for p in picked]
    assert len(ids) == 3
    assert "657937696" not in ids


def test_split_long_shortform_paragraphs_passes_geo_short_paragraphs():
    long_en = (
        "Sentence one explains the CRM intake bottleneck. "
        "Sentence two defines the input schema. "
        "Sentence three shows the AI triage step. "
        "Sentence four adds the human approval handoff. "
        "Sentence five states the verification check."
    )
    assert geo_check(long_en)["checks"]["short_paragraphs"] is False
    fixed = DraftGenerator._split_long_shortform_paragraphs(long_en)
    assert geo_check(fixed)["checks"]["short_paragraphs"] is True
    assert "Sentence five states the verification check." in fixed


def test_performance_collector_catches_late_redirect_and_query_homepage():
    class FakeLocator:
        def __init__(self, page):
            self._page = page

        def is_visible(self):
            return False

        def inner_text(self, timeout=8000):
            # Simulate client-side redirect completing during settle/read
            self._page.url = "https://juejin.cn/?from=creator"
            return "作品 1 点赞 60000 阅读 100"

    class FakePage:
        url = "https://juejin.cn/creator/content"

        def goto(self, url, wait_until="domcontentloaded", timeout=45000):
            self.url = url

        def wait_for_timeout(self, ms):
            return None

        def locator(self, sel):
            return FakeLocator(self)

        def close(self):
            return None

    class FakeContext:
        def new_page(self):
            return FakePage()

        def close(self):
            return None

    class FakeBrowser:
        def new_context(self, **kwargs):
            return FakeContext()

        def close(self):
            return None

    class FakeChromium:
        def launch(self, **kwargs):
            return FakeBrowser()

    fake_pw = type("FakePlaywright", (), {"chromium": FakeChromium()})()
    res = _probe_browser_backend_route(
        fake_pw,
        state_file="state.json",
        target={"urls": ["https://juejin.cn/creator/content"]},
        config={"timeout_ms": 1000, "settle_ms": 1},
        route_name="direct",
        proxy_url="",
        diagnostic_only=False,
    )
    assert res["status"] == "backend_signal_unavailable"
    assert "redirected_to_public_homepage" in res["reason"]
