"""Validate a rights-cleared local collection and rotate instrumental cues per work."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
from pathlib import Path

from ..audio_plan_resolver import resolve_audio_plan
from .playbooks import get_playbook
from .runtime import assert_in_workspace, atomic_write_bytes

# Style is an explicit property of the recording, never inferred from slot order.
_STYLES = {
    "tech_pulse": {"synth_pop_electronic", "light_electronic"},
    "office_lofi": {"lofi_chillhop", "lofi", "chillhop"},
    "pet_warm": {"acoustic_guitar", "soft_piano"},
    "global_upbeat": {"upbeat_power_pop", "pop_beat"},
    "lifestyle_bright": {"acoustic_pop", "ukulele", "light_electronic", "pop_beat", "acoustic_guitar", "lofi_chillhop"},
    "pet_playful": {"playful_acoustic", "ukulele", "pizzicato", "acoustic_guitar", "soft_piano",
                    "playful_instrumental", "lofi_chillhop"},
}
_ACCOUNTS = dict(tech_pulse="bilibili", office_lofi="shipinhao", pet_warm="douyin_pet",
                 global_upbeat="youtube_shorts", lifestyle_bright="kuaishou", pet_playful="douyin_pet")


# Keep the four v4.1 inventory floors. Additional pools contain CC0 recordings only.
_BASE = ("tech_pulse", "office_lofi", "pet_warm", "global_upbeat")
_CC0 = "https://creativecommons.org/publicdomain/zero/1.0/"
_DEFAULTS = {
    "tech_pulse": (["tech", "electronic"], "medium"),
    "office_lofi": (["office", "focused"], "medium"),
    "pet_warm": (["pet", "warm", "gentle"], "low"),
    "global_upbeat": (["upbeat", "bright"], "high"),
    "lifestyle_bright": (["lifestyle", "food", "bright"], "medium"),
    "pet_playful": (["pet", "playful", "warm"], "medium"),
}
_SCENES = {
    "pet": r"猫|狗|萌宠|宠物|幼犬|犬只|兔子|仓鼠|鹦鹉|\b(?:cats?|dogs?|pets?|kittens?|puppy|puppies)\b",
    "food": (r"美食|冰箱|[早中午晚夜剩吃做煮炒]饭|[早午晚三]餐|做菜|买菜|食材|剩菜|厨房|菜谱|厨具|烹饪|下厨|备菜|甜品|烘焙|火锅"
             r"|炒蛋|煮面|煎蛋|下锅|翻炒|凉拌|炖汤|焖肉|烧菜|切菜|油炸|煎牛排|番茄|鸡蛋|米饭|水果|西瓜|蔬菜|餐厅|外卖|点餐|意面|面条|饺子|三明治|吐司|面包|蛋糕|咖啡"
             r"|\b(?:eggs?|omelets?|pasta|noodles?|steaks?|salads?|fruit|vegetables?|restaurants?|stir[- ]?fry|skillet|baking|sandwich|coffee|food|dinner|lunch|breakfast|cooking|cook|meals?|kitchen|recipes?|groceries|grocery|fridge|leftovers?)\b"),
    "lifestyle": (r"生活|居家|家务|收纳|家里|通勤|旅行|打包|行李|购物|逛超市|买东西|省钱|洗衣|清洁|打扫|日常|穿搭"
                  r"|\b(?:home|lifestyle|daily|everyday|household|cleaning|packing|shopping|laundry|travel|errands)\b"),
    "office": r"办公|职场|开会|会议|改期|周报|月报|同事|报表|待办|日程|邮件|\b(?:office|workplace|meeting|email|spreadsheet)\b",
    "tech": r"技术|编程|软件|代码|手机|人工智能|\b(?:AI|apps?|coding|python|technology|software)\b",
}
_LABELS = {
    "tech_pulse": "电子节拍", "office_lofi": "轻松办公节拍", "pet_warm": "轻柔原声",
    "global_upbeat": "轻快流行鼓点", "lifestyle_bright": "明快生活配乐", "pet_playful": "俏皮暖调",
}
_DARK = {"dark", "dark_electronic", "suspense", "melancholy", "sad", "ominous"}
_ENERGY = {"low": "舒缓", "medium": "适中", "high": "活跃"}


def _profile(record):
    """Enrich v4.1 style records without rewriting the licensed originals."""
    defaults, level = _DEFAULTS[record["category"]]
    moods = record.get("mood_tags", defaults)
    avoid = record.get("avoid_topics", [])
    energy = record.get("energy", level)
    if (not isinstance(moods, list) or not moods or not isinstance(avoid, list)
            or not isinstance(energy, str) or energy not in _ENERGY
            or any(not isinstance(tag, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", tag)
                   for tag in moods + avoid)):
        raise ValueError("invalid_music_profile")
    tags, excluded = set(moods), set(avoid)
    name = str(record.get("title", ""))
    if re.search(r"\bstrange\s+signal\b", name, re.I):
        tags = {"dark_electronic", "suspense"}
        excluded.add("all")
    if re.search(r"\bnocturne\s+op\.?\s*15\s*[,.:–-]?\s*no\.?\s*1\b", name, re.I):
        tags = {"melancholy", "piano"}
        excluded.add("all")
    if tags & _DARK:
        excluded.update(("food", "lifestyle", "pet"))
    return dict(mood_tags=sorted(tags), energy=energy, avoid_topics=sorted(excluded))


def _context(category, topic, script):
    text = f"{topic}\n{script}"
    scenes = {k for k, pattern in _SCENES.items() if re.search(pattern, text, re.I)}
    if category == "pet_warm":
        scenes.add("pet")
    scene = next((k for k in _SCENES if k in scenes), category)
    if scene == "pet":
        rest = re.search(r"睡觉|安静|休息|午睡|打盹|\b(?:sleep|nap|rest)\b", text, re.I)
        pools = ("pet_warm", "pet_playful") if rest else ("pet_playful", "pet_warm")
        scenes.add("pets")
    elif scene in ("food", "lifestyle"):
        pools = ("lifestyle_bright", "global_upbeat", "office_lofi")
        scenes.update(("lifestyle", "daily", "home"))
        if scene == "food":
            scenes.add("cooking")
    elif scene == "office":
        pools = ("office_lofi", "tech_pulse")
    else:
        pools = (category,)
    return scene, scenes | {category, pools[0]}, pools


def _rank(track, context):
    scene, tags, pools = context
    pool = track["category"]
    if pool not in pools or set(track["avoid_topics"]) & (tags | {"all"}):
        return None
    moods = set(track["mood_tags"])
    # No account requests a suspense bed. A passing mention of AI is not evidence of that mood.
    if moods & _DARK:
        return None
    if scene in ("food", "lifestyle"):
        if not moods & {"bright", "upbeat", "playful", "cheerful", "happy"} or track["energy"] == "low":
            return None
    if scene == "pet" and not moods & {"warm", "playful", "gentle", "cheerful"}:
        return None
    return pools.index(pool), int(scene not in moods)


def _match_reason(track, context):
    scene, _, pools = context
    intent = {
        "pet": "萌宠休息时需要安静陪衬" if pools[0] == "pet_warm" else "萌宠互动需要温暖轻盈的氛围",
        "food": "做饭与食材示范需要轻快的节拍衔接步骤",
        "lifestyle": "生活小技巧适合轻松明亮的节奏",
        "office": "职场核对步骤需要给旁白留出空间",
        "tech": "工具演示需要清晰的操作节拍",
    }.get(scene, "沿用账号的默认配乐方向")
    return f"{intent}，选用{_LABELS[track['category']]}，能量{_ENERGY[track['energy']]}。"


def validate_match(track, topic, script):
    """Verify the actual recording pool against both narration and title at final review."""
    try:
        category, pool = track["category"], track["semantic_pool"]
        if category not in _BASE or track["style"] not in _STYLES[pool]:
            return False
        if pool not in _BASE and track["license"] != _CC0:
            return False
        context = _context(category, topic, script)
        row = dict(track, category=pool, title=track["id"])
        fields = _profile(row)
        return (all(row[k] == v for k, v in fields.items()) and _rank(row, context) is not None
                and row["fit_reason"] == row["bgm_match_reason"] == _match_reason(row, context))
    except (KeyError, TypeError, ValueError):
        return False


def _validate_inventory(tracks):
    if (not isinstance(tracks, list)
            or any(not isinstance(t, dict) or t.get("style") not in _STYLES.get(t.get("category"), set())
                   for t in tracks)
            or any(sum(t["category"] == name for t in tracks) < 4 for name in _BASE)
            or any(len({t[k] for t in tracks}) != len(tracks) for k in ("sha256", "pcm"))):
        raise ValueError("invalid_track_inventory")


def _pcm_hash(path):
    sample = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-t", "40", "-ac", "1",
                             "-ar", "8000", "-f", "s16le", "-"], capture_output=True, check=True, timeout=30)
    if not sample.stdout:
        raise ValueError("empty_music")
    return hashlib.sha256(sample.stdout).hexdigest()


def _settings(config):
    raw = json.loads(config.legacy_config_path.read_text(encoding="utf-8"))["audio_plan_resolver"]
    return {k: raw[k] for k in ("sources", "license_grants", "native_quality_script", "native_quality_sha256")}


def _resolve(settings, source, account, identity, directory):
    route = "youtube" if account == "youtube_shorts" else account
    plan = resolve_audio_plan({"audio_plan_resolver": dict(settings, sources=[source])},
                              {"id": identity, "platform": route}, directory)
    if plan.get("status") != "resolved" or plan["quality_evidence"]["status"] != "passed":
        raise ValueError("music_rights_or_quality_rejected")
    return plan


def install_library(config, *, sources=None):
    """Publish the catalog only once all recordings, metadata and categories pass."""
    from tempfile import TemporaryDirectory

    settings = _settings(config)
    root = assert_in_workspace(config.workspace_dir / "instrumentals", config)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    seen, tracks = set(), []
    with TemporaryDirectory(dir=root) as work:
        for slot, source in enumerate(settings["sources"] if sources is None else sources):
            category = source.get("category")
            if category not in _STYLES:
                raise ValueError("missing_music_category")
            plan = _resolve(settings, source, _ACCOUNTS[category], str(slot), work)
            if category not in _BASE and plan["license"] != _CC0:
                raise ValueError("cc0_required_for_semantic_pool")
            audio = Path(plan["audio_path"])
            metadata = Path(plan["source_record_path"]).read_bytes()
            record = json.loads(metadata)
            style = record.get("style")
            if record.get("category") != category or style not in _STYLES[category]:
                raise ValueError("invalid_music_style")
            fields = _profile(record)
            fingerprint = _pcm_hash(audio)
            if fingerprint in seen:
                raise ValueError("duplicate_instrumental")
            seen.add(fingerprint)
            folder = assert_in_workspace(root / category / plan["fingerprint"], config)
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Preserve v4.0 metadata for rollback even for a reused warm recording.
            dest = folder / "bgm_source.json"
            if dest.is_file() and dest.read_bytes() != metadata:
                folder = assert_in_workspace(folder / plan["source_record_sha256"], config)
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            atomic_write_bytes(folder / "bgm.mp3", audio.read_bytes())
            atomic_write_bytes(folder / "bgm_source.json", metadata)
            tracks.append(dict(category=category, style=style, sha256=plan["fingerprint"], pcm=fingerprint,
                               folder=str(folder.relative_to(root)), metadata=plan["source_record_sha256"],
                               **fields))
    _validate_inventory(tracks)
    atomic_write_bytes(root / "library.json", json.dumps(tracks, indent=2).encode())
    return tracks


def select_track(config, platform, job_id, *, topic="", script="", avoid_ids: tuple[str, ...] | list[str] = ()):
    """Choose a recording by content first, then rotate equals across all accounts."""
    category = get_playbook(platform)["bgm"]
    context = _context(category, topic, script)
    root = assert_in_workspace(config.workspace_dir / "instrumentals", config)
    tracks = json.loads(assert_in_workspace(root / "library.json", config).read_text())
    _validate_inventory(tracks)
    eligible = []
    for t in tracks:
        folder = assert_in_workspace(root / t["folder"], config)
        metadata = assert_in_workspace(folder / "bgm_source.json", config).read_bytes()
        if hashlib.sha256(metadata).hexdigest() != t["metadata"]:
            raise ValueError("track_changed")
        record = json.loads(metadata)
        if record["category"] != t["category"] or record["style"] != t["style"]:
            raise ValueError("invalid_music_style")
        fields = _profile(record)
        if any(t[k] != v for k, v in fields.items() if k in t):
            raise ValueError("music_profile_changed")
        t.update(fields)
        t["_record_title"] = str(record.get("title") or record.get("id") or "")
        t["_record_id"] = str(record.get("id") or "")
        rank = _rank(t, context)
        if rank is not None:
            eligible.append((rank, t))
    if not eligible:
        raise ValueError("no_matching_music")
    best = min(rank for rank, _ in eligible)
    pool = [row for rank, row in eligible if rank == best]
    identity = hashlib.sha256((platform + "\0" + job_id).encode()).hexdigest()
    db = sqlite3.connect(assert_in_workspace(root / "rotation.sqlite", config), timeout=90)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS plays(job TEXT PRIMARY KEY, category TEXT, digest TEXT)")
        cached = db.execute("SELECT digest FROM plays WHERE job=?", (identity,)).fetchone()
        if cached:
            selected = next((t for _, t in eligible if t["sha256"] == cached[0]), None)
            if selected is None:
                raise ValueError("music_context_changed")
        else:
            avoid_list = [str(x).strip() for x in (avoid_ids or ()) if str(x).strip()]
            avoid_rank = {val: idx for idx, val in enumerate(avoid_list)}

            def _avoid_penalty(track: dict) -> tuple[int, int]:
                keys = (track["sha256"], track.get("_record_title", ""), track.get("_record_id", ""))
                hits = [avoid_rank[k] for k in keys if k and k in avoid_rank]
                if not hits:
                    return (0, -1)
                return (1, max(hits))

            recent = dict(db.execute("SELECT digest,max(rowid) FROM plays GROUP BY digest"))
            selected = min(pool, key=lambda t: (*_avoid_penalty(t), recent.get(t["sha256"], 0)))
        folder = assert_in_workspace(root / selected["folder"], config)
        source = dict(audio_path=str(folder / "bgm.mp3"), record_path=str(folder / "bgm_source.json"))
        plan = _resolve(_settings(config), source, platform, identity, root)
        if plan["fingerprint"] != selected["sha256"] or plan["source_record_sha256"] != selected["metadata"]:
            raise ValueError("track_changed")
        reason = _match_reason(selected, context)
        # category is the playbook contract. semantic_pool identifies the actual recording family.
        result = dict(category=category, semantic_pool=selected["category"], id=plan["attribution"]["title"],
                      path=plan["audio_path"], source=plan["attribution"]["artist"], license=plan["license"],
                      sha256=plan["fingerprint"], style=selected["style"], mood_tags=selected["mood_tags"],
                      energy=selected["energy"], avoid_topics=selected["avoid_topics"],
                      fit_reason=reason, bgm_match_reason=reason)
        if not validate_match(result, topic, script):
            raise ValueError("music_semantic_mismatch")
        db.execute("INSERT OR IGNORE INTO plays VALUES(?,?,?)", (identity, selected["category"], plan["fingerprint"]))
        db.commit()
        return result
    finally:
        db.close()
