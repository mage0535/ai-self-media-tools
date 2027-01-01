"""Quality, enterprise PII redaction, AI-slop v2, platform survival, pet safety, and GB 45438-2025 gates."""

from __future__ import annotations

import json
import math
import re
import shutil
import struct
import subprocess
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .accounts import is_pet


# Patterns avoid hardcoding sensitive user terms in public source; host-local blocklist extends this set.
_PII_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[已脱敏邮箱]"),
    ("cn_mobile", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "[已脱敏手机号]"),
    ("cn_id_card", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"), "[已脱敏证件号]"),
    (
        "private_ipv4",
        re.compile(
            r"(?<!\d)(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])(?:\.\d{1,3}){2})(?!\d)"
        ),
        "[已脱敏内网地址]",
    ),
    (
        "api_secret",
        re.compile(r"(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z\-_]{20,}|Bearer\s+[A-Za-z0-9\-_.=]{16,})"),
        "[已脱敏凭据]",
    ),
    (
        "internal_server_path",
        re.compile(r"/(?:srv|opt)/[A-Za-z0-9_.-]+(?:/[^\s\"')]*)?"),
        "[已脱敏服务路径]",
    ),
    (
        "ssh_alias",
        re.compile(r"\b[a-z][a-z0-9-]*-(?:team|node|prod|staging)-[a-z0-9-]+\b"),
        "[已脱敏主机别名]",
    ),
    (
        "contract_amount",
        re.compile(r"(?:合同金额|中标价|报价单号|订单总额)\s*[:：]?\s*(?:¥|RMB|USD|\$)?\s*\d[\d,.]*(?:\s*(?:万元|元))?"),
        "[已脱敏商业金额]",
    ),
)

_AI_CLICHE_PATTERNS: tuple[str, ...] = (
    "在当今数字化时代",
    "在当今人工智能飞速发展的时代",
    "随着大模型的不断演进",
    "总而言之，综上所述",
    "不言而喻",
    "赋能抓手",
    "全面赋能",
    "底层逻辑闭环",
    "一键躺赢",
    "颠覆性革命",
)

_FRONTMATTER_LEAK_RE = re.compile(r"\btitle:\s*\S+.*?\bcategory:\s*\S+", re.DOTALL)
_MIDWORD_TRUNC_RE = re.compile(r"(?:[A-Za-z0-9]{2,}…|\b(?:ESP3|ESPS)(?![0-9]))")

_EVIDENCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"https?://"),
    re.compile(r"```|`[A-Za-z0-9_.-]+"),
    re.compile(r"(?:\d+(?:\.\d+)?\s*(?:%|ms|s|秒|分钟|小时|GB|MB|元|KB|条|步|项|倍|台|种))"),
    re.compile(r"\|.+\|.+\|", re.MULTILINE),
    re.compile(r"^\s*(?:1\.|1️⃣|-\s*\[\s*[x ]\s*\])", re.MULTILINE),
    re.compile(r"(?:参考\s*[A-Za-z0-9_\u4e00-\u9fff.-]{2,20}\s*(?:官方文档|文档|源码|手册|规范)|来源说明：)"),
)

_PLATFORM_ABSOLUTE_RE = re.compile(
    r"(?:全网最[强好快低]|绝对有效|100%\s*(?:成功|有效|准确)|稳赚不赔|包治百病|史上第一)"
)
WECHAT_ECOSYSTEM_CTA = {
    "wechat": "长按识别下方二维码，关注【马吉克AI】视频号，看 1 分钟小白实操演示",
    "shipinhao": "微信扫码关注公众号【马吉克AI】｜领取完整图文步骤与模板",
}
WECHAT_ECOSYSTEM_TEXT = {
    "wechat": "在微信搜索视频号【马吉克AI】，看 1 分钟小白实操演示",
    "shipinhao": "在微信搜索公众号【马吉克AI】｜查看完整图文步骤与模板",
}
_HARD_FUNNEL_RE = re.compile(
    r"(?:加\s*(?:一下|个|我的?|好友)?\s*(?:[V微]|WeChat)|威信|V信|vx(?:号|[:：\s])|微\s*信\s*[号：:]|私聊免费领|扫(?:描)?下方二维码"
    r"|(?:扫(?:描)?码|长按识别|扫描|识别).{0,8}(?:二维码|关注|加群|添加|领取)"
    r"|(?:关注|搜索|私信|转到|前往|跳转至).{0,16}(?:微信|视频号|公众号|小红书|知乎|掘金)"
    r"|(?:我的|私聊|联系|联系我|私信我).{0,3}(?:微信|WeChat|VX)|(?:add|message) me on wechat"
    r"|加\s*(?:一下|个)?\s*我(?:的)?\s*(?:[V微]|WeChat)"
    r"|(?:微信|小红书|知乎|掘金|视频号|公众号).{0,8}(?:加(?:一下|个)?我|关注我|搜(?:索)?我|私信我|找我|领(?:取)?(?:资料|模板|完整版)))",
    re.IGNORECASE
)

_PET_UNSAFE_CLAIM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("toxic_food_unwarned", re.compile(r"(?:喂|吃|补)(?:洋葱|大蒜|葡萄|巧克力|木糖醇).{0,12}(?:安全|没事|放心|有益)")),
    ("human_otc_drug", re.compile(r"(?:人用)?(?:布洛芬|对乙酰氨基酚|阿司匹林|感冒药).{0,16}(?:喂猫|喂狗|直接给宠物吃)")),
    ("diagnosis_guarantee", re.compile(r"(?:包治|一定能治好|无需去医院|替代兽医)")),
)

PET_SAFETY_DISCLAIMER = "提示：本内容仅供日常养宠科普参考，不构成医疗诊断；若宠物出现持续异常症状，请及时咨询执业兽医。"

DISCLOSURE_STANDARD = "GB 45438-2025"

PLATFORM_DISCLOSURES: dict[str, str] = {
    "juejin": "> 声明（GB 45438-2025）：本文文字与配图由 AI 辅助生成，示例和操作步骤请结合实际环境核验。",
    "zhihu": "> 内容声明（GB 45438-2025）：本文文字与配图由 AI 辅助生成，引用资料请以原文为准。",
    "wechat": "说明（GB 45438-2025）：本文文字与配图由 AI 辅助生成，关键信息请以原始资料为准。",
    "xiaohongshu": "📌 本笔记文案与卡片配图由 AI 辅助生成（请于发布页勾选「AI 辅助创作」标识）。",
    "douyin_pet": "AI 辅助生成动画/配音科普，仅供日常参考（GB 45438-2025）。",
}


@dataclass
class GateResult:
    name: str
    passed: bool
    score: int
    findings: list[dict[str, Any]] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)


