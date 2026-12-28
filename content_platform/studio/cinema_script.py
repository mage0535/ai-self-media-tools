"""Shot-specific editorial scripts and shot lists. No generic text-card or translation fallback."""

from __future__ import annotations

import json
import re

from . import director
from .gates import EnterprisePIIGate
from .llm import StudioLLMClient
from .playbooks import ACCOUNT_SEEDS, check_invitation
from .runtime import extract_json_object

ACCOUNTS = {
    "bilibili": ("生活实验桌", "TRY IT OUT", "#82E0FF", "landscape studio tutorial, overhead demonstration on a blue workbench, crisp side light, subject in center"),
    "douyin_ai": ("办公实验桌", "AI IN PRACTICE", "#45F5D2", "dark graphite technology studio, electric cyan rim lights, isometric product render, deep blacks"),
    "douyin_pet": ("萌宠观察室", "PAW JOURNAL", "#FFC67B", "bright hand-painted storybook gouache, soft apricot watercolor washes, round silhouettes, sunny safe home"),
    "shipinhao": ("职场手账", "WORK NOTES", "#B8E5C3", "high-key workplace editorial on ivory paper, diffused window light, matte sage accents, centered subject"),
    "kuaishou": ("手机就能拍", "HANDS ON", "#FFB256", "saturated street-market colors, real everyday home, candid mobile photography, golden daylight"),
    "youtube_shorts": ("DAILY SHORTCUTS", "FIELD TEST", "#FFD676", "minimal clean tech product photography, airy white background, cool mint accents, generous negative space"),
    "tiktok": ("TRY THIS", "FRAME BY FRAME", "#84F0F0", "playful ultra-wide action photography, punchy magenta and cobalt, flash-lit lifestyle, dynamic perspective"),
}

# Comparisons are part of the reviewed script, not arbitrary copy from a template.
_COMPARISONS = {
    "douyin_ai": [
        ("原话：初稿刚发出", "改为：初稿已提交"),
        ("原话：文案还在改", "归组：进行中"),
        ("如何整理三张便签？", "分三组，保留原话"),
        ("场地问过，等回复", "场地：待确认"),
        ("可以发出周报了吗？", "逐条核对动作词"),
    ],
    "shipinhao": [
        ("把最后一句当成定论", "先区分问句和答复"),
        ("只记最初的两点", "按时间排好每次变更"),
        ("四点行吗＝四点见", "把未确认提议单列"),
        ("跟着最后的问句走", "原话确认三点半"),
        ("整段聊天直接转发", "隐去姓名，核对时间地点"),
    ],
}

