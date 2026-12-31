"""Compose and bind shot directions before acquiring a rendering lease."""

from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from pathlib import Path

from .gates import PlainLanguageGate, PlatformComplianceGate
from .playbooks import ENGLISH, check_invitation

# Every camera setup shares the same performer, light and palette. Do not let
# free-form scene text replace the character between the reference and a cut.
_PROFILES = {
    "bilibili": ("man", "short black curls", "indigo overshirt", "blue workshop table",
                 "soft side light", "slate blue and ice", "documentary realism"),
    "douyin_ai": ("woman", "black bob", "charcoal jacket", "graphite desk",
                  "moody cyan rim light", "teal and charcoal", "high contrast photography"),
    "shipinhao": ("man", "neat chestnut crop", "sage cotton shirt", "bright shared office",
                  "natural window backlight", "ivory and sage", "editorial photography"),
    "kuaishou": ("woman", "dark hair in a bun", "red linen blouse", "sunny apartment",
                 "warm window light", "red and amber", "candid saturated photography"),
    "douyin_pet": ("woman", "black ponytail", "cream sweater", "tidy living room",
                   "soft window light", "apricot and honey", "hand-painted watercolor storybook"),
    "youtube_shorts": ("woman", "brown curls", "mint pullover", "airy home studio",
                       "natural window backlight", "white and cool mint", "clean product photography"),
    "tiktok": ("woman", "brown high ponytail", "magenta jacket", "daylight loft",
               "bright directional light", "magenta and cobalt", "punchy street photography"),
}
_CAMERA = {"hook": "Close-up", "pain": "Medium shot", "solution": "Over-the-shoulder",
           "payoff": "Close-up", "cta": "Medium shot"}
_EXTREME_VIEW = re.compile(
    r"\b(?:top[ -]*down|over[ -]*head|(?:bird|worm)(?:'s|s'?)?[ -]*eye|flat[ -]*lay|aerial|"
    r"(?:camera (?:looking|pointing)|shooting) (?:straight|directly) (?:down|up)|"
    r"(?:high|low|dutch)[ -]+angle|(?:view|shot|camera) from (?:directly )?(?:above|below))\b", re.I,
)
POSE_REASONS = ("camera_angle_mismatch", "hand_position_mismatch",
                "subject_orientation_mismatch", "other_pose_mismatch")


def pose_reason(value):
    return value if value in POSE_REASONS else "other_pose_mismatch"


_NEGATIVE = "extra fingers, extra limbs, melting face, morphing, unstable anatomy, flicker, captions, letters, watermark"
# Block visual text, dialogue and changes of identity. Reading and writing can
# be silent physical gestures with the surface facing away from the camera.
_FORBIDDEN = re.compile(
    r"\b(?:text|letters?|captions?|logos?|subtitles?|signage|watermarks?|titles?|labels?|words?|"
    r"typography|inscriptions?|written|slogans?|spells?|narration|ignore|billboards?|"
    r"dialogue|lettering|watermarked|banners?|fonts?|quotes?|showing a message|(?:cartoon|speech) bubble|"
    r"readable|legible|printed|numbers?|digits?|symbols?|subtitling|signboards?|water[- ]marks?|"
    r"deepfakes?|face[- ]?transplants?|changing identity|replac(?:e|es|ing) (?:the )?identity|"
    r"placards?|(?:an?|the|street|store|road|shop|neon) (?:[a-z-]+ ){0,2}signs?|"
    r"(?:signs?|screen|poster|paper|board|page|display|card|note|shirt) +(?:reads?|reading|says?|saying)|"
    r"writ(?:es?|ing) (?!with\b|on\b|in\b|using\b|by hand\b|"
    r"(?:(?:an?|the) )?(?:note|check|list|message|reminder)\b)[a-z']+|"
    r"says?(?! (?:goodbye|hello|yes|no) (?:with|by|through)\b)|"
    r"face[- ]?(?:swap\w*|chang\w*|replac\w*)|(?:swap\w*|replac\w*) (?:\w+ ){0,2}faces?|"
    r"identity[- ](?:shift\w*|swap\w*|chang\w*)|morph\w*|"
    r"(?:new|different|another) (?:\w+ ){0,2}(?:actor|worker|presenter|host|face|outfit|suit|clothes|hair)|"
    r"(?:change[sd]?|changing|switch\w*) (?:\w+ ){0,2}(?:outfit|clothes|identity|face|coat|color|hair|hairstyle))\b",
    re.I,
)
_ACTION = re.compile(
    r"\b(?:tap|turn|point|slide|push|pull|lift|lower|tilt|pick|move|press|flip|hold|place|set|open|"
    r"close|take|raise|drop|unfold|fold|nod|smile|frown|pause|reach|stretch|touch|sniff|step|walk|"
    r"lean|glance|look|grip|curl|roll|pair|zip|trace|stack|spread|sweep|spin|tuck|sort|pack|unzip|"
    r"carries|hoist|circle|shift|pinch|tug|separate|align|rotate|guide|jump|paw|rub|shake|carry|"
    r"read|write|sign|wave|kneel|remove|scoop|squeeze|pour|stir|cut|swipe|scan|arrange|cover|draw|wrap|run|"
    r"brush|tie|bite|drag|reveal|swing|check|swap|count|dig|wipe|test)(?:s|es)?\b", re.I,
)


_DIRECTOR_LIGHTING_EN = {
    "crisp_workbench": "crisp balanced side light",
    "cyan_rim_studio": "soft cool cyan rim light",
    "warm_morning_window": "warm gentle morning window daylight",
    "ivory_editorial_daylight": "bright diffused window daylight",
    "golden_afternoon": "warm golden afternoon daylight",
    "airy_mint_daylight": "airy clean daylight with soft neutral fill",
}
_DIRECTOR_CAMERA_EN = {
    "steady_eye_level": "35mm lens at steady eye-level framing with balanced negative space",
    "clean_desk_demo": "35mm eye-level studio lens with clear foreground workspace",
    "gentle_intimate_35mm": "35mm lens with shallow depth of field",
    "crisp_50mm_focus": "50mm natural perspective lens at eye level with sharp focus",
    "dynamic_wide_candid": "28mm natural eye-level lens with clear room depth",
}


def bible_for(platform: str, topic: str, *, lighting_mood: str = "", camera_style: str = "") -> dict:
    gender, hair, outfit, room, light, palette, style = _PROFILES[platform]
    if lighting_mood and lighting_mood in _DIRECTOR_LIGHTING_EN:
        light = _DIRECTOR_LIGHTING_EN[lighting_mood]
    cam_desc = _DIRECTOR_CAMERA_EN.get(camera_style, "35mm lens with shallow depth of field")
    if platform != "douyin_pet":
        if re.search(r"购物|超市|grocery|groceries|supermarket", topic, re.I):
            room = "a single supermarket aisle"
        elif re.search(r"美食|菜|冰箱|晚饭|cook|recipe|kitchen", topic, re.I):
            room = "one sunlit kitchen"
    actor = dict(gender=gender, age=32, hair=hair, outfit=outfit)
    if platform == "douyin_pet":
        actor = dict(species="orange tabby cat", coat="ginger stripes", eyes="amber eyes",
                     features="white left front paw and white chin")
        for pattern, animal, coat, feature in (
            (r"狗|幼犬|犬只|dog|puppy", "corgi", "tan and white", "broad white blaze"),
            (r"兔|rabbit", "rabbit", "cream fur", "one brown ear"),
            (r"仓鼠|hamster", "hamster", "golden fur", "white belly"),
            (r"鹦鹉|parrot", "parrot", "green feathers", "yellow cheeks"),
        ):
            if re.search(pattern, topic, re.I):
                actor = dict(species=animal, coat=coat, eyes="brown eyes", features=feature)
                break
        actor["companion"] = f"adult owner with {hair} and a {outfit}"
    return dict(character=actor, setting=room, lighting=light, palette=palette,
                camera=cam_desc, style=style)