@dataclass
class GateReport:
    passed: bool
    overall_score: int
    gates: dict[str, dict[str, Any]]
    redacted_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class EnterprisePIIGate:
    """Detect and safely anonymize enterprise secrets, personal PII, and custom blocklist terms."""

    def __init__(self, blocklist_file: Path | str | None = None, extra_terms: tuple[str, ...] = ()) -> None:
        self.custom_terms: list[str] = []
        seen: set[str] = set()
        for term in extra_terms:
            cleaned = str(term).strip()
            if cleaned and cleaned not in seen:
                self.custom_terms.append(cleaned)
                seen.add(cleaned)
        if blocklist_file:
            p = Path(blocklist_file)
            if not p.is_file():
                raise ValueError("pii_blocklist_unavailable")
            for line in p.read_text(encoding="utf-8").splitlines():
                cleaned = line.strip()
                if not cleaned or cleaned.startswith("#") or cleaned in seen:
                    continue
                self.custom_terms.append(cleaned)
                seen.add(cleaned)

    def audit(self, text: str) -> GateResult:
        findings: list[dict[str, Any]] = []
        for kind, pattern, _replacement in _PII_PATTERNS:
            for match in pattern.finditer(text):
                findings.append({"kind": kind, "length": len(match.group(0)), "position": match.start()})
        lower_text = text.casefold()
        for idx, term in enumerate(self.custom_terms):
            if term.casefold() in lower_text:
                findings.append({"kind": "custom_blocklist", "rule_index": idx, "length": len(term)})
        passed = len(findings) == 0
        score = max(0, 100 - len(findings) * 25)
        hints = ["使用 redact() 对企业客户名、联系人、私有路径和凭据脱敏后重试"] if not passed else []
        return GateResult(name="enterprise_pii", passed=passed, score=score, findings=findings, hints=hints)

    def redact(self, text: str) -> str:
        updated = text
        for _kind, pattern, replacement in _PII_PATTERNS:
            updated = pattern.sub(replacement, updated)
        for term in sorted(self.custom_terms, key=len, reverse=True):
            updated = re.sub(re.escape(term), "[已脱敏机构/专有名词]", updated, flags=re.IGNORECASE)
        return updated


def _sentence_length_std(text: str) -> tuple[int, float]:
    prose = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    sents = [s.strip() for s in re.split(r"[。！？!?;\n]+", prose) if len(s.strip()) >= 6]
    if len(sents) < 6:
        return len(sents), 99.0
    lens = [len(s) for s in sents]
    mean = sum(lens) / len(lens)
    var = sum((x - mean) ** 2 for x in lens) / len(lens)
    return len(sents), math.sqrt(var)


