"""Spoken-copy invariants and account-local creative rotation from verified deliveries."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
import json
import math
from pathlib import Path
import random
import re
import sqlite3

from .accounts import VIDEO, needs_interface


ARCHETYPES = {
    "contrarian": "Start with a tempting assumption and expose its exception.",
    "postmortem": "Trace a documented failure back to its cause. Without evidence use an explicitly hypothetical example.",
    "walkthrough": "Give a copyable 30-second sequence, then a way to check the result.",
    "comparison": "Compare an unreliable and a reliable method on exactly the same example.",
    "mystery": "Pose a specific puzzle, plant a clue, then show how to verify the answer.",
    "reversal": "Show a familiar dilemma, a mistaken decision and the detail that changes it.",
}
HOOKS = {
    "consequence": "Name a concrete mistake and show what it would cost the viewer.",
    "number": "Question a verifiable count in the example. Never invent a statistic.",
    "myth": "Challenge a specific misconception.",
    "result": "Show the useful outcome first and ask how it happened.",
    "pain": "Name an everyday frustration in the first clause.",
    "contrast": "Ask which of two concrete outcomes is trustworthy.",
    "missing": "Ask about one missing fact that changes the outcome.",
    "test": "Give the viewer a quick, answerable test.",
}
_WRITTEN = {
    "juejin": "用最小可复现的例子演示输入、执行结果和撤销方法。",
    "zhihu": "区分主张和证据。给出反例、适用边界和可查证出处。",
    "wechat": "从具体职场或生活场景切入，用步骤和清单给出可收藏的处理办法。",
    "xiaohongshu": "封面明确收益，逐页推进一个操作，收尾给出可自查的结果。",
}
_CONTEXT = {
    **_WRITTEN,
    "douyin_ai": "A copyable AI prompt, a worked result and a fast check for beginners.",
    "kuaishou": "Fast household demonstration in everyday spoken Mandarin. Give one immediately usable trick.",
    "shipinhao": "Use a familiar work or family decision. Short labels for large type, no industry slang.",
    "bilibili": "Unpack cause, control case, counterexample and limitations in depth.",
    "douyin_pet": "Pet behavior only. Describe an observable cue and a safe response. No tech metaphors or diagnoses.",
    "youtube_shorts": "Native conversational US English. Teach one repeatable test with an exception. No translated idioms.",
    "tiktok": "Native spoken US English. Show the surprising payoff early. Tight cuts, a playful challenge, no literal translation.",
}


def _history(config):
    path = getattr(config, "db_path", None)
    if not path or not Path(path).is_file():
        return
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_archives'").fetchone():
            return
        metrics = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_metric_fields'").fetchone():
            for platform, job, field, count in db.execute("""
                SELECT m.platform,m.job_id,f.field,f.value FROM studio_metrics m JOIN studio_metric_fields f
                    ON m.id=f.metric_id AND m.recorded_at=f.recorded_at
                 WHERE f.field IN ('views','saves','completion_rate','hook_retention_3s','save_rate')
                   AND m.job_id <> '' AND f.value >= 0
                   AND lower(m.source) NOT IN ('mock','test','demo','legacy','')
                   AND julianday(f.recorded_at) BETWEEN julianday('now','-30 days') AND julianday('now')
                 ORDER BY f.recorded_at"""):
                metrics.setdefault((platform, job), {})[field] = count
        # Keep large delivery manifests and unrelated legacy data out of Python.
        rows = db.execute("""
            SELECT platform,job_id,json_extract(detail,'$.created_at'),json_extract(detail,'$.qc.retention')
              FROM studio_archives
             WHERE json_valid(detail) AND json_extract(detail,'$.archive_status')='verified'
               AND json_type(detail,'$.qc.retention')='object' ORDER BY rowid DESC""")
        for platform, job, created, choice in rows:
            choice = json.loads(choice)
            if (platform in _CONTEXT and choice.get("archetype") in ARCHETYPES
                    and choice.get("hook") in HOOKS):
                try:
                    stamp = datetime.fromisoformat(created)
                except (ValueError, TypeError):
                    continue
                if stamp.tzinfo is not None:
                    yield platform, stamp, choice, metrics.get((platform, job))


def _signal_score(entry):
    """Combine retention ratios (when present) with log-views; return None if unmeasured."""
    if not entry:
        return None
    if isinstance(entry, (int, float)):
        return math.log1p(entry)
    views = entry.get("views")
    has_retention = any(k in entry for k in ("completion_rate", "hook_retention_3s", "save_rate"))
    if views is None and not has_retention:
        return None
    score = math.log1p(views) if views is not None else 0.0
    # Normalize ratio metrics (accept 0..1 or 0..100 percentages) into bounded retention bonus.
    def norm(val):
        return min(1.0, max(0.0, val / 100.0 if val > 1.0 else val))
    save_ratio = (
        norm(entry["save_rate"]) if "save_rate" in entry
        else (min(1.0, entry["saves"] / views) if "saves" in entry and views and views > 0 else 0.0)
    )
    bonus = (
        (4.0 * norm(entry["completion_rate"]) if "completion_rate" in entry else 0.0)
        + (3.0 * norm(entry["hook_retention_3s"]) if "hook_retention_3s" in entry else 0.0)
        + 3.0 * save_ratio
    )
    return score + bonus


def report(config):
    """No history means equal exploration. Weight hooks by retention ratios + log-views."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=14)
    recent, performance = {}, {}
    for platform, created, choice, entry in _history(config):
        if cutoff <= created <= now:
            recent.setdefault(platform, []).append((created, choice["archetype"]))
        val = _signal_score(entry)
        if val is not None:
            performance.setdefault(platform, {}).setdefault(choice["hook"], []).append(val)
    result = {}
    for platform in _CONTEXT:
        samples = performance.get(platform, {})
        # Log-scale and cap the influence of an isolated hit. Unmeasured hooks remain eligible.
        weights = {hook: round(1 + min(2, sum(values) / (5 * (len(values) + 1))), 3)
                   for hook, values in samples.items()}
        result[platform] = {
            "recent_archetypes": [k for _, k in sorted(recent.get(platform, ()), key=lambda row: row[0], reverse=True)],
            "measured_works": sum(map(len, samples.values())),
            "hook_weights": {k: weights.get(k, 1) for k in HOOKS},
        }
    return result