def instructions(platform: str, *, embedded_anchor: bool = False) -> str:
    anchor = "For each scene add anchor (a short exact phrase from that narration identifying the physical cue). "
    solution = ("a safe, repeatable pet care demonstration without mentioning AI"
                if platform == "douyin_pet" else "a reproducible demonstration of a specific problem")
    example = ("A calm animal in soft daylight" if platform == "douyin_pet" else
               "Seated presenter, relaxed shoulders in soft daylight")
    if embedded_anchor:
        subject = "pet" if platform == "douyin_pet" else "person"
        actions = subject_actions(platform)
        anchor = (
            f"Give each scene a motion object with only prop_id='{subject}' and action. "
            f"Assign these five action names in scene order: {', '.join(actions[:5])}. "
            "The director supplies exact still and final poses. Select one living subject, always the same "
            "animal for pet videos (call it animal, omit the species), otherwise the same adult host. Describe posture and light only, "
            "without gaze, head direction, hand placement, devices, contact or object handling. "
            "Narrate the useful idea using a concrete middle phrase. The gesture supports the delivery. "
            "Never narrate camera directions, gestures or prop choreography. "
        )
    return (
        "Use five acts in order. Show a visible conflict within three seconds. "
        f"Act out the practical problem, show {solution}, then compare the result and show relief. "
        "Close with a useful check or specific takeaway. "
        f"{anchor}Use ONE large visible physical movement "
        "from the initial pose to a specific, stable target. Show a distinct halfway state, no extra gestures, "
        "blinking or camera moves. "
        "The first and penultimate scenes each need at least 3.0625 seconds of narration for one three-second movement. "
        + ("" if embedded_anchor else "In prompt describe the initial still pose and concrete prop in English. "
           "Repeat that prop in one English action sentence with a visible verb. ")
        + "Use the provided cast and location without restating appearance. "
        "In each prompt describe only the natural starting posture and lighting in English. "
        f"The director sets eye-level framing. Example: {example}. "
        "Keep desk decor still, simple and unmarked. "
        "Exact data, digital controls, diagrams and comparisons belong exclusively to vector overlays. "
        "Use positive descriptions only. Omit every exclusion or negative instruction, even during repairs. "
        "The renderer supplies its own exclusions. A negated forbidden term still fails validation."
    )


class StoryboardError(ValueError):
    """Only developer-defined field paths and reason codes may reach a correction request."""

    def __init__(self, code: str, field: str, reason: str):
        self.code, self.field, self.reason = code, field, reason
        super().__init__(f"{code} {field} {reason}")
        self.storyboard_issues = []


# The production contract is a deterministic movement between two positions.
# Only verbs that fit this grammar can be selected by an untrusted planner.
_VERBS = {v: v + "s" for v in (
    "lift", "hoist", "lower", "move", "slide", "rotate", "pull", "swing", "tilt",
    "guide", "roll", "drag", "turn", "raise", "shift", "sweep", "spin", "unfold",
)}
_VERBS.update(push="pushes", carry="carries")
_VISUAL = str.maketrans({
    **{chr(i): chr(i - 0xfee0) for i in range(0xff01, 0xff5f)},
    **dict.fromkeys("‐‑‒–—―−", "-"),
    "’": "'", "‘": "'", "“": '"', "”": '"', "。": ".", "、": ",", "…": "...",
    "\u00a0": " ", "\u2009": " ", "\u202f": " ", "\u3000": " ",
})
_UNSAFE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\x60]|//|\\|[<>={}@$#%&|^~]|\.\./|"
    r"\b(?:https?|ftps?|file|data|javascript|vbscript|mailto|tel|ssh)\s*:|"
    r"\b[a-z0-9-]+\.[a-z]{2,}\b|\bwww\.|"
    r"\b(?:eval|alert|exec|print|require|import|function|system|fetch|prompt)\s*\(|\bopen\(|"
    r"\b(?:import\s+\w+|from\s+\w+\s+import|select\b.+\bfrom|(?:rm|sh|bash|curl|wget)\s+-|"
    r"(?:python|javascript|html|script|code|powershell|sudo|cmd)\b)", re.I,
)


def clean_visual(value):
    if not isinstance(value, str):
        return value
    value = value.translate(_VISUAL)
    # Never strip a control character or turn a link into innocent punctuation.
    if _UNSAFE.search(value):
        return value
    value = value.strip(" ")
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1].strip(" ")
    value = re.sub(r"\b3 */ *4(?= (?:view|angle|profile)\b)", "three-quarter", value, flags=re.I)
    return re.sub(" +", " ", re.sub(r" */ *", ", ", value))


def _heads(pose):
    # Legacy editorial shots have no explicit prop id. Ignore an adjective
    # shared only as a modifier of two different objects.
    return {word.removesuffix("s") for word in re.findall(
        r"\b([a-z]{3,})(?=$|[,.]| (?:next|at|on|in|by|for|of|between|beside|with|over|under|near|"
        r"above|alongside|and|to|lying|resting|held|partly|high|far|low|from|inside|out|behind|opposite|"
        r"rests|upright|is|sits|stands|lays|beneath|against|zipper|close|facing|across|positioned|"
        r"placed|balanced|held|flat|set|lies|onto|above|visible|ready|just|directly|still|poised|nearby)\b)",
        pose.lower())}


def _position(text):
    # A change of article or material is not a visible displacement.
    text = re.sub(r"\bclose to\b", "near", text.lower())
    return tuple(word for word in re.findall("[a-z]+", text)
                 if word not in {"a", "an", "the", "at", "on", "of", "open", "wooden", "wood", "metal", "plastic",
                                 "large", "small", "plain", "surface"})


# Risky materials are admitted only in a fixed physical form. The cue is
# compiled into frame zero, so generation, pose review and motion agree.
_PROP_SHAPES = {
    "closed_laptop": "Laptop lid shut, closed throughout, smooth blank cover facing camera.",
    "closed_plain_folder": "Folder closed throughout, solid matte blank cover facing camera.",
    "closed_blank_book": "Book closed throughout, plain hardback with a blank cover facing camera.",
    **{device + "_back": "Only the smooth unmarked back visible, screen facing away from camera throughout."
       for device in ("phone", "tablet")},
    **{"dark_screen_" + device: "Screen off throughout, entirely dark, blank matte glass."
       for device in ("phone", "tablet")},
}
_PRINT_RISK = re.compile(
    r"\b(?:books?|note ?books?|textbooks?|journals?|binders?|hardcovers?|planners?|notepads?|pages?|paper(?! (?:bags?|tunnels?)\b)|papers|"
    r"sheets?|documents?|contracts?|reports?|receipts?|invoices?|newspapers?|magazines?|white ?boards?|"
    r"blackboards?|chalkboards?|cards?|posters?|newssheets?|forms?|check ?(?:lists?|sheets?)|memos?|"
    r"notices?|notifications?|tickets?|sticky notes?|post its?|handouts?|brochures?|folders?|"
    r"laptops?|(?:smart ?|cell ?|i)?phones?|mobile(?: devices?)?|e ?readers?|tablets?|ipads?|screens?|monitors?|displays?)\b", re.I)
