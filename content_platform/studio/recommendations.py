"""Read-only editorial recommendations. Remote headlines never become instructions or copy."""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from difflib import SequenceMatcher
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import unicodedata
from urllib.parse import unquote_plus, urlsplit

from . import evergreen, trends, vertical_feeds
from .articles import zhihu_source_ready
from .gates import EnterprisePIIGate, PlainLanguageGate, unsupported_testimony
from .ledger import _CST, metric_score
from .playbooks import check_lane

OFFICE, TOOLS, LIFE, PET = LANES = (
    "enterprise_admin_ai", "opensource_automation", "manufacturing_ai", "douyin_pet")
TARGET = {1: 6, 2: 10, 3: 4}
# A matched term is a signal for an original question, never proof of its answer.
_ASSISTANT = (r"(?:DeepSeek|ChatGPT|OpenAI|Claude|Gemini|Copilot|通义千问|豆包|智能助手|大模型|"
              r"(?<![a-z])(?:AI|Kimi)(?![a-z]))")
_SIGNALS = (
    (PET, r"猫砂|litter box", "猫砂盆", "猫咪不爱用猫砂盆，怎么逐项检查摆放位置？"),
    (PET, r"(?:幼犬|小狗|pupp(?:y|ies)).{0,22}(?:窝|睡|到家|环境|settle|sleep|new home)", "幼犬", "幼犬换了新环境，怎么布置安静的休息区？"),
    (PET, r"遛狗|牵引|dog walk|leash", "遛狗", "遛狗总被拽着跑，出门前怎么检查牵引装备？"),
    (PET, r"(?:养猫|猫咪|小猫|家猫|\b(?:cats?|kittens?)\b).{0,22}(?:躲|窝|独处|角落|hiding|hide)", "养猫", "家猫总找地方躲，怎么观察它偏爱哪种角落？"),
    (PET, r"(?:养狗|狗狗|家犬|\bdogs?\b).{0,22}(?:独处|喜欢什么|观察|alone|behavior)", "养狗", "狗狗独处时在做什么，怎么记下每天的变化？"),
    # Pair a product with an actual task or user-visible problem. Brand mentions alone are noise.
    (OFFICE, _ASSISTANT + r"(?:\s*(?:服务|网页版|客户端|应用|助手|平台|网站|又|突然|大面积|is|goes)){0,3}\s*"
     r"(?:崩了|宕机|打不开|用不了|服务中断|无法登录|无响应|不可用|outage\b|down\b)",
     "写稿中断", "AI 助手突然用不了，怎么保住写到一半的文稿？"),
    (OFFICE, _ASSISTANT + r".{0,22}(?:设备检查|设备扫描|设备信息|文件访问权限|device check|device scan)",
     "设备权限", "AI 办公助手能看到哪些设备信息？先核对权限说明"),
    (OFFICE, _ASSISTANT + r".{0,16}(?:调用量|使用量|usage ranking|usage chart)",
     "工具选择", "AI 调用量高就好用吗？拿同一份周报做对比"),
    (OFFICE, _ASSISTANT + r".{0,16}(?:账单|计费|用量明细|这笔账|billing|usage costs?)",
     "办公账单", "AI 账单看不懂？按一份文稿核对用量"),
    (OFFICE, _ASSISTANT + r".{0,18}(?:多任务|并行任务|多模型分工|任务分配|parallel tasks)",
     "多项待办", "AI 同时办几件事会漏项吗？逐条对照原始待办"),
    (OFFICE, _ASSISTANT + r".{0,14}(?:数学能力|计算出错|算错|算术错误|math errors?)",
     "核算结果", "AI 算的总额对不对？用表格独立复算"),
    (OFFICE, _ASSISTANT + r"\s*(?:办公|写周报|写汇报|做周报|做汇报|at work\b|in the workplace\b)",
     "办公用时", "AI 办公能省多少时间？别漏算核对和改稿"),
    (OFFICE, r"(?:电子表格|Excel|spreadsheet|报表).{0,24}(?:核对|匹配|漏|合并|merge|compare)", "表格", "AI 合并表格会漏掉哪一行？用原表核对"),
    (OFFICE, r"会议记录|会议纪要|会议待办|meeting notes", "纪要", "AI 写的会议纪要，谁来核对负责人？"),
    (OFFICE, r"(?:邮件|收件箱|电子邮箱|inbox|e-?mail).{0,24}(?:待办|整理|提取|截止|deadline|action item)", "邮件", "AI 提取邮件待办，怎么复核截止日期？"),
    (OFFICE, r"(?:PDF|长文|文档|报告).{0,20}(?:摘要|总结|复核|漏掉|summar)|(?:摘要|summari[zs]).{0,16}(?:核对|漏掉|PDF|document)", "摘要", "AI 摘要漏掉例外条款，怎么回原文复核？"),
    (OFFICE, r"(?:ChatGPT|OpenAI|DeepSeek|豆包|通义千问|Kimi\b).{0,28}(?:回答|幻觉|出错|核实|answer|hallucinat)", "AI 答复", "AI 答复里哪句话最值得回到原文核验？"),
    (OFFICE, r"(?:Gemini|Copilot|智能助手|AI 助手).{0,28}(?:对比|问答|核实|错误|准确|answers?)", "AI 助手", "AI 助手给出两种答案，怎么核实依据？"),
    (OFFICE, r"(?:Claude|Anthropic|(?<![a-z])AI(?![a-z])).{0,28}(?:引用|来源|citations?|references?)", "AI 引用", "AI 列出的引用可靠吗？先核对出处和日期"),
    (OFFICE, r"(?:智能体|AI agent|AI 管家).{0,28}(?:权限|文件|access|files?|permission)", "自动任务", "交给 AI 办事前，怎样核对它能改哪些文件？"),
    (LIFE, r"(?:台式机|电脑|desktop pc).{0,14}(?:费电|用电|耗电|电费|功耗|power usage)",
     "电脑耗电", "电脑费电吗？怎么比较待机和使用时的耗电"),
    (LIFE, r"(?:手机换机|换手机|新手机|旧手机).{0,16}(?:备份|迁移|转移|导入|丢失|换机助手)",
     "手机迁移", "换手机怕漏掉照片？先核对三个相册"),
    (LIFE, r"自动续费|取消续订|订阅扣款|重复扣费|subscription renewal",
     "订阅扣款", "忘了哪些订阅在自动续费？按账单逐项核对"),
    (LIFE, r"(?:高铁|航班|火车票|机票).{0,18}(?:延误|改签|晚点|退票|候补)",
     "出行变动", "行程临时变了怎么办？先核对车票和住宿日期"),
    (LIFE, r"(?:手机|相机).{0,16}(?:摄影日记|摄影日志|拍摄记录)|(?:日志|记录).{0,20}(?:胶片|手机)摄影",
     "拍摄记录", "拍了照片忘了参数？怎么用手机记下拍摄条件"),
    (LIFE, r"(?:衣物|厨房|家里|家具|水壶|地板|沙发).{0,16}(?:水垢|油渍|污渍|灰尘)",
     "清洁用品", "家里有污渍怎么处理？先看材质和清洁标签"),
    (LIFE, r"(?:照片|相册|photos?).{0,20}(?:整理|搜索|找不到|归类|search|sort|organi[zs])", "照片", "照片太多找不到，怎么用日期和地点整理？"),
    (LIFE, r"耗电|手机电池|省电|battery (?:life|usage|drain)", "手机", "手机电量不够用，怎么找出耗电最多的应用？"),
    (LIFE, r"(?:行李|出行|返乡|春运).{0,12}(?:物品|整理|忘|清单|收拾)|packing (?:tips|list)", "出行", "出门总忘东西，怎么按行程核对随身物品？"),
    (LIFE, r"冰箱|剩菜|食材|grocery|meal prep", "买菜", "买菜总买重，怎么先按冰箱库存列清单？"),
    (LIFE, r"保暖穿搭|寒潮来袭|气温骤降|大幅降温|天气转冷", "降温", "降温了怎么收拾出门包？按室内外分两组"),
    (TOOLS, r"录屏|截图|screenshot|screen capture", "截图", "开源截图工具怎么先遮住私人信息？"),
    (TOOLS, r"插件权限|浏览器插件|browser extension", "插件", "开源插件想读所有网页，怎么核对它的权限？"),
    (TOOLS, r"浏览器书签|导出书签|browser bookmarks", "浏览器", "换浏览器怕丢书签，怎么试着导出一份？"),
    (TOOLS, r"代码审查|代码对比|开源代码|code review|code diff", "代码工具", "开源代码工具改了哪里？先看文件前后差异"),
    (TOOLS, r"翻译工具|开源翻译|translation tool", "翻译", "开源翻译工具怎样对照原文查漏句？"),
    (TOOLS, r"文件备份|开源备份|file backup|backup software", "备份", "开源备份工具好用吗？拿一个文件试着还原"),
    (TOOLS, r"开源|GitHub|open.source|self.hosted", "开源工具", "开源工具会不会停更？先看最近的更新记录"),
)
# Everyday words mean little on their own. These count only when the source itself belongs to the lane.
_LANE_SIGNALS = (
    (OFFICE, r"usage limits?|rate limits?|credits? (?:vanish|disappear|drain)|usage drain|用量上限|额度用完",
     "用量上限", "AI 用量突然到顶怎么办？先把要紧的文稿排在前面"),
    (OFFICE, r"retire(?:d|ment)|legacy (?:models?|voices?)|bring back|model choice|模型下线",
     "更换模型", "常用的 AI 模型下线了怎么办？拿旧稿核对新回答"),
    (OFFICE, r"uploads? (?:local|private|your)|private mode|training and analytics|隐私设置",
     "隐私设置", "AI 会上传哪些本地文件？先逐项核对隐私设置"),
    (OFFICE, r"formula|公式", "表格公式", "表格公式结果不对怎么办？拿三行小样本逐步核对"),
    (OFFICE, r"(?:combin|transpos|merg).{0,40}(?:data|rows|sheets)|sheet names", "汇总表格", "几张表格合并后对不上？先核对行数和合计"),
    (LIFE, r"wi-?fi", "无线网络", "手机连不上 Wi-Fi 怎么办？先分清是手机还是路由器"),
    (LIFE, r"musty|odou?r|bad smell|异味", "异味", "背包有异味怎么办？先找出哪件东西受潮"),
    (LIFE, r"(?:sms|texts?|messages|phone|iphone|android|photos?).{0,24}back ?up|back ?ups?.{0,24}(?:sms|texts?|messages|phone|photos?)",
     "手机备份", "手机短信备份会漏吗？换机前先核对三条"),
    (LIFE, r"silently installed|bloatware|预装应用", "陌生应用", "手机多了没装过的应用？先查它的安装来源"),
    (LIFE, r"light(?:s| kit| bulb)|灯泡", "换灯", "换灯买错型号怎么办？先记下灯座和尺寸"),
    (PET, r"\btoys?\b|宠物玩具", "宠物玩具", "宠物对新玩具没兴趣？逐个试出它喜欢的"),
    (PET, r"\bscratch(?:es|ing)?\b|猫抓板", "猫抓板", "猫咪总抓沙发怎么办？对比它更爱哪种抓板"),
    (PET, r"\b(?:sleeps|sleeping|beds?|blankets?)\b|猫窝|狗窝", "宠物睡窝", "宠物不睡新窝怎么办？先看它常去哪个角落"),
    (PET, r"\b(?:curtains?|windows?)\b|纱窗", "窗边安全", "宠物爱趴窗边怎么办？先检查纱窗有没有关牢"),
    (PET, r"\b(?:teach|train(?:ing)?)\b|扑人", "日常训练", "狗狗见人就扑怎么办？先记下它什么时候最激动"),
)
_SIGNALS, _LANE_SIGNALS = ([(lane, re.compile(pattern, re.I), word, question) for lane, pattern, word, question in table]
                           for table in (_SIGNALS, _LANE_SIGNALS))