class AntiSlopGate:
    """Reject hollow AI clichés, leaked frontmatter, mid-word truncation, and robotic prose uniformity."""

    def audit(self, text: str, *, min_chars: int = 80, titles: list[str] | tuple[str, ...] = ()) -> GateResult:
        findings: list[dict[str, Any]] = []
        hints: list[str] = []
        stripped = text.strip()
        if len(stripped) < min_chars:
            findings.append({"kind": "too_short", "chars": len(stripped), "min_chars": min_chars})
            hints.append(f"正文有效长度至少 {min_chars} 字符，避免空壳摘要")

        first_block = " ".join(stripped.splitlines()[:4])
        for phrase in _AI_CLICHE_PATTERNS:
            if phrase in stripped:
                in_lead = phrase in first_block
                findings.append({"kind": "ai_cliche", "phrase": phrase, "in_lead": in_lead})
                hints.append(f"删除 AI 套话“{phrase}”，改用具体痛点、数据或故障现场开篇")

        if _FRONTMATTER_LEAK_RE.search(stripped[:800]):
            findings.append({"kind": "frontmatter_leak"})
            hints.append("移除混入正文的 YAML frontmatter（title/category）原文")

        for t in titles:
            if _MIDWORD_TRUNC_RE.search(str(t)):
                findings.append({"kind": "midword_title_truncation", "title": str(t)})
                hints.append(f"标题“{t}”存在英文词截断或拼写损坏，改用词边界完整表述")

        bold_count = len(re.findall(r"\*\*[^*]{2,40}\*\*", stripped))
        if len(stripped) > 200 and bold_count > max(14, len(stripped) // 90):
            findings.append({"kind": "excessive_bold", "count": bold_count})
            hints.append("减少机械加粗数量，仅保留真正关键的结论或指标")

        evidence_hits = sum(1 for pat in _EVIDENCE_PATTERNS if pat.search(stripped))
        if evidence_hits == 0:
            findings.append({"kind": "missing_concrete_evidence"})
            hints.append("补充至少 1 处可核验事实（实测数据、代码块、来源链接或可执行检查步骤）")

        sent_count, std_dev = _sentence_length_std(stripped)
        if sent_count >= 10 and std_dev < 3.5:
            findings.append({"kind": "low_burstiness", "std_dev": round(std_dev, 2)})
            hints.append("长短句过于均质（易触 AIGC 韵律检测），混合短句结论与细节长句")

        penalty = 0
        for row in findings:
            penalty += 30 if row["kind"] in {"ai_cliche", "missing_concrete_evidence", "frontmatter_leak", "midword_title_truncation"} else 15
        score = max(0, 100 - penalty)
        blocking = {"ai_cliche", "missing_concrete_evidence", "too_short", "frontmatter_leak", "midword_title_truncation"}
        passed = score >= 70 and not any(r["kind"] in blocking for r in findings)
        return GateResult(name="anti_slop", passed=passed, score=score, findings=findings, hints=hints)


class PlatformComplianceGate:
    """Catch advertising-law absolutes and hard-funnel triggers that cause platform shadowbans."""

    def audit(self, text: str, *, platform: str = "", ecosystem_cta: bool = False) -> GateResult:
        # Only the renderer calls this for an isolated, fixed footer. Never exempt a whole post.
        if ecosystem_cta:
            allowed = (ecosystem_cta is True and platform in WECHAT_ECOSYSTEM_CTA
                       and text in (WECHAT_ECOSYSTEM_CTA[platform], WECHAT_ECOSYSTEM_TEXT[platform]))
            return GateResult(name="platform_compliance", passed=allowed, score=100 if allowed else 0,
                              findings=[] if allowed else [{"kind": "hard_funnel_trigger"}])
        findings: list[dict[str, Any]] = []
        hints: list[str] = []
        for match in _PLATFORM_ABSOLUTE_RE.finditer(text):
            findings.append({"kind": "absolute_claim", "term": match.group(0)})
        normalized = re.sub(r"[\u200b-\u200f\ufeff]", "", unicodedata.normalize("NFKC", text))
        for match in _HARD_FUNNEL_RE.finditer(normalized):
            findings.append({"kind": "hard_funnel_trigger", "term": match.group(0)})
        if any(f["kind"] == "absolute_claim" for f in findings):
            hints.append("替换绝对化用语（最/第一/100%/包治），改为限定条件下的实测说明")
        if any(f["kind"] == "hard_funnel_trigger" for f in findings):
            hints.append("移除加V/威信/二维码等硬引流词，改为评论交流或公开仓库参考")
        passed = len(findings) == 0
        score = max(0, 100 - len(findings) * 35)
        return GateResult(name="platform_compliance", passed=passed, score=score, findings=findings, hints=hints)


class AIComplianceGate:
    """Enforce GB 45438-2025 explicit disclosure text and implicit media metadata preservation."""

    def disclosure_for(self, platform: str) -> str:
        key = str(platform or "").strip().casefold()
        return PLATFORM_DISCLOSURES.get(
            key,
            f"说明（{DISCLOSURE_STANDARD}）：部分内容或视觉素材由 AI 辅助生成，请核对关键信息。",
        )

    def ensure_disclosure(self, text: str, platform: str) -> str:
        footer = self.disclosure_for(platform)
        if text.rstrip().splitlines()[-1:] == [footer]:
            return text
        sep = "\n\n---\n\n" if text.strip() else ""
        return f"{text.rstrip()}{sep}{footer}\n"

    def audit_text(self, text: str, platform: str = "") -> GateResult:
        if platform in {"juejin", "zhihu", "wechat", "xiaohongshu"}:
            has_marker = text.rstrip().splitlines()[-1:] == [self.disclosure_for(platform)]
        elif not platform:
            has_marker = any(text.rstrip().splitlines()[-1:] == [footer] for footer in PLATFORM_DISCLOSURES.values())
        else:
            has_marker = any(tok in text for tok in ("GB 45438-2025", "AI 辅助", "AI辅助", "AI 创作"))
        findings = [] if has_marker else [{"kind": "missing_ai_disclosure"}]
        hints = [] if has_marker else ["附加符合 GB 45438-2025 的平台 AI 辅助声明"]
        return GateResult(name="ai_compliance", passed=has_marker, score=100 if has_marker else 0, findings=findings, hints=hints)

    @staticmethod
    def preserve_metadata_ffmpeg_args(*, ai_tag: str = "AI-Assisted Content (GB 45438-2025)") -> list[str]:
        """Return FFmpeg flags that preserve upstream metadata and stamp standard AI declaration."""
        return [
            "-map_metadata",
            "0",
            "-movflags",
            "+use_metadata_tags",
            "-metadata",
            f"comment={ai_tag}",
            "-metadata",
            f"ai_disclosure={DISCLOSURE_STANDARD}",
        ]

    @staticmethod
    def validate_ffmpeg_args(args: list[str]) -> bool:
        """Reject metadata-stripping FFmpeg arguments (-map_metadata -1)."""
        for idx, item in enumerate(args[:-1]):
            if item == "-map_metadata" and args[idx + 1].strip() == "-1":
                return False
        return "-map_metadata" in args

    @staticmethod
    def picture_labelled(path: Path | str) -> bool:
        """AI-made or AI-composed art carries the AI label. An untouched photograph says that it is one."""
        found = AIComplianceGate.verify_media_metadata_preserved(path)
        return found["ok"] or (found.get("metadata") or {}).get("AssetKind") == "real_photo"

    @staticmethod
    def verify_media_metadata_preserved(path: Path | str) -> dict[str, Any]:
        """Verify implicit PNG tEXt/iTXt chunks or video format metadata remain intact."""
        target = Path(path)
        if not target.is_file():
            return {"ok": False, "reason": "file_missing"}
        suffix = target.suffix.lower()
        if suffix == ".png":
            return _inspect_png_text_metadata(target)
        if suffix in {".mp4", ".mov", ".mkv", ".webm", ".mp3"} and shutil.which("ffprobe"):
            proc = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", str(target)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0:
                tags = (json.loads(proc.stdout or "{}").get("format") or {}).get("tags") or {}
                blob = json.dumps(tags, ensure_ascii=False)
                has_ai = "GB 45438" in blob or "AI-Assisted" in blob or "ai_disclosure" in tags
                return {"ok": has_ai, "format": suffix.lstrip("."), "tags": tags}
        return {"ok": True, "format": suffix.lstrip("."), "note": "metadata_probe_not_required"}


def _inspect_png_text_metadata(path: Path) -> dict[str, Any]:
    """Read PNG tEXt/iTXt chunks cleanly using stdlib struct without extra dependencies."""
    raw = path.read_bytes()
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return {"ok": False, "reason": "invalid_png_signature"}
    offset = 8
    meta: dict[str, str] = {}
    while offset + 8 <= len(raw):
        length, ctype = struct.unpack(">I4s", raw[offset : offset + 8])
        if offset + 12 + length > len(raw):
            break
        chunk_data = raw[offset + 8 : offset + 8 + length]
        offset += 12 + length
        if ctype == b"tEXt" and b"\x00" in chunk_data:
            k, v = chunk_data.split(b"\x00", 1)
            meta[k.decode("latin-1", "replace")] = v.decode("utf-8", "replace")
        elif ctype == b"iTXt" and b"\x00" in chunk_data:
            k, rest = chunk_data.split(b"\x00", 1)
            meta[k.decode("utf-8", "replace")] = rest.split(b"\x00")[-1].decode("utf-8", "replace")
        elif ctype == b"IEND":
            break
    has_ai = any("GB-45438" in v or "GB 45438" in v or "AI-Assisted" in v for v in meta.values()) or "AI-Assisted" in meta
    return {"ok": has_ai, "format": "png", "metadata": meta}


class PetSafetyGate:
    """Enforce pet-health safety redline and non-diagnostic vet disclaimer on douyin_pet content."""

    def ensure_disclaimer(self, text: str) -> str:
        if "执业兽医" in text or "仅供参考" in text:
            return text
        return f"{text.rstrip()}\n\n{PET_SAFETY_DISCLAIMER}\n"

    def audit(self, text: str) -> GateResult:
        findings: list[dict[str, Any]] = []
        hints: list[str] = []
        for kind, pat in _PET_UNSAFE_CLAIM_PATTERNS:
            if pat.search(text):
                findings.append({"kind": kind})
                hints.append("移除危险喂养/用药/医疗保证表述，改为权威机构安全边界说明")
        if "执业兽医" not in text and "仅供参考" not in text:
            findings.append({"kind": "missing_vet_disclaimer"})
            hints.append("补充执业兽医非诊疗免责声明")
        passed = len(findings) == 0
        score = max(0, 100 - len(findings) * 35)
        return GateResult(name="pet_safety", passed=passed, score=score, findings=findings, hints=hints)


# Generated editorial copy has no authenticated first-person testimony.
# A model-supplied link, quote or "verified" flag cannot authorize such claims.
_PERSONAL = re.compile(
    r"我(?:们)?(?:上周|上星期|昨天|前天|前几天|最近|上个月|曾经?|刚刚?|亲自|实际|亲身)"
    r"(?:在[^。！？\n]{1,12})?(?:帮|替|给|做|试|测|用|遇到|整理|处理|花了|查了)|"
    r"我(?:们)?(?:帮|替|给)(?:一个|一位|我的)?(?:朋友|同事|客户|邻居|家人)|"
    r"(?:亲测|亲身体验|本人实测)|我(?:们)?(?:实测|试了|用了|只用|耗时|花了)"
    r"(?:不到|约|只要|近)?[零〇一二三四五六七八九十百两半\d.]+(?:个)?(?:秒|分钟|小时|天)"
)


def unsupported_testimony(text: str) -> bool:
    return bool(_PERSONAL.search(re.sub(r"[\s*_>\x60]+", "", unicodedata.normalize("NFKC", text))))


_FICTION = re.compile(r"假设|假如|虚构|模拟|示例|假想|样例|\b(?:hypothetical|fictional|sample)\b", re.I)
_AUTHORITY = re.compile(r"统计|调查|研究|数据显示|实测|官方|普及率|成功率|患病率|据[^。，,]{0,8}(?:报告|报道|披露)|政策|法规|条例", re.I)
_ASSERTS = re.compile(r"[0-9%％]|百分之|[一二三四五六七八九十百千万]+\s*(?:倍|成|元|人|万)|规定|必须|应当|可以|能够|有效|导致|"
                      r"说明|意味|证明|证实|显示|发现|预防|治|有权|免费")


def unsourced_claims(text: str, sources=(), *, platform: str = "") -> list[str]:
    """High-risk statements that no approved excerpt covers. ``sources`` comes only from the approval record."""
    from .. import claim_facts
    from .exposition import _REAL_ENTITY, _bound, high_risk

    def covered(sentence):
        return any(_bound(s) and (claim_facts.embedded(sentence, s["quote"], lambda t: high_risk(t, platform))
                                  or claim_facts.supported(sentence, s["quote"])) for s in sources)

    prose = re.sub(r"```[\s\S]*?```|~~~[\s\S]*?~~~|https?://[^\s)）]+", "", _without_disclosure(text))
    found, invented = [], False
    for block in re.split(r"\n[ \t]*\n", prose):
        # A table or list directly under an explicitly invented case belongs to that case.
        invented = bool(_FICTION.search(block)) or invented and bool(re.match(r"\s*(?:[-*|]|\d+[.、)])", block))
        for match in re.finditer(r"(?:“[^”\n]*”|「[^」\n]*」|『[^』\n]*』|[^。！？!?；;\n])+[。！？!?；;]*", block):
            sentence = match[0].strip()
            if (not high_risk(sentence, platform) or not _ASSERTS.search(sentence)
                    or sentence.endswith(("?", "？")) and not re.search(r"[0-9%％]|百分之", sentence)):
                continue
            if invented and not _AUTHORITY.search(sentence) and not _REAL_ENTITY.search(sentence):
                continue
            if not covered(sentence):
                found.append(sentence)
    return found


def opening_text(text: str) -> str:
    """Use exactly the same visible characters during generation, repair and review."""
    lead = re.sub(r"(?m)^#{1,6}[ \t]+.*$|!\[[^\]]*\]\([^)]+\)|https?://\S+", "", _without_disclosure(text))
    return re.sub(r"[\s*_>\x60]+", " ", lead).strip()


class PlainLanguageGate:
    """Require a useful opening and flag dense, unexplained engineering vocabulary."""

    _jargon = re.compile(
        r"覆盖索引|联合索引|(?:查询|执行)计划|B\s*[+＋]\s*树|回表|事务隔离|(?:反)?序列化|容器编排|"
        r"慢查询|全表扫描|分库分表|数据库分片|读写分离|幂等性?|JSON[\s_-]*Schema|"
        r"\b(?:covering index|query plan|execution plan|table lookup|transaction isolation|"
        r"container orchestration|serialization|deserialization|full table scan|B\+ tree)\b", re.I,
    )
    _explanation = re.compile(
        r"^[”’\"'」】]*\s*(?:[，,:：。]\s*)?(?:[（(]|就?像|好比|比作|可以理解为|相当于|也就是|"
        r"简单说|说白了|指的是|意思是|就是|think of|is like|means|works like)\s*"
        r"([^。！？.!?()\n（）]{5,60})", re.I,
    )
    # Count a missed shot only when it forces concrete work, not a neutral mention.
    _reshoot = re.compile(
        r"^(?:如果|一旦|要是|若)?漏拍(?!了?[，,；;])了?[\u3400-\u9fffA-Za-z0-9]{1,10}[，,；;]"
        r"(?:(?:(?![不没无未非])[\u3400-\u9fff]){1,6}后)?(?:就|还|又)?(?:得|要|需要|必须|只能)"
        r"(?:拆开|拆箱|开箱|重新|回去)?(?:补拍|重拍|返工)")
    _benefit = re.compile(
        r"(?:[一二三四五六七八九十两百\d]+[份个条篇张次项家封套]).{1,10}[，、,却].{0,4}(?:只有|只剩|却|仅有|都不|竟)|"
        r"(?:看似|以为|明明|本以为).{1,12}(?:却|反而|其实|竟)|(?:误删|误发|误判|白忙|多付|错过|丢失|失败|无效|搜不到|省一半)|"
        r"(?<![不没未])(?<!没有)(?<!并非)(?<!不会)(?:"
        r"[挡堵](?:住|出口|通道|(?:了?[前退去]?)路(?!由|线|径)|"
        r"(?:猫咪?|狗狗?|小猫|小狗|宠物|幼犬|幼猫|它)的?(?:退路|去路|出口|通道))|"
        r"漏(?:确认|一步|检查|报|加|收|存|排|放|装|(?:一|两|[1-9])笔(?!画)))|"
        r"(?:跑|走|订|进|选|改|贴|抄|买|放|装|复制)错|"
        r"\b(?:vanish(?:es|ed)?|slows?|sluggish|laggy|losing|fails?|broken|costs?|wrong|duplicate|lost|wasted|instead of|yet only)\b|"
        r"(?:少|多|错|漏|重复)[算计报扣收填跑买交记发付带装]|白跑|白花|白费|(?:早到|迟到|晚到|误车|晚点).{0,5}(?:分钟|小时|天|半个钟头)|会漏|漏没漏|漏了没|白折腾|冤枉路|买错|翻错|(?:顺|成功|通过|看懂|能跑|能用).{0,5}不(?:等于|代表)|不肯靠近|不想靠近|不敢上前|漏查|会卡住|反复舔|不停舔|忘[写带存加关]|"
        r"(?:就|却|总|容易|反而|老是)(?:卡住?|出错|漏|丢|失败|没用|找不到)|"
        r"(?:查|找|搜|算|听|认|看|说|对|分|问|装|用|拿)(?:不到|不出|不清|不上|不了|不准|不对)|"
        # A blocked operation must name the affected resource or the missing prerequisite.
        r"(?<!并非)(?<!不是)(?<!并没有)(?<!没有)(?:"
        r"(?:表格?|文件|附件|账单|清单|数据|文档|CSV|PDF)(?:总是|一直|却|还)?"
        r"(?:导不进|导不出|打不开|传不上|存不了|载不入|读不出)|"
        r"(?:没(?:有)?(?:门卡|卡|钥匙|权限)|库房|房间|大门|账号)(?:就|却)?进不去)|"
        r"\b(?:losing|lose|loses|dead battery|slows? .{1,12} down|runs? out|dies|drains?|kills? (?:your |the )?(?:battery|charge)|shuts? down|costly|disappears?|misses|fails?|ignored|mistakes?|"
        r"incomplete|misread|dropped|forgotten|mismatch|missing|too late|can['’]t|won['’]t)\b|"
        r"(?:吓[跑到坏退住着]|受惊|惊吓|害怕|紧张|躲开|挣扎|不敢靠近|错拿|晚了|回头路|过期|超期|超时|来回跑)|"
        r"(?:别急着|先别|别再)(?!看完|离开|划走|跳过)[\u3400-\u9fff]{2,8}|"
        r"(?:退|找|拿|要|追|交|改|赶|回|取|查|送|买|对)(?:不回|不了|不及|不过|不成|不上|不进)|"
        r"为什么|怎么|怎样|如何|能不能|要不要|谁来|哪[里个些]|原来|竟然|总[爱是]|经常|每次都|还[在要得]|"
        r"犯愁|头疼|困扰|麻烦|太多|[搞写弄看算填听记排发认]错|漏[了掉写看事项记填]|"
        r"忘[了记]|来不及|找不到|不知[道该]|不小心|看不懂|分不清|搞不清|怕|"
        r"节省|省[下时事力心钱去]|少[花跑做走写用漏等]|避免|防止|一眼|学会|搞定|只需|告别|不用再|还没|"
        r"每天记录|快速[查找整]|(?:[一二三四五两\d]+)(?:步|招|分钟|秒)(?:就|能|看|搞|学|教|理|做|弄|写|读|找)|"
        r"\b(?:why|how|can you|ever|forget|forgot|missing|missed|lost|tired|waste|struggle|messy|"
        r"stuck|confused|want|need|save|skip|fix|avoid|faster|easier|stop|turn .{1,14} into)\b", re.I,
    )

    @classmethod
    def has_hook(cls, text: str) -> bool:
        window = opening_text(text)[:30]
        if re.match(r"^你(?:想)?知道吗[?？]", window):
            return False
        return bool(cls._benefit.search(window) or cls._reshoot.match(window)
                    or re.search(r"[\w\u3400-\u9fff].{3,}[?？]", window))

    def _unknown(self, text: str) -> list[int]:
        positions = []
        for match in self._jargon.finditer(text):
            gloss = self._explanation.match(text[match.end():match.end()+80])
            if not gloss or self._jargon.search(gloss[1]):
                positions.append(match.start())
        return positions

    def audit_cards(self, spec: dict) -> GateResult:
        cards = spec["cards"]
        lines = card_copy(spec) if "skeleton" in spec else [str(value) for card in cards for value in card.values()]
        lines.extend(spec.get("steps", []))
        return self.audit("\n".join(lines), platform="xiaohongshu", opening=spec["body"],
                          titles=[c.get("headline", "") for c in cards])

    def audit(self, text: str, *, platform: str = "wechat", opening: str | None = None,
              titles: list[str] | tuple[str, ...] = ()) -> GateResult:
        if platform == "juejin":
            return GateResult("plain_language", True, 100)
        # Heading text, filenames, tracking URLs and the disclosure cannot stand in for a spoken or written lead.
        opening = text if opening is None else opening
        lead = opening_text(opening)
        findings, hints = [], []
        if not self.has_hook(opening):
            findings.append({"kind": "missing_opening_hook"})
            hints.append("正文或第一句旁白前30字直接写具体困扰、好奇的问题或读者能得到的好处。")
        prose = re.sub(r"https?://\S+|!\[[^\]]*\]\([^)]+\)", "", text)
        unknown = self._unknown(prose)
        hard_opening = any(pos < 30 for pos in self._unknown(lead[:110]))
        # Two opaque terms within 100 characters are already a cluster. Long articles may not dilute a hard opening.
        if (any(self._jargon.search(t) for t in titles) or hard_opening
                or any(b - a < 100 for a, b in zip(unknown, unknown[1:]))):
            findings.append({"kind": "unexplained_jargon", "occurrences": len(unknown)})
            hints.append("标题改用日常说法，删去工程黑话，必要术语紧接生活类比，再用人话分步示范。")
        return GateResult("plain_language", not findings, 0 if findings else 100, findings, hints)


def article_opening_issue(text: str) -> str:
    """Diagnose a single visible lead without quoting the draft in diagnostics."""
    lead = opening_text(text)
    count = body_chars(lead)
    limits = f"实际计数{count}字（要求4–28字），清洗后{len(lead)}字符（上限30）"
    issues = []
    if unsupported_testimony(text):
        issues.append("触发真实性检查，去掉无凭据的亲身经历、亲测或耗时")
    if re.search(r"[{}｛｝]|```|~~~", text):
        issues.append("开场句不得包含大括号或代码围栏")
    if not 4 <= count <= 28 or len(lead) > 30:
        issues.append("长度不合格")
    if re.search(r"[\r\n#]|https?://|!\[", text.strip()) or re.search(r"[。？！?!；;].", lead):
        issues.append("只写一句，不带标题、链接或换行")
    if not PlainLanguageGate.has_hook(lead):
        issues.append("问题过于空泛" if lead.endswith(("?", "？")) else "缺少句末问号或明确痛点、收益")
    return limits + "，" + "，".join(issues) if issues else ""


def run_all_gates(
    text: str,
    *,
    platform: str = "juejin",
    pillar: str = "manufacturing_ai",
    blocklist_file: Path | str | None = None,
    extra_blocklist: tuple[str, ...] = (),
    auto_redact_pii: bool = False,
    auto_fix_disclosures: bool = True,
    min_chars: int = 80,
    titles: list[str] | tuple[str, ...] = (),
    opening: str | None = None,
) -> GateReport:
    """Run PII, Anti-Slop v2, Platform Compliance, GB 45438-2025, and optional Pet Safety gates."""
    pii_gate = EnterprisePIIGate(blocklist_file=blocklist_file, extra_terms=extra_blocklist)
    slop_gate = AntiSlopGate()
    plat_gate = PlatformComplianceGate()
    compliance_gate = AIComplianceGate()
    pet_gate = PetSafetyGate()

    working = text
    if auto_redact_pii:
        working = pii_gate.redact(working)
    if auto_fix_disclosures:
        working = compliance_gate.ensure_disclosure(working, platform)
        if pillar == "douyin_pet" or is_pet(platform):
            working = pet_gate.ensure_disclaimer(working)

    prose = _without_disclosure(working) if platform in {"juejin", "zhihu", "wechat", "xiaohongshu"} else working
    results: dict[str, GateResult] = {
        "enterprise_pii": pii_gate.audit(working),
        "anti_slop": slop_gate.audit(prose, min_chars=min_chars, titles=titles),
        "platform_compliance": plat_gate.audit(working),
        "ai_compliance": compliance_gate.audit_text(working, platform),
    }
    from .playbooks import PLAYBOOKS
    if platform == "master" or (platform in PLAYBOOKS and platform != "juejin"):
        results["plain_language"] = PlainLanguageGate().audit(
            working, platform=platform, opening=opening, titles=titles,
        )
    if platform in {"master", "juejin", "wechat", "zhihu", "xiaohongshu"}:
        if unsupported_testimony("\n".join([*titles, working])):
            results["authenticity"] = GateResult(
                "authenticity", False, 0, [{"kind": "unsupported_personal_claim"}],
                ["删除无凭证的个人经历、亲测结果和耗时。请明确标为模拟案例并用第三人称说明。"],
            )
    if pillar == "douyin_pet" or is_pet(platform):
        results["pet_safety"] = pet_gate.audit(working)

    passed = all(res.passed for res in results.values())
    overall = round(sum(res.score for res in results.values()) / len(results))
    return GateReport(
        passed=passed,
        overall_score=overall,
        gates={k: asdict(v) for k, v in results.items()},
        redacted_text=working,
    )


def _without_disclosure(text: str) -> str:
    # A mandatory footer is neither editorial prose nor evidence.
    lines = text.rstrip().splitlines()
    if lines and lines[-1] in PLATFORM_DISCLOSURES.values():
        return "\n".join(lines[:-1]).rstrip().removesuffix("---").rstrip()
    return text


def body_chars(text: str) -> int:
    text = _without_disclosure(text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]+\)", lambda m: "" if m[0].startswith("!") else m[1], text)
    text = re.sub(r"https?://[^\s\u3000-\u9fff]+", "", text)
    return len(re.findall(r"[\u3400-\u9fff]|[A-Za-z0-9]+", text))