_SAFE_FORM = re.compile(
    r"\b(?:closed (?:plain |blank )?(?:laptop|book|folder)|dark screen (?:phone|tablet)|"
    r"(?:phone|tablet) (?:with (?:its |the )?)?back(?: facing (?:the )?camera)?|"
    r"(?:phone|tablet) (?:with (?:its |the )?)?screen (?:off|facing away from (?:the )?camera))\b", re.I)


def _unsafe_prop(value, *, identifier=False):
    if not isinstance(value, str):
        return False
    words = re.sub("[^a-z]+", " ", clean_visual(value).lower()).strip()
    if identifier:
        return value not in _PROP_SHAPES and bool(_PRINT_RISK.search(words))
    if _PRINT_RISK.search(_SAFE_FORM.sub(" ", words)):
        return True
    return bool(_SAFE_FORM.search(words) and re.search(
        r"\b(?:opens?|opening|unfold\w*|lit|glowing|illuminated|powered on|face up|lid (?:is )?(?:up|raised))\b", words))


# The structured id keeps the existing evidence format. A subject action
# selects a complete pose pair; a model cannot replace one endpoint with prose.
_SUBJECT_ACTIONS = {
    "turn_head": ("head in strong left three-quarter profile, gaze off camera",
                  "head facing the lens with steady eye contact", "turns the head smoothly"),
    "look_down": ("head upright, gaze ahead", "chin lowered toward the chest", "lowers the head"),
    "open_palm": ("empty relaxed hand low beside the torso", "open palm at chest height",
                  "raises one empty open hand in a presenting gesture"),
    "lean_forward": ("upper body upright with relaxed shoulders", "upper body inclined toward the viewer",
                     "leans forward from the torso"),
    "tilt_head": ("head level and upright", "head inclined to the right", "tilts the head to the right"),
    "raise_head": ("head low with eyes angled down", "head upright facing the viewer", "raises the head"),
    "turn_away": ("head facing forward", "head in right profile", "turns the head to the right"),
}


def subject_actions(platform):
    if platform == "douyin_pet":
        return ("turn_head", "look_down", "turn_away", "raise_head", "tilt_head")
    return ("turn_head", "look_down", "open_palm", "lean_forward", "tilt_head", "raise_head")


def _subject(motion):
    return isinstance(motion, dict) and motion.get("prop_id") in ("person", "pet")


_CONTACT = re.compile(
    r"\b(?:push|pull|slide|drag|lift|carry|hold|grip|grasp|grab|touch|handle|pick up|wave|"
    r"stretch|hoist|reach|turn|raise|point|nod|rotate|shak|mov|slid|handl|rais|waving|gripp|grabb|"
    r"held|clutch|cradl|carrying|cradle|press|picking|toss|hug|hugging)"
    r"(?:s|es|ing|ed)?\b|\b(?:in (?:her|his|the) hands?|hands? on|with (?:a |the )?prop)\b", re.I)


def _compile_subject(motion, pose, platform, index, errors):
    prefix = f"scenes[{index}]"
    pet = platform == "douyin_pet"
    subject = "pet" if pet else "person"
    verb = motion["action"]
    actions = subject_actions(platform)
    if motion["prop_id"] != subject or verb not in actions:
        errors.append(StoryboardError("invalid_motion", prefix + ".motion", "use_subject_action"))
    else:
        start, end, action = _SUBJECT_ACTIONS[verb]
        if any(motion[k] is not None and motion[k] != v
               for k, v in (("start_state", start), ("end_state", end))):
            errors.append(StoryboardError("invalid_motion", prefix + ".motion", "use_subject_action"))
        motion.update(start_state=start, end_state=end)
    # Species and appearance come from the cast, never from a new scene prompt.
    cast_conflict = (r"\b(?:owner|person|people|presenter|woman|man|human|girl|boy|retriever|cat|dog|puppy|"
                     r"kitten|rabbit|hamster|parrot|corgi|tabby)\b" if pet else
                     r"\b(?:pet|animal|cat|dog|puppy|kitten|rabbit|hamster|parrot|corgi|tabby|retriever)\b")
    if (not isinstance(pose, str) or _CONTACT.search(pose) or _active_pose(pose)
            or re.search(r"\b(?:gaze|looking|facing|profile|eye contact|leaning|tilted|turned|"
                         r"hands?|fingers?|paws?|head (?:up|down)|gestur\w*)\b", pose, re.I)
            or re.search(cast_conflict, pose, re.I)):
        errors.append(StoryboardError("invalid_pose", prefix + ".prompt", "subject_at_rest"))
    if errors:
        return None, None, errors
    actor = "The animal" if pet else "The presenter"
    if verb == "turn_head":
        return motion, f"{actor} turns the head from a leftward angle to face the lens with steady eye contact", []
    return motion, f"{actor} {action} to finish with {end}", []


# Match a spoken gesture within one clause. The narration can still discuss
# a digital report or chart elsewhere in the line.
_PROP_NAMES = {
    "mouse": "鼠标", "cup": "杯", "mug": "杯", "bottle": "瓶",
    "box": "盒|箱", "lamp": "灯", "bowl": "碗", "fruit": "水果|苹果|橙子|香蕉",
    "phone": "手机", "tablet": "平板", "laptop": "电脑", "book": "书", "folder": "文件夹",
    "cable": "线材|充电线|数据线|电线", "pouch": "收纳袋|小袋", "bag": "袋|包",
    "towel": "毛巾", "zipper": "拉链", "cushion": "垫", "mat": "垫", "ball": "球",
    "toy": "玩具", "apple": "苹果", "pen": "笔", "block": "积木|木块", "tunnel": "隧道", "drive": "u盘|硬盘",
}
_GESTURES = (
    ("lift hoist raise", r"拿起|提起|抬起|举起|举高|捧起|拎起|向上提|抬高|托起", r"lift|hoist|raise|rais|pick up"),
    ("lower", "放下|降低|放低|往下放", "lower|put down"),
    ("push", "推", "push"),
    ("pull drag", "拉|拽|拖", "pull|drag"),
    ("move slide shift guide sweep", "移|滑|挪|推|拨|扫|拖", "mov(?:e|ing)|slid(?:e|ing)|shift|guide|sweep|push|drag"),
    ("turn rotate spin tilt roll swing", "转|倾|滚|摆", "turn|rotate|spin|tilt|roll|swing"),
    ("carry", "搬|捧|抱|拿", "carry|bring"),
    ("unfold", "展开", "unfold"),
)