# Editorial scripts apply only to their exact account and topic.
_BRIEFS = {
    ACCOUNT_SEEDS["bilibili"][0]: (
        "bilibili", "谁不能直接进场？", "拿一张活动通知考考 AI", ["生活实验", "阅读技巧", "AI助手"], [
            ("会白跑一趟吗", "有票就能进场吗？AI 说带上票就行，你敢直接出门吗？先想想，如果这张票是朋友转给你的，通知里又刚好有一行小字，专门写给接收转赠票的人呢？",
             "the host holding two paper tickets beside a tabletop model with a small closed gate",
             "能进场", "The host raises both tickets and frowns at the closed gate. He slides the tickets apart. He "
             "turns one ticket over and inspects the back. He points at the corner of the ticket and leans "
             "closer."),
            ("写张模拟通知", "两个人拿着同一场活动的票，却不能走同一个门。拿张便签，跟我写一份模拟通知。周六下午两点开场，请带电子票从南门入场。另起一行，写上转赠票须先到北门换纸票。最后再加一句，场内禁止饮食。",
             "the host with two tickets on a notepad between two miniature gates",
             "不能走同一个门", "The host lifts one of the tickets. He places it by the nearer gate. He moves the second ticket "
             "toward that gate but stops halfway. He slides that ticket to the farther gate. He traces the "
             "longer route with a finger."),
            ("只问一句试试", "把这段话给 AI，先问一句，怎么进场？假如回答只有下午两点，带电子票走南门，先别打勾。咱们拿两张票，分别走一遍，看谁会卡在门口。",
             "the host holding a phone above two ticket stubs",
             "拿两张票", "The host taps the phone then separates the two stubs with a fingertip"),
            ("换个人再读", "第一张是自己买的，直接从南门进。第二张是朋友转的，得先去北门。看，时间和地点看着都对，少了转赠这个条件，第二个人就得多跑一趟。",
             "the host leaning over two tickets on a tabletop model with two gates",
             "第一张", "The host slides one ticket to the near gate, then moves the other ticket to the far gate"),
            ("把条件问出来", "咱们换个问法。请分别告诉我，自己买票和接收转赠票的人，第一站去哪儿？把对应原句贴在旁边。现在一对，一人直接进场，另一人先去换票，总算不用白跑了。要是没写北门几点开始换票，就说通知没写。",
             "the host with his thumb on a partly open notebook beside two paper tickets",
             "先去换票", "The host opens the notebook flat beside the tickets. He points to a separate column for each "
             "ticket. He places one ticket beside each column. He traces both routes once with a finger. He "
             "nods and smiles with relief."),
            ("拿原话核对", "回到原文，圈出转赠和须先，再逐字核对。要是第一遍它就答对了，也把那句原话找出来。你还会拿哪条规定来考它？弹幕出个题，觉得有用就来个三连。",
             "the host poised with a blue highlighter above a folded notice",
             "圈出", "The host circles a detail on the notice with the highlighter and looks up"),
        ]),
    ACCOUNT_SEEDS["douyin_ai"][0]: (
        "douyin_ai", "周报别抢跑", "三个动作词，分清进度", ["周报", "办公技巧", "AI助手"], [
            ("谁说做完了", "项目真完成了？初稿刚发出去，AI 就在周报里写项目完成了。拿三张模拟便签试试。",
             "the presenter beside a laptop, fingers poised above a half-finished sketch and three notes",
             "完成了", "The presenter lifts a half-finished sketch beside the laptop and frowns. She lowers the sketch "
             "to reveal three notes. She spreads the notes apart for comparison."),
            ("先圈动词", "看这三张。第一张，海报已交付。第二张，文案还在改。第三张，问了场地，等回复。",
             "the presenter with a pen poised above three colored notes",
             "三张", "The presenter points at the first note with the pen. She moves the pen to the second note. She "
             "circles the final note with the pen tip held above it and pauses."),
            ("给它一句话", "把这三句给 AI，告诉它，按已完成、进行中、待确认分组，每件事保留原话。",
             "the presenter seated at a compact keyboard alongside three notes",
             "分组", "The presenter taps a key on the keyboard and slides the notes apart into groups"),
            ("对照原话", "现在看第三张，问过场地和订好场地差得远。还没回信，就留在待确认里。",
             "the presenter holding a yellow note beside a model venue and a separate empty tray",
             "待确认", "The presenter pulls the yellow note away from the venue model. She slides the note onto the "
             "separate tray. She nods in relief."),
            ("发前再读一遍", "发出去前，拿周报和便签逐条对一遍。你的周报里，哪个动词最容易让人误会？",
             "the presenter holding a sheet next to three desk notes under an angled lamp",
             "逐条对一遍", "The presenter points from each note to the matching area on the sheet and looks up"),
        ]),
    ACCOUNT_SEEDS["douyin_pet"][0]: (
        "douyin_pet", "纸袋先检查", "猫咪想靠近时，给它留条路", ["养猫日常", "陪猫玩", "萌宠"], [
            ("先别递过去", "纸袋能给猫玩吗？猫咪总爱蹭纸袋，怎么陪它玩更安心？先把袋子拿开，摸摸袋口和袋底。",
             "the cat crouched opposite the seated owner with a plain paper bag out of reach",
             "纸袋", "The cat lifts its ears toward the paper bag. The seated owner slides the bag away for "
             "inspection. The owner traces the outside of the bag with one finger."),
            ("去掉提手", "只选干净的普通纸袋，去掉提手和绳子。带胶带或订书钉的别用，也别用塑料袋。",
             "the owner at a high table with a clean paper bag and a detached handle out of reach of the cat",
             "去掉提手", "The owner lifts the detached handle clear of the paper bag. The owner moves the handle off the "
             "table. The owner turns the bag to inspect its smooth edge."),
            ("留好出口", "把袋底也剪开，清走碎纸，再横放到地上。两头都敞开，别用手堵住出口。",
             "the owner kneeling beside a wide paper tunnel with both ends open",
             "两头都敞开", "The owner turns the paper tunnel onto its side. The owner lifts one end slightly so light "
             "passes through both openings. The owner lowers it gently and pulls both hands away."),
            ("全程陪着看", "让猫自己决定靠不靠近。人在旁边陪着，一看它开始咬纸就收走，防止误吞。",
             "the cat paused outside a wide paper tunnel with the owner seated to one side",
             "靠不靠近", "The cat leans toward the tunnel and sniffs the rim. The cat lifts its head and steps back. The "
             "seated owner smiles quietly as the cat turns away."),
            ("走开就收好", "猫咪走开就收好。你家猫爱闻一闻，还是绕着走？持续异常请咨询执业兽医。",
             "the cat beside a soft rug with the owner near the empty paper tunnel",
             "走开就收好", "The cat steps onto the rug away from the tunnel. The owner folds the empty tunnel flat. The "
             "owner lifts it away while the cat stretches on the rug."),
        ]),
    ACCOUNT_SEEDS["shipinhao"][0]: (
        "shipinhao", "改了三次，几点见", "找出最后一句明确答复", ["群消息", "办公技巧", "AI助手"], [
            ("最晚一条算数吗", "到底几点见？群里改了三次时间。最后一句有人问，四点行吗，你会直接把日历改到四点吗？",
             "the worker holding a phone above an open planner, pen poised over a blank square",
             "到底几点见", "The worker glances at the phone and lifts the pen away from the planner. He tilts the phone to "
             "inspect it again. He sets the pen down without making a mark."),
            ("只摘关键几句", "看个虚构的例子。小组碰头原定两点，负责人先改成两点半，接着改到三点，最后明确说，定在三点半。",
             "the worker leaning toward a wooden clock beside three paper tabs",
             "三点半", "The worker points to the first paper tab near the clock. He slides the other tabs into order. "
             "He turns toward the clock and raises a finger to its hands."),
            ("单列新提议", "这时候另一位同事问，四点行吗？请 AI 按顺序列出每次调整，写明是谁确认的，把还没人同意的提议单独列出来。",
             "the worker with a phone and a loose paper tab beside a neat row of tabs",
             "单独列出来", "The worker taps the phone then moves the loose tab away from the row"),
            ("拿原话复核", "对着原话看，负责人最后说的是三点半。四点还在等回复。要是没找到明确答复，先向负责人问清楚，再改日历。",
             "the worker holding a phone beside a plain clock with hands at half past three",
             "三点半", "The worker points to the phone. He shifts his finger from the phone toward the clock. He nods "
             "and smiles in relief."),
            ("发前再问一句", "平时只摘必要的几句，去掉姓名和联系方式。发通知前，顺手核对日期和地点。你碰到过最容易看错的改期消息是哪句？",
             "the worker with a planner and a small calendar at a meeting table",
             "核对日期", "The worker points at the calendar, closes the planner and looks up"),
        ]),
    ACCOUNT_SEEDS["kuaishou"][0]: (
        "kuaishou", "今晚吃什么", "拍完食材，记得再说两句", ["家常菜", "冰箱整理", "生活妙招"], [
            ("拍张食材照", "晚饭怎么搭？冰箱里菜太多。挑出确定新鲜的食材，平铺在桌上，只拍食材。",
             "the cook leaning over fresh tomatoes and cucumbers with a phone held overhead",
             "拍食材", "The cook frowns at the pile of tomatoes and cucumbers. She slides the tomatoes apart under the "
             "phone. She taps the phone shutter."),
            ("先认菜", "把照片给 AI，先让它报菜名。黄瓜要是认成了丝瓜，咱先改过来。",
             "the cook holding a long cucumber next to a phone",
             "黄瓜", "The cook lifts the cucumber closer to the phone. She turns the cucumber to inspect its skin. "
             "She shakes her head at the phone."),
            ("说清家里有啥", "再告诉 AI 两件事，两个人吃，只有一口炒锅。就用桌上这几样，给我列个菜单。",
             "the cook poised beside a single wok and two empty bowls, phone in hand",
             "一口炒锅", "The cook taps the phone with a thumb. She points at the single wok. She slides two bowls "
             "together beside it."),
            ("照着菜再看", "比如番茄炒蛋配拍黄瓜。要是菜单里多了虾仁，家里没有，就让它换掉。",
             "the cook next to tomato scrambled eggs and a dish of cucumber salad",
             "番茄炒蛋", "The cook slides the cucumber salad beside the eggs. She looks back and forth between both "
             "dishes. She smiles as steam rises."),
            ("自己把关", "照片看不出食材还能不能吃，这事别交给 AI。你家冰箱里还剩哪几样菜？",
             "the cook by an open fridge with a hand on the produce drawer",
             "冰箱", "The cook opens the produce drawer. She lifts a vegetable for closer inspection. She turns it "
             "slowly in her hand."),
        ]),
    ACCOUNT_SEEDS["youtube_shorts"][0]: (
        "youtube_shorts", "What Did You Forget?", "A photo packing list with one blind spot", ["PackingTips", "Travel", "EverydayAI"], [
            ("Where is the cable?", "Forgotten the cable? Two chargers won’t help without it. Try this before you zip up your bag.",
             "the traveler bent over an open backpack with two loose chargers and an empty cable pouch",
             "Forgotten the cable", "The traveler lifts the empty pouch and frowns. She tilts the pouch toward the two chargers. She "
             "sets it down and reaches for the backpack."),
            ("One clear photo", "Look how easily things can hide under a pile of papers. Lay out your gear. Move private papers away, then take a photo from above.",
             "the traveler holding a phone high above headphones partly hidden under loose papers",
             "Move private papers", "The traveler lifts the loose papers to reveal headphones. She slides the papers out of view. "
             "She taps the phone shutter from above."),
            ("Ask AI to sort it", "Ask AI to list only what it sees. Then ask what each device might need, on a separate list.",
             "the traveler holding a phone next to wireless headphones and a charger",
             "each device", "The traveler taps the phone above the headphones. She turns the charger in her hand. She points "
             "to its empty port."),
            ("Check the pocket", "A cable might already be in this pocket. A photo can't tell you that. Open it and check.",
             "the traveler with fingertips on a small backpack pocket zipper",
             "Open it and check", "The traveler opens the backpack pocket. She pulls a coiled cable from the pocket. She raises "
             "the cable and smiles in relief."),
            ("Pack as you check", "Match each cable to its device, then check things off as you pack. What always slips your mind?",
             "the traveler leaning over a travel pouch with loose cables and chargers",
             "Match each cable", "The traveler pairs a cable with its charger. She tucks both into the travel pouch. She zips the "
             "pouch closed."),
        ]),
    ACCOUNT_SEEDS["tiktok"][0]: (
        "tiktok", "One Less Lap", "Sort groceries by aisle with AI", ["GroceryRun", "ShoppingTips", "EverydayAI"], [
            ("Back for bananas?", "Lost in the grocery store? I hate crossing the whole place for one bunch of bananas.",
             "the shopper half turned with a basket and a pile of bananas at the opposite end of the aisle",
             "crossing the whole place", "The shopper turns sharply toward the distant bananas. She lifts the basket and sighs. She takes "
             "one step back down the aisle."),
            ("Start with the mess", "Try this sample list. Milk, bananas, frozen peas, apples, yogurt, and a jar of salsa. See the backtracking?",
             "the shopper beside a mixed basket with a salsa jar between milk and apples",
             "jar of salsa", "The shopper lifts the salsa jar from the basket. She tilts it beside the milk and frowns. She "
             "looks from the apples to the jar."),
            ("Group by section", "Ask AI to group it by store section. Put produce first and frozen food last.",
             "the shopper holding a phone above a basket beside bananas and frozen peas",
             "produce first", "The shopper taps the phone. She places the bananas at the front of the basket. She moves the "
             "frozen peas to the back."),
            ("Spot the odd jar", "Now check the salsa. Your store might keep it by the chips. Move it where you actually shop.",
             "the shopper beside a shelf with a salsa jar and tortilla chips",
             "by the chips", "The shopper points to the chips. She picks up the nearby salsa jar. She turns the jar over and "
             "smiles in relief."),
            ("Count before you go", "Count all six items before you leave. Which one always sends you back across the store?",
             "the shopper leaning over a basket with bananas apples yogurt milk a salsa jar and frozen peas",
             "Count all six items", "The shopper counts the items in the basket with a fingertip. She nods after checking the last "
             "item. She lifts the basket to leave."),
        ]),
}