def _table_ranges(rows):
    """Recognise the same comparison rows for evidence and for downstream typesetting."""
    fence = ""
    parsed = []
    for row in rows:
        line = row.strip()
        marker = re.match(r"`{3,}|~{3,}", line)
        if fence:
            if line.startswith(fence) and not line.strip(fence[0]):
                fence = ""
        elif marker:
            fence = marker[0]
        elif "|" in line and not row.startswith(("    ", "\t")):
            line = line.removeprefix("|").removesuffix("|")
            parsed.append([part.strip() for part in re.split(r"(?<!\\)\|", line)])
            continue
        parsed.append([])

    for i in range(1, len(rows) - 2):
        columns = parsed[i]
        if len(columns) < 2 or not all(re.fullmatch(r":?-{3,}:?", value) for value in columns):
            continue

        def complete(row):
            return len(row) == len(columns) and all(re.search(r"[^\s:：—–….-]", cell) for cell in row)

        if not complete(parsed[i - 1]):
            continue
        end = i + 1
        while end < len(rows) and complete(parsed[end]):
            end += 1
        if end >= i + 3:
            yield range(i - 1, end)


def _comparison_tables(prose):
    rows = prose.splitlines()
    for block in _table_ranges(rows):
        yield "\n".join(rows[i] for i in block)


