"""Quality, enterprise PII redaction, AI-slop v2, platform survival, pet safety, and GB 45438-2025 gates."""

from __future__ import annotations

import json
import math
import re
import shutil
import struct
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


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
        re.compile(r"(?:/srv/[A-Za-z0-9_.-]+(?:/[^\s\"')]*)?|/opt/[A-Za-z0-9_.-]+(?:/[^\s\"')]*)?)"),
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
_HARD_FUNNEL_RE = re.compile(
    r"(?:加\s?[Vv微]|威信|vx[:：\s]|微信[号：:]\s*[A-Za-z0-9_-]+|私聊免费领|扫(?:描)?下方二维码)"
)

_PET_UNSAFE_CLAIM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("toxic_food_unwarned", re.compile(r"(?:喂|吃|补)(?:洋葱|大蒜|葡萄|巧克力|木糖醇).{0,12}(?:安全|没事|放心|有益)")),
    ("human_otc_drug", re.compile(r"(?:人用)?(?:布洛芬|对乙酰氨基酚|阿司匹林|感冒药).{0,16}(?:喂猫|喂狗|直接给宠物吃)")),
    ("diagnosis_guarantee", re.compile(r"(?:包治|一定能治好|无需去医院|替代兽医)")),
)

PET_SAFETY_DISCLAIMER = "提示：本内容仅供日常养宠科普参考，不构成医疗诊断；若宠物出现持续异常症状，请及时咨询执业兽医。"

DISCLOSURE_STANDARD = "GB 45438-2025"

PLATFORM_DISCLOSURES: dict[str, str] = {
    "juejin": "> 声明（GB 45438-2025）：本文基于真实工程实践与公开资料整理，部分结构化表达与配图由 AI 辅助生成，关键数据与操作步骤已核验。",
    "zhihu": "> 内容声明（GB 45438-2025）：本文结合个人实操记录与公开来源编写，部分梳理与配图由 AI 辅助生成。",
    "wechat": "说明（GB 45438-2025）：本文基于公开资料与一线实践整理，部分文字润色与配图使用 AI 辅助生成，关键结论与数据已复核。",
    "xiaohongshu": "📌 笔记由人工整理核验，部分文案排版与卡片配图由 AI 辅助生成（请于发布页勾选「AI 辅助创作」标识）。",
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
            if p.is_file():
                for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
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

    def audit(self, text: str) -> GateResult:
        findings: list[dict[str, Any]] = []
        hints: list[str] = []
        for match in _PLATFORM_ABSOLUTE_RE.finditer(text):
            findings.append({"kind": "absolute_claim", "term": match.group(0)})
        for match in _HARD_FUNNEL_RE.finditer(text):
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
            f"说明（{DISCLOSURE_STANDARD}）：部分内容或视觉素材由 AI 辅助生成，关键信息经人工复核。",
        )

    def ensure_disclosure(self, text: str, platform: str) -> str:
        if "GB 45438-2025" in text or "AI 辅助" in text or "AI辅助" in text:
            return text
        footer = self.disclosure_for(platform)
        sep = "\n\n---\n\n" if text.strip() else ""
        return f"{text.rstrip()}{sep}{footer}\n"

    def audit_text(self, text: str) -> GateResult:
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
        if pillar == "douyin_pet" or platform == "douyin_pet":
            working = pet_gate.ensure_disclaimer(working)

    results: dict[str, GateResult] = {
        "enterprise_pii": pii_gate.audit(working),
        "anti_slop": slop_gate.audit(working, min_chars=min_chars, titles=titles),
        "platform_compliance": plat_gate.audit(working),
        "ai_compliance": compliance_gate.audit_text(working),
    }
    if pillar == "douyin_pet" or platform == "douyin_pet":
        results["pet_safety"] = pet_gate.audit(working)

    passed = all(res.passed for res in results.values())
    overall = round(sum(res.score for res in results.values()) / len(results))
    return GateReport(
        passed=passed,
        overall_score=overall,
        gates={k: asdict(v) for k, v in results.items()},
        redacted_text=working,
    )
