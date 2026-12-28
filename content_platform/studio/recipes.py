"""Editorial evidence selects layouts. Only local presets reach the renderer."""
from __future__ import annotations

import json
import re

from .playbooks import get_playbook
from .runtime import assert_in_workspace

TEMPLATES = {
    "bilibili": "bili_explainer", "douyin_ai": "ai_chat_demo", "douyin_pet": "warm_journal",
    "shipinhao": "light_magazine_split", "kuaishou": "street_bold_sticker",
    "youtube_shorts": "yt_clean_tech", "tiktok": "tiktok_kinetic_pop",
}
_LAYOUTS = {
    "bili_explainer": ("横屏大纲逐章点亮，右侧同步实操", "#66E7FF", ["fade", "wipeleft", "smoothleft", "dissolve"]),
    "ai_chat_demo": ("暗色对话气泡逐条演示改写", "#6FFFE0", ["slideleft", "wipeup", "zoomin", "slideright"]),
    "warm_journal": ("暖光相纸配柔和溶解，给观察留时间", "#F6C698", ["fade", "dissolve", "fadegrays", "fade"]),
    "light_magazine_split": ("米白职场杂志分屏对照误区与做法", "#15685C", ["fade", "smoothleft", "wipeup", "dissolve"]),
    "street_bold_sticker": ("黄黑贴纸逐步讲清生活窍门", "#FFE22E", ["wipeup", "slideleft", "smoothright", "fade"]),
    "yt_clean_tech": ("通透构图配英文关键词高亮和细进度条", "#84FFDF", ["fade", "smoothright", "wipeleft", "dissolve"]),
    "tiktok_kinetic_pop": ("快切配下半屏英文逐词弹跳", "#FF95E5", ["zoomin", "slideright", "wipeup", "slideleft"]),
}


def _energy(signal):
    own = signal.get("performance", {})
    finish, views = own.get("completion_rate"), own.get("views")
    likes, saves = own.get("likes"), own.get("saves")
    if own.get("views_samples") != own.get("posts"):
        views = None
    if own.get("likes_samples") != own.get("posts"):
        likes = None
    if own.get("saves_samples") != own.get("posts"):
        saves = None
    short = signal.get("pacing") == "fast"
    # Treat lower completion as a reason to test a quicker demonstration.
    return (int(short) + int(signal.get("heat", 0) >= 75)
            + 2 * int(finish is not None and finish < 45)
            + int(bool(views and likes and likes / views >= 0.03))
            - int(bool(views and saves and saves / views >= 0.02)))


def make_recipe(platform, topic, accounts):
    """Recompute from measured features so edited JSON cannot inject filter expressions."""
    signal = accounts.get(platform, {})
    book = get_playbook(platform)
    if book["kind"] != "video":
        return None
    own = signal.get("performance", {})
    energy = _energy(signal)
    layout = TEMPLATES[platform]
    if layout == "warm_journal":
        pace = "gentle"
    elif platform in ("douyin_ai", "kuaishou", "tiktok") or (energy >= 2 and platform != "bilibili"):
        pace = "fast"
    else:
        pace = "steady"
    highlight = "word" if book["language"] == "en" else "phrase"
    numbered = re.search(r"\d|[一二三四五]个|[一二三四五]步|\b(?:two|three|four|five)\b", topic, re.I)
    if book["language"] != "en" and layout != "warm_journal" and (numbered or signal.get("formula") == "steps"):
        highlight = "number"
    style, accent, transitions = _LAYOUTS[layout]
    moves = ["push_in", "pan_right", "pull_out", "pan_left", "drift_up"]
    offset = int(platform in ("kuaishou", "tiktok")) + int(energy > 1) + int(signal.get("formula") == "contrast")
    moves = moves[offset:] + moves[:offset]
    if layout != "warm_journal":
        transitions = transitions[offset:] + transitions[:offset]
    mood = book["bgm"]
    posts = own.get("posts", 0)
    finish = own.get("completion_rate")
    history = f"近30天{posts}篇" if posts else "暂无本号样本"
    if finish is not None:
        history += f"，均值完播率{finish:g}%"
    strength = signal.get("heat") or 0
    sample = {"fast": "短节奏样本", "steady": "中长讲解样本"}.get(signal.get("pacing"), "无实测时长")
    reason = f"{history}，匹配热度{strength:g}，{sample}。{style}。按选题和旁白匹配配乐情绪。"
    return {"template_id": layout, "pacing": pace, "transitions": transitions,
            "camera_moves": moves + moves[:1], "highlight": highlight, "bgm_mood": mood,
            "accent": accent, "reason": reason}


def resolve_recipe(config, platform, topic="", *, _strategy_snapshot=None):
    """Recompute from the batch's frozen signals, or the current analysis for a single work."""
    data = _strategy_snapshot
    if data is None and config is not None:
        path = assert_in_workspace(config.workspace_dir / "weekly_strategy.json", config)
        if path.is_file():
            data = json.loads(path.read_bytes())
    accounts = (data or {}).get("pre_analysis_report", {}).get("accounts", {})
    return make_recipe(platform, topic, accounts)
