"""Production contracts shared by authors, renderers and acceptance."""

from __future__ import annotations

import re

from ..account_lane_gate import validate_account_lane
from . import accounts
from .accounts import ENGLISH, is_pet
from ..generation_quality_contract import validate_generation_quality_contract

CJK = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\U00020000-\U000323af]")
ARTICLES = ("juejin", "zhihu", "wechat")


def _article(width, height, style, maximum=2800, minimum=1800):
    return dict(width=width, height=height, language="zh", min_chars=minimum, max_chars=maximum,
                min_images=3, style=style, kind="article")


def _video(account):
    start, end = account.seconds
    return dict(width=1920 if account.landscape else 1080, height=1080 if account.landscape else 1920,
                language=account.language, voice=account.voice, bgm=account.bgm, min_seconds=start,
                max_seconds=end, style=account.style, kind="video")


ACCOUNT_SEEDS = {
    "juejin": ("AI 列的待办靠不靠谱？用几行 Python 查漏项", "用三条模拟记录核对任务和日期，再手工确认异常"),
    "zhihu": ("为什么 AI 写的周报很漂亮，却说不清做了什么？", "对照同一组模拟记录，区分已完成和还在等回复的事"),
    "wechat": ("开完会总漏事？让 AI 把原话变成待办清单", "把任务、负责人和日期分别对回原话，缺的先留空"),
    "xiaohongshu": ("用 AI 读长 PDF，怎么知道它没看错？", "找原文、查页码、看上下文，少走翻页的弯路"),
    "bilibili": ("AI 读长文会漏掉什么？拿一张活动通知试试", "把例外条件藏进模拟通知，示范怎样核对 AI 摘要"),
    "douyin_ai": ("AI 把待办写成已完成？周报这样改", "把三条便签分成已完成、进行中、待确认"),
    "douyin_pet": ("猫咪总爱蹭纸袋，怎么陪它玩更安心", "先剪掉提手、留好出口，再观察猫咪愿不愿意靠近"),
    "shipinhao": ("群里改了三次时间，怎么用 AI 找到最后的安排", "核对最后一次明确答复，再把未确认的提议单列"),
    "kuaishou": ("冰箱剩菜太多？拍照让 AI 帮你列菜单", "只展示食材，核对识别结果，再补上人数和厨具"),
    "youtube_shorts": ("Turn a Messy Desk Into a Packing List With AI", "Try a photo checklist and catch what the camera missed"),
    "tiktok": ("Can AI Fix a Chaotic Grocery List?", "Group groceries by aisle and check the odd item before shopping"),
}

PLAYBOOKS = {
    "juejin": _article(1280, 720, "轻实用 AI 工具教程，用日常小任务演示可运行的短代码、复现步骤、输出及局限"),
    "zhihu": _article(1280, 720, "从普通人的困惑切入，开篇回答问题，用真实出处、生活类比和对比表讲清例外"),
    "wechat": _article(900, 383, "杂志式排版，从职场里的一个小麻烦讲起，给出照做步骤和核对清单", 3200),
    "xiaohongshu": dict(width=1080, height=1440, language="zh", min_images=5, max_images=7,
                       style="给新手的日常省事笔记，摄影封面讲明好处，一张卡解决一个小问题", kind="cards"),
    **{name: _video(account) for name, account in accounts.VIDEO.items()},
}


def get_playbook(platform: str) -> dict:
    if platform == "master":
        return _article(1280, 720, "零基础读者能跟做的完整科普母稿，事实可复核，明确示例与实测的区别", 3000, 2200)
    if platform not in PLAYBOOKS:
        raise ValueError("unknown_studio_account")
    audience = (accounts.VIDEO[platform].audience if platform in accounts.VIDEO else
                "AI 工具实操初学者" if platform == "juejin" else "没有技术背景的普通读者和上班族")
    return dict(PLAYBOOKS[platform], platform=platform, audience=audience)


def check_lane(platform: str, topic: str) -> dict:
    get_playbook(platform)
    if is_pet(platform):
        if not re.search(r"猫|狗|萌宠|宠物|幼犬|犬只|柯基|金毛犬|柴犬|拉布拉多犬|兔子|仓鼠|鹦鹉|\b(?:cats?|dogs?|pets?|kitten|puppy)\b", topic, re.I) or re.search(
            r"办公|会议纪要|报表|数据库|提效|自动化|工作流|[Ee]xcel|SQL|\bAI\b", topic, re.I
        ):
            raise ValueError("pet_lane_mismatch")
        return validate_account_lane(dict(account_key=platform, lane="pet_healing", content_line="healing_moments"))
    if platform == "douyin_ai":
        return validate_account_lane(dict(account_key=platform, lane="real_world_ai_implementation_v1",
                                          content_line="practical_demo"))
    return {"passed": True, "account_key": platform}


