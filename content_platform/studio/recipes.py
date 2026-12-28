"""Editorial evidence selects layouts. Only local presets reach the renderer."""
from __future__ import annotations

import json
import re

from .playbooks import get_playbook
from .runtime import assert_in_workspace

_ACCENTS = {
    "bilibili": "#66E7FF", "douyin_ai": "#FFF060", "douyin_pet": "#FFE9C3",
    "shipinhao": "#97F9CE", "kuaishou": "#FFBC65", "youtube_shorts": "#87FF8D", "tiktok": "#FC91E2",
}
_LAYOUTS = {
    "bili_explainer": ("横屏分章，左右对照", ["fade", "wipeleft", "smoothleft", "dissolve"]),
    "kinetic_pop": ("逐词弹跳，强调开场结果", ["slideleft", "wipeup", "zoomin", "slideright"]),
    "warm_journal": ("柔和画框，给观察留时间", ["fade", "dissolve", "smoothright", "smoothleft"]),
    "bold_headline": ("大字分步，方便看完照做", ["wipeup", "slideleft", "smoothright", "fade"]),
    "global_shorts": ("英文逐词强调，先展示效果", ["zoomin", "slideright", "wipeup", "dissolve"]),
}
_MUSIC = {
    "tech_pulse": "电子脉冲跟随操作节拍", "office_lofi": "轻拍衬托职场旁白",
    "pet_warm": "温暖原声配合宠物观察", "global_upbeat": "流行鼓点配合英文重音",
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
    # Preserve one high-energy Chinese slot and a separate step-by-step demonstration.
    pop = ("kuaishou" if _energy(accounts.get("kuaishou", {})) > _energy(accounts.get("douyin_ai", {}))
           else "douyin_ai")
    layout = {
        "bilibili": "bili_explainer", "douyin_pet": "warm_journal", "shipinhao": "bold_headline",
        "douyin_ai": "kinetic_pop" if pop == "douyin_ai" else "bold_headline",
        "kuaishou": "kinetic_pop" if pop == "kuaishou" else "bold_headline",
        "youtube_shorts": "global_shorts", "tiktok": "kinetic_pop" if energy >= 2 else "global_shorts",
    }[platform]
    if layout == "warm_journal":
        pace = "gentle"
    elif layout in ("global_shorts", "kinetic_pop") or (energy >= 2 and layout != "bili_explainer"):
        pace = "fast"
    else:
        pace = "steady"
    highlight = "word" if layout in ("kinetic_pop", "global_shorts") else "phrase"
    numbered = re.search(r"\d|[一二三四五]个|[一二三四五]步|\b(?:two|three|four|five)\b", topic, re.I)
    if layout not in ("warm_journal", "global_shorts") and (numbered or signal.get("formula") == "steps"):
        highlight = "number"
    style, transitions = _LAYOUTS[layout]
    moves = ["push_in", "pan_right", "pull_out", "pan_left", "drift_up"]
    offset = int(platform in ("kuaishou", "tiktok")) + int(energy > 1) + int(signal.get("formula") == "contrast")
    moves = moves[offset:] + moves[:offset]
    transitions = transitions[offset:] + transitions[:offset]
    mood = book["bgm"]
    posts = own.get("posts", 0)
    finish = own.get("completion_rate")
    history = f"近30天{posts}篇" if posts else "暂无本号样本"
    if finish is not None:
        history += f"，均值完播率{finish:g}%"
    strength = signal.get("heat") or 0
    sample = {"fast": "短节奏样本", "steady": "中长讲解样本"}.get(signal.get("pacing"), "无实测时长")
    reason = f"{history}，匹配热度{strength:g}，{sample}。{style}，{_MUSIC[mood]}。"
    return {"template_id": layout, "pacing": pace, "transitions": transitions,
            "camera_moves": moves + moves[:1], "highlight": highlight, "bgm_mood": mood,
            "accent": _ACCENTS[platform], "reason": reason}


def resolve_recipe(config, platform, topic="", *, _strategy_snapshot=None):
    """Recompute from the batch's frozen signals, or the current analysis for a single work."""
    data = _strategy_snapshot
    if data is None and config is not None:
        path = assert_in_workspace(config.workspace_dir / "weekly_strategy.json", config)
        if path.is_file():
            data = json.loads(path.read_bytes())
    accounts = (data or {}).get("pre_analysis_report", {}).get("accounts", {})
    return make_recipe(platform, topic, accounts)
