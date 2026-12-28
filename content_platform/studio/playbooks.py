"""Production contracts shared by authors, renderers and acceptance."""

from __future__ import annotations

import re

from ..account_lane_gate import validate_account_lane
from ..generation_quality_contract import validate_generation_quality_contract

CJK = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\U00020000-\U000323af]")
ARTICLES = ("juejin", "zhihu", "wechat")
ENGLISH = ("youtube_shorts", "tiktok")


def _article(width, height, style, maximum=2800, minimum=1800):
    return dict(width=width, height=height, language="zh", min_chars=minimum, max_chars=maximum,
                min_images=3, style=style, kind="article")


def _video(start, end, voice, bgm, style, landscape=False):
    return dict(width=1920 if landscape else 1080, height=1080 if landscape else 1920,
                language=voice[:2], voice=voice, bgm=bgm, min_seconds=start, max_seconds=end,
                style=style, kind="video")


PLAYBOOKS = {
    "juejin": _article(1280, 720, "硬核技术实战，交代复现环境、命令、可验证输出与边界"),
    "zhihu": _article(1280, 720, "开篇直接给出结论，以可溯源引用和对比表检验论点，分析反例"),
    "wechat": _article(900, 383, "杂志式排版，用一个真实场景串起层次分明的短段与核对清单", 2600),
    "xiaohongshu": dict(width=1080, height=1440, language="zh", min_images=5, max_images=7,
                       style="中文实操笔记，摄影封面大字钩子，每张卡演示一步", kind="cards"),
    "bilibili": _video(60, 120, "zh-CN-YunyangNeural", "tech_pulse", "中文深度拆解，三连与弹幕交流", True),
    "douyin_ai": _video(35, 60, "zh-CN-YunxiNeural", "tech_pulse", "暗调科技摄影，节奏男声，真实 AI 实操"),
    "douyin_pet": _video(30, 50, "zh-CN-XiaoxiaoNeural", "pet_warm", "暖光宠物实景，温暖女声，执业兽医免责"),
    "shipinhao": _video(45, 75, "zh-CN-YunyangNeural", "office_lofi", "沉稳职场声线，办公摄影与易读大字幕"),
    "kuaishou": _video(30, 55, "zh-CN-YunjianNeural", "tech_pulse", "直接演示，高对比摄影与明快转场"),
    "youtube_shorts": _video(30, 55, "en-US-AndrewMultilingualNeural", "global_upbeat",
                             "US English, practical demo, polished cinematic tech photography"),
    "tiktok": _video(25, 45, "en-US-AriaNeural", "global_upbeat",
                     "Fast conversational US English, kinetic cuts, high contrast photography"),
}


def get_playbook(platform: str) -> dict:
    if platform == "master":
        return _article(1280, 720, "完整技术母稿，事实可复核，明确示例与实测的区别", 3000, 2200)
    if platform not in PLAYBOOKS:
        raise ValueError("unknown_studio_account")
    return dict(PLAYBOOKS[platform])


def check_lane(platform: str, topic: str) -> dict:
    get_playbook(platform)
    if platform == "douyin_pet":
        if not re.search(r"猫|狗|萌宠|宠物|幼犬|犬只|兔子|仓鼠|鹦鹉|\b(?:cats?|dogs?|pets?|kitten|puppy)\b", topic, re.I) or re.search(
            r"办公|会议纪要|报表|数据库|提效|自动化|工作流|[Ee]xcel|SQL|\bAI\b", topic, re.I
        ):
            raise ValueError("pet_lane_mismatch")
        return validate_account_lane(dict(account_key=platform, lane="pet_healing", content_line="healing_moments"))
    if platform == "douyin_ai":
        return validate_account_lane(dict(account_key=platform, lane="real_world_ai_implementation_v1",
                                          content_line="practical_demo"))
    return {"passed": True, "account_key": platform}


def validate_script(platform: str, topic: str, lines: list[str]) -> dict:
    lane = check_lane(platform, topic)
    book = get_playbook(platform)
    if book["kind"] != "video" or not 4 <= len(lines) <= 6:
        raise ValueError("storyboard_size")
    if platform in ENGLISH and any(CJK.search(line) or not re.search("[a-zA-Z]", line) for line in lines):
        raise ValueError("english_script_required")
    if book["language"] == "zh" and any(not re.search(r"[\u3400-\u9fff]", line) for line in lines):
        raise ValueError("chinese_script_required")
    if platform == "douyin_pet":
        check_lane(platform, " ".join(lines))
        if "执业兽医" not in "".join(lines):
            raise ValueError("vet_disclaimer_missing")
    beats = [dict(beat_id=str(i), content_job="hook" if i == 0 else "cta" if i == len(lines)-1 else "demo",
                  claim=line, evidence=line, viewer_result=lines[min(i+1, len(lines)-1)]) for i, line in enumerate(lines)]
    contract = dict(audience=book["style"], repeated_task=topic, ai_intervention="storyboard, imagery and narration",
                    verifiable_result=lines[-2], human_handoff="review the rendered pack before manual upload",
                    viewer_promise=lines[1], beats=beats, account=lane,
                    hook=dict(scene=topic, conflict=lines[0], consequence=lines[1], watch_reason=lines[-2]),
                    evidence_ledger=[dict(claim=line, status="illustrative", source=f"storyboard shot {i+1}")
                                     for i, line in enumerate(lines)],
                    failure_boundary=dict(trigger="missing evidence", failure_mode="unverified demonstration",
                                          verification_action="repeat the steps and compare the result",
                                          authority_limit="manual review only"),
                    cta=dict(audience_identity=platform, specific_question=lines[-1], next_value=lines[-2]))
    return validate_generation_quality_contract(contract, beat_count_range=(4, 6))