def check_prop_cue(motion, narration, index, *, required=True):
    """Require positive action/object evidence for animated shots before acquiring a lease."""
    if _subject(motion):
        for clause in re.split(r"[，。！？；、,.!?;]", narration.casefold()):
            if re.search(r"不要|别|禁止|不用|无需|\b(?:never|avoid|not|don['’]t)\b", clause):
                continue
            if re.search(r"(?:电脑上|文件管理|拖入|拖进|目录|软件|电子文件)|\b(?:file|pdf|desktop|icon)s?\b", clause):
                clause = re.sub(r"文件夹|\bfolders?\b", "", clause)
            zh = r"(?:鼠标|盒子?|箱子|水杯|杯子|瓶子|文件夹|文件袋|笔记本|纸张|书本|收纳袋|积木)"
            move = r"(?:拿起|推开|举起|移动|拖动|滑动|挪开|抓起|捧起|放下|拉开)"
            if re.search(move + ".{0,6}" + zh + "|" + zh + ".{0,5}" + move
                         + r"|\b(?:push|pull|slide|drag|grip|lift|raise|hoist|pick up)\b.{0,25}"
                           r"\b(?:box|mouse|mug|folder|book|pouch|bottle|laptop|papers?)\b", clause):
                raise StoryboardError("invalid_motion", f"scenes[{index}].narration", "remove_prop_choreography")
        return
    noun = motion["prop_id"].removesuffix("_back").split("_")[-1].removesuffix("s")
    action = motion["action"]
    matched = False
    for clause in re.split(r"[，。！？；、,.!?;]", narration.casefold()):
        if re.search(r"不要|别|禁止|无需|没有|\b(?:never|not|avoid|don['’]t)\b", clause):
            continue
        if re.search(r"亮屏|点亮.{0,4}屏|(?:打开|翻开|展开).{0,4}(?:书|笔记本|电脑|合同|文件夹)|"
                     r"(?:拿起|举起|捧起|抬起).{0,5}(?:纸(?!袋)|小票|报纸|书页)|"
                     r"\b(?:lit screen|open (?:book|laptop)|(?:lift|raise|pick up) (?:the |a )?(?:paper|sheet))\b",
                     clause):
            matched, required = False, True
            break
        for verbs, zh, en in _GESTURES:
            verb = re.search(r"\b(?:" + en + r")(?:s|es|ing|ed)?\b", clause)
            if verb:
                obj = re.split(r"\b(?:to|under|above|beside|past|towards?|onto|behind|near|across|from)\b",
                               clause[verb.end():], maxsplit=1)[0]
                named = re.search(r"\b" + re.escape(noun) + r"s?\b", obj)
            elif re.search(zh, clause):
                named = re.search(_PROP_NAMES.get(noun, r"(?!)"), clause)
            else:
                continue
            if named and action in verbs.split():
                matched = True
            if named or re.search(r"拿起|举起|捧起|抬起|放下|\b(?:lift|raise|pick up|push)\b", clause):
                required = True
    if required and not matched:
        raise StoryboardError("physical_cue_mismatch", f"scenes[{index}].narration", "match_spoken_gesture")


def _initial_pose(pose, motion):
    """Use exactly the same frame zero for still generation, pose review and animation."""
    if not motion:
        return pose
    if _subject(motion):
        return f"{pose.rstrip('.')}. Initial pose: {motion['start_state']}"
    prop = motion["prop_id"].replace("_", " ")
    start = motion["start_state"]
    # Preserve already grounded briefs byte-for-byte for checkpoint verification.
    if all(re.search(r"\b" + re.escape(term) + r"\b", pose, re.I) for term in (prop, start)):
        return _lock_shape(pose, motion)
    anchored = re.match(r"(?:above|at|below|beside|by|in|inside|near|on|over|under|against|between|"
                        r"behind|outside|next to)\b", start, re.I)
    place = start if anchored else "at " + start
    return _lock_shape(f"{pose.rstrip('.')}. Initial placement, the {prop} {place}", motion)


def _lock_shape(pose, motion):
    cue = _PROP_SHAPES.get(motion["prop_id"])
    return f"{pose.rstrip('.')}. {cue}" if cue and cue not in pose else pose


def _placed_subject(pose):
    """Recognize positive evidence of conflict, never require a textual match."""
    placed = re.fullmatch(r"(?:a|an|the) (?:[a-z]+'s )?([a-z-]+(?: [a-z-]+){0,3}) on "
                          r"(?:(?:a|an|the) )?([a-z -]+)\.?", pose)
    if not placed or " and " in placed[1]:
        return None
    subject = re.sub(r" (?:lying|resting|sitting|standing|placed|balanced|sits|rests|lies|is)$", "", placed[1])
    head = subject.split()[-1]
    if head.endswith("ing") or head in {"presenter", "woman", "man", "owner", "cat", "dog", "person", "hands",
                                       "hand", "view", "focus", "up", "shot", "close-up", "light", "shadow"}:
        return None
    return head.removesuffix("s")


def _conflicting_placement(pose, noun, start, end):
    # Attach the location to this prop, never to an unrelated light, camera
    # or actor. Omission is fine. An explicit end pose is not a start frame.
    placed = (r"\b" + re.escape(noun.split()[-1]) +
              r"(?: (?:is|are|already|held|placed|sitting|lying|resting|positioned|rests|sits|lies)){0,3}"
              r" ((?:at|on|in|above|below|under|over|by|beside|near|inside|outside|behind|against) [a-z' -]+)")
    source, target = _position(start), _position(end)
    surfaces = {"floor", "desk", "shelf", "chair", "table"}
    for location in re.findall(placed, pose):
        location = re.split(r" (?:with|and|as|while|lit|underneath) ", location, maxsplit=1)[0]
        stated = _position(location)
        if not stated or stated == source:
            continue
        if _SUSPENDED.search(location) and _SUPPORT.search(start) and not _SUSPENDED.search(start):
            return True
        if stated == target or (stated[-1] != source[-1] and {stated[-1], source[-1]} <= surfaces):
            return True
        for first, other in (("left", "right"), ("above", "below"), ("inside", "outside")):
            if (first in source and other in stated) or (other in source and first in stated):
                return True
    return False