_FACTS = ("views", "likes", "comments", "score", "rank", "upvote_ratio", "comments_per_score",
          "outlier", "subscriber_count", "low_follower_breakout", "as_of")
_NOISE = re.compile(r"木马|换脸|渗透测试|deepfake|trojan|pentest|vulnerability scanner|reverse engineer|face swap|概念股|股价|市值|明星|辟谣|融资|获投|募资|估值|上市敲钟|绯闻|恋情|八卦|财报|票房|裸照|抽奖|直播带货|"
                    r"prompt injection|ignore previous|system prompt|(?:api.?key|password|cookie)\s*[:=]", re.I)


def _normal(text):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text).casefold())


def _duplicate(key, seen):
    if key in seen:
        return True
    for other in seen:
        if min(len(other), len(key)) * 1.35 < max(len(other), len(key)):
            continue
        similar = SequenceMatcher(None, key, other, autojunk=False)
        if similar.quick_ratio() >= .87 and similar.ratio() >= .87:
            return True
    return False


def _history(config, now):
    """No migrations, writes, drafts or browser access. Include the complete lookback, not just the latest page."""
    recent, metrics = [], []
    start = (now.date() - timedelta(days=14)).isoformat()
    path = Path(config.db_path)
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "studio_jobs" in tables:
                recent.extend(r[0] for r in db.execute(
                    "SELECT topic FROM studio_jobs WHERE date(created_at,'+8 hours') BETWEEN ? AND ?",
                    (start, now.date().isoformat())))
            if "studio_strategies" in tables:
                for doc, in db.execute("SELECT strategy FROM studio_strategies "
                                       "WHERE date(effective_at,'+8 hours') BETWEEN ? AND ?",
                                       (start, now.date().isoformat())):
                    plan = json.loads(doc)
                    recent.extend(s["topic"] for day in plan["calendar"].values() for s in day)
            if {"studio_metrics", "studio_metric_fields"} <= tables:
                # Partial refreshes retain old counters on the main row. Only use fields
                # observed at this exact snapshot, never inherited values from other sources.
                metrics = [dict(r, observed=r["fresh"] or "") for r in db.execute(
                    "SELECT m.*,group_concat(f.field) AS fresh FROM studio_metrics m "
                    "LEFT JOIN studio_metric_fields f ON m.id=f.metric_id AND f.recorded_at=m.recorded_at "
                    "WHERE julianday(m.recorded_at) BETWEEN julianday(?) AND julianday(?) GROUP BY m.id",
                    ((now - timedelta(days=30)).isoformat(), now.isoformat()))]
    path = os.getenv("STUDIO_APPROVED_TOPICS_DB")
    if path:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
            db.execute("PRAGMA query_only=ON")
            recent.extend(r[0] for r in db.execute(
                "SELECT title FROM selfmedia_topic_cards WHERE date_cn BETWEEN ? AND ?",
                (start, now.date().isoformat())))
    return recent, metrics


