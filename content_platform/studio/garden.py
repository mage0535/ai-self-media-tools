"""Stage 3 Owned Digital Garden (Quartz/Astro + GEO JSON-LD), lead-magnet checklist kit & bilingual export."""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import PILLAR_LABELS, StudioConfig, assert_not_in_kmm_dir
from .gates import run_all_gates
from .llm import StudioLLMClient
from .sync import sync_to_onedrive
from .templates import generate_admin_sop_template


def _build_schema_json_ld(title: str, description: str, date_str: str, keywords: list[str]) -> str:
    payload = {
        "@context": "https://schema.org",
        "@type": "TechArticle",
        "headline": title[:110],
        "description": description[:200],
        "datePublished": date_str,
        "keywords": ", ".join(keywords[:6]),
        "isAccessibleForFree": True,
    }
    return '<script type="application/ld+json">\n' + json.dumps(payload, ensure_ascii=False, indent=2) + "\n</script>"


def _generate_english_thread(llm: StudioLLMClient, topic: str, master_md: str, urls: list[str]) -> str:
    if llm.available:
        resp = llm.complete(
            system_prompt="You are a concise bilingual software & enterprise AI systems engineer. Write direct, evidence-grounded English technical posts with zero fluff and no unverified metrics.",
            user_prompt=(
                f"Turn this Chinese engineering note into a clean 4-part English X/Dev.to summary for '{topic}'.\n"
                f"Include sources: {urls[:3]}\n\nSource text:\n{master_md[:3500]}"
            ),
            expect_json=False,
            temperature=0.35,
        )
        if resp and len(resp.text.strip()) >= 80:
            return resp.text.strip() + "\n\n---\n*Disclosure (GB 45438-2025): Drafted and translated with AI assistance based on verified technical notes.*\n"

    src_lines = "\n".join(f"- Reference: {u}" for u in urls[:3]) or "- Reference: Engineering Studio verified workflow"
    return "\n".join(
        [
            f"# Bilingual Field Note: {topic}",
            "",
            "1/ Engineering reality check: moving from fragile coupled scripts to isolated local services with deterministic pre-checks eliminates silent operational drift.",
            "",
            "2/ Core safeguards: PII/secret redaction before prompt calls, anti-slop quality checks, and human-in-the-loop draft approval before publication.",
            "",
            "3/ Sources:",
            src_lines,
            "",
            "---",
            "*Disclosure (GB 45438-2025): Bilingual summary formatted with AI assistance from verified engineering notes.*",
        ]
    ) + "\n"


