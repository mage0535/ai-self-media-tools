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


def bible_for(platform: str, topic: str) -> dict:
    gender, hair, outfit, room, light, palette, style = _PROFILES[platform]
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
                camera="35mm lens with shallow depth of field", style=style)


def instructions(platform: str, *, embedded_anchor: bool = False, bar_cards=False) -> str:
    anchor = ("Use the middle narration fragment as the exact physical cue. " if embedded_anchor
              else "For each scene add anchor (a short exact phrase from that narration identifying the physical cue). ")
    limit = "six English words" if platform in ENGLISH else "ten Chinese characters"
    solution = ("a safe, repeatable pet care demonstration without mentioning AI"
                if platform == "douyin_pet" else "an AI demonstration with AI named in the third narration")
    if embedded_anchor:
        anchor += ("Give each scene a motion object with prop_id (one concrete lowercase English noun or "
                   "snake_case noun phrase with alphabetic segments), action (one of " + ", ".join(_VERBS) + "), start_state and end_state "
                   "(two distinct stationary locations, each a short English noun phrase, such as "
                   "the left edge of the desk, shoulder height, the far shelf or the center of the table). "
                   "Of the visual fields, only motion.action contains a movement verb. The director adds "
                   "the prop and initial position to the still, then connects the locations with from and to. ")
        anchor += ("Use the same responsible adult owner and animal throughout, with the owner handling the prop. "
                   if platform == "douyin_pet" else "Use the same adult presenter throughout. ")
    return (
        "Use five acts in order. Show a visible conflict within three seconds. "
        f"Begin narration with a direct question of at most {limit} ending in a question mark. "
        f"Act out the practical problem, show {solution}, then compare the result and show relief. "
        "Close with a question specific to this account and example. "
        f"{anchor}Use ONE large visible physical movement "
        "from the initial pose to a specific, stable target. Show a distinct halfway state, no extra gestures, "
        "blinking or camera moves. "
        "The first and penultimate scenes each need at least four seconds of narration for a full movement. "
        + ("" if embedded_anchor else "In prompt describe the initial still pose and concrete prop in English. "
           "Repeat that prop in one English action sentence with a visible verb. ")
        + "Use the provided cast and location without restating appearance. "
        "In each prompt give only the visible still composition in English: viewpoint, pose and light. "
        "Vary the angle by scene. Example: Overhead close-up, relaxed fingertips in soft daylight. "
        + ("Use unlabeled geometric shapes on physical chart cards. " if bar_cards else
           "Use blank surfaces, plain unmarked objects, device backs facing the camera. ") +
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


def _initial_pose(pose, motion):
    """Use exactly the same frame zero for still generation, pose review and animation."""
    if not motion:
        return pose
    prop = motion["prop_id"].replace("_", " ")
    start = motion["start_state"]
    # Preserve already grounded briefs byte-for-byte for checkpoint verification.
    if all(re.search(r"\b" + re.escape(term) + r"\b", pose, re.I) for term in (prop, start)):
        return pose
    anchored = re.match(r"(?:above|at|below|beside|by|in|inside|near|on|over|under|against|between|"
                        r"behind|outside|next to)\b", start, re.I)
    place = start if anchored else "at " + start
    return f"{pose.rstrip('.')}. Initial placement, the {prop} {place}"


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
        stated = _position(re.split(r" (?:with|and|as|while|lit|underneath) ", location, maxsplit=1)[0])
        if not stated or stated == source:
            continue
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
    elif not re.search("[a-zA-Z]", part):
        reason = "expected_english_description"
    elif not re.fullmatch(r"[a-zA-Z0-9 ',.():;-]+", part):
        reason = "unsupported_visual_character"
    else:
        reason = ""
    if reason:
        raise StoryboardError("unsafe_visual_direction", prefix + "." + field, reason)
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


def _direction(scene: dict, act: str, bible: dict, index: int) -> dict:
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
    # Require a visible gesture and an object shared with the initial pose.
    # The three-frame review checks the actual outcome against the narration.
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
    scale = _CAMERA[act]
    actor = ", ".join(f"{v} years old" if k == "age" else v for k, v in bible["character"].items())
    keyframe = (
        f"{scale}. {actor}. {pose.rstrip('.')}. {bible['setting']}, {bible['lighting']}, "
        f"{bible['palette']}. {bible['camera']}. {bible['style']}. "
        "Keep the subject in the middle third and the lower quarter clear. Blank surfaces, no typography."
    )
    beat = "Show the conflict within the first three seconds. " if act == "hook" else ""
    motion = (
        f"Frame 0: {pose.rstrip('.')}. One clear action: {action.rstrip('.')}. "
        "Frame 32: halfway through that same movement, visibly displaced from the start. "
        "Frame 64: the target pose is fully visible and steady for the final half second. "
        f"{beat}Camera locked. Preserve the same subject, setting and anatomy. Smooth continuous motion at 16 fps."
    )
    return dict(scene, act=act, i2v=act in {"hook", "payoff"},
                keyframe_prompt=keyframe, motion_prompt=motion, negative_prompt=_NEGATIVE,
                **({"hook_seconds": 3.0} if act == "hook" else {}))


def uses_bar_card(scene):
    parts = set((scene.get("motion") or {}).get("prop_id", "").split("_"))
    if not parts.intersection({"chart", "graph"}) and not {"comparison", "sheet"}.issubset(parts):
        return False
    if {"graph", "paper"}.issubset(parts):
        return False
    if parts.intersection({"line", "pie", "flow", "scatter", "gantt"}):
        return False
    return ("bar" in parts or "bars" in parts
            or bool(re.search(r"柱状|柱形|柱子|条形图|\bbar (?:chart|graph)s?\b", scene.get("narration", ""), re.I)))


def bar_order(scene):
    """The spoken result overrides a generic prop name, never the approved physical action."""
    prop = (scene.get("motion") or {}).get("prop_id", "")
    line = scene.get("narration", "")
    if scene.get("act") == "hook" and re.search(r"乱|高低不一|unsorted|out of order", line, re.I):
        return "mixed"
    if "ascending" in prop or re.search(r"低到高|矮到高|小到大|升序|ascending|shortest to tallest", line, re.I):
        return "ascending"
    if "sorted" in prop.split("_") or re.search(r"高到低|高到矮|大到小|降序|descending|tallest to shortest", line, re.I):
        return "descending"
    return "mixed"


def _bar_pattern(scene, parts):
    if "comparison" in parts:
        return "two groups of vertical bars side by side, irregular on the left and descending on the right"
    order = bar_order(scene)
    if order == "descending":
        return "four vertical bars descending like stairs from left to right, tallest at left, shortest at right"
    if order == "ascending":
        return "four vertical bars ascending like stairs from left to right, shortest at left, tallest at right"
    return "four vertical bars in irregular order, short then tall then short then tall, a zigzag silhouette"


def frame_brief(scene):
    """Ground ambiguous props without changing the approved pose or any action."""
    motion = scene.get("motion") or {}
    prop = motion.get("prop_id", "")
    composition = scene["keyframe_prompt"]
    # Add distinguishing physical features, never a request for lettering or a screen UI.
    parts = set(prop.split("_"))
    cue = ""
    if motion.get("start_state") and uses_bar_card(scene):
        # The signed shot and the pending action stay intact. Only the generic
        # blank-surface styling competes with the visible information on this prop.
        card = (f"A stiff white chart card with {_bar_pattern(scene, parts)}. Separate solid teal rectangles "
                "on one horizontal baseline. Sharp, fully visible artwork facing camera. "
                f"Starting position: {motion['start_state']}. ")
        composition = composition.replace("Blank surfaces, no typography.", "")
        composition = composition.replace("Keep the subject in the middle third and the lower quarter clear.",
                                          "Keep the lower quarter clear.")
        if motion.get("action") in ("lift", "raise"):
            composition = composition.removeprefix("Close-up. ")
            card = ("Medium view including the presenter's entire torso. Both hands hold a small upright card "
                    "by its edges, with ample clear space above it. " + card)
        elif motion.get("action") == "slide":
            composition = composition.removeprefix("Close-up. ")
            if "left" in motion["start_state"]:
                card = ("Asymmetric overhead framing. A small card lies flat entirely in the left third "
                        "of a wide desk. The right two thirds are empty tabletop. " + card)
            elif "near" in motion["start_state"]:
                card = ("Overhead desk view. Small card lying flat near the viewer, centered horizontally. "
                        "The far half of the desk is empty. " + card)
        composition = (card + composition.strip() + " Still before movement. Bare fingertips at the outer margin. "
                       "Only geometric shapes on the card. No lettering, numbers, logos, pseudo-writing or pens.")
    elif parts & {"phone", "smartphone", "mobile", "cellphone"}:
        cue = "A prominent phone in clear focus, thin edge, rounded corners and a visible side button."
    elif parts & {"checklist", "checksheet"} or "check_list" in prop:
        cue = "A prominent checklist with a neat column of empty square boxes beside wide blank rows."
    elif parts & {"notice", "notification", "memo"}:
        cue = "A prominent paper notice with a distinct header color band, inset border and blank panels."
    if cue:
        composition = f"{cue} {composition} Still before movement, hands at rest. No marks or pseudo-writing."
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
    reply = poster._visual(config, path, (
        "Check the initial still before animation. Report JSON booleans image_observed, pose_matches "
        "(subject posture, orientation and framing, e.g. a full side profile cannot show both eyes), "
        "prop_matches (correct object in its starting position), room_to_move (sufficient unobstructed "
        "space in frame), target_pending (the requested movement has not already finished). "
        "Reject unclear or contradictory evidence. Judge only the start, not whether motion is already visible."
    ), json.dumps({"frame_0": _initial_pose(scene["prompt"], scene.get("motion")),
                   "action": scene["action"]}, ensure_ascii=False))
    fields = ("pose_matches", "prop_matches", "room_to_move", "target_pending")
    if (not isinstance(reply, dict) or reply.get("image_observed") is not True
            or any(type(reply.get(k)) is not bool for k in fields) or poster._sha(path) != original):
        raise ValueError("invalid_pose_evidence")
    if evidence is not None:
        evidence.update({k: reply[k] for k in fields})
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
    data = [platform, story["bible"], [[s.get(k) for k in keys] for s in story["scenes"]]]
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def validate(story: dict, platform: str) -> None:
    """Verify the CPU-approved cast, words and shots before rendering or export."""
    if (story.get("director_digest") != _digest(story, platform)
            or [s.get("act") for s in story["scenes"] if s.get("i2v")] != ["hook", "payoff"]):
        raise ValueError("director_plan_changed")


def opening_length(platform, line):
    """The first question has a tighter limit than the general plain-language check."""
    hook = re.match(r"([^?？.!。！]+)[?？]", line)
    english = platform in ENGLISH
    count = (len(hook[1].split()) if english else len(hook[1])) if hook else None
    return count, 6 if english else 10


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
    count, limit = opening_length(platform, lines[0])
    if count is None or count > limit:
        issue("opening_must_fit_hook", 0, "short_opening_question")
    if not re.search(r"[?？]", lines[-1]) or (platform == "bilibili" and not all(
            word in lines[-1] for word in ("弹幕", "三连"))):
        issue("specific_invitation_required", len(lines) - 1, "end_with_specific_question")
    if platform != "douyin_pet" and not re.search(r"(?<![a-z])AI(?![a-z])|人工智能", lines[2], re.I):
        issue("ai_solution_required", 2, "name_ai_in_solution")
    return errors


def direct(story: dict, platform: str) -> dict:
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
    if not all(isinstance(s.get("action"), str) for s in scenes):
        raise ValueError("missing_action")
    bible = bible_for(platform, story.get("topic", story["title"]))
    acts = ["hook", "pain"] + ["solution"] * (len(scenes)-4) + ["payoff", "cta"]
    directed = [_direction(scene, act, bible, i)
                for i, (scene, act) in enumerate(zip(scenes, acts, strict=True))]
    if len({s["action"].casefold() for s in directed}) != len(directed):
        raise ValueError("repeated_motion")
    visuals = "\n".join(s[k] for s in directed for k in ("prompt", "action"))
    if not PlatformComplianceGate().audit(visuals, platform=platform).passed:
        raise ValueError("unsafe_visual_direction")
    output = dict(story, scenes=directed, bible=bible)
    output["director_digest"] = _digest(output, platform)
    return output