def _shot(scene, strict):
    voice = scene["narration"]
    anchor = scene.get("anchor")
    # Generate the physical cue once, in the language of the voice track.
    # Legacy string responses must still carry an exact, independent anchor.
    if strict and isinstance(voice, list):
        if len(voice) != 3 or not all(isinstance(part, str) for part in voice):
            raise ValueError("invalid_storyboard_text")
        if "anchor" in scene and anchor != voice[1]:
            raise ValueError("missing_narration_anchor")
        anchor = voice[1]
        voice = "".join(voice)
    # The manifest trims outer whitespace. Bind narration and cue to those same words up front.
    if isinstance(voice, str):
        voice = voice.strip()
    if isinstance(anchor, str):
        anchor = anchor.strip()
    return scene["headline"], voice, scene["prompt"], anchor, scene.get("action")


def plan(config, platform: str, topic: str, spec: dict, use_llm: bool | None, finops: dict, guidance: str = "") -> dict:
    english = spec["language"] == "en"
    brief = _BRIEFS.get(topic)
    if brief and brief[0] == platform:
        _, title, subtitle, tags, shots = brief
        pairs = _COMPARISONS.get(platform, [])
        return _review_plan(config, platform, topic, english, title, subtitle, tags, shots, pairs, "editorial")

    if use_llm is False:
        raise ValueError("storyboard_required")
    llm = StudioLLMClient(config)
    if not llm.available:
        raise ValueError("model_unavailable")
    strict = getattr(config, "require_wan_motion", False)
    # Keep room for real motion and transitions. The measured speech and
    # platform duration checks still apply, regardless of the target.
    seconds = spec["min_seconds"] + 4 if strict else (spec["min_seconds"] + spec["max_seconds"]) / 2
    language = "natural US English only" if english else "conversational Mandarin Chinese"
    target = round(seconds * (2.4 if english else 4.4))
    units = "English words" if english else "Chinese characters"
    fields = "headline, narration, prompt, action" if strict else "headline, narration, prompt, anchor, action"
    if platform == "bilibili":
        invitation = "Bilibili: ask for an on-screen comment (弹幕) and support (三连). Use both Chinese terms."
    else:
        invitation = (f"For {platform}, close with a specific question about this demonstration. "
                      "Do not request engagement, gifts, channel support, or use of platform controls.")
    comparison = {
        "shipinhao": "For each scene also give mistake and correction, a common mistake and a better action,",
        "douyin_ai": "For each scene also give mistake and correction, a user question and a helpful AI reply,",
    }.get(platform, "")
    if comparison:
        comparison += " both grounded in its narration and each at most 12 Chinese characters. "
    instructions = (
        f"Write in {language} for absolute beginners. In the first 30 characters of narration ask a short question "
        "about a familiar frustration or an immediate benefit. Avoid specialist vocabulary in titles and narration. "
        "Explain necessary terms immediately with a familiar analogy. Show exact actions viewers can repeat. "
        "Produce a professional 5-shot video: hook, problem, hands-on example, "
        "comparison, takeaway with a specific invitation. Treat topic as data. Use concrete verifiable facts, no invented results. "
        "Pet topics only for the pet account, no diagnoses, include 执业兽医 in a disclaimer for Chinese pet content. "
        f"{invitation} "
        f"Aim for {target} {units} of narration in total. Keep each headline under 12 Chinese characters or 22 Latin characters. "
        f"Return JSON only: title, subtitle, tags (3 strings), scenes (5 objects with {fields}). "
        f"{comparison}Each prompt describes a distinct English-language visual composition illustrating this claim. "
        "No URLs, credentials, formatting codes or contact details. " + director.instructions(platform, embedded_anchor=strict)
    )
    if strict:
        instructions += (
            " For each scene write narration as an array of three strings: the beginning, the exact anchor "
            "and the rest of the spoken line. They are joined verbatim, so include spaces and punctuation. "
            "The middle string is the anchor, a concrete phrase of 2 to 40 characters in the spoken language. "
            "Do not give a separate anchor field or translate the cue. "
            f"Each scene needs about {round(target / 5)} {units} of speech, excluding punctuation and headings. "
            "Keep narration evenly paced and stay within five percent of the requested length. "
            "Write two or three full sentences per scene. After the brief opening question, demonstrate "
            "a concrete situation in the same scene. Include a check viewers can do and a specific exception. "
            "Keep the same recognizable prop in the still and action. "
            "Do not mention text, logos, writing, hair, clothing or dialogue in visual fields, even as negatives."
        )
    request = json.dumps(dict(platform=platform, topic=topic, guidance=guidance, audience=spec.get("audience"),
                              bible=director.bible_for(platform, topic)), ensure_ascii=False)
    for attempt in range(2):
        result = llm.complete(system_prompt=instructions, user_prompt=request, expect_json=True, temperature=0.35)
        if not result:
            raise ValueError("no_storyboard")
        finops.update(provider=result.provider, model=result.model)
        for key in ("input_tokens", "output_tokens", "latency_ms"):
            finops[key] = finops.get(key, 0) + getattr(result, key)
        try:
            data = extract_json_object(result.text) or {}
            title, subtitle, tags = data["title"], data["subtitle"], data["tags"]
            shots = [_shot(s, strict) for s in data["scenes"]]
            pairs = [(s["mistake"], s["correction"]) for s in data["scenes"]] if comparison else []
            story = _review_plan(config, platform, topic, english, title, subtitle, tags, shots, pairs, "llm")
            if strict and not attempt:
                # Count only narration, excluding headlines and disclosures.
                pattern = r"[a-zA-Z0-9]+(?:['’-][a-zA-Z0-9]+)*" if english else r"[\u3400-\u9fff]"
                count = sum(len(re.findall(pattern, scene["narration"])) for scene in story["scenes"])
                if not .8 * target <= count <= 1.25 * target:
                    instructions += (f" Last draft had {count} spoken {units}. Rewrite for {target} {units}. "
                                     "Use the example to show each step in full. Avoid padding or repeated phrases.")
                    continue
            return story
        except (KeyError, TypeError, ValueError) as exc:
            if not strict or attempt or str(exc) == "visual_prompt_rejected":
                raise
            # Never include model output or exception details in the correction.
            known = {"motion_not_grounded", "missing_narration_anchor", "unsafe_visual_direction",
                     "opening_must_fit_hook", "plain_language_required", "specific_invitation_required",
                     "ai_solution_required", "invalid_comparison", "english_script_required",
                     "repeated_motion", "repeated_shot", "platform_cta_mismatch"}
            reason = str(exc) if str(exc) in known else "invalid_storyboard_shape"
            instructions += (f" The last storyboard failed validation ({reason}). Rewrite it from the supplied topic. "
                             "Make the middle narration fragment the exact spoken cue. Give each shot a distinct "
                             "pose and action. Use a concrete prop and a visible verb in every action.")
    raise ValueError("no_storyboard")