def _needs_diagram(platform, topic):
    """Only for choices without a compute decision, where the archetype still selects the route."""
    legacy = VIDEO[platform].legacy_story if platform in VIDEO else ()
    return bool(legacy) and set(legacy) != set(ARCHETYPES) and needs_interface(topic)


def choose(config, platform, topic, compute=None):
    """Rotate the narrative. A confirmed compute decision is sealed with it, never derived from it."""
    stats = report(config)[platform]
    recent = stats["recent_archetypes"]
    counts = Counter(recent)
    eligible = [k for k in ARCHETYPES if not recent or k != recent[0]]
    if compute is None and _needs_diagram(platform, topic):
        eligible = [k for k in eligible if k not in VIDEO[platform].legacy_story]
    least = min(counts[k] for k in eligible)
    rng = random.Random(json.dumps([platform, topic, recent]))
    archetype = rng.choice([k for k in eligible if counts[k] == least])
    hook = rng.choices(list(HOOKS), weights=list(stats["hook_weights"].values()))[0]
    choice = {"archetype": archetype, "hook": hook}
    return choice if compute is None else {**choice, "compute": compute}


def validate_choice(config, platform, choice):
    """A metrics refresh must not silently reassign the spoken hook of an approved checkpoint."""
    if (not isinstance(choice, dict) or set(choice) - {"compute"} != {"archetype", "hook"}
            or choice.get("compute", "cpu") not in ("cpu", "gpu")
            or choice["archetype"] not in ARCHETYPES or choice["hook"] not in HOOKS
            or choice["archetype"] in report(config)[platform]["recent_archetypes"][:1]):
        raise ValueError("invalid_creative_choice")


def written_brief(platform, choice):
    angle = ARCHETYPES[choice["archetype"]].replace("30-second ", "")
    return (f"{_WRITTEN[platform]} 叙事方向：{angle} 开头角度：{HOOKS[choice['hook']]} "
            "只按上述方向创作自然中文，不写标签或套话。首句有具体困扰、反差或收益。"
            "假设案例明说是假设，禁止编造数字或经历。结尾给读者实际可做的检验。")


def written_issues(body):
    # Code, URLs and literal quotations are not the author's narration.
    prose = re.sub(r"(?ms)^```.*?^```|^>[^\n]*|https?://\S+|`[^`\n]*`", "", body)
    if _EMPTY.search(prose):
        return ["删去说明书式套话和无效道别，直接给出做法和判断依据"]
    return []


