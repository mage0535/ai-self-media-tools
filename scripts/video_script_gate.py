#!/usr/bin/env python3
"""短视频脚本质量门禁（2026-08-14 基于中英文爆款方法论创建）

综合来源：
- 抖音爆款策划师（yaojingang）：完播率优化 4 条（开头3秒抛场景悬念/每10秒新信息点/结尾前置/口播≤60秒）
- douyin-script（5tldr/claude-skills）：黄金3秒 4 类型（悬念/利益/反常识/共鸣）+ 60秒结构（Hook→痛点→干货→总结→互动）
- tiktok-viral-hooks（shixinzhang）：7 种观众心理钩子 + 第7/14/21秒 retention moves
- 杜杜老师抖音笔记：7 心理钩子 + 流量口诀（开头定生死/悬念多完播高/争议多评论多/共鸣多点赞多/实用多收藏多）

检查维度：开头3秒钩子 / 信息点密度 / 结尾互动 / 口语化（短句+无AI套话）/ 每段长度 / 情绪词 / 争议或共鸣点
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# AI 套话/机器感词（命中即扣分）
AI_CLICHES = [
    "首先", "其次", "最后", "总之", "综上所述", "值得注意的是",
    "不仅如此", "总而言之", "简单来说", "需要注意的是", "让我们来",
    "接下来", "除此之外", "换句话说", "这意味着", "事实上",
    "not only", "furthermore", "moreover", "additionally", "in conclusion",
]
# 钩子类型关键词（开头 3 秒应命中至少 1 类）
HOOK_PATTERNS = {
    "悬念": [r"为什么", r"怎么办", r"如何", r"竟然", r"居然", r"没想到", r"秘密", r"真相", r"后悔没", r"不会告诉你", r"结果它", r"结果居然", r"[?？]"],
    "利益": [r"赚", r"省", r"免费", r"学会", r"月入", r"涨", r"提升", r"技巧", r"攻略", r"\d+分钟学会", r"\d+秒", r"\d+万", r"\d+块", r"\d+元", r"攒下", r"存下", r"多赚"],
    "反常识": [r"别", r"千万别", r"都错了", r"一直", r"原来", r"错了", r"误区", r"别再做", r"浪费时间", r"反而", r"更差", r"根本", r"第一步就", r"\d+%的人", r"90%", r"别再", r"stop\b", r"wrong", r"mistake", r"worse", r"don't use", r"overrated", r"waste of time"],
    "共鸣": [r"有没有人", r"是不是", r"你也", r"都一样", r"打工", r"打工人", r"头疼", r"崩溃", r"烦", r"想放弃", r"坚持不下去", r"emo", r"身份", r"农村", r"宝妈", r"新手", r"月薪"],
}
# 情绪词（真实感信号）
EMOTION_WORDS = ["气死", "离谱", "太爽", "崩溃", "后悔", "惊喜", "意外", "心疼", "绝了", "真香", "emo", "难受", "炸裂", "跪了", "离谱", "frustrating", "frustrated", "amazing", "awesome", "love", "hate", "annoying", "exhausted", "tired of", "worth it", "insane", "game changer", "nightmare", "genius", "ridiculous"]
# 互动引导（结尾应有）
CTA_PATTERNS = [r"关注", r"点赞", r"收藏", r"评论", r"扣\d", r"回复", r"评论区", r"转发", r"关注我", r"下期", r"follow", r"like", r"comment", r"share", r"tell me", r"try it"]


def check_hook(text: str) -> dict:
    head = text[:120]
    hits = {}
    for name, pats in HOOK_PATTERNS.items():
        matched = [p for p in pats if re.search(p, head, re.IGNORECASE)]
        if matched:
            hits[name] = matched
    return {"passed": len(hits) >= 1, "hook_types": list(hits.keys()), "matched": hits}


def check_ai_cliches(text: str) -> dict:
    found = [c for c in AI_CLICHES if c in text]
    return {"passed": len(found) == 0, "found": found}


def check_cta(text: str) -> dict:
    found = [p for p in CTA_PATTERNS if re.search(p, text[-200:], re.IGNORECASE)]
    return {"passed": len(found) >= 1, "found": found}


def check_emotion(text: str) -> dict:
    lowered = text.casefold()
    found = [w for w in EMOTION_WORDS if w.casefold() in lowered]
    return {"passed": len(found) >= 1, "found": found}


def check_segments(segments: list[str], lang: str) -> dict:
    issues = []
    for i, seg in enumerate(segments, 1):
        length = len(seg)
        if lang == "zh":
            if length > 80:
                issues.append(f"段{i} 过长({length}字>80)")
        else:
            if length > 100:
                issues.append(f"seg{i} too long({length}chars>100)")
    return {"passed": len(issues) == 0, "issues": issues}


def check_subtitle_line_budget(subtitles: list[str], max_chars: int = 19) -> dict:
    """2026-09-21 固化：竖屏字幕单行不超过 19 字（1080p 屏幕安全区 ≤ 650px，防止手机裁切越界）"""
    overflows = [s.strip() for s in subtitles if len(s.strip()) > max_chars]
    return {"passed": len(overflows) == 0, "overflows": overflows, "max_allowed": max_chars}


def check_info_density(segments: list[str], min_points: int = 3) -> dict:
    """每 10 秒应有新信息点 → 8 段至少 3 段含具体数字/工具名/结果"""
    dense = 0
    for seg in segments:
        has_num = bool(re.search(r"\d+", seg))
        has_tool = bool(re.search(r"[A-Z][a-zA-Z]{2,}", seg)) or bool(re.search(r"[\u4e00-\u9fff]{2,}", seg))
        has_result = bool(re.search(r"成功|失败|涨|降|提升|结果|测试|实测|win|lose|result|test", seg, re.I))
        if has_num and (has_tool or has_result):
            dense += 1
    return {"passed": dense >= min_points, "dense_segments": dense, "required": min_points}


def check_save_value(segments: list[str]) -> dict:
    """2026-08-16 新增（公众号文章洞察 [012][103]）：抖音收藏率权重 TOP1。
    收藏型内容 = 可保存复用信息（步骤清单/模板/参数/避坑），结尾有收藏引导更佳。
    """
    save_signals = [r"步骤", r"清单", r"模板", r"参数", r"避坑", r"教程", r"免费", r"合集", r"整理",
                    r"收藏", r"保存", r"先用", r"直接抄", r"拿去用", r"干货",
                    # 2026-08-17 英文适配：收藏型内容信号词
                    r"list", r"template", r"checklist", r"steps", r"guide", r"free",
                    r"save", r"bookmark", r"copy", r"workflow", r"tools?", r"tips"]
    has_content = sum(1 for s in segments if any(re.search(p, s, re.IGNORECASE) for p in save_signals))
    tail = " ".join(segments[-1:])
    has_guide = bool(re.search(r"收藏|保存|先收|存下|建议收藏|save this|bookmark|save for later|save it", tail, re.IGNORECASE))
    return {"passed": has_content >= 1 and has_guide, "content_hits": has_content, "save_guide": has_guide}


def check_engagement_comment(script_text: str) -> dict:
    """2026-08-16 新增（公众号文章洞察 [095]）：抖音高质量评论率权重高于点赞。
    有效评论 = 10字以上观点/提问/经验；禁止封闭问答（'你学会了吗'只回会/不会）。
    结尾必须开放提问/制造争议/布置任务/自建评论区氛围。
    """
    tail = script_text[-200:]
    closed = re.search(r"你学会了吗|学会了吗|好不好用\?|是不是很简单|你们觉得呢$|did you like it\?|was it helpful\?|right\?$", tail, re.IGNORECASE)
    open_question = re.search(r"什么|怎么|吗|呢|哪|最大|卡点|观点|站队|扣\d|回复|评论区|what|how|which|your favorite|your fav|comment|tell me|share", tail, re.IGNORECASE)
    task = re.search(r"评论区.*(留下|发|分享|扣|回复|交流|给)|comment.*(below|your)|share.*(your|below)", tail, re.IGNORECASE)
    return {
        "passed": bool(open_question or task) and not closed,
        "closed_question": bool(closed),
        "open_question": bool(open_question or task),
    }


def validate_script(script_text: str, lang: str = "zh") -> dict:
    segments = [s.strip() for s in re.split(r"\n\s*\n", script_text) if s.strip()]
    checks = {
        "hook_3s": check_hook(script_text),
        "ai_cliches": check_ai_cliches(script_text),
        "cta": check_cta(script_text),
        "emotion": check_emotion(script_text),
        "segments": check_segments(segments, lang),
        "info_density": check_info_density(segments),
        "save_value": check_save_value(segments),
        "engagement_comment": check_engagement_comment(script_text),
    }
    failed = [k for k, v in checks.items() if not v["passed"]]
    return {
        "passed": not failed,
        "segment_count": len(segments),
        "checks": checks,
        "failed": failed,
    }



def validate_original_knowledge_script(script_text: str) -> dict:
    """Operational tutorials use action and evidence; no forced emotion/comment bait."""
    segments=[s.strip() for s in re.split(r"\n\s*\n",script_text) if s.strip()]
    tail=segments[-1] if segments else ""
    numeric=r"(?:\d+|[一二三四五六七八九十]+)(?:条|份|次|类|行)|B\d+"
    dense=sum(bool(re.search(numeric,s)) for s in segments)
    steps=sum(bool(re.search(r"(?:按.*计数|比较.*集合|分别.*编号|核对.*(?:原始|业务)|保存.*(?:基准|原表|清单))",s)) for s in segments)
    actions=bool(re.search(r"保存.*基准.*原表.*清单",tail) and re.search(r"(?:负责人|人工).*检查.*再.*确认",tail))
    boundary=bool(re.search(r"公开自制|公开.*示例|样例",script_text) and re.search(r"不要直接删除|先.*核对.*再.*判断",script_text))
    false_success=bool(re.search(r"(?:已|已经)(?:确认|完成|交付)|核对通过(?:了|！|。|，|$)|保证.*(?:成功|无误)",script_text))
    checks={"hook_3s":check_hook(script_text),"ai_cliches":check_ai_cliches(script_text),
        "cta":{"passed":actions,"kind":"save_materials_and_human_confirmation"},
        "segments":{"passed":len(segments)==8 and check_segments(segments,'zh')['passed'] and 280<=len(script_text)<=420},
        "info_density":{"passed":dense>=3,"dense_segments":dense,"required":3,"chinese_quantity_words_included":True},
        "operational_steps":{"passed":steps>=3,"concrete_step_count":steps},
        "risk_and_boundary":{"passed":boundary and not false_success,"false_completed_claim":false_success},
        "save_value":check_save_value(segments)}
    failed=[k for k,v in checks.items() if not v['passed']]
    return {"passed":not failed,"profile":"original_knowledge_operational_tutorial","segment_count":len(segments),"checks":checks,"failed":failed}


def _bound_original_profile(text):
    import os
    scope=os.environ.get('MEDIA_QUALIFIED_VISION_SCOPE_PATH')
    if not scope:return None
    from content_platform.native_layout import PROJECT
    from content_platform.original_knowledge import _bytes,read_original_inputs
    from content_platform.store import Store
    ref=json.loads(_bytes(scope,private=True));store=Path(os.environ.get('NATIVE_VIDEO_STORE_PATH',''))
    if store!=PROJECT / 'data/state.db':raise ValueError('script_original_actual_store_required')
    proof=read_original_inputs(Store(store),ref['job_id'],ref)
    if text!='\n\n'.join(proof['beats']):raise ValueError('script_original_frozen_narration_changed')
    return validate_original_knowledge_script(text)


def main() -> int:
    ap = argparse.ArgumentParser(description="短视频脚本质量门禁")
    ap.add_argument("script", help="脚本文件路径")
    ap.add_argument("--lang", default="zh", choices=["zh", "en"])
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    text = Path(args.script).read_text(encoding="utf-8")
    result = _bound_original_profile(text) or validate_script(text, args.lang)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("passed") else 1
    else:
        print(f"脚本质量: {'✅ PASS' if result['passed'] else '❌ FAIL'}")
        print(f"  段数: {result['segment_count']}")
        for k, v in result["checks"].items():
            status = "✅" if v["passed"] else "❌"
            detail = json.dumps(v, ensure_ascii=False)[:80]
            print(f"  {status} {k}: {detail}")
        if result["failed"]:
            print(f"  失败项: {result['failed']}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