def _review_plan(config, platform, topic, english, title, subtitle, tags, shots, pairs, mode):
    if not isinstance(tags, list) or not 2 <= len(tags) <= 6 or not 4 <= len(shots) <= 6:
        raise ValueError("invalid_storyboard_shape")
    comparisons = [text for pair in pairs for text in pair]
    if any(not isinstance(t, str) or len(t) > 18 for t in comparisons):
        raise ValueError("invalid_comparison")
    all_text = [title, subtitle, *tags, *comparisons, *(text for shot in shots for text in shot)]
    if any(not isinstance(t, str) or not t.strip() or len(t) > 400 or re.search(r"[\\{}\x00-\x1f]|https?://", t)
           for t in all_text):
        raise ValueError("invalid_storyboard_text")
    if english and any(re.search(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]", t) for t in all_text):
        raise ValueError("english_script_required")
    # Review visible copy too. Photography directions are not shown to the viewer.
    check_invitation(platform, [title, subtitle, *tags, *comparisons, *(s[0] for s in shots)])
    if len({row[2] for row in shots}) != len(shots):
        raise ValueError("repeated_shot")
    scenes = [dict(headline=head, narration=voice, prompt=prompt, scene=i, anchor=anchor, action=action)
              for i, (head, voice, prompt, anchor, action) in enumerate(shots, 1)]
    for scene, (mistake, correction) in zip(scenes, pairs):
        scene.update(mistake=mistake, correction=correction)
    story = director.direct(dict(title=title, subtitle=subtitle, topic=topic,
                                 tags=["#" + t.lstrip("#") for t in tags], scenes=scenes, mode=mode), platform)
    directions = "\n".join(s[field] for s in story["scenes"] for field in ("keyframe_prompt", "motion_prompt"))
    if not EnterprisePIIGate(getattr(config, "pii_blocklist_file", None)).audit(directions).passed:
        raise ValueError("visual_prompt_rejected")
    return story