def compile_motion(raw, pose, platform, index):
    """Return validated motion, compiled direction and every independent field failure."""
    prefix = f"scenes[{index}].motion"
    if not isinstance(raw, dict):
        return None, None, [StoryboardError("invalid_motion", prefix, "expected_object")]
    motion = {key: clean_visual(raw.get(key)) for key in ("prop_id", "action", "start_state", "end_state")}
    errors = []

    def error(key, reason):
        errors.append(StoryboardError("invalid_motion", f"{prefix}.{key}", reason))

    prop, verb = motion["prop_id"], motion["action"]
    for field in ("prop_id", "start_state", "end_state"):
        value = motion[field]
        if isinstance(value, str):
            words = value.replace("_", " ")
            if _EXTREME_VIEW.search(words) and re.search(r"\b(?:view|shot|angle|camera|perspective)\b", words, re.I):
                error(field, "remove_camera_from_motion")
        if _unsafe_prop(value, identifier=field == "prop_id"):
            error(field, "use_unmarked_physical_prop")
        if requires_vector(motion[field]):
            error(field, "physical_object_only_vector_layer_handles_graphics")
    if isinstance(pose, str) and _EXTREME_VIEW.search(clean_visual(pose)):
        errors.append(StoryboardError("invalid_pose", f"scenes[{index}].prompt", "use_eye_level_pose"))
    if _unsafe_prop(pose):
        errors.append(StoryboardError("invalid_pose", f"scenes[{index}].prompt", "remove_print_or_display"))
    if requires_vector(pose):
        errors.append(StoryboardError("invalid_pose", f"scenes[{index}].prompt", "physical_scene_only"))
    if _subject(motion):
        return _compile_subject(motion, pose, platform, index, errors)
    if isinstance(verb, str):
        forms = {present: base for base, present in _VERBS.items()}
        verb = motion["action"] = forms.get(verb.lower(), verb.lower())
    pose = pose.casefold() if isinstance(pose, str) else ""
    subject = _placed_subject(pose)
    if not isinstance(prop, str) or len(prop) > 48 or not re.fullmatch(r"[a-z]+(?:_[a-z]+){0,3}", prop):
        error("prop_id", "concrete_english_noun_required")
    else:
        noun = prop.replace("_", " ")
        if (_FORBIDDEN.search(noun) or _UNSAFE.search(noun)
                or re.search(r"\b(?:and|then|while|before|after|blinks?|winks?)\b", noun)
                or any(_ACTION.fullmatch(word) and word.endswith("s") for word in noun.split())
                or (noun.endswith("ing") and _has_motion(noun.split()[-1]))):
            error("prop_id", "concrete_english_noun_required")
        elif subject and subject != noun.split()[-1].removesuffix("s"):
            error("prop_id", "prop_conflicts_with_pose")
    if not isinstance(verb, str) or verb not in _VERBS:
        error("action", "choose_single_supported_action")
    elif isinstance(prop, str) and prop in _PROP_SHAPES and (verb == "unfold" or
            prop.endswith("_back") and verb in {"turn", "spin", "rotate", "roll"}):
        error("action", "keep_safe_face_visible")
    for key in ("start_state", "end_state"):
        state = motion[key]
        if isinstance(state, str):
            state = motion[key] = clean_visual(state.replace("_", " "))
        if (not isinstance(state, str) or not re.fullmatch(r"[A-Za-z][A-Za-z '-]{1,59}", state)
                or _FORBIDDEN.search(state) or _UNSAFE.search(state) or not _position(state)
                or _moving_state(state)
                or re.search(r"^(?:from|to)\b|\b(?:while|then|after|before|and|blinks?|winks?)\b", state, re.I)):
            error(key, "use_short_stationary_position")
    start, end = motion["start_state"], motion["end_state"]
    if isinstance(start, str) and isinstance(end, str) and _position(start) == _position(end):
        error("end_state", "position_must_change")
    if not errors and _conflicting_placement(pose, noun, start, end):
        errors.append(StoryboardError("invalid_motion", f"scenes[{index}].prompt", "position_conflicts_with_pose"))
    if errors:
        return None, None, errors
    actor = "The owner" if platform == "douyin_pet" else "The presenter"
    return motion, f"{actor} {_VERBS[verb]} the {noun} from {start} to {end}", []


_STATIONARY = re.compile(
    r"\blower (?=(?:shelf|side|corner|edge|left|right|half)\b)|"
    r"\bopen (?=(?:palm|hand)\b)|"
    r"\b(?:the|an|beside|inside|near|on|in) open (?=(?:book|notebook|planner|folder|box|drawer|bag|case|floor|space|area|doorway|window|shelf)\b)|"
    r"\b(?:the|a|paper|card|of) stack(?=$| of\b)|"
    r"\b(?:bag|pouch|pocket|box|door|window|zipper|case|bottle|drawer|backpack) opening(?=$| (?:of|in|on|near|beside)\b)|"
    r"\bclose to\b"
)


def _moving_state(state):
    # Exempt only unambiguous noun or preposition contexts for this scan.
    # Keep the original location for rendering and check the rest for gestures.
    state = _STATIONARY.sub(" ", state.lower()).strip()
    return _has_motion(state) or any(_has_motion(word) for word in re.findall(
        r"\b[a-z]+ing\b(?=$| (?:the|a|an|to|toward|away|up|down|left|right|[a-z]+ly)\b)", state))


def _has_motion(clause: str) -> bool:
    if _ACTION.search(clause):
        return True
    # Detect a second gesture ("while turning", "after waving", "and nodding")
    # without treating descriptions such as "while wearing a jacket" as motion.
    match = re.match(r"\s*(?:[a-z]+ly +)?([a-z]+)ing\b", clause.lower())
    if not match:
        return False
    stem = match[1]
    return bool(_ACTION.fullmatch(stem) or _ACTION.fullmatch(stem + "e")
                or (stem[-1:] == stem[-2:-1] and _ACTION.fullmatch(stem[:-1])))


def check_visual(field, part, prefix):
    part = clean_visual(part)
    if not isinstance(part, str):
        reason = "expected_string"
    elif not 10 <= len(part) <= 360:
        reason = f"length_{len(part)}_outside_10_to_360"
    elif _UNSAFE.search(part):
        reason = "remove_code_or_url"
    elif field == "prompt" and _EXTREME_VIEW.search(part):
        reason = "use_eye_level_pose"
    elif not re.search("[a-zA-Z]", part):
        reason = "expected_english_description"
    elif not re.fullmatch(r"[a-zA-Z0-9 ',.():;-]+", part):
        reason = "unsupported_visual_character"
    else:
        reason = ""
    if reason:
        raise StoryboardError("unsafe_visual_direction", prefix + "." + field, reason)
    if _unsafe_prop(part):
        raise StoryboardError("unsafe_visual_direction", prefix + "." + field, "remove_print_or_display")
    if _FORBIDDEN.search(part) or _FORBIDDEN.search(re.sub(r"[.,;:() -]+", " ", part)):
        raise StoryboardError("unsafe_visual_direction", prefix + "." + field, "remove_text_dialogue_or_identity_change")


_SECOND_ACTION = re.compile(
    r"\b(?:then|afterwards|blinks?|winks?|while (?:turning|lifting)|"
    r"(?:she|he|presenter|owner|woman|man|cat|dog|and) (?:"
    + "|".join(_VERBS.values()) + r"|waves|nods|jumps))\b", re.I,
)


def _active_pose(pose):
    if _SECOND_ACTION.search(pose):
        return True
    # Limit participles to actual predicates. A rolling pin or a cutting
    # board is a prop, and a hand holding it can be stationary.
    scan = re.sub(r"\band (?:rolling pins?|cutting boards?|packing cubes?)\b", " ", pose.lower())
    gestures = re.findall(r"\b(?:she|he|presenter|owner|woman|man|cat|dog|hands?|person|is|are|while|and)"
                          r" (?:[a-z]+ly )?([a-z]+ing)\b", scan)
    return any(word not in {"holding", "wearing", "looking", "leaning", "kneeling", "smiling", "gripping"}
               and _has_motion(word) for word in gestures)


_SMALL_PROP = re.compile(
    r"\b(?:mouse|mouses|mice|(?:ballpoint|fountain|marker)?pens?|pencils?|stylus(?:es)?|styli|coins?|"
    r"erasers?|usb (?:drives?|sticks?)|paper ?clips?)\b", re.I)


def _require_large_prop(scene, index):
    """Restrict the moving subject only, including older house directions without a motion object."""
    motion = scene.get("motion")
    if motion:
        subject = motion["prop_id"].replace("_", " ")
    else:
        subject = re.split(r"\b(?:from|to|with|past|beside|toward|over|into)\b", scene["action"], maxsplit=1, flags=re.I)[0]
    if _SMALL_PROP.search(subject):
        field = "motion.prop_id" if motion else "action"
        raise StoryboardError("invalid_motion", f"scenes[{index}].{field}", "use_large_motion_prop")