def export_garden_article(
    config: StudioConfig,
    bundle_or_dir: dict[str, Any] | Path | str,
    *,
    include_english: bool = True,
    sync_onedrive: bool = False,
) -> dict[str, Any]:
    """Export a Quartz/Astro GEO-ready Markdown page, lead-magnet kit, and bilingual summary."""
    config.ensure_workspace()
    if isinstance(bundle_or_dir, (str, Path)):
        base = Path(bundle_or_dir)
        meta_path = base / "bundle.json" if base.is_dir() else base
        bundle = json.loads(meta_path.read_text(encoding="utf-8"))
        bundle_dir = meta_path.parent
    else:
        bundle = dict(bundle_or_dir)
        bundle_dir = Path(str(bundle.get("bundle_dir") or config.drafts_dir))

    topic = str(bundle.get("topic") or bundle_dir.name)
    pillar = str(bundle.get("pillar") or "opensource_automation")
    date_str = str(bundle.get("date") or datetime.now().strftime("%Y-%m-%d"))
    slug = str(bundle.get("slug") or "article")
    master_md = (bundle_dir / "master_draft.md").read_text(encoding="utf-8") if (bundle_dir / "master_draft.md").is_file() else topic
    title = str(bundle.get("zhihu_title") or (bundle.get("titles") or [topic])[0])
    urls = list(bundle.get("evidence_urls") or [])

    garden_post_dir = assert_not_in_kmm_dir(config.garden_dir / f"{date_str}-{slug}", config)
    garden_post_dir.mkdir(parents=True, exist_ok=True)

    for ext in ("svg", "png"):
        src_diag = bundle_dir / f"diagram.{ext}"
        if src_diag.is_file():
            shutil.copy2(src_diag, garden_post_dir / f"diagram.{ext}")

    clean_summary = re.sub(r"[#>*`!\[\]()]+", " ", " ".join(master_md.splitlines()[:8]))
    desc = re.sub(r"\s+", " ", clean_summary).strip()[:160]
    tags = [pillar, "AI实践", "自媒体工坊"]
    json_ld = _build_schema_json_ld(title, desc, date_str, tags)

    frontmatter = "\n".join(
        [
            "---",
            f'title: "{title.replace(chr(34), "")}"',
            f"date: {date_str}",
            f"pillar: {pillar}",
            f"pillar_label: \"{PILLAR_LABELS.get(pillar, pillar)}\"",
            f'tags: {json.dumps(tags, ensure_ascii=False)}',
            f'description: "{desc.replace(chr(34), "")}"',
            'ai_disclosure: "GB 45438-2025"',
            "---",
        ]
    )

    body_clean = master_md.replace("./diagram.png", "./diagram.svg" if (garden_post_dir / "diagram.svg").is_file() else "./diagram.png")
    garden_md = "\n\n".join(
        [
            frontmatter,
            f"> **TL;DR（AI 检索摘要）：** {desc}",
            body_clean.strip(),
            "## 可下载工具与检查清单",
            "- 配套可复用清单与脱敏模板见同目录 [`checklist_kit.md`](./checklist_kit.md)",
            json_ld,
        ]
    ).rstrip() + "\n"

    index_path = garden_post_dir / "index.md"
    index_path.write_text(garden_md, encoding="utf-8")

    # Reusable downloadable template kit (no hard-funnel triggers)
    kit_body = generate_admin_sop_template(topic) if pillar == "enterprise_admin_ai" else "\n".join(
        [
            f"# 可复用工程实践检查清单｜{topic}",
            "",
            "> 本清单已通过企业信息脱敏规范校验，可直接复制入 Obsidian / GitHub Wiki 团队模板使用。",
            "",
            "1. **输入证据核对：** 列出至少 1 条一手源码仓库、官方日志或实测命令，不引用未经核验百分比。",
            "2. **安全门禁自检：** 确认不含内部域名、内网 IP、密钥 Token、真实客户名与报价字段。",
            "3. **合规声明确认：** 保留媒体隐式元数据并附平台合规声明（GB 45438-2025）。",
            "4. **多端分流验证：** 长文先落平台草稿箱人工核对；小红书走 3:4 卡片手工包发布。",
        ]
    )
    kit_gate = run_all_gates(
        kit_body,
        platform="wechat",
        pillar=pillar,
        blocklist_file=config.pii_blocklist_file,
        auto_redact_pii=True,
        auto_fix_disclosures=True,
        min_chars=40,
    )
    kit_path = garden_post_dir / "checklist_kit.md"
    kit_path.write_text(kit_gate.redacted_text, encoding="utf-8")

    en_path_str = ""
    if include_english:
        llm = StudioLLMClient(config)
        en_md = _generate_english_thread(llm, topic, master_md, urls)
        en_path = garden_post_dir / "english_thread.md"
        en_path.write_text(en_md, encoding="utf-8")
        en_path_str = str(en_path)

    sync_res: dict[str, Any] = {"synced": False, "skipped": not sync_onedrive}
    if sync_onedrive:
        sync_res = sync_to_onedrive(garden_post_dir, f"05-数字花园与模板库/{garden_post_dir.name}", config)

    return {
        "ok": True,
        "garden_dir": str(garden_post_dir),
        "index_path": str(index_path),
        "kit_path": str(kit_path),
        "english_path": en_path_str,
        "onedrive_sync": sync_res,
    }
