"""Shot-specific editorial scripts and shot lists. No generic text-card or translation fallback."""

from __future__ import annotations

import json
import re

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
            ("会白跑一趟吗", "AI 说带上票就能进场，你敢直接出门吗？先想想，如果这张票是朋友转给你的，通知里又刚好有一行小字，专门写给接收转赠票的人呢？",
             "concert tickets and a folded paper notice by a front door, evening blue light"),
            ("写张模拟通知", "拿张便签，跟我写一份模拟通知。周六下午两点开场，请带电子票从南门入场。另起一行，写上转赠票须先到北门换纸票。最后再加一句，场内禁止饮食。",
             "handwriting three lines on a blue notepad, over the shoulder shot with soft focus on ink"),
            ("只问一句试试", "把这段话给 AI，先问一句，怎么进场？假如回答只有下午两点，带电子票走南门，先别打勾。咱们拿两张票，分别走一遍，看谁会卡在门口。",
             "phone beside two distinct ticket stubs on a desk, side view of a hand separating the stubs"),
            ("换个人再读", "第一张是自己买的，直接从南门进。第二张是朋友转的，得先去北门。看，时间和地点看着都对，少了转赠这个条件，第二个人就得多跑一趟。",
             "outdoor event entrance with two separate paths around the building, wide view from above"),
            ("把条件问出来", "咱们换个问法。请分别告诉我，自己买票和接收转赠票的人，第一站去哪儿？把对应原句贴在旁边。要是没写北门几点开始换票，就说通知没写。",
             "open notebook with two columns and a blue ticket next to each, pencils aligned in daylight"),
            ("拿原话核对", "回到原文，圈出转赠和须先，再逐字核对。要是第一遍它就答对了，也把那句原话找出来。你还会拿哪条规定来考它？弹幕出个题，觉得有用就来个三连。",
             "blue highlighter circling a short line on paper beside a ticket, closeup of translucent ink"),
        ]),
    ACCOUNT_SEEDS["douyin_ai"][0]: (
        "douyin_ai", "周报别抢跑", "三个动作词，分清进度", ["周报", "办公技巧", "AI助手"], [
            ("谁说做完了", "初稿刚发出去，AI 就在周报里写项目完成了？拿三张模拟便签试试。",
             "office desk with a laptop and three bright sticky notes, cinematic teal rim light"),
            ("先圈动词", "第一张，海报已交付。第二张，文案还在改。第三张，问了场地，等回复。",
             "three colored notes fanned out beside a miniature poster, pen hovering over the last note"),
            ("给它一句话", "把这三句给 AI，告诉它，按已完成、进行中、待确认分组，每件事保留原话。",
             "typist entering notes on a compact keyboard, low angle teal light on fingers"),
            ("对照原话", "现在看第三张，问过场地和订好场地差得远。还没回信，就留在待确认里。",
             "empty venue with neat rows of chairs seen through a half open door, afternoon shadow"),
            ("发前再读一遍", "发出去前，拿周报和便签逐条对一遍。你的周报里，哪个动词最容易让人误会？",
             "worker comparing a printed page with a sticky note under an angled desk lamp"),
        ]),
    ACCOUNT_SEEDS["douyin_pet"][0]: (
        "douyin_pet", "纸袋先检查", "猫咪想靠近时，给它留条路", ["养猫日常", "陪猫玩", "萌宠"], [
            ("先别递过去", "猫咪总爱蹭纸袋，怎么陪它玩更安心？先把袋子拿开，摸摸袋口和袋底。",
             "ginger cat watching an owner inspect a plain handleless paper bag from across a sunny room"),
            ("去掉提手", "只选干净的普通纸袋，剪掉提手和绳子。带胶带或订书钉的别用，也别用塑料袋。",
             "clean kraft paper bag without handles lying flat on a wooden table, smooth bare edges"),
            ("留好出口", "把袋底也剪开，清走碎纸，再横放到地上。两头都敞开，别用手堵住出口。",
             "open ended paper tunnel cut from plain handleless kraft paper, daylight visible through both ends"),
            ("全程陪着看", "让猫自己决定靠不靠近。人在旁边陪着，一看它开始咬纸就收走，防止误吞。",
             "ginger cat sniffing the outer edge of a wide paper tunnel beside a seated attentive owner"),
            ("走开就收好", "猫咪走开就收好。你家猫爱闻一闻，还是绕着走？持续异常请咨询执业兽医。",
             "relaxed ginger cat walking toward a soft rug in a tidy sunlit room, empty floor"),
        ]),
    ACCOUNT_SEEDS["shipinhao"][0]: (
        "shipinhao", "改了三次，几点见", "找出最后一句明确答复", ["群消息", "办公技巧", "AI助手"], [
            ("最晚一条算数吗", "群里改了三次时间，到底几点见？最后一句有人问，四点行吗，你会直接把日历改到四点吗？",
             "office worker holding a phone above an open weekly planner, clean soft morning light"),
            ("只摘关键几句", "看个虚构的例子。小组碰头原定两点，负责人先改成两点半，接着改到三点，最后明确说，定在三点半。",
             "wooden desk clock showing half past three next to a closed notebook and three paper tabs"),
            ("单列新提议", "这时候另一位同事问，四点行吗？请 AI 按顺序列出每次调整，写明是谁确认的，把还没人同意的提议单独列出来。",
             "two office colleagues discussing a change to a plan, one pointing at a wall clock"),
            ("拿原话复核", "对着原话看，负责人最后说的是三点半。四点还在等回复。要是没找到明确答复，先向负责人问清楚，再改日历。",
             "finger comparing two highlighted messages on a phone, close crop with shallow focus"),
            ("发前再问一句", "平时只摘必要的几句，去掉姓名和联系方式。发通知前，顺手核对日期和地点。你碰到过最容易看错的改期消息是哪句？",
             "team member checking a paper organizer outside a meeting room, bright natural window light"),
        ]),
    ACCOUNT_SEEDS["kuaishou"][0]: (
        "kuaishou", "今晚吃什么", "拍完食材，记得再说两句", ["家常菜", "冰箱整理", "生活妙招"], [
            ("拍张食材照", "冰箱里菜太多，晚饭怎么搭？挑出确定新鲜的食材，平铺在桌上，只拍食材。",
             "fresh tomatoes eggs and cucumbers arranged separately on a kitchen table, overhead daylight"),
            ("先认菜", "把照片给 AI，先让它报菜名。黄瓜要是认成了丝瓜，咱先改过来。",
             "closeup of fresh dark green cucumbers with bumpy skin beside red tomatoes"),
            ("说清家里有啥", "再补两句，两个人吃，只有一口炒锅。就用桌上这几样，给我列个菜单。",
             "single wok beside two bowls and pairs of chopsticks in a small home kitchen"),
            ("照着菜再看", "比如番茄炒蛋配拍黄瓜。要是菜单里多了虾仁，家里没有，就让它换掉。",
             "homemade scrambled eggs with tomatoes beside a small cucumber salad on a simple table"),
            ("自己把关", "照片看不出食材还能不能吃，这事别交给 AI。你家冰箱里还剩哪几样菜？",
             "open fridge with fresh vegetables neatly visible in a clear produce drawer"),
        ]),
    ACCOUNT_SEEDS["youtube_shorts"][0]: (
        "youtube_shorts", "What Did You Forget?", "A photo packing list with one blind spot", ["PackingTips", "Travel", "EverydayAI"], [
            ("Where is the cable?", "Ever packed two chargers and forgotten the cable? Try this before you zip up your bag.",
             "open travel backpack and two charger bricks on a cluttered home office desk"),
            ("One clear photo", "Lay out your gear. Move private papers out of the shot, then take a photo from above.",
             "overhead travel gear flat lay with headphones a phone and chargers on a bare oak desk"),
            ("Ask AI to sort it", "Ask AI to list only what it sees. Then ask what each device might need, on a separate list.",
             "traveler checking a photo on a smartphone beside wireless headphones, side profile"),
            ("Check the pocket", "A cable might already be in this pocket. A photo can't tell you that. Open it and check.",
             "hand pulling a coiled charging cable from a small zippered backpack pocket, macro detail"),
            ("Pack as you check", "Match each cable to its device, then check things off as you pack. What always slips your mind?",
             "neatly packed travel pouch with paired cables and chargers, morning light on an open suitcase"),
        ]),
    ACCOUNT_SEEDS["tiktok"][0]: (
        "tiktok", "One Less Lap", "Sort groceries by aisle with AI", ["GroceryRun", "ShoppingTips", "EverydayAI"], [
            ("Back for bananas?", "Lost in the grocery store? I hate crossing the whole place for one bunch of bananas.",
             "shopper with a basket looking back down a long grocery aisle toward fresh produce"),
            ("Start with the mess", "Try this sample list. Milk, bananas, frozen peas, apples, yogurt, and a jar of salsa.",
             "groceries spread across a kitchen counter with a jar of salsa in front, wide shot"),
            ("Group by section", "Ask AI to group it by store section. Put produce first and frozen food last.",
             "produce section full of apples and bananas with a basket on the counter"),
            ("Spot the odd jar", "Now check the salsa. Your store might keep it by the chips. Move it where you actually shop.",
             "salsa jars on a grocery shelf beside bags of tortilla chips, bold colors and soft focus"),
            ("Count before you go", "Count all six items before you leave. Which one always sends you back across the store?",
             "shopping basket with bananas apples yogurt milk a salsa jar and frozen peas, overhead angle"),
        ]),
}


