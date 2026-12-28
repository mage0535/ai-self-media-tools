# AI Self-Media Tools

[中文](README.md) | Current version: `3.1.0` | [Continuous Dev Guide (EN)](docs/CONTINUOUS_DEVELOPMENT_STUDIO.en.md) · [连续开发文档（中文）](docs/CONTINUOUS_DEVELOPMENT_STUDIO.zh.md)

Studio v3.1.0 brings editorial planning, review, draft delivery and performance analysis into one workspace. Hermes, OpenMausBot and other MCP clients share a SQLite ledger and 16 tools for schedules, jobs and receipts. An offline demo is available without platform accounts.

## Start with Studio v3.1

- **Try the offline demo** below, then read the [Studio operations guide](skills/studio-ops/SKILL.md). Older skills and overnight examples are historical references.
- **Inspect the plan** with `python -m content_platform.studio.cli strategy`. The first local read creates a baseline without a model call. Each plan includes a staggered calendar, pillar mix, topics and angles, style and title patterns, and A/B experiments.
- **开始今日自媒体** runs today’s slots immediately. **开始全平台自媒体** covers all 11 accounts. Both attempt real draft or cloud delivery. Configure the relevant accounts privately first and poll the returned job ID with `studio_job_status`.
- **Check the results** at the loopback-only `/dashboard`. Sign in to inspect health, deliveries, trends, strategy and job audits. Marking a work as published only records a human confirmation.

| Delivery mode | Accounts | Evidence |
| --- | --- | --- |
| Draft only | `wechat`, `zhihu`, `juejin` | Draft identifier or editor link, article and archive receipt |
| Manual handoff | `xiaohongshu` | Five 1080 × 1440 PNG cards, paste-ready copy and receipt |
| Manual handoff | `douyin_ai`, `douyin_pet`, `shipinhao`, `kuaishou`, `bilibili`, `youtube_shorts`, `tiktok` | Vertical video with branded intro, outro and burned-in captions, cover, SRT, copy, three-track JianYing draft and receipt |

Studio never publishes publicly. A failed gate blocks delivery. One-way copies go to `OneDrive/自媒体工坊/<platform>/<YYYY-MM-DD-topic>/` by default, with remote path and byte-size checks for every file. Knowledge notes remain read-only. Read the [v3.1 handover](docs/CONTINUOUS_DEVELOPMENT_STUDIO.en.md) for configuration, metric definitions, failure handling and the weekly schedule.

This public repository contains source code, rules, example configuration, and helper scripts only. It does not include cookies, browser profiles, API keys, proxy nodes, account data, generated works, screenshots, logs, or databases.

## Features retained from Studio v3.0

0. **Unified Runtime & High-Performance Media Layer (`runtime.py` + `media.py`)**:
   - **Single-Thread Pooled Chromium Worker**: Reuses one headless Chromium daemon on a dedicated worker thread (`180s` idle auto-close + auto-recovery) for batch Xiaohongshu card & Excalidraw rendering—eliminating cross-thread Playwright hazards and repeated cold launches.
   - **DAG Concurrency & Single-Pass Video Pipeline**: Concurrent trend fetching with 10-minute TTL cache; concurrent Stage-2 LLM + Excalidraw diagram rendering and parallel XHS/Garden/Podcast exports; 4-way concurrent `edge-tts` synthesis; single-pass `ffmpeg -filter_complex` + single-pass OpenCV/RapidOCR pre-screening.
   - **Hardened State & Security**: Persistent WAL SQLite ledger with deduplicated `UPSERT` metrics, exact filename subset verification on `rclone lsjson`, workspace escape checks (`assert_in_workspace`), SSRF egress validation on external URLs, atomic temp-file writes, and zero-subprocess read-only cookie status checks.

1. **Zero-Cookie 1-Minute Quickstart (`studio demo`)**: Generates a topic brief, Juejin/Zhihu/WeChat drafts (including GFM-alert inline-CSS HTML + `<figure>` embeds), Excalidraw `diagram.svg/png`, multi-theme `1080×1440` Xiaohongshu carousel PNGs, a GEO Digital Garden page (`index.md` + `TechArticle` JSON-LD + `checklist_kit.md`), a dual-host podcast audio overview, and a 9:16 video pack with native JianYing `draft_content.json` completely offline.
2. **One Master Draft -> Four Native Adaptations + Owned GEO Assets**:
   - **Multi-Model LLM + Clean Full KMM Ingestion + Critique-Refine**: Strips YAML frontmatter safely before prompting; supports `/chat/completions` and `/v1/responses` SSE fallback chains with 60s circuit breakers and automatic Critique-Refine repair when gates fail.
   - **Last-Mile Draft Box Delivery (Strict Draft-Only)**: Supports Juejin draft API + ImageX uploads, Zhihu Playwright drafts, and WeChat Official Account `draft/add` over configured proxy; Xiaohongshu remains hard-locked to `manual-handoff` (`PolicyViolationError` if auto-publish is attempted).
   - **Word-Boundary Titles & Multi-Layout 3:4 Visual Cards (`cards.py` + `diagrams.py`)**: Uses token-aware `smart_xhs_title()` to avoid mid-word truncation across 4 themes and 5 card layouts (`cover`, `steps`, `diagram`, `comparison`, `checklist`).
   - **Owned Digital Garden & Dual-Host Audio Overview (`garden.py` + `podcast.py`)**: Exports Quartz/Astro markdown with Schema.org `TechArticle` JSON-LD, downloadable checklist kits, optional bilingual summaries, and dual-voice Chinese podcast audio (`edge-tts` + FFmpeg `loudnorm`).
   - **Dynamic Video & Native JianYing Export (`video.py` + `jianying.py`)**: Applies FFmpeg `zoompan` Ken Burns motion, optional Pexels/Pixabay royalty-free stock B-roll, word-synced subtitles, and multi-track `draft_content.json` export.