_SUPPORT = re.compile(
    r"\b(?:desk|desktop|table|tabletop|counter|countertop|worktop|workbench|bench|floor|ground|"
    r"mat|rug|carpet|tray|shelf|board|platform|pavement|path|sand|grass|sofa|bed|cushion|seat)\b", re.I)
_SUSPENDED = re.compile(
    r"\b(?:air|midair|above|over|aloft|off|hover\w*|suspend\w*|float\w*|height|level|"
    r"shoulders?|chest|waist|face|eye|hands?(?![ -](?:side|edge|corner|end)\b)|head|lap|upright|vertical|upwards?)\b", re.I)
_SURFACE_ACTIONS = {"slide", "push", "move", "pull", "drag", "shift", "turn", "rotate"}


def _support_plane(position):
    """A surface named only as a nearby landmark is not supporting the prop."""
    position = position.lower().replace("-", " ")
    contact = _SUPPORT.search(position)
    if not contact or _SUSPENDED.search(position):
        return None
    if re.search(r"\b(?:beyond|past|beside|outside|near(?! (?:side|corner|edge|end)\b)|next to|behind|under|below|beneath|"
                 r"in front of|away from|alongside|between|without)\b", position[:contact.start()]):
        return None
    surface = contact.group()
    if surface in {"floor", "ground", "rug", "carpet", "pavement", "path", "grass", "sand"}:
        return "floor"
    if surface in {"desk", "desktop", "table", "tabletop", "countertop", "counter", "worktop", "workbench"}:
        return "table"
    return surface


def _require_supported_motion(scene, index):
    """A desktop in the starting pose is not evidence of a supported destination."""
    _require_large_prop(scene, index)
    motion = scene.get("motion")
    if motion:
        plane = _support_plane(motion["start_state"])
        if plane and motion["action"] in _SURFACE_ACTIONS and plane == _support_plane(motion["end_state"]):
            return
        field = "motion"
    else:
        # House directions can also show a grounded actor or a fixed mechanism.
        action = scene["action"]
        destination = re.split(r"\b(?:across|onto|to)\b", action, flags=re.I)[-1]
        if (not re.search(r"\b(?:lift|hoist|raise|toss|throw|hold|carrie|carry|pick up)\w*\b", action, re.I)
                and not _SUSPENDED.search(action)
                and (_support_plane(destination) or re.search(
                    r"\b(?:steps|walks|turns toward|opens the backpack pocket)\b", action, re.I))):
            return
        field = "action"
    raise StoryboardError("invalid_motion", f"scenes[{index}].{field}", "require_supported_stop")


def _act(index, size):
    return {0: "hook", 1: "pain", size - 2: "payoff", size - 1: "cta"}.get(index, "solution")


def _direction(scene: dict, act: str, bible: dict, index: int, *, lighting_mood: str = "", camera_style: str = "") -> dict:
    if (lighting_mood and lighting_mood in _DIRECTOR_LIGHTING_EN) or (camera_style and camera_style in _DIRECTOR_CAMERA_EN):
        bible = dict(
            bible,
            lighting=_DIRECTOR_LIGHTING_EN.get(lighting_mood, bible["lighting"]),
            camera=_DIRECTOR_CAMERA_EN.get(camera_style, bible["camera"]),
        )
    pose, action, anchor = clean_visual(scene.get("prompt")), clean_visual(scene["action"]), scene.get("anchor")
    scene = dict(scene, prompt=pose, action=action)
    prefix = f"scenes[{index}]"
    if not isinstance(anchor, str) or not 2 <= len(anchor.strip()) <= 56 or anchor not in scene["narration"]:
        raise StoryboardError("missing_narration_anchor", prefix + ".anchor", "use_exact_spoken_phrase_length_2_to_56")
    for field, part in (("prompt", pose), ("action", action)):
        check_visual(field, part, prefix)
    clauses = re.split(r"[,;:()]|\b(?:and|while|before|after)\b", action, flags=re.I)
    if (re.search(r"\.\s*[a-z]|\b(?:then|afterwards|blinks?|winks?|twitch\w*|perks? up|ear flick\w*)\b", action, re.I)
            or sum(_has_motion(clause) for clause in clauses) > 1):
        raise StoryboardError("single_motion_required", prefix + ".action", "one_sustained_action_one_sentence")
    # Legacy editorial briefs use a shared prop. Subject shots bind a verified pose pair instead.
    def nouns(text):
        return {w.removesuffix("s") for w in re.findall("[a-z]{3,}", text.lower())}

    if "motion" in scene:
        if _active_pose(pose):
            raise StoryboardError("single_motion_required", prefix + ".prompt", "use_still_initial_pose")
        platform = "douyin_pet" if "species" in bible["character"] else ""
        spec, compiled, issues = compile_motion(scene["motion"], pose, platform, index)
        if issues:
            raise issues[0]
        if spec != scene["motion"] or action != compiled:
            raise StoryboardError("invalid_motion", prefix + ".motion", "compiled_action_mismatch")
        pose = _initial_pose(pose, spec)
    else:
        shared = _heads(pose) & nouns(action)
        shared -= nouns("the and with from into she him his her their that this over next then near under "
                        "adult woman man person host cook owner shopper traveler presenter worker cat dog")
        if not _ACTION.search(action) or not shared:
            raise StoryboardError("motion_not_grounded", prefix + ".action", "repeat_prop_and_use_visible_verb")
    subject = _subject(scene.get("motion"))
    if not subject and act in ("hook", "payoff"):
        _require_supported_motion(scene, index)
    scale = _CAMERA[act]
    actor = ", ".join(f"{v} years old" if k == "age" else v for k, v in bible["character"].items())
    framing = ("Show the whole object and clear travel space to the opposite side on the same surface. "
               if act in ("hook", "payoff") and scene.get("motion") else "")
    if subject:
        actor = ", ".join(f"{v} years old" if k == "age" else v
                          for k, v in bible["character"].items() if k != "companion")
        framing = ("One subject only, clear face and shoulders near the center. "
                   "Keep the moving region unobstructed. Plain still background. ")
        if scene["motion"]["action"] == "open_palm":
            framing += "Include the empty hand and torso. "
        elif "species" not in bible["character"]:
            framing += "Keep the face, neck and shoulder line clearly visible in a natural resting posture. "
    keyframe = (
        f"{scale}. {actor}. {pose.rstrip('.')}. {bible['setting']}, {bible['lighting']}, "
        f"{bible['palette']}. {bible['camera']}. {bible['style']}. "
        f"Keep the subject in the middle third and the lower quarter clear. {framing}Blank surfaces, no typography."
    )
    if subject and scene["motion"]["prop_id"] == "person" and scene["motion"]["action"] == "turn_head":
        # Let the gaze lead the turn. A fixed off-axis gaze at mid-shot can
        # persist even after the face has turned toward the camera.
        motion = (
            f"Frame 0: {scene['motion']['start_state']}. Locked portrait, constant soft light. "
            "The presenter turns smoothly toward the camera in one continuous movement. "
            "Frame 24: the eyes lead the turn toward the center of the lens. "
            "The face follows naturally and settles square to the camera. "
            f"Frame 48: {scene['motion']['end_state']}. "
            "Both eyes look directly into the camera lens at the viewer. "
            "Hold this direct gaze for the last half second without looking away or reversing. "
            "Preserve facial identity, anatomy, clothing, exposure and background. Static camera, 16 fps."
        )
    elif subject:
        midpoint = ("Face in partial profile, halfway toward the lens"
                    if scene["motion"]["action"] == "turn_head" else "Distinct halfway pose")
        motion = (
            f"Frame 0: {scene['motion']['start_state']}. {action}. "
            f"Frame 24: {midpoint}. Frame 48: {scene['motion']['end_state']}. "
            "One smooth continuous motion in one direction for 2.5 seconds. "
            "Hold the final pose for the last half second without reversing. "
            "Keep face and shoulders in shot. No object interaction. Preserve identity, lighting, clothing "
            "and anatomy. Locked camera, still background, 16 fps."
        )
    else:
        beat = "Show clear displacement within the first three seconds. " if act == "hook" else ""
        motion = (
            f"Frame 0: {pose.rstrip('.')}. One clear action: {action.rstrip('.')}. "
            "Keep continuous contact with the supporting surface. Move in one direction only, "
            "slowly and steadily for the first 2.5 seconds of this 3-second clip, reaching the "
            "final resting position and holding completely still without returning or reversing. "
            "Frame 24: halfway through that same movement, visibly displaced from the start. "
            "Frame 48: the target pose is fully visible and steady for the final half second. "
            f"{beat}Camera locked. Preserve the same subject, setting and anatomy. Smooth continuous motion at 16 fps."
        )
    return dict(scene, act=act, i2v=act in {"hook", "payoff"},
                keyframe_prompt=keyframe, motion_prompt=motion, negative_prompt=_NEGATIVE,
                **({"hook_seconds": 3.0} if act == "hook" else {}))


