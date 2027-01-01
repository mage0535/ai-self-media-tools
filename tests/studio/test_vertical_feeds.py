"""Vertical feed fixtures. No live provider or account access."""
import json
import os
from collections import Counter
from datetime import UTC, datetime, timedelta
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from content_platform.studio import recommendations, vertical_feeds as feeds
from content_platform.studio.gates import EnterprisePIIGate

NOW = datetime(2026, 1, 12, tzinfo=UTC)


def encoded(data):
    return json.dumps(data).encode()


def source(report, name):
    return next(row for row in report["sources"] if row["source"] == name)


def rows(report, name):
    return [row for row in report["items"] if row["source"] == name]


class VerticalFeeds(TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_unconfigured_sources_make_no_requests_and_untrusted_payloads_cannot_redirect(self):
        urls = []

        def read(url, *, timeout, headers=None):
            urls.append((url, headers))
            raise OSError(429, "private error text")

        report = feeds.collect(now=NOW, fetch=read)
        self.assertEqual(len(report["sources"]), 38)
        self.assertFalse(report["items"])
        self.assertTrue(all(not headers for _, headers in urls))
        for host in ("reddit", "googleapis", "jiqizhixin"):
            self.assertFalse(any(host in url for url, _ in urls))
        self.assertEqual(source(report, "youtube")["status"], "not_configured")
        self.assertEqual(source(report, "reddit_cats")["reason"], "approval_required")
        self.assertEqual(source(report, "bilibili_knowledge")["reason"], "http_429")
        self.assertEqual(source(report, "bilibili_tech")["status"], "skipped")
        self.assertNotIn("private error text", str(report))
        self.assertEqual(feeds._link("https://sspai.com.fake.invalid/item", "sspai.com"), "")
        self.assertEqual(feeds._link("https://user@sspai.com/item", "sspai.com"), "")

    def test_bilibili_aggregates_and_freshness(self):
        def read(url, *, timeout):
            if "bilibili.com/" in url:
                return encoded({"code": 0, "data": {"list": [
                    {"bvid": "BV1234567890", "title": "如何陪猫玩", "pubdate": NOW.timestamp(),
                     "stat": {"like": 87, "view": 433, "reply": 7}},
                    {"bvid": "BV1234567891", "title": "融资独角兽"},
                    {"bvid": "BV1234567892", "title": "明星恋情"}]}})
            raise TimeoutError

        result = feeds.collect(now=NOW, fetch=read)
        for name in ("bilibili_knowledge", "bilibili_tech", "bilibili_animals"):
            self.assertEqual(source(result, name)["count"], 3)
            entry, = rows(result, name)
            self.assertEqual([entry[k] for k in ("likes", "views", "comments", "rank")], [87, 433, 7, 1])
        self.assertFalse([r for r in result["sources"] if r["source"].startswith("uapi_")])
        self.assertEqual(source(result, "sspai")["reason"], "timeout")

    def test_rss_hackernews_and_weekly_repository_delta(self):
        def read(url, *, timeout):
            if "sspai.com/" in url:
                return b"<!DOCTYPE rss><rss/>"
            if "36kr.com/" in url:
                return b"""<rss><channel>
                 <item><title>AI at work</title><link>https://36kr.com/p/42?f=rss</link>
                 <pubDate>2026-01-12 08:00:00  +0800</pubDate></item>
                 <item><title>Fashion</title><link>https://36kr.com/p/41</link></item>
                 </channel></rss>"""
            if "github.com/" in url:
                return b"""<article><h2><a href="/owner/example">Example</a></h2>
                    <p>read PDFs</p>8,452 stars this week</article>"""
            if "algolia.com" in url:
                return encoded({"hits": [dict(title="Show HN: PDFs", points=246, objectID="58", num_comments=10)]})
            return b"bad"

        result = feeds.collect(now=NOW, fetch=read)
        self.assertEqual(source(result, "sspai")["reason"], "invalid_feed")
        self.assertEqual(source(result, "36kr_ai")["count"], 2)
        story, = rows(result, "36kr_ai")
        self.assertEqual(story["url"], "https://36kr.com/p/42")
        self.assertEqual(story["published_at"], NOW.isoformat())
        self.assertIsNone(story["score"])
        self.assertEqual(rows(result, "github_trending")[0]["score"], 8452)
        self.assertEqual(rows(result, "hackernews")[0]["comments"], 10)

    def test_new_sources_carry_a_lane_a_date_and_a_real_count_and_fail_alone(self):
        day = NOW - timedelta(days=1)
        asked = []

        def read(url, *, timeout):
            asked.append(url)
            host, query = urlsplit(url).netloc, parse_qs(urlsplit(url).query)
            if host == "lemmy.world" and query["community_name"] == ["cat"]:
                post = dict(id=5, name="No interest in toys", published="2026-01-11T00:00:00.5Z")
                counts = dict(score=90, comments=4)
                return encoded({"posts": [dict(post=post, counts=counts), dict(post=dict(post, id=6, nsfw=True), counts=counts)]})
            if host == "api.stackexchange.com" and query["site"] == ["android"]:
                self.assertEqual(query["fromdate"], [str(int((NOW - timedelta(days=7)).timestamp()))])
                return encoded({"items": [dict(question_id=9, title="Can&#39;t see wifi", creation_date=day.timestamp(),
                                               view_count=70, score=2, answer_count=1)]})
            if host == "dev.to" and query["tag"] == ["productivity"]:
                return encoded([dict(title="Notes", url="https://dev.to/a/notes", published_at=day.isoformat(),
                                     positive_reactions_count=30, comments_count=5),
                                dict(title="Elsewhere", url="https://dev.to.example.com/a", published_at=day.isoformat())])
            if host == "community.openai.com":
                topic = dict(id=3, title="Usage limits", created_at=day.isoformat(), views=900, like_count=40, reply_count=6)
                return encoded({"topic_list": {"topics": [topic, dict(topic, id=4, pinned=True)]}})
            if host == "api.github.com":
                return encoded({"items": [dict(full_name="a/b", description=None, html_url="https://github.com/a/b",
                                               created_at=day.isoformat(), stargazers_count=80)]})
            if "whole-dog-journal" in host:
                return b"""<rss xmlns:slash="http://purl.org/rss/1.0/modules/slash/"><channel><item><title>Training a puppy</title>
                  <link>https://www.whole-dog-journal.com/a/</link><pubDate>Sun, 11 Jan 2026 00:00:00 +0000</pubDate>
                  <slash:comments>12</slash:comments></item></channel></rss>"""
            if host == "www.mrexcel.com":
                return b"<html>moved</html>"
            raise OSError(503, "down")

        report = feeds.collect(now=NOW, fetch=read)
        expected = dict(lemmy_cat="douyin_pet", stack_android="manufacturing_ai", dev_productivity="enterprise_admin_ai",
                        openai_forum="enterprise_admin_ai", github_new="opensource_automation", whole_dog_journal="douyin_pet")
        for name, lane in expected.items():
            with self.subTest(source=name):
                row, = rows(report, name)
                self.assertEqual(row["lane"], lane)
                self.assertEqual(datetime.fromisoformat(row["published_at"]).date(), day.date())
                self.assertGreaterEqual(recommendations._heat(row), 20)
                self.assertIn(name, feeds.DATED)
        self.assertEqual(rows(report, "stack_android")[0]["title"], "Can't see wifi")
        self.assertEqual(source(report, "mrexcel")["reason"], "invalid_feed")
        self.assertEqual(source(report, "stack_pets")["reason"], "http_503")
        self.assertEqual(sum("site=pets" in url for url in asked), 1)
        self.assertFalse([url for url in asked if feeds.sources.is_broad_list(url)])
        self.assertEqual(set(expected.values()), set(recommendations.LANES))

    def test_a_dropped_connection_gets_one_more_try_but_a_refusal_or_timeout_does_not(self):
        for error, tries in ((OSError("reset"), 2), (OSError(429, "no"), 1), (TimeoutError(), 1)):
            asked = []

            def read(url, *, timeout):
                asked.append(url)
                raise error
            with self.subTest(error=repr(error)):
                feeds.collect(now=NOW, fetch=read)
                self.assertEqual(sum("whole-dog-journal" in url for url in asked), tries)

    def test_everyday_words_count_only_inside_their_own_lane_and_only_while_fresh(self):
        item = dict(title="Android wifi drops", lane=recommendations.LIFE, source="stack_android", score=90,
                    url="https://android.stackexchange.com/questions/1", observed_at=NOW.isoformat())
        def topics(**change):
            return [r["topic"] for r in recommendations._live([{**item, **change}], NOW, Counter())]
        fresh = (NOW - timedelta(days=6)).isoformat()
        self.assertEqual(topics(published_at=fresh), ["手机连不上 Wi-Fi 怎么办？先分清是手机还是路由器"])
        self.assertEqual(topics(published_at=fresh, lane=""), [])
        self.assertEqual(topics(published_at=(NOW - timedelta(days=8)).isoformat()), [])
        self.assertEqual(topics(published_at=""), [])
        self.assertEqual(topics(published_at=fresh, score=1), [])     # Recent but unnoticed.

    def test_every_lane_question_passes_the_publishing_checks(self):
        guard = EnterprisePIIGate(None)
        for lane, _, word, question in recommendations._LANE_SIGNALS:
            with self.subTest(question=question):
                hooks = [word + "哪里容易错？", question.split("？")[1]]
                self.assertTrue(recommendations._quality(dict(topic=question, hooks=hooks, lane=lane,
                                                              url="https://a.example.com/x"), guard))

    def test_feed_positions_are_not_rankings_and_only_explicit_counts_are_measured(self):
        def read(url, *, timeout):
            if "36kr.com/" in url:
                return """<rss xmlns:slash="http://purl.org/rss/1.0/modules/slash/"><channel>
                  <item><title>ＡＩ办公实用教程</title><link>https://36kr.com/p/1</link>
                  <pubDate>2026-01-12T00:00:00Z</pubDate><comments>https://36kr.com/p/1/comments</comments></item>
                  <item><title>智能助手同时办多项任务</title><link>https://36kr.com/p/2</link>
                  <pubDate>2026-01-12T00:00:00Z</pubDate><slash:comments>23</slash:comments></item>
                  <item><title>Email at work</title><link>https://36kr.com/p/3</link></item>
                  </channel></rss>""".encode()
            raise TimeoutError
        first, second = rows(feeds.collect(fetch=read, now=NOW), "36kr_ai")
        self.assertEqual(first["title"], "AI办公实用教程")
        self.assertIsNone(first["rank"])
        self.assertIsNone(first["comments"])
        self.assertEqual(second["comments"], 23)
        self.assertIsNone(second["rank"])

    def test_reddit_weekly_questions_use_observed_scores_without_guessing_upvotes(self):
        os.environ.update(STUDIO_REDDIT_APPROVED="1", STUDIO_REDDIT_USER_AGENT="reader",
                          STUDIO_REDDIT_ACCESS_TOKEN="fixture")
        calls = []

        def read(url, *, timeout, headers=None):
            calls.append((url, headers))
            if "oauth.reddit.com" not in url:
                raise TimeoutError
            sub = urlsplit(url).path.split("/")[2]
            post = dict(title="How to make a list?", created_utc=NOW.timestamp(), score=110,
                        num_comments=55, upvote_ratio=0.75, id="abc", subreddit=sub)
            data = [post, dict(post, created_utc=(NOW - timedelta(days=8)).timestamp()),
                    dict(post, title="A story"), dict(post, score=4, num_comments=0), dict(post, over_18=True)]
            return encoded({"data": {"children": [{"data": row} for row in data]}})

        report = feeds.collect(now=NOW, fetch=read)
        self.assertEqual(len(report["items"]), 7)
        self.assertTrue(all((headers is not None) == ("oauth.reddit.com" in url) for url, headers in calls))
        item, = rows(report, "reddit_cats")
        self.assertEqual(item["url"], "https://www.reddit.com/r/cats/comments/abc/")
        self.assertEqual(item["upvote_ratio"], 0.75)
        self.assertEqual(item["comments_per_score"], 0.5)
        self.assertIsNone(item["likes"])
        self.assertNotIn("fixture", str(report))

    def test_youtube_ratio_threshold_zero_hidden_and_stale(self):
        videos = ["v" + str(i).zfill(10) for i in range(5)]
        requests = []
        os.environ["STUDIO_YOUTUBE_API_KEY"] = "fixture"

        def read(url, *, timeout, headers=None):
            requests.append((url, headers))
            if "youtube.googleapis.com" not in url:
                raise TimeoutError
            route = urlsplit(url).path.split("/")[-1]
            if route == "search":
                return encoded({"items": [{"id": {"videoId": v}} for v in videos]})
            if route == "videos":
                return encoded({"items": [
                    dict(id=v, statistics={"viewCount": 299 if i == 1 else 300},
                         snippet=dict(title="PDF how to", channelId=str(i),
                                      publishedAt=(NOW - timedelta(days=8 if i == 4 else 0)).isoformat()))
                    for i, v in enumerate(videos)]})
            return encoded({"items": [
                dict(id=str(i), statistics=dict(subscriberCount=0 if i == 2 else 100, hiddenSubscriberCount=i == 3))
                for i in range(5)]})

        report = feeds.collect(now=NOW, fetch=read)
        self.assertEqual(source(report, "youtube")["reason"], "derived_metrics_approval_required")
        os.environ["STUDIO_YOUTUBE_DERIVED_METRICS_APPROVED"] = "1"
        report = feeds.collect(now=NOW, fetch=read)
        data = rows(report, "youtube")
        self.assertEqual([item["outlier"] for item in data], [3, 2.99, None, None])
        self.assertEqual([item["low_follower_breakout"] for item in data], [True, False, None, None])
        self.assertEqual(sum(headers is not None for _, headers in requests), 6)
        self.assertTrue(all("fixture" not in url for url, _ in requests))
        self.assertNotIn("fixture", str(report))

    def test_bad_category_isolated_but_access_refusal_stops_remaining_boards(self):
        visited = []
        timeouts = []

        def read(url, *, timeout):
            if "github.com/trending" in url:
                timeouts.append(timeout)
            if "bilibili.com/" in url:
                category = parse_qs(urlsplit(url).query)["rid"][0]
                visited.append(category)
                return encoded({"code": -404 if category == "36" else -352})
            raise TimeoutError

        report = feeds.collect(now=NOW, fetch=read)
        self.assertEqual(timeouts, [10])
        self.assertEqual(visited, ["36", "188"])
        self.assertEqual(source(report, "bilibili_knowledge")["provider_code"], -404)
        self.assertEqual(source(report, "bilibili_tech")["provider_code"], -352)
        self.assertEqual(source(report, "bilibili_animals")["status"], "skipped")