3. **Executable Safety, Survival & Compliance Gates (`content_platform/studio/gates.py`)**:
   - `EnterprisePIIGate`, `AntiSlopGate` v2 (frontmatter leak, mid-word truncation, clichés, burstiness), `PlatformComplianceGate` (ad-law absolutes & hard-funnel triggers), `AIComplianceGate` (GB 45438-2025 text & PNG/MP4/MP3 metadata preservation), and `PetSafetyGate`.
4. **Data-Driven Flywheel & Chinese Pain-Point Radar**: Combines read-only KMM notes, Chinese tech/V2EX hot boards, GitHub Issues pain points, RSS feeds, and 30-day engagement weights (`studio_sync_metrics`).

### Studio offline quickstart (Zero Cookies Required)

```bash
git clone https://github.com/mage0535/ai-self-media-tools.git
cd ai-self-media-tools
python -m pip install Pillow requests

# 1. Run end-to-end offline demo
python -m content_platform.studio.cli demo --output ./studio_demo_out --no-video

# 2. Run Studio unit tests
python -m unittest discover -s tests/studio -v

# 3. Check & redact PII + AI compliance on any markdown draft
python -m content_platform.studio.cli check-gates --platform wechat --file draft.md --redact
```

### MCP server and clients

Set `STUDIO_AUTH_TOKEN_FILE` privately for both the service and proxy. Restrict the file to the service account, configure a separate `STUDIO_WORKSPACE` and run from the repository root. For remote access, establish an SSH local forward first. The proxy defaults to local port `18862`. Set the client timeout to 300 seconds too. Keep credentials out of commands, client examples and source control.

```bash
python -m content_platform.studio.cli serve
```

```json
{
  "mcpServers": {
    "media-studio": {
      "command": "python3",
      "args": ["-u", "scripts/media_studio_mcp_proxy.py"],
      "env": {"STUDIO_PROXY_TIMEOUT": "300"}
    }
  }
}
```

## Legacy toolkit reference

The following general utilities, channel tables, onboarding and overnight examples provide historical context. Some publishing modes are obsolete. Use the 11-account table and operations guide above for Studio v3.1. Never invoke legacy publishing or upload scripts from Studio.

## What It Solves

- Multi-platform work often reuses the same topic, template, BGM, and video file.
- Content lacks hooks, useful detail, real visual matching, and clear CTA.
- Videos may have no BGM, BGM may bury the voice, subtitles may block the subject, or visuals may not match the script.
- Uploaders may report success while the platform backend contains no draft or work.
- Private cookies, analytics, and generated works can accidentally leak into the project folder.

The goal is not "one-click spam". The goal is operations-first content production with executable gates and visible evidence.

## Workflow

1. Account and niche analysis: platform rules, historical metrics, account state, and positioning.
2. Trend and topic planning: platform data, same-lane accounts, external trend sources, and dedup history.
3. Content planning: quantity, format, title, hook, script, asset needs, cover, and schedule.
4. Content generation: articles, notes, knowledge cards, scripts, titles, captions, tags, SEO, and GEO.
5. Media production: real or compliant generated assets, knowledge cards, voice-over, subtitles, BGM, covers, and final video files.
6. Quality gates: preflight, recipes, tool invocation evidence, licenses, BGM fingerprint, subtitles, duplication, and platform format.
7. Draft or handoff: Studio supports platform drafts and manual handoff packages only.
8. Performance review: views, reads, likes, comments, saves, shares, follows, completion rate, 3-second rate, and average watch time.

## Enforced Contract Layer

Current builds turn rules into code-level gates:

- `preflight_manifest`: proves that rules, strategy, asset needs, and publishing constraints were loaded.
- `content_recipe`: required for articles, notes, and knowledge-card packages; records structure, visual binding, variation, first-screen promise, payoff schedule, and 7-day fatigue checks.
- `visual_recipe`: required for videos; records template family, effect modules, scene-to-asset matching, visual differentiation, and anti-reuse identity.
- `tool_invocation_manifest`: required evidence of planned and invoked tools.
- BGM gate: requires real online instrument music with source, license, and fingerprint; rejects silence, synthetic fallback, and duplicates.
- Media delivery gate: video and cover handoff must be sent as separate `MEDIA:<absolute_path>` messages, never appended to a long report tail.

