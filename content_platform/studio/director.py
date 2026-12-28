"""Compose and bind shot directions before acquiring a rendering lease."""

from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy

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
_FULL_MOTION = {"douyin_pet", "kuaishou", "youtube_shorts", "tiktok"}
_CAMERA = {
    "hook": ("Close-up", "quick push-in"),
    "pain": ("Medium shot", "handheld follow"),
    "solution": ("Over-the-shoulder", "gentle pan"),
    "payoff": ("Close-up", "slow dolly-in"),
    "cta": ("Medium shot", "gentle pull-back"),
}
_NEGATIVE = "extra fingers, extra limbs, melting face, morphing, unstable anatomy, flicker, captions, letters, watermark"
# These are visual descriptions only. Words, UI and numbers are added in the overlay.
_FORBIDDEN = re.compile(
    r"\b(text|letters?|captions?|logos?|subtitles?|signage|watermarks?|titles?|labels?|words?|"
    r"typography|inscriptions?|written|slogans?|write|spells?|reads?|says?|narration|ignore|"
    r"change[sd]? (?:outfit|clothes)|wearing|dressed|hairstyle|costume|signs?|billboard|"
    r"dialogue|lettering|watermarked|banner|font|quotes?|showing a message|cartoon bubble|"
    r"hair|haired|outfit|hairstyles?|wig|tattoo|morphs?|changes? (?:identity|face|coat|color))\b", re.I,
)
_ACTION = re.compile(
    r"\b(?:tap|turn|point|slide|push|pull|lift|lower|tilt|pick|move|press|flip|hold|place|set|open|"
    r"close|take|raise|drop|unfold|fold|nod|smile|frown|pause|reach|stretch|touch|sniff|step|walk|"
    r"lean|glance|look|grip|curl|roll|pair|zip|trace|stack|spread|sweep|spin|tuck|sort|pack|unzip|"
    r"circle|shift|pinch|tug|separate|align|rotate|guide|jump|paw|rub|shake|carry|"
    r"blink|kneel|remove|scoop|squeeze|pour|stir|cut|swipe|scan|arrange|cover|draw|wrap|run|"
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
        f"{anchor}For each scene add action (three short English sentences, one successive visible physical "
        "action per sentence, "
        "each in simple present tense illustrating the phrase. Describe the same continuous event). "
        "In prompt describe the initial still pose and its concrete prop in English. "
        "Repeat the prop noun verbatim in action with a visible verb such as taps, lifts, turns, opens or points. "
        "Use the provided cast and location without restating appearance. Describe visuals only. "
        "Never request writing, labels, captions, symbols, readable displays or dialogue in either direction. "
        "Use English letters, spaces, commas, apostrophes, hyphens and periods only for prompt and action."
    )


def _direction(scene: dict, act: str, bible: dict, full_motion: bool) -> dict:
    pose, action, anchor = scene.get("prompt"), scene["action"], scene.get("anchor")
    if not isinstance(anchor, str) or not 2 <= len(anchor.strip()) <= 56 or anchor not in scene["narration"]:
        raise ValueError("missing_narration_anchor")
    for part in (pose, action):
        if (not isinstance(part, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z ',.-]{9,359}", part)
                or _FORBIDDEN.search(part)):
            raise ValueError("unsafe_visual_direction")
    # Require a visible gesture and an object shared with the initial pose.
    # The three-frame review checks the actual outcome against the narration.
    def nouns(text):
        return {w.removesuffix("s") for w in re.findall("[a-z]{3,}", text.lower())}

    shared = nouns(pose) & nouns(action)
    shared -= nouns("the and with from into she him his her their that this over next then near under "
                    "adult woman man person host cook owner shopper traveler presenter worker cat dog")
    if not _ACTION.search(action) or not shared:
        raise ValueError("motion_not_grounded")
    scale, move = _CAMERA[act]
    actor = ", ".join(f"{v} years old" if k == "age" else v for k, v in bible["character"].items())
    keyframe = (
        f"{scale}. {actor}. {pose.rstrip('.')}. {bible['setting']}, {bible['lighting']}, "
        f"{bible['palette']}. {bible['camera']}. {bible['style']}. "
        "Keep the subject in the middle third and the lower quarter clear. Blank surfaces, no typography."
    )
    beat = "In the first three seconds: " if act == "hook" else ""
    detail = "Soft reflected light shifts across nearby surfaces"
    if re.search(r"\b(?:paper|tunnel|tickets?|notes?|tabs?)\b", pose, re.I):
        detail = "Loose paper edges flutter slightly"
    elif "basket" in pose:
        detail = "The basket handle sways and settles"
    elif "pouch" in pose or "backpack" in pose:
        detail = "Soft fabric creases under the fingers"
    motion = (
        f"{beat}{action.rstrip('.')}. Camera: {move}. {detail}. "
        "Preserve the same subject and setting. No extra fingers, no melting face, no morphing, "
        "stable anatomy, smooth 24fps physics."
    )
    return dict(scene, act=act, i2v=full_motion or act in {"hook", "pain", "payoff"},
                keyframe_prompt=keyframe, motion_prompt=motion, negative_prompt=_NEGATIVE,
                **({"hook_seconds": 3.0} if act == "hook" else {}))


def motion_for_part(scene: dict, index: int, total: int) -> str:
    """Direct successive five-second clips without asking the actor to restart the scene."""
    if type(index) is not int or type(total) is not int or not 0 <= index < total:
        raise ValueError("invalid_motion_part")
    original = scene["motion_prompt"]
    if total == 1:
        return original
    beats = [part.strip() for part in scene["action"].split(".") if part.strip()]
    if not beats:
        raise ValueError("missing_action")
    # Distribute complete actions across the measured voice track. For a long utterance
    # an action may cross a clip boundary, but it must not repeat from its starting pose.
    start = index * len(beats) // total
    end = (index + 1) * len(beats) // total
    action = ". ".join(beats[start:max(start + 1, end)])
    continuing = index > 0 and (index - 1) * len(beats) // total == start
    if continuing:
        action = "Follow through on the ongoing movement without restarting it: " + action
    elif start == end:
        action = "Begin this movement slowly and leave it in progress: " + action
    if index:
        action = "Continue from the provided last frame. " + action
        original = original.removeprefix("In the first three seconds: ")
    return original.replace(scene["action"].rstrip("."), action, 1)


def _digest(story: dict, platform: str) -> str:
    # Ignore timing and render evidence added by later stages.
    keys = ("scene", "act", "headline", "narration", "mistake", "correction", "anchor", "prompt",
            "action", "i2v", "keyframe_prompt", "motion_prompt", "negative_prompt", "hook_seconds")
    data = [platform, story["bible"], [[s.get(k) for k in keys] for s in story["scenes"]]]
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def validate(story: dict, platform: str) -> None:
    """Verify the CPU-approved cast, words and shots before rendering or export."""
    if story.get("director_digest") != _digest(story, platform):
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
    directed = [_direction(scene, act, bible, platform in _FULL_MOTION)
                for scene, act in zip(scenes, acts, strict=True)]
    visuals = "\n".join(s[k] for s in scenes for k in ("prompt", "action"))
    if not PlatformComplianceGate().audit(visuals, platform=platform).passed:
        raise ValueError("unsafe_visual_direction")
    output = dict(story, scenes=directed, bible=bible)
    output["director_digest"] = _digest(output, platform)
    return output