def guidance(platform, choice):
    return (
        f" {_CONTEXT[platform]} Narrative direction: {ARCHETYPES[choice['archetype']]} "
        f"Opening angle: {HOOKS[choice['hook']]} "
        "Within three seconds the first compact clause must express a concrete risk, contrast or missing detail. A question is optional. "
        "Make the pain or payoff explicit within the FIRST 30 CHARACTERS including spaces (e.g. wrong, missed, "
        "lost, avoid, save, missing / 算错、少算、漏掉、找不到、白跑、错过、避免、一眼). Use only what fits. "
        "Every spoken sentence must advance the example. Avoid generic tutorials, repetition and empty sign-offs. "
        "Write narration as complete, punctuated speech. headline is a separate screen label, never paste it into speech. "
        "Set anchor separately to a literal meaningful phrase copied from the spoken sentence, never a slogan."
    )


_EMPTY = re.compile(
    r"大家好[，,！!]|欢迎(?:大家)?(?:来到|收看)|接下来(?:我|我们)?将(?:为大家)?(?:介绍|讲解)|"
    r"本文将|本(?:期|条)视频将|在当今(?:这个)?|综上所述|谢谢(?:大家)?(?:的)?(?:观看|收看)|感谢(?:大家)?(?:的)?(?:观看|收看)|"
    r"希望(?:这期视频|以上内容|本视频)对你有帮助|下期再见|"
    r"\b(?:in this (?:video|tutorial) (?:we|i)|thanks? (?:you )?for watching|welcome back to|"
    r"i hope (?:that |this )?helps|see you (?:next time|in the next video))\b", re.I)
_TEASER = re.compile(
    r"(?:(?:你|您|大家)?(?:知道|想知道|准备好了|听说过|猜到了|懂了|学会了|想学|好奇|见过)(?:了)?(?:吗|么)?|"
    r"怎么(?:办|做)|为什么|真的吗|猜猜看|(?:did you know|are you ready|guess what|want to know|ready|why|hello|how))", re.I)
_BOUNDARY = re.compile(r"(?:把|将|请|再把|先把|如果|要是|查不到|找不到|搜不到|别|不要|试试|用这|打开|点开|复制|输入|核对|检查|逐条|只要)")
# A direction can put its destination before the instruction ("去官网核对").
# Match only this unpunctuated continuation of a screen title, never a spoken anchor.
_DESTINATION_STEP = re.compile(
    r"(?:去|回到|前往|进入|到)(?!哪|何)[\w -]{1,12}(?=" + _BOUNDARY.pattern + r"|查证|查找|搜索|下载|比对)")
_PUNCT = re.compile(r"[^\w]+", re.UNICODE)


def _pasted_label(line, title, anchor):
    for is_title, label in ((True, title), (False, anchor)):
        if not isinstance(label, str) or len(label.strip()) < 3:
            continue
        label = label.strip()
        # A standalone label followed immediately by a second instruction.
        # Ordinary anchors inside a sentence ("核对报告原文") are valid.
        for match in re.finditer(re.escape(label), line):
            prefix = line[:match.start()].rstrip()
            if prefix and prefix[-1] not in "。！？!?.；;":
                continue
            rest = line[match.end():]
            if re.search("[A-Za-z]$", label) and re.match("[A-Za-z]", rest):
                return True
            step = _BOUNDARY.match(rest) or (is_title and _DESTINATION_STEP.match(rest.lstrip()))
            if step and not label.endswith(("先", "想", "可以", "需要", "如何", "应该", "必须")):
                return True
    return False


def issues(lines, rows):
    """Deterministic rejects. Topic-specific meaning also needs the semantic review."""
    previous = []
    for i, line in enumerate(lines):
        if not line:
            continue
        if i == 0:
            question = re.split(r"[?？]", line, maxsplit=1)[0].strip()
            if not question or _TEASER.fullmatch(question):
                yield i, "empty_hook"
        if _EMPTY.search(line):
            yield i, "empty_filler"
        row = rows[i]
        voice = row.get("narration")
        cue = voice[1] if isinstance(voice, list) and len(voice) == 3 else row.get("anchor")
        if _pasted_label(line, row.get("headline"), cue):
            yield i, "pasted_label"
        for part in re.split(r"[。！？!?;；.]+", line):
            text = _PUNCT.sub("", part).casefold()
            if len(text) < (14 if re.search(r"[\u4e00-\u9fff]", text) else 32):
                continue
            if any(SequenceMatcher(None, text, old).ratio() >= 0.92 for old in previous):
                yield i, "repeated_sentence"
                break
            previous.append(text)