## Platform Scope

Domestic platforms:

| Platform | Default mode | Content types |
| --- | --- | --- |
| WeChat Official Account | Draft/API/Hermes adapter | Long articles, GitHub picks, trend articles, knowledge cards |
| Kuaishou | Studio manual handoff only | Knowledge-card videos, real-material shorts, microcases |
| Bilibili | Manual handoff | 16:9 tutorials, knowledge videos, case videos |
| Zhihu | Draft/article package | Deep answers, opinion analysis, experience reviews |
| Juejin | Draft/article package | Technical articles, open-source project reviews, engineering notes |
| Douyin | Manual handoff | TikTok localized reposts, pet content, short videos |
| WeChat Video Channels | Manual handoff | WeChat-ecosystem shorts, knowledge cards, case videos |
| Xiaohongshu / RedNote | Manual handoff | Notes, knowledge blocks, short-video mix |

International platforms:

| Platform | Default mode | Content types |
| --- | --- | --- |
| X/Twitter | Automated or draft, depending on config | Short posts, links, growth experiments |
| YouTube | Manual handoff | Shorts, landscape tutorials, knowledge videos |
| TikTok | Manual handoff | Hot material analysis, localized short videos |
| Dev.to | Draft/API | English technical articles |
| Bluesky / Mastodon / Nostr | API or draft | Short posts and link sharing |

Baijiahao and Toutiao are not part of the current main workflow.

## Installation

### Windows PowerShell

```powershell
git clone https://github.com/mage0535/ai-self-media-tools.git
cd ai-self-media-tools
.\install.ps1
python scripts\onboard_operator.py
```

### macOS / Linux

```bash
git clone https://github.com/mage0535/ai-self-media-tools.git
cd ai-self-media-tools
./install.sh
python scripts/onboard_operator.py
```

Basic validation:

```bash
python -m content_platform.cli project-audit
python scripts/validate_channel_rulebook.py
pytest -q
```

## Beginner Onboarding

Run:

```bash
python scripts/onboard_operator.py
```

Status check only:

```bash
python scripts/onboard_operator.py --check
```

Single-platform guide:

```bash
python scripts/onboard_operator.py --platform wechat
python scripts/onboard_operator.py --platform kuaishou
python scripts/onboard_operator.py --platform bilibili
python scripts/onboard_operator.py --platform xiaohongshu
python scripts/onboard_operator.py --platform youtube
python scripts/onboard_operator.py --platform tiktok
```

## Useful Commands

```bash
# Privacy and release audit
python -m content_platform.cli project-audit

# Channel rule validation
python scripts/validate_channel_rulebook.py

# Free image provider smoke test without printing secrets
python scripts/smoke_image_provider.py --providers pollinations,cloudflare,auto

# Visual recipe validation
python scripts/validate_visual_recipe.py --recipe /path/to/visual_recipe.json

# BGM fingerprint gate
python scripts/check_bgm_uniqueness.py /path/to/render_dir --platform kuaishou

# Platform topic independence gate
python scripts/check_platform_topic_independence.py 20260807 --platforms wechat,kuaishou,bilibili

# Send media as separate Hermes messages; target comes from HERMES_DELIVERY_TARGET
python scripts/deliver_media.py "video handoff" /path/to/final.mp4 /path/to/cover.jpg
```

## Privacy Boundary

Do not commit or share:

- `config.json`
- `.env`, `secrets/`
- `data/`
- `cookies/`
- `logs/`
- `artifacts/`
- browser profiles
- account screenshots, generated works, databases, publish records
- cookies, API keys, tokens, proxy nodes

When sharing with friends, share the GitHub repository or a clean public release bundle only. See [docs/PUBLIC_DISTRIBUTION.md](docs/PUBLIC_DISTRIBUTION.md).

## Legacy Hermes / agent workflow (historical)

Before an automated run, Hermes or another agent should:

1. Load the fixed account growth strategy.
2. Run `performance-cycle` and refresh real platform data.
3. Check `capability_status` through MCP or project tooling.
4. Build an independent `platform_source_matrix` for every platform.
5. Ensure each package contains `preflight_manifest`, `content_recipe` or `visual_recipe`, and `tool_invocation_manifest`.
6. Run postcheck for automated platforms; use `handoff_pending` for manual platforms.

If a gate fails, repair and rerun. If repeated repair fails, mark the platform `blocked`. Do not bypass gates.

## Development Validation

```bash
python -m py_compile content_platform/content_recipe.py content_platform/video_recipe.py scripts/mix_bgm_with_gate.py
pytest -q
python -m content_platform.cli project-audit
python scripts/validate_channel_rulebook.py
```

## License and Compliance

You are responsible for complying with each platform's rules and every asset license. This project does not grant rights to third-party media, music, accounts, or platform APIs.