def normalize_comparison_tables(text):
    rows = text.split("\n")
    for block in _table_ranges(rows):
        for i in block:
            line = rows[i].strip()
            if not line.startswith("|"):
                line = "| " + line
            if not line.endswith("|"):
                line += " |"
            if line != rows[i].strip():
                rows[i] = line
    return "\n".join(rows)


def check_depth(text: str, platform: str) -> dict:
    from ..content_depth import build_content_depth_plan, validate_content_depth_plan
    from .playbooks import get_playbook

    book = get_playbook(platform)
    text = _without_disclosure(text)
    prose = re.sub(r"```[\s\S]*?```", "", text)
    sections = re.findall(r"^##[ \t]+(\S.*)", prose, re.M)
    code = re.findall(r"^```[^\n]*\n([\s\S]+?)^```", text, re.M)
    examples = [x for x in code if re.search(r"\b(?:SELECT|WITH|CREATE|INSERT|EXPLAIN|curl|git|python3?|print|import|def|function|const|docker|npm|pip|echo|cd|go|cargo|systemctl)\b|\w+\s*\(", x, re.I)]
    table = list(_comparison_tables(text))
    checks = re.findall(r"^[ \t]*(?:[-*] +\[.\]|\d+[.、)]|[-*])\s*(.{6,})$", prose, re.M)
    evidence = examples + table + (checks if len(checks) >= 3 else [])
    plan = build_content_depth_plan(sections[0] if sections else "", text, evidence=evidence, platform=platform)
    failures = validate_content_depth_plan(plan)["failures"]
    chars = body_chars(text)
    if not max(1500, book["min_chars"]) <= chars <= book["max_chars"]:
        failures.append("word_count")
    if len(set(sections)) < 3:
        failures.append("sections")
    if not evidence:
        failures.append("missing_code_table_or_checklist")
    if platform == "zhihu" and (not table or not re.search(r"https?://", text)):
        failures.append("comparison_or_citation_missing")
    if platform == "juejin" and not examples:
        failures.append("missing_executable_example")
    if not AntiSlopGate().audit(text, min_chars=1500).passed:
        failures.append("anti_slop")
    return dict(passed=not failures, failures=failures, chars=chars, sections=len(sections))