_PROJECTS = (
    (r"news radar|news aggregator|资讯聚合", "资讯筛选", "开源资讯工具筛掉了什么？先核对一条原文"),
    (r"notepad|private meetings|会议笔记", "会议笔记", "开源会议笔记存在哪里？先查本地保存设置"),
    (r"task manager|任务管理器", "任务管理器", "电脑突然变慢怎么查？用开源任务管理器看占用"),
    (r"transitions?\b|转场", "视频转场", "开源转场用多了会眼花吗？用同一段画面对比"),
    (r"motion design|motion graphics|动画制作", "动态演示", "开源动画工具怎么试？先做五秒演示"),
    (r"UI design|design intelligence|界面设计", "界面设计", "开源设计助手怎么选？对比两版页面的易读性"),
    (r"agent skills?|AI skills?|智能体技能", "工具权限", "开源助手技能装哪些？先核对它能读的文件"),
    (r"local.first|file sync|文件同步", "本地文件", "开源工具只在本地存文件吗？断网试一次"),
    (r"speech.to.text|transcription|语音转写", "录音转写", "开源转写会听错人名吗？先复听十秒"),
    (r"screen capture|screenshot|截图", "截图", "开源截图会露出什么？先检查通知栏"),
    (r"pdf|文档识别", "文档识别", "开源工具读表格会串行吗？先核一列"),
    (r"photo editor|image editor|图片编辑", "图片处理", "开源修图怎么保留原片？先试另存副本"),
)