def plan(config, platform: str, topic: str, spec: dict, use_llm: bool | None, finops: dict, guidance: str = "") -> dict:
    english = spec["language"] == "en"
    brief = _BRIEFS.get(topic)
    if brief and brief[0] == platform:
        _, title, subtitle, tags, shots = brief
        mode = "editorial"
        pairs = _COMPARISONS.get(platform, [])
    else:
        if use_llm is False:
            raise ValueError("storyboard_required")
        llm = StudioLLMClient(config)
        if not llm.available:
            raise ValueError("model_unavailable")
        seconds = (spec["min_seconds"] + spec["max_seconds"]) / 2
        language = "natural US English only" if english else "conversational Mandarin Chinese"
        amount = f"{round(seconds * 2.4)} English words" if english else f"{round(seconds * 4.4)} Chinese characters"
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
            f"Aim for {amount} of narration in total. Keep each headline under 12 Chinese characters or 22 Latin characters. "
            "Return JSON only: title, subtitle, tags (3 strings), scenes (5 objects with headline, narration, prompt). "
            f"{comparison}Each prompt describes a distinct English-language visual composition illustrating this claim. "
            "No URLs, credentials, formatting codes or contact details."
        )
        result = llm.complete(system_prompt=instructions, user_prompt=json.dumps(
            dict(platform=platform, topic=topic, guidance=guidance, audience=spec.get("audience"), style=ACCOUNTS[platform][3]), ensure_ascii=False),
            expect_json=True, temperature=0.35)
        if not result:
            raise ValueError("no_storyboard")
        finops.update({k: getattr(result, k) for k in ("provider", "model", "input_tokens", "output_tokens", "latency_ms")})
        data = extract_json_object(result.text) or {}
        title, subtitle, tags = data["title"], data["subtitle"], data["tags"]
        shots = [(s["headline"], s["narration"], s["prompt"]) for s in data["scenes"]]
        pairs = [(s["mistake"], s["correction"]) for s in data["scenes"]] if comparison else []
        mode = "llm"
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
    scenes = [dict(headline=head, narration=voice, prompt=prompt, scene=i)
              for i, (head, voice, prompt) in enumerate(shots, 1)]
    for scene, (mistake, correction) in zip(scenes, pairs):
        scene.update(mistake=mistake, correction=correction)
    return dict(title=title, subtitle=subtitle, tags=["#" + t.lstrip("#") for t in tags], scenes=scenes, mode=mode)