def _merge(report: GateReport, name, failures, **details):
    passed = not failures
    report.gates[name] = {**asdict(GateResult(name, passed, 100 if passed else 0,
                                             [{"kind": issue} for issue in failures])), **details}
    report.passed = report.passed and passed
    if not passed:
        report.overall_score = 0


def card_copy(spec) -> list[str]:
    """Every string a reader sees on the cards, plus tags and the diagram nodes."""
    from .xhs_pages import copy
    blocks = [*spec.get("blocks", ()), *(b for card in spec["cards"] for b in card.get("blocks", ()))]
    return [*spec.get("tags", ()), *spec.get("steps", ()), *(part for block in blocks for part in copy(block)),
            *(part for card in spec["cards"] for value in card.values()
              for part in (value if isinstance(value, list) else [value]) if isinstance(part, str))]


def _facts(report, bundle, texts):
    # Sealed bundles from before approved excerpts were recorded keep their original review.
    if "claim_sources" in bundle:
        claims = [c for text in texts for c in unsourced_claims(text, bundle["claim_sources"])]
        _merge(report, "fact_evidence", ["unsourced_claim"] if claims else [])


def _pixels(config, path, size=None, *, role="photo"):
    import hashlib
    from PIL import Image
    from .runtime import assert_in_workspace

    if path.is_symlink() or not assert_in_workspace(path, config).is_file():
        raise ValueError("unsafe_image")
    if not AIComplianceGate.picture_labelled(path):
        raise ValueError("art_metadata")
    with Image.open(path) as im:
        if im.format != "PNG" or (size and im.size != size):
            raise ValueError("art_geometry")
        from . import art_pixels
        if role == "diagram":
            art_pixels.diagram(im)
        elif role != "card":
            art_pixels.photo(im, role)
        return hashlib.sha256(im.convert("RGB").tobytes()).hexdigest()