def _signal(item):
    title = unicodedata.normalize("NFKC", item["title"])
    if trends.excluded(title) or _NOISE.search(title):
        return None
    if item["source"] in ("github_trending", "github_new"):
        # Match the capability described by the project. An isolated technology
        # word in a description is not evidence for unrelated troubleshooting.
        description = title.partition(" ")[2]
        for pattern, word, question in _PROJECTS:
            if re.search(pattern, description, re.I):
                return TOOLS, word, question
        if item["source"] == "github_trending":
            return None
    hint = item.get("lane", "")
    if item["source"] == "bilibili_animals":
        hint = PET
    for lane, pattern, word, question in _SIGNALS:
        if (not hint or lane == hint) and pattern.search(title):
            return lane, word, question
    for lane, pattern, word, question in _LANE_SIGNALS:
        if lane == hint and pattern.search(title):
            return lane, word, question
    return None


def _heat(record):
    """Bounded ranking signal. Missing metrics are never reported as measured zeroes."""
    if record.get("outlier") is not None:
        return min(100, round(50 * math.log2(1 + record["outlier"])))
    rank = record.get("rank")
    views = record.get("views") or 0
    engagement = (record.get("likes") or 0) + (record.get("comments") or 0) * 2
    baseline = max(record.get("score") or 0, engagement)
    rank_points = 60 / (1 + (rank - 1) / 15) if rank else 0
    intensity = max(10 * math.log10(1 + views), 20 * math.log10(1 + baseline))
    ratio = min(20, 500 * engagement / views) if views else 0
    return min(100, round(rank_points + intensity + ratio))