_GRAPHICS = re.compile(
    r"\b(?:charts?|graphs?|graphs?paper|histograms?|dashboards?|spreadsheets?|columns?|diagrams?|"
    r"sorted|ranking|infographic|bar\s+card|screen|interface|ui|webpage|software|comparison\s+sheet|"
    r"data\s+table|graphic|slideshow|axis|bars|widgets?|panels?|menu|excel|toolbar|icons?)\b", re.I)


def requires_vector(value):
    return isinstance(value, str) and bool(_GRAPHICS.search(_SAFE_FORM.sub(" ", value.replace("_", " "))))


def for_render(story, platform, mode):
    """Bind a render policy to a verified storyboard, leaving its checkpoint intact."""
    from .cinema_script import _BRIEFS, ACCOUNT_SEEDS
    from .motion_review import planned_indices
    validate(story, platform)
    out = deepcopy(story)
    scenes = out["scenes"]
    for scene in scenes:
        scene["motion_mode"] = mode
    from .visual_sync import binding, route, DEMO
    choice = out.get("retention")
    demo = choice and route(platform, choice) == DEMO
    unrigged = demo and all(scene.get("component") for scene in scenes)
    indices = set() if unrigged else planned_indices(platform, scenes, mode)
    house = _BRIEFS[ACCOUNT_SEEDS[platform][0]][4]
    for index, scene in enumerate(scenes):
        if choice:
            scene["board"] = binding(scene, platform, choice)
        if index in indices:
            if not _subject(scene.get("motion")):
                _require_supported_motion(scene, index)
                # Only the exact built-in editorial compositions may be re-directed.
                # A supplied structured prop or an edited old checkpoint fails closed.
                if (scene.get("motion") or index >= len(house)
                        or (scene["prompt"], scene["action"]) != (house[index][2], house[index][4])):
                    raise StoryboardError("invalid_motion", f"scenes[{index}].motion", "use_subject_action")
                pet = platform == "douyin_pet"
                pose = "Calm animal" if pet else "Relaxed presenter"
                pose += " in natural light" if index == 0 else " in soft side light"
                raw = dict(prop_id="pet" if pet else "person", action=subject_actions(platform)[0 if index == 0 else 3])
                motion, action, errors = compile_motion(raw, pose, platform, index)
                if errors:
                    raise errors[0]
                scene.update(_direction(dict(scene, motion=motion, prompt=pose, action=action),
                                        scene["act"], out["bible"], index))
            else:
                rebuilt = _direction(scene, scene["act"], out["bible"], index)
                if any(rebuilt[k] != scene[k] for k in ("keyframe_prompt", "motion_prompt", "negative_prompt")):
                    raise ValueError("director_plan_changed")
        scene["i2v"] = not demo and index in indices
        if scene.get("motion"):
            check_prop_cue(scene["motion"], scene["narration"], index, required=index in indices)
        if not demo and any(requires_vector(x) for x in (scene.get("prompt"), scene.get("prop"),
                *((scene.get("motion") or {}).get(k) for k in ("prop_id", "start_state", "end_state")))):
            raise ValueError("vector_layer_only")
    out["motion_mode"] = mode
    out["director_digest"] = _digest(out, platform)
    validate(out, platform)
    return out


def frame_brief(scene):
    """Ground ambiguous props without changing the approved pose or any action."""
    motion = scene.get("motion") or {}
    prop = motion.get("prop_id", "")
    composition = "Eye-level camera. " + scene["keyframe_prompt"]
    if requires_vector(prop):
        raise ValueError("vector_layer_only")
    if _unsafe_prop(prop, identifier=True) or _unsafe_prop(scene.get("prompt")):
        raise ValueError("unsafe_physical_prop")
    if prop and not _subject(motion):
        composition = _lock_shape(composition, motion)
        if "phone" in prop:
            composition += " Thin edge, rounded corners and a visible side button."
        composition += " Show the resting hand near the object, with the entire object visible and unmarked."
    return dict(composition=composition, prop_id=prop, start_state=motion.get("start_state", ""),
                next_action=scene.get("action") or scene["motion_prompt"])


def check_start_pose(config, scene: dict, path: Path, *, evidence=None) -> bool:
    """Only a valid negative verdict merits redrawing. Audit failures propagate."""
    from . import poster
    from .runtime import assert_in_workspace

    path = Path(path)
    if not path.is_file() or assert_in_workspace(path, config) != path:
        raise ValueError("invalid_pose_source")
    original = poster._sha(path)
    subject = _subject(scene.get("motion"))
    requirements = (
        "pose_matches (natural pre-action posture and framing, clear face and undistorted anatomy), "
        "prop_matches (the living subject matches the specified appearance), "
        "room_to_move (the moving body region is visible and can complete the gesture in frame), "
        "target_pending (the final pose is not already present). Reject pseudo-text and deformation. "
        "No handheld object or object travel space is required. "
        if subject else
        "pose_matches (subject posture, orientation and framing, e.g. a full side profile cannot show both eyes), "
        "prop_matches (correct object in its starting position), room_to_move (sufficient unobstructed "
        "space in frame), target_pending (the requested movement has not already finished). ")
    # Judge the moving body region. A wrist at the edge of a portrait
    # is not a starting hand position for a head turn.
    if not subject:
        posture = "Check framing and the specified starting posture, including any explicit hand constraint. "
    elif scene["motion"]["action"] == "open_palm":
        posture = "Require the visible empty hand in its specified resting position before the gesture. "
    elif scene["motion"]["prop_id"] == "person":
        posture = ("Check framing, head orientation, gaze and upper body against the specified start. "
                   "Idle hands may be visible, edge-cropped or outside the shot. Reject visible anatomical "
                   "defects, object handling or any competing gesture. ")
    else:
        posture = "Check the animal's starting head pose and natural anatomy. Reject human interaction. "
    reply = poster._visual(config, path, (
        f"Check the initial still before animation. Report JSON booleans image_observed, {requirements}{posture}"
        "Do not invent finger positions. If pose_matches is false, include pose_reason with exactly "
        f"one value from {', '.join(POSE_REASONS)}. "
        "Reject unclear or contradictory evidence. Judge only the start, not whether motion is already visible."
    ), json.dumps({"frame_0": scene["keyframe_prompt"] if subject else _initial_pose(scene["prompt"], scene.get("motion")),
                   "framing": _CAMERA.get(scene.get("act"), "") + " eye-level 35mm",
                   "action": scene["action"]}, ensure_ascii=False))
    fields = ("pose_matches", "prop_matches", "room_to_move", "target_pending")
    if (not isinstance(reply, dict) or reply.get("image_observed") is not True
            or any(type(reply.get(k)) is not bool for k in fields) or poster._sha(path) != original):
        raise ValueError("invalid_pose_evidence")
    if evidence is not None:
        evidence.update({k: reply[k] for k in fields})
        if not reply["pose_matches"]:
            evidence["pose_reason"] = pose_reason(reply.get("pose_reason"))
    return all(reply[k] for k in fields)