def _cover(config, platform, path):
    import hashlib
    from .playbooks import get_playbook

    book = get_playbook(platform)
    pixels = _pixels(config, path, (book["width"], book["height"]), role="cover")
    proof = path.with_suffix(".review.json")
    if proof.is_symlink() or not proof.is_file():
        raise ValueError("missing_cover_evidence")
    data = json.loads(proof.read_bytes())
    from .poster import _reviewed_digests
    _reviewed_digests(data["attempts"])
    if data["attempts"]:
        last = data["attempts"][-1]
        if last.get("score") != data["score"] or last.get("sha256", data["sha256"]) != data["sha256"]:
            raise ValueError("cover_review_invalid")
    dims = data["dimensions"]
    scores = [dims[k] for k in ("composition", "lighting", "typography", "integrity")]
    if (data.get("platform") != platform or data.get("passed") is not True or data["model"] != "gpt-6.2-sol"
            or data["image_observed"] is not True or not 1 <= len(data["attempts"]) <= 3
            or not all(type(s) in (float, int) and 0 <= s <= 10 for s in scores)
            or not 8.5 <= data["score"] == sum(scores) / 4 or data["quality"]["passed"] is not True
            or data["quality"]["failures"] or data["sha256"] != hashlib.sha256(path.read_bytes()).hexdigest()
            or (data["width"], data["height"]) != (book["width"], book["height"])):
        raise ValueError("cover_review_invalid")
    return pixels


def audit_article_delivery(config, *, platform, title, body, cover, images, bundle, offline_only=False):
    import hashlib
    from ..asset_semantic_review import validate
    from .playbooks import ARTICLES, CJK, get_playbook

    if platform not in ARTICLES:
        raise ValueError("invalid_article_account")
    report = run_all_gates(body, platform=platform, titles=[title], auto_fix_disclosures=False,
                           blocklist_file=config.pii_blocklist_file)
    depth = check_depth(body, platform)
    _merge(report, "depth", depth["failures"], chars=depth["chars"], sections=depth["sections"])
    _merge(report, "language", [] if CJK.search(body) else ["chinese_required"])
    _facts(report, bundle, [title, body])
    errors = []
    try:
        seen = {_cover(config, platform, cover)}
        rows = bundle["assets"][platform]["illustrations"]
        if len(images) < get_playbook(platform)["min_images"] or len(images) != len(rows):
            errors.append("illustration_count")
        if not {"architecture", "section", "comparison"} <= {r["kind"] for r in rows}:
            errors.append("illustration_mix")
        backgrounds = set()
        for path, row in zip(images, rows, strict=True):
            if row["kind"] == "architecture":
                if path.name != "diagram.png" or row["source"] != "diagram":
                    raise ValueError("untrusted_diagram")
                pixel = _pixels(config, path, role="diagram")
            else:
                if row["kind"] not in ("section", "comparison") or not row["source"] or row["source"] == "diagram":
                    raise ValueError("invalid_panel")
                art = path.with_suffix(".art.png")
                original = _pixels(config, art)
                if original in backgrounds or hashlib.sha256(art.read_bytes()).hexdigest() != row["background_sha256"]:
                    errors.append("duplicate_or_changed_background")
                backgrounds.add(original)
                pixel = _pixels(config, path, (1600, 900), role="panel")
            if pixel in seen or hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
                errors.append("duplicate_or_changed_image")
            seen.add(pixel)
            if (row["passed"] is not True or row.get("model") != "gpt-6.2-sol"
                    or validate(row)["score"] < .72 or row["section"] not in body
                    or body.count(f"](./{platform}/{path.name})") != 1):
                errors.append("image_semantics")
    except (ValueError, TypeError, KeyError, OSError):
        errors.append("art_evidence_invalid")
    _merge(report, "art_and_cover", errors)
    return report


def _card_pages(config, bundle, spec, cards, seen, errors):
    """A 5-7 card pack: whole readable pages, and the reviewed photographs really visible on them."""
    import hashlib
    from PIL import Image
    from ..cover_quality import MIN_ENTROPY, MIN_GRAY_STD, _pixel_metrics
    from . import xhs_pages
    from .art_pixels import _opaque, _visible, photo

    if "blocks" in spec or not xhs_pages.valid(spec):
        raise ValueError("xhs_pages_invalid")
    folder = Path(bundle["bundle_dir"]) / "xiaohongshu"
    rows = {row["file"]: row for row in bundle["assets"]["xiaohongshu"]["illustrations"]}
    used, read = [], True
    for path, card in zip(cards[1:], spec["cards"][1:], strict=True):
        seen.add(_pixels(config, path, (xhs_pages.WIDTH, xhs_pages.HEIGHT), role="card"))
        with Image.open(path) as image:
            _opaque(image)
            metrics = _pixel_metrics(image)
            if metrics["gray_std"] < MIN_GRAY_STD or metrics["entropy"] < MIN_ENTROPY:
                errors.append("empty_card")
            missing = xhs_pages.unread(image, card["blocks"])
            read = read and missing is not None
            if missing:
                errors.append("card_text_truncated")
            for block in card["blocks"]:
                if block["type"] != "pair":
                    continue
                row, source = rows[block["photo"]], folder / block["photo"]
                if (row["kind"] != "photo_pair" or row["asset_kind"] != "real_photo" or row["passed"] is not True
                        or len(row["rights"]) != 2 or hashlib.sha256(source.read_bytes()).hexdigest() != row["sha256"]):
                    raise ValueError("photo_pair_changed")
                _pixels(config, source, xhs_pages.PHOTO)
                with Image.open(source) as pair:
                    for x in (0, 488):
                        side = pair.crop((x, 0, x + 464, xhs_pages.PHOTO[1]))
                        photo(side)
                        _visible(image, side)
                used.append(block["photo"])
    if sorted(used) != sorted(rows):
        raise ValueError("photo_pair_missing")
    if len(seen) != len(cards):
        errors.append("duplicate_card")
    # The browser already refused cut text. Say so when the second, optical reading could not run.
    return {"card_text_read": "ocr" if read else "browser_only"}