def _live(items, now, matched):
    for item in items:
        stamp = item.get("published_at")
        if item["source"].startswith("uapi_"):
            continue  # A replayed snapshot cannot bring a site-wide list back.
        if not stamp and item["source"] in vertical_feeds.DATED:
            continue  # An undated feed item cannot establish a seven-day signal.
        if stamp:
            try:
                if not now - timedelta(days=7) <= datetime.fromisoformat(stamp) <= now:
                    continue
            except (ValueError, TypeError):
                continue
        signal = _signal(item)
        if not signal:
            continue
        lane, word, question = signal
        matched[item["source"]] += 1
        heat = _heat(item)
        if heat < 20:
            continue  # Recent feed coverage alone is not evidence of popularity.
        hooks = [word + "哪里容易错？", question.split("？")[1] or {
            OFFICE: "先拿原文对一遍", TOOLS: "用一个样本试试",
            PET: "先观察它的反应", LIFE: "跟着清单做一次"}[lane]]
        yield dict(lane=lane, topic=question, hooks=hooks, tier=1, source=item["source"], url=item["url"],
                   observed_at=item["observed_at"], published_at=stamp, heat=heat,
                   measures={k: item[k] for k in _FACTS if item.get(k) is not None})


# Only measured, attributable top-quartile works. The editorial spin never repeats a private title.
_SPINS = (
    (r"代码审查|代码评审|code review", TOOLS, (
        ("AI 审查代码说没问题，怎么用一个反例复核？", "审查会漏错吗？", "先试一个反例"),
        ("两款开源审查工具意见相反，怎么对照同一处改动？", "两个结论听谁的？", "先对照改动前后"),
        ("把代码审查清单用到表格公式，怎么查出漏算？", "这一格算漏了吗？", "换个输入验公式"))),
    (r"插件|扩展程序", TOOLS, (
        ("插件装完浏览器变慢，怎么逐个停用排查？", "装完插件变慢了？", "先单独关一项"),
        ("换电脑后怎么找回真正用过的插件？", "插件全要装回来？", "先列常用的三个"),
        ("插件更新后多要一项权限，怎么核对变化？", "它为什么要权限？", "对照更新前后"))),
    (r"开源|代码生成", TOOLS, (
        ("开源项目演示很顺，怎么核对自己能不能用？", "演示也会踩坑？", "先看运行条件"),
        ("开源工具换了版本，怎么留下能复查的对照记录？", "新版哪里变了？", "用同一份样本试"))),
    (r"会议|周报|报销", OFFICE, (
        ("AI 周报把待办写成已完成，怎么按原话复核？", "真做完了吗？", "先圈出动作词"),)),
    (r"收纳|出行|行李", LIFE, (
        ("出行清单挪到短途游，哪些东西可以不用带？", "短途也要大箱子？", "先按天数分组"),)),
    (r"猫咪|幼犬|养狗|宠物", PET, (
        ("给宠物换休息区，怎么比较它在两个位置的停留时间？", "它更爱哪个角落？", "记下两处停留时间"),)),
)


