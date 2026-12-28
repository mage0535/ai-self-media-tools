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
    r"readable|legible|printed|numbers?|digits?|symbols?|subtitling|"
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
    r"circle|shift|pinch|tug|separate|align|rotate|guide|jump|paw|rub|shake|carry|"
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


def instructions(platform: str, *, embedded_anchor: bool = False) -> str:
    anchor = ("Use the middle narration fragment as the exact physical cue. " if embedded_anchor
              else "For each scene add anchor (a short exact phrase from that narration identifying the physical cue). ")
    limit = "six English words" if platform in ENGLISH else "ten Chinese characters"
    solution = ("a safe, repeatable pet care demonstration without mentioning AI"
                if platform == "douyin_pet" else "an AI demonstration with AI named in the third narration")
    return (
        "Use five acts in order. Show a visible conflict within three seconds. "
        f"Begin narration with a direct question of at most {limit} ending in a question mark. "
        f"Act out the practical problem, show {solution}, then compare the result and show relief. "
        "Close with a question specific to this account and example. "
        f"{anchor}Each action must be a single short English sentence with ONE large visible physical movement "
        "from the initial pose to a specific, stable target. Show a distinct halfway state, no extra gestures, "
        "blinking or camera moves. Use a simple present-tense physical verb. "
        "The first and penultimate scenes each need at least four seconds of narration for a full movement. "
        "In prompt describe the initial still pose and its concrete prop in English. "
        "Repeat the prop noun verbatim in action with a visible verb such as taps, lifts, turns, opens or points. "
        "Use the provided cast and location without restating appearance. Describe visuals only. "
        "Never request readable writing, labels, captions, symbols, displays with text or dialogue. "
        "Use English letters, spaces, commas, apostrophes, hyphens and periods only for prompt and action."
    )


class StoryboardError(ValueError):
    """Only developer-defined field paths and reason codes may reach a correction request."""

    def __init__(self, code: str, field: str, reason: str):
        super().__init__(f"{code} {field} {reason}")
        self.storyboard_issues = []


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


def _direction(scene: dict, act: str, bible: dict, index: int) -> dict:
    pose, action, anchor = scene.get("prompt"), scene["action"], scene.get("anchor")
    prefix = f"scenes[{index}]"
    if not isinstance(anchor, str) or not 2 <= len(anchor.strip()) <= 56 or anchor not in scene["narration"]:
        raise StoryboardError("missing_narration_anchor", prefix + ".anchor", "use_exact_spoken_phrase_length_2_to_56")
    for field, part in (("prompt", pose), ("action", action)):
        if not isinstance(part, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z ',.-]{9,359}", part):
            raise StoryboardError("unsafe_visual_direction", prefix + "." + field, "english_visual_phrase_length_10_to_360")
        if _FORBIDDEN.search(part):
            raise StoryboardError("unsafe_visual_direction", prefix + "." + field, "remove_text_dialogue_or_identity_change")
    clauses = re.split(r",|\b(?:and|while|before|after)\b", action, flags=re.I)
    if (re.search(r"\.\s*[a-z]|\b(?:then|afterwards|blinks?|winks?|twitch\w*|perks? up|ear flick\w*)\b", action, re.I)
            or sum(_has_motion(clause) for clause in clauses) > 1):
        raise StoryboardError("single_motion_required", prefix + ".action", "one_sustained_action_one_sentence")
    # Require a visible gesture and an object shared with the initial pose.
    # The three-frame review checks the actual outcome against the narration.
    def nouns(text):
        return {w.removesuffix("s") for w in re.findall("[a-z]{3,}", text.lower())}

    shared = nouns(pose) & nouns(action)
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


def check_start_pose(config, scene: dict, path: Path) -> bool:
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
    ), json.dumps({"frame_0": scene["prompt"], "action": scene["action"]}, ensure_ascii=False))
    fields = ("pose_matches", "prop_matches", "room_to_move", "target_pending")
    if (not isinstance(reply, dict) or reply.get("image_observed") is not True
            or any(type(reply.get(k)) is not bool for k in fields) or poster._sha(path) != original):
        raise ValueError("invalid_pose_evidence")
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
    data = [platform, story["bible"], [[s.get(k) for k in keys] for s in story["scenes"]]]
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def validate(story: dict, platform: str) -> None:
    """Verify the CPU-approved cast, words and shots before rendering or export."""
    if (story.get("director_digest") != _digest(story, platform)
            or [s.get("act") for s in story["scenes"] if s.get("i2v")] != ["hook", "payoff"]):
        raise ValueError("director_plan_changed")


def direct(story: dict, platform: str) -> dict:
    """Return a fresh, serializable plan. Re-entry must preserve the approved directions."""
    if "director_digest" in story:
        validate(story, platform)
        return deepcopy(story)
    scenes = story["scenes"]
    if len(scenes) not in ((5, 6) if platform == "bilibili" else (5,)):
        raise ValueError("five_acts_required")
    lines = [s["narration"] for s in scenes]
    check_invitation(platform, lines)
    if not PlainLanguageGate().audit("\n".join(lines), platform=platform, titles=[story["title"]]).passed:
        raise ValueError("plain_language_required")
    hook = re.match(r"([^?？.!。！]+)[?？]", lines[0])
    if not hook or (len(hook[1].split()) > 6 if platform in ENGLISH else len(hook[1]) > 10):
        raise ValueError("opening_must_fit_hook")
    if not re.search(r"[?？]", lines[-1]) or (platform == "bilibili" and not all(
            word in lines[-1] for word in ("弹幕", "三连"))):
        raise ValueError("specific_invitation_required")
    if platform != "douyin_pet" and not re.search(r"(?<![a-z])AI(?![a-z])|人工智能", lines[2], re.I):
        raise ValueError("ai_solution_required")
    if not all(isinstance(s.get("action"), str) for s in scenes):
        raise ValueError("missing_action")
    if len({s["action"].casefold() for s in scenes}) != len(scenes):
        raise ValueError("repeated_motion")
    bible = bible_for(platform, story.get("topic", story["title"]))
    acts = ["hook", "pain"] + ["solution"] * (len(scenes)-4) + ["payoff", "cta"]
    directed = [_direction(scene, act, bible, i)
                for i, (scene, act) in enumerate(zip(scenes, acts, strict=True))]
    visuals = "\n".join(s[k] for s in scenes for k in ("prompt", "action"))
    if not PlatformComplianceGate().audit(visuals, platform=platform).passed:
        raise ValueError("unsafe_visual_direction")
    output = dict(story, scenes=directed, bible=bible)
    output["director_digest"] = _digest(output, platform)
    return output