def audit_xhs_delivery(config, *, bundle, spec, cards, offline_only=False):
    from .playbooks import get_playbook
    from ..cover_quality import _pixel_metrics, MIN_GRAY_STD, MIN_ENTROPY
    from PIL import Image

    platform = "xiaohongshu"
    book = get_playbook(platform)
    report = run_all_gates(spec["body"], platform=platform, min_chars=30, auto_fix_disclosures=False,
                           blocklist_file=config.pii_blocklist_file, titles=spec["titles"])
    errors = []
    if unsupported_testimony(json.dumps(spec, ensure_ascii=False)):
        errors.append("unsupported_personal_claim")
    language = PlainLanguageGate().audit_cards(spec)
    _merge(report, "card_language", [i["kind"] for i in language.findings], hints=language.hints)
    _facts(report, bundle, [*spec["titles"], spec["body"], *card_copy(spec)])
    if not book["min_images"] <= len(cards) == len(spec["cards"]) <= book["max_images"]:
        errors.append("card_count")
    try:
        import hashlib
        from .art_pixels import card_art
        seen = {_cover(config, platform, cards[0])}
        if "skeleton" in spec:
            details = _card_pages(config, bundle, spec, cards, seen, errors)
            _merge(report, "art_and_cover", errors, **details)
            return report
        flow_path = Path(bundle["bundle_dir"]) / platform / "diagram.png"
        flow_row, = bundle["assets"][platform]["illustrations"]
        _pixels(config, flow_path, role="diagram")
        if (flow_row["kind"] != "architecture" or flow_row["source"] != "diagram"
                or flow_row["sha256"] != hashlib.sha256(flow_path.read_bytes()).hexdigest()
                or sum(c["kind"] == "diagram" for c in spec["cards"][1:]) != 1):
            raise ValueError("invalid_card_diagram")
        with Image.open(cards[0]) as cover, Image.open(flow_path) as flow:
            for card, item in zip(cards[1:], spec["cards"][1:], strict=True):
                seen.add(_pixels(config, card, (book["width"], book["height"]), role="card"))
                with Image.open(card) as im:
                    metrics = _pixel_metrics(im)
                    if metrics["gray_std"] < MIN_GRAY_STD or metrics["entropy"] < MIN_ENTROPY:
                        errors.append("empty_card")
                    card_art(im, cover, item["kind"], flow)
        if len(seen) != len(cards):
            errors.append("duplicate_card")
    except (ValueError, KeyError, TypeError, OSError, IndexError):
        errors.append("card_evidence_invalid")
    _merge(report, "art_and_cover", errors)
    return report


def _motion_telemetry(video):
    """A fallback must not advertise GPU shots and a GPU receipt needs positive per-clip proof."""
    from .motion_review import _scene_hash, motion_indices, verified_motion

    try:
        scenes = video.get("scenes", [])
        if video.get("motion_mode", "acceptance") not in ("daily", "acceptance"):
            return False
        indices = motion_indices(video["platform"], scenes, mode=video.get("motion_mode", "acceptance"))
        count = video.get("i2v_shots_count", 0)
        score = video.get("vlm_motion_score")
        if type(count) is not int or count != len(indices):
            return False
        if not indices:
            from .visual_sync import demo_metrics, verified
            if demo_metrics(video["platform"], video):
                return verified(video["platform"], video)
            return "motion_mode" not in video and video.get("render_backend", "v42_fallback") == "v42_fallback" and score in (0, None)
        proofs = [p for i in indices for p in scenes[i]["motion_reviews"]]
        return (video["render_backend"] == "digital_24g_wan22"
                and len({p["sha256"] for p in proofs}) == count
                and all(verified_motion(p) for p in proofs)
                and all(scenes[i]["motion_reviews"][0]["scene_sha256"] == _scene_hash(scenes[i])
                        and scenes[i]["motion_reviews"][0]["start_pose_verified"] is True
                        and scenes[i].get("start_pose_verified") is True
                        and scenes[i]["motion_reviews"][0]["start_frame_sha256"] == scenes[i]["start_frame_sha256"]
                        for i in indices)
                and score == min(p["score"] for p in proofs))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def final_video_check(config, pack):
    from .cinema_review import final_video_check as review

    result = review(config, pack)
    if not _motion_telemetry(pack):
        result["failures"].append("motion_telemetry_mismatch")
        result["passed"] = False
    if not PlainLanguageGate().audit(pack.get("script") or "", platform=pack.get("platform"),
                                     titles=[(pack.get("paste_summary") or {}).get("title") or pack.get("title") or ""]).passed:
        result["failures"].append("plain_language")
        result["passed"] = False
    try:
        _cover(config, pack["platform"], Path(pack["cover_path"]))
    except (KeyError, TypeError, OSError, ValueError):
        result["failures"].append("poster_revalidation")
        result["passed"] = False
    return result


def acceptance(platform, files, gates, *, proof=None, video=None):
    """Require a real draft readback or verified manual handoff, never a public publish receipt."""
    from ..final_acceptance_matrix import validate_platform_acceptance
    from .playbooks import get_playbook
    book = get_playbook(platform)
    packet = dict(platform=platform, lane=platform.removeprefix("douyin_"), artifact_manifest=sorted(files),
                  quality_gate=bool(gates) and all(g["passed"] for g in gates),
                  renderer="chromium", cover=next((f for f in files if f in ("cover.png", "01_封面.png")), ""),
                  inline_images=[k for k in files if k.endswith(".png") and k.startswith(platform + "/")])
    if video:
        if not _motion_telemetry(video):
            packet["quality_gate"] = False
        packet.update(renderer=video["renderer"], video=dict(
            aspect_ratio="16:9" if book["width"] > book["height"] else "9:16",
            duration=video["probe"]["duration_seconds"], audio_track=video["probe"]["channels"],
            subtitle="captions.srt" in files, cover=packet["cover"]))
    return validate_platform_acceptance(platform, packet, receipt={"postcheck_verified": proof is True})
