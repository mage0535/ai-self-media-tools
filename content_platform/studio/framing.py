"""How a supplied picture sits on screen, decided scene by scene from what the line says.

The account is never an input. The words, the kind of evidence, the picture's shape, the neighbouring
scene, the film's director recipe and this week's openings are.
"""
from __future__ import annotations

import re

from .accounts import _ON_CAMERA

FULL, SPLIT, FRAMED = "full_bleed", "split_focus", "framed_editorial"
FRAMINGS = (FULL, SPLIT, FRAMED)
_WINDOWS = {FULL: ((0, 0, 1080, 1920), (0, 0, 1920, 1080)),
            SPLIT: ((0, 0, 1080, 900), (0, 0, 1140, 718)),
            FRAMED: ((91, 408, 898, 838), (480, 176, 960, 540))}

# Each pattern is one independent reason, so a repeated word never counts twice.
_WATCH = (_ON_CAMERA[0], _ON_CAMERA[1], _ON_CAMERA[2], re.compile(
    r"盯|嗅|闻|舔|走近|走过|走开|钻|趴|蜷|耳朵|尾巴|眼神|看着你|抬头|低头|打哈欠|呼噜|"
    r"\b(?:sniff\w*|lick\w*|star(?:e|es|ing)|ears?|tail|yawn\w*|purr\w*|curl\w* up|walks? (?:up|over|away))\b", re.I))
_DO = (re.compile(r"先.{0,24}再|第[一二三四五]步?|接着|然后|点击|点开|打开|输入|勾选|拖到|按下|\b(?:first|next|then|step \w+|click|tap|open|type|drag)\b", re.I),
       re.compile(r"对比|区别|相比|而不是|换成|之前.{0,16}之后|前后|一边.{0,16}一边|\b(?:versus|vs|compared?|instead of|before and after|difference)\b", re.I),
       re.compile(r"记住|关键|要点|重点|检查|核对|确认|\b(?:remember|key point|check|make sure)\b", re.I))
_WHY = (re.compile(r"因为|所以|原因|为什么|是由于|\b(?:because|reason|why|so that)\b", re.I),
        re.compile(r"其实|说明|意味着|不代表|不等于|通常|往往|并不是|\b(?:actually|means?|usually|tends? to|not always)\b", re.I))
_LISTED = re.compile(r"清单|逐[项条]|打勾|参数|规格|对照表|表格|配比|用量表|\b(?:checklists?|specs?|parameters?|table of)\b", re.I)
_AMOUNT = re.compile(r"(?:\d+(?:\.\d+)?|[一二两三四五六七八九十]+)\s*(?:张|克|毫升|次|天|份|件|片|勺|元|度|厘米|分钟|小时|%|cm|mm|ml|kg|g)(?![A-Za-z])", re.I)
_PAIRED = ("compare", "metric", "source", "steps", "io")

# The director's layout and story shape lean towards one framing. They never decide alone.
_LAYOUT = {"evidence_hero": FULL, "split_compare": SPLIT, "vertical_timeline": SPLIT, "chat_thread": SPLIT,
           "editorial_sheet": FRAMED}
_ARC = {"scene_story": FULL, "pain_question": FULL, "step_checklist": SPLIT, "contrast_fix": SPLIT,
        "deep_breakdown": FRAMED, "myth_bust": FRAMED}


def window(width, height, framing=None):
    """Left, top, width and height of the picture. Films made before framings existed used the frame."""
    return _WINDOWS[framing or FRAMED][width > height]


def _reasons(patterns, text):
    return sum(bool(p.search(text)) for p in patterns)


def listed(scene):
    """A pure list, table or set of amounts. A real picture could only decorate it."""
    line, kind = scene["narration"], (scene.get("board") or {}).get("kind")
    amounts = len(_AMOUNT.findall(line))
    if amounts >= 3 or amounts == 2 and kind in _PAIRED:
        return True
    return bool(_LISTED.search(line)) and not _reasons(_WATCH, line)


def _possible(scene, item, size):
    from . import scene_media
    found = []
    for name in item.get("framings") or FRAMINGS:
        _, _, w, h = window(*size, name)
        if item["evidence_kind"] == scene_media.SCREEN:
            # Writing over an interface could hide the very thing it proves.
            if name == FULL:
                continue
            try:
                scene_media.crop_for(item["union_box"], item["size"], w / h)
            except ValueError:
                continue
        elif name == FULL and item.get("size"):
            shape = item["size"][0] / item["size"][1] / (w / h)
            if min(shape, 1 / shape) < .5:       # More than half the picture would be cut away.
                continue
        if name == SPLIT and not 2 <= len((scene.get("board") or {}).get("items") or ()) <= 3:
            continue
        found.append(name)
    return found or [FRAMED]


def choose(scene, item, recipe, size, *, opening=False, before=()):
    """One framing for one scene. `before` holds the framings already chosen for the scenes just before it."""
    names = _possible(scene, item, size)
    line = "\n".join((scene["narration"], scene.get("headline") or ""))
    kind = (scene.get("board") or {}).get("kind")
    score = {FULL: 1.0 * min(2, _reasons(_WATCH, line)) + 1.0 * opening + .4 * (kind == "observation"),
             SPLIT: 1.0 * min(2, _reasons(_DO, line)) + .6 * (kind in (*_PAIRED, "branch")) + 1.0 * (item["evidence_kind"] == "screen_recording"),
             FRAMED: 1.0 * _reasons(_WHY, line) + .5 + .6 * (item["evidence_kind"] == "illustration")}
    for leaning, weight in ((_LAYOUT.get(recipe.get("spatial_layout")), .5), (_ARC.get(recipe.get("narrative_arc")), .3)):
        if leaning:
            score[leaning] += weight
    if before:
        score[before[-1]] = score.get(before[-1], 0) - 1.2
        if len(before) > 1 and before[-1] == before[-2] and len(names) > 1:
            names = [n for n in names if n != before[-1]]
    if opening:
        recent = recipe.get("recent_openings") or []
        fresh = [n for n in names if f"{n}:{recipe.get('visual_skin')}" not in recent]
        names = fresh or names
        if recent:
            score[recent[-1].split(":")[0]] = score.get(recent[-1].split(":")[0], 0) - .6
    return max(names, key=lambda n: (score[n], -FRAMINGS.index(n)))


def plan(scenes, media, recipe, size):
    """Framing by scene number. None means the scene keeps its native board instead of spare stock footage."""
    chosen, before = {}, []
    for i, scene in enumerate(scenes):
        item = media.get(scene["scene"])
        if not item:
            before = []
            continue
        # Only footage we searched for may be left out. A picture a person supplied is always shown.
        if i and item.get("optional") and listed(scene):
            chosen[scene["scene"]], before = None, []
            continue
        name = chosen[scene["scene"]] = choose(scene, item, recipe, size, opening=not i, before=before)
        before.append(name)
    return chosen