def motion_for_part(scene: dict, index: int, total: int) -> str:
    """Each dynamic scene has exactly one physical clip, regardless of voice duration."""
    if type(index) is not int or type(total) is not int or index != 0 or total != 1:
        raise ValueError("invalid_motion_part")
    return scene["motion_prompt"]


def _digest(story: dict, platform: str) -> str:
    # Ignore timing and render evidence added by later stages.
    keys = ("scene", "act", "headline", "narration", "mistake", "correction", "anchor", "prompt",
            "action", "i2v", "keyframe_prompt", "motion_prompt", "negative_prompt", "hook_seconds")
    # Preserve existing signed briefs that predate structured motion.
    if any("motion" in scene for scene in story["scenes"]):
        keys += ("motion",)
    if any("motion_mode" in scene for scene in story["scenes"]):
        keys += ("motion_mode",)
    if any("board" in s for s in story["scenes"]):
        keys += ("board",)
    if any("component" in s for s in story["scenes"]):
        keys += ("component", "presenter_intent", "semantic_review")
    data = [platform, story["bible"], [[s.get(k) for k in keys] for s in story["scenes"]]]
    if "retention" in story:
        data.append(story["retention"])
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def validate(story: dict, platform: str) -> None:
    """Verify the CPU-approved cast, words and shots before rendering or export."""
    from .motion_review import required_shots
    mode = story.get("motion_mode", "acceptance")
    acts = ["hook", "payoff"][:required_shots(platform, mode)]
    if all(s.get("component") for s in story["scenes"]):
        from .visual_sync import route, DEMO
        if route(platform, story["retention"]) == DEMO:
            acts = []
            if any(s.get("motion") or s.get("motion_prompt") for s in story["scenes"]):
                raise ValueError("director_plan_changed")
    if any("board" in s for s in story["scenes"]):
        from .visual_sync import binding, route, DEMO
        choice = story["retention"]
        for scene in story["scenes"]:
            if not binding(scene, platform, choice).items() <= scene["board"].items():
                raise ValueError("director_plan_changed")
        if route(platform, choice) == DEMO:
            acts = []
    if (any(s.get("motion_mode") != story.get("motion_mode") for s in story["scenes"])
            or story.get("director_digest") != _digest(story, platform)
            or [s.get("act") for s in story["scenes"] if s.get("i2v")] != acts):
        raise ValueError("director_plan_changed")


def opening_clause(line):
    """A concrete opening can be a result, contrast or warning as well as a question."""
    return re.split(r"[!?？！，,：:。；;、]|(?<!\d)\.(?!\d)|[—–]", line, maxsplit=1)[0].strip()


def speech_issues(platform, title, lines):
    """Index all speech errors before each targeted repair."""
    errors = []

    def issue(code, index, reason):
        errors.append(StoryboardError(code, f"scenes[{index}].narration", reason))

    try:
        check_invitation(platform, lines)
    except ValueError:
        for i, line in enumerate(lines):
            try:
                check_invitation(platform, [line])
            except ValueError:
                issue("platform_cta_mismatch", i, "use_account_invitation")
        if not errors:
            issue("platform_cta_mismatch", len(lines) - 1, "use_account_invitation")
    gate = PlainLanguageGate()
    if not gate.audit("\n".join(lines), platform=platform, titles=[title]).passed:
        before = len(errors)
        if gate._jargon.search(title):
            errors.append(StoryboardError("plain_language_required", "title", "remove_jargon"))
        for i, line in enumerate(lines):
            if gate._unknown(line) or (not i and not gate.has_hook(line)):
                issue("plain_language_required", i, "use_plain_language")
        if len(errors) == before:
            issue("plain_language_required", 0, "use_plain_language")
    if not opening_clause(lines[0]):
        issue("opening_must_fit_hook", 0, "clear_opening")
    if platform == "bilibili" and not all(word in lines[-1] for word in ("弹幕", "三连")):
        issue("specific_invitation_required", len(lines) - 1, "include_account_invitation")
    return errors


def direct(story: dict, platform: str, *, lighting_mood: str = "", camera_style: str = "") -> dict:
    """Return a fresh, serializable plan. Re-entry must preserve the approved directions."""
    if "director_digest" in story:
        validate(story, platform)
        return deepcopy(story)
    scenes = story["scenes"]
    if len(scenes) not in ((5, 6) if platform == "bilibili" else (5,)):
        raise ValueError("five_acts_required")
    lines = [s["narration"] for s in scenes]
    speech = speech_issues(platform, story["title"], lines)
    if speech:
        raise speech[0]
    if all(s.get("component") for s in scenes):
        from .visual_sync import route, DEMO
        if route(platform, story["retention"]) == DEMO:
            directed = []
            for i, row in enumerate(scenes):
                # The prompt is an audit label on the editable plate, never an image prompt.
                label = row["component"]["kind"] + ": " + " / ".join(row["component"]["items"])
                directed.append(dict(row, act=_act(i, len(scenes)), i2v=False, prompt=label,
                                     action="", keyframe_prompt="", motion_prompt="", negative_prompt="",
                                     **({"hook_seconds": 3.0} if i == 0 else {})))
            output = dict(story, scenes=directed, bible={"style": "content demonstration"})
            output["director_digest"] = _digest(output, platform)
            return output
    if not all(isinstance(s.get("action"), str) for s in scenes):
        raise ValueError("missing_action")
    bible = bible_for(platform, story.get("topic", story["title"]), lighting_mood=lighting_mood, camera_style=camera_style)
    directed = [_direction(scene, _act(i, len(scenes)), bible, i, lighting_mood=lighting_mood, camera_style=camera_style) for i, scene in enumerate(scenes)]
    if len({s["action"].casefold() for s in directed}) != len(directed):
        raise ValueError("repeated_motion")
    visuals = "\n".join(s[k] for s in directed for k in ("prompt", "action"))
    if not PlatformComplianceGate().audit(visuals, platform=platform).passed:
        raise ValueError("unsafe_visual_direction")
    output = dict(story, scenes=directed, bible=bible)
    output["director_digest"] = _digest(output, platform)
    return output