# Match platform-specific invitations, not everyday uses of money, saved items or UI controls.
_BILI_INVITATION = re.compile(
    r"弹幕|三连(?![拍胜冠问跳休击发音号屏续])|"
    r"(?:点赞|收藏|关注|支持|打赏)[、，,和与 ]{0,4}投币|投币[、，,和与 ]{0,4}(?:点赞|收藏|关注|支持|打赏)|"
    r"(?:^|记得|欢迎|请|别忘了|帮我|给我|给视频|给作者)投币(?=[！!。，,？?\s]|$)|"
    r"\bcoins?(?:\s+it)?(?:\s*,\s*(?:and\s+)?|\s+(?:and|&)\s+)favou?rite\b"
    r"(?=\s*(?:[,.!?;:]|$|(?:this|it|the video)\b))|"
    r"(?:^|[.!?;,:]|\b(?:please|and|then|now|can you|remember to|don't forget to|(?:drop|leave|post|send) (?:a|your)))\s*"
    r"comment\b[^.!?;:\n]{0,96}\bon[ -](?:(?:the|your) )?screen\b",
    re.I | re.M,
)


def check_invitation(platform: str, lines: list[str]) -> None:
    if platform != "bilibili" and _BILI_INVITATION.search("\n".join(lines)):
        raise ValueError("platform_cta_mismatch")


def validate_script(platform: str, topic: str, lines: list[str], *, scenes=None,
                    title="", subtitle="") -> dict:
    lane = check_lane(platform, topic)
    book = get_playbook(platform)
    if book["kind"] != "video" or not 4 <= len(lines) <= 6:
        raise ValueError("storyboard_size")
    check_invitation(platform, lines)
    if platform in ENGLISH and any(CJK.search(line) or not re.search("[a-zA-Z]", line) for line in lines):
        raise ValueError("english_script_required")
    if book["language"] == "zh" and any(not re.search(r"[\u3400-\u9fff]", line) for line in lines):
        raise ValueError("chinese_script_required")
    if is_pet(platform):
        check_lane(platform, " ".join(lines))
        if "执业兽医" not in "".join(lines):
            raise ValueError("vet_disclaimer_missing")
    from . import exposition

    beats, ledger = [], []
    if scenes is not None and [s["narration"] for s in scenes] != lines:
        raise ValueError("evidence_mismatch")
    for i, line in enumerate(lines):
        comp = scenes[i].get("component") if scenes else None
        if comp:
            if scenes[i].get("semantic_review") != exposition.seal(platform, topic, scenes[i], title, subtitle):
                raise ValueError("semantic_review_mismatch")
            basis = comp["basis"]
            check = comp["check"]
            source = comp["url"] if basis == "fact" else check
            status = "illustrative" if basis == "example" else "pending_validation"
            if check.strip() == line.strip():
                raise ValueError("circular_evidence")
        else:
            if exposition.unsupported_label(line, platform, ()):
                raise ValueError("unsupported_fact")
            # Old editorial examples are illustrations, not real measurements.
            basis, status = "example", "illustrative"
            source = check = "Replay the example and compare the observed steps with the stated result."
        ledger.append(dict(claim=line, basis=basis, status=status, source=source,
                           **({"quote": comp["quote"]} if basis == "fact" else {})))
        beats.append(dict(beat_id=str(i), content_job="hook" if i == 0 else "cta" if i == len(lines)-1 else "demo",
                          claim=line, evidence=check, viewer_result=lines[min(i+1, len(lines)-1)]))
    contract = dict(audience=book["audience"], repeated_task=topic, ai_intervention="storyboard, imagery and narration",
                    verifiable_result=lines[-2], human_handoff="review the rendered pack before manual upload",
                    viewer_promise=lines[1], beats=beats, account=lane,
                    hook=dict(scene=topic, conflict=lines[0], consequence=lines[1], watch_reason=lines[-2]),
                    evidence_ledger=ledger,
                    failure_boundary=dict(trigger="missing evidence", failure_mode="unverified demonstration",
                                          verification_action="repeat the steps and compare the result",
                                          authority_limit="manual review only"),
                    cta=dict(audience_identity=platform, specific_question=lines[-1], next_value=lines[-2]))
    return validate_generation_quality_contract(contract, beat_count_range=(4, 6))