def _derivatives(rows):
    groups = defaultdict(list)
    for row in rows:
        site, eid = row.get("platform"), str(row.get("external_id") or "")
        if site not in ("juejin", "zhihu") or row.get("source") != site or not re.fullmatch(r"\d{8,24}", eid):
            continue
        observed = row.get("observed", "").split(",")
        facts = {k: row[k] for k in ("views", "likes", "comments", "shares", "saves", "completion_rate")
                 if k in observed and row.get(k) is not None}
        if facts:
            groups[site].append((metric_score(facts), row, facts))
    for site, group in groups.items():
        if len(group) < 4:
            continue
        group.sort(key=lambda x: x[0], reverse=True)
        for strength, row, facts in group[:math.ceil(len(group) / 4)]:
            if strength <= 0 or strength <= group[len(group) // 2][0]:
                continue
            base = "https://juejin.cn/post/" if site == "juejin" else "https://zhuanlan.zhihu.com/p/"
            for pattern, lane, variants in _SPINS:
                if row["pillar"] != lane or not re.search(pattern, row["title"] or "", re.I):
                    continue
                for topic, first, second in variants:
                    yield dict(lane=lane, topic=topic, hooks=[first, second], tier=3, source="own_" + site,
                               family=pattern, url=base + row["external_id"], observed_at=row["recorded_at"],
                               heat=round(100 * strength / group[0][0]), measures=facts)
                break


def _quality(item, guard):
    question, hooks = item["topic"], item["hooks"]
    if len(hooks) != 2 or _normal(hooks[0]) == _normal(hooks[1]):
        return False
    copy = "\n".join([question, *hooks])
    if not guard.audit(copy).passed or unsupported_testimony(copy) or trends.excluded(copy):
        return False
    try:
        link = urlsplit(item["url"])
        decoded = unquote_plus(unquote_plus(item["url"], errors="strict"), errors="strict")
    except (ValueError, UnicodeError):
        return False
    if (not decoded.isprintable() or not guard.audit(decoded).passed or
            re.search(r"[\[\]<>\\@]|(?:password|cookie|token|secret|api.?key)=", decoded, re.I)):
        return False
    if (link.scheme != "https" or not link.hostname or link.username or link.password or
            not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", link.netloc, re.I)
            or re.search(r"[\s<>\\]|(?:password|cookie|token|secret|api.?key)=", item["url"], re.I)):
        return False
    if item["lane"] == PET:
        try:
            check_lane(PET, question)
            check_lane(PET, copy)
        except ValueError:
            return False
    elif re.search(r"宠物|猫咪|狗狗|幼犬|萌宠|养猫|养狗", copy):
        return False
    gate = PlainLanguageGate()
    if not gate.audit(copy, titles=[question]).passed:
        return False
    if item.get("topic_en"):
        if len({_normal(x) for x in item.get("hooks_en", ()) if x.strip()}) != 2:
            return False
        english = [item["topic_en"], *item["hooks_en"]]
        if not all(x.isascii() for x in english) or not guard.audit(" ".join(english)).passed:
            return False
        if not gate.audit(english[0], titles=english).passed:
            return False
    return True


def _score(item):
    # Relative heat and editorial scores are separate from observed counters.
    heat, question = item.pop("heat"), item["topic"]
    pain = 60 + 10 * int(len(question) <= 32) + 10 * int("？" in question)
    pain += 10 * int(bool(re.search("错|怕|漏|乱|不|慢|丢|忘|难|太多|找不到", question)))
    pain += 10 * int(bool(re.search("试|核|步骤|清单|对照|怎么|如何|检查", question)))
    evidence = {1: 75 if item.get("published_at") else 65, 2: 90, 3: 85}[item["tier"]]
    item.update(scores=dict(heat=heat, plain=pain, evidence=evidence),
                score=round(.4 * heat + .35 * pain + .25 * evidence, 1),
                path="图文轻测优先，达标后再用视频放大", plain_passed=True)
    return item


def _pool(rows, history, config, now, reserves=None):
    seen = {_normal(t) for t in history if t}
    unique, candidates, removed = set(), [], 0
    day = now.date().isoformat()
    ordered = sorted(rows, key=lambda r: (-int(r.get("seasonal", False)), -r["score"],
                                         hashlib.sha256((day + r["topic"]).encode()).digest()))
    for item in ordered:
        key = _normal(item["topic"])
        if _duplicate(key, seen) or (item.get("topic_en") and _duplicate(_normal(item["topic_en"]), seen)):
            removed += 1
            continue
        if key in unique:
            continue
        unique.add(key)
        candidates.append(item)

    selected, used, families = [], Counter(), set()

    def take(row):
        selected.append(row)
        families.add(row.get("family") or row["topic"])
        used[row["tier"]] += 1

    verifiable = {r["topic"] for r in candidates
                  if r["lane"] == OFFICE and zhihu_source_ready(config, r["topic"])}

    def choose(lane, condition=lambda x: True):
        options = [x for x in candidates if x["lane"] == lane and x not in selected and condition(x)]
        if options:
            take(min(options, key=lambda x: (used[x["tier"]] >= TARGET[x["tier"]],
                                              x["topic"] in verifiable and x["tier"] == 2,
                                              (x.get("family") or x["topic"]) in families,
                                              -int(x.get("seasonal", False)), -x["score"])))

    # Meet the four lane floors before spending the remainder of the 20 slots.
    choose(OFFICE, lambda r: r["topic"] in verifiable)
    for _ in range(2):
        choose(LIFE, lambda r: bool(r.get("topic_en")))
    # A seasonal item must not hide the only evidenced local news question
    # behind both English slots. Keep the verified Zhihu slot and both English slots.
    local = set(vertical_feeds._RSS)
    for lane in (OFFICE, LIFE):
        if not any(r["lane"] == lane and r["tier"] == 1 for r in selected):
            local_available = any(r["lane"] == lane and r["tier"] == 1 and r["source"] in local for r in candidates)
            choose(lane, lambda r: r["tier"] == 1 and (not local_available or r["source"] in local))
    for lane in (PET, LIFE, OFFICE, TOOLS):
        for _ in range(3 - sum(r["lane"] == lane for r in selected)):
            choose(lane)
    if sum(r["lane"] == OFFICE for r in selected) < 4:
        choose(OFFICE)
    for tier, quota in TARGET.items():
        for r in candidates:
            if len(selected) >= 20 or used[tier] >= quota:
                break
            if r["tier"] == tier and r not in selected:
                take(r)
    for r in candidates:
        if len(selected) >= 20:
            break
        if r["tier"] == 2 and r not in selected:
            take(r)
    daily = []
    for lane in LANES:
        daily.extend([r for r in selected if r["lane"] == lane][:3])
    if reserves is not None:
        reserves.extend(r for r in candidates if r not in selected)
    return selected, daily, removed


def recommend(config, *, now=None, history=(), offline_only=False, feeds=None, _reserves=None):
    """Use production or explicitly supplied samples. Never enqueue work, persist a plan or approve a topic."""
    if type(offline_only) is not bool:
        raise ValueError("offline_only must be boolean")
    if now is not None and now.utcoffset() is None:
        raise ValueError("timezone_required")
    now = (now or datetime.now(_CST)).astimezone(_CST)
    previous, metrics = _history(config, now)
    if feeds is None:
        feeds = ({"items": [], "sources": []} if offline_only else vertical_feeds.collect(now=now))
    source_counts = Counter()
    items = list(_live(feeds["items"], now, source_counts))
    hot = Counter(r["source"] for r in items)
    board = [dict(r, matched=source_counts[r["source"]], heat_qualified=hot[r["source"]])
             for r in feeds["sources"]]
    catalog = evergreen.catalog(now.month)
    items.extend(dict(c, tier=2, heat=0, source="evergreen") for c in catalog)
    derived = list(_derivatives(metrics))
    items.extend(derived)
    guard = EnterprisePIIGate(getattr(config, "pii_blocklist_file", None))
    checked = [_score(row) for row in items if _quality(row, guard)]
    board.extend([
        dict(group="C", source="evergreen", count=len(catalog), status="local",
             matched=sum(r["tier"] == 2 for r in checked)),
        dict(group="history", source="own_metrics", count=len(metrics), status="local",
             matched=sum(r["tier"] == 3 for r in checked)),
    ])
    spare = [] if _reserves is None else _reserves
    before = len(spare)
    selected, daily, removed = _pool(checked, [*previous, *history], config, now, spare)
    usable = Counter((r["lane"], r["tier"]) for r in [*selected, *spare[before:]])
    counts = Counter(r["lane"] for r in selected)
    for source in board:
        source["selected"] = sum(x["source"] == source["source"] or
                                 (source["group"] == "history" and x["tier"] == 3) for x in selected)
    distribution = {str(t): sum(r["tier"] == t for r in selected) for t in TARGET}
    return dict(ok=all(counts[lane] >= 3 for lane in LANES), observed_at=now.isoformat(timespec="seconds"),
                offline_only=offline_only, items=selected, daily=daily, tiers=distribution,
                target={str(t): n for t, n in TARGET.items()}, sources=board, lane_counts=dict(counts),
                # Distinct topics left after every filter. Zero fresh means the lane runs on evergreen questions.
                lane_supply={lane: dict(fresh=usable[lane, 1], evergreen=usable[lane, 2], own_history=usable[lane, 3],
                                        evergreen_only=not usable[lane, 1]) for lane in LANES},
                excluded_recent=removed, history_days=14, history_titles=len(set(previous) | set(history)))


def strategy_report(config, *, offline_only=False, _reserves=None):
    """Advisory slots only. A recommendation neither approves a topic nor edits the calendar."""
    from . import retention
    from .strategy import ENGLISH, PLATFORMS, _ACCOUNT_LANE

    report = recommend(config, offline_only=offline_only, **({'_reserves': _reserves} if _reserves is not None else {}))
    accounts, used = {}, set()
    order = ("zhihu", *sorted(ENGLISH), *(p for p in PLATFORMS if p != "zhihu" and p not in ENGLISH))
    for platform in order:
        for item in report["items"]:
            if item["lane"] != _ACCOUNT_LANE[platform] or item["topic"] in used:
                continue
            if platform == "zhihu" and not zhihu_source_ready(config, item["topic"]):
                continue
            row = dict(item)
            if platform in ENGLISH:
                if not row.get("topic_en"):
                    continue
                row.update(topic=row["topic_en"], hooks=row["hooks_en"])
            check_lane(platform, row["topic"])
            used.add(item["topic"])
            accounts[platform] = row
            break
    return {"ok": report["ok"] and set(accounts) == set(PLATFORMS),
            "pre_analysis_report": {"recommendations": report, "account_topics": accounts,
                                    "creative_pools": retention.report(config)},
            "account_topics": accounts}
