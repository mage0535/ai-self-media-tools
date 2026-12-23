# AI Self-Media Tools

[中文](README.md) | Current version: `2.0.0-studio`

AI Self-Media Tools is an **agent-neutral** multi-platform content operations toolkit (`Studio v2`). It provides a zero-cookie offline demo, a standalone **MCP Server (HTTP + Stdio proxy)** compatible with Hermes, OpenMausBot, Claude Desktop, and Cursor, read-only knowledge note ingestion, resilient public trend radar, **"1 Evidence Master Draft -> 4 Platform-Native Adaptations"**, enterprise PII redaction, GB 45438-2025 AI disclosure compliance, and strict draft-only / manual-handoff delivery.

This public repository contains source code, rules, example configuration, and helper scripts only. It does not include cookies, browser profiles, API keys, proxy nodes, account data, generated works, screenshots, logs, or databases.

## What's New in Studio v2 (Recommended Entry Point)

1. **Zero-Cookie 1-Minute Quickstart (`studio demo`)**: Generates a topic brief, Juejin/Zhihu/WeChat drafts (including pure inline-CSS HTML for WeChat draft box), `1080×1440` (3:4) Xiaohongshu carousel PNGs + 1-minute mobile copy-paste card, a 9:16 pet explainer video pack, and a 4-metric health digest completely offline.
2. **One Master Draft -> Four Native Adaptations**:
   - **Juejin**: architecture flow, configuration blocks, verifiable boundaries (draft-only).
   - **Zhihu**: bottom-line-up-front conclusion, trade-off matrix table, scope limits (draft-only).
   - **WeChat Official Account**: mobile-friendly storytelling + inline-styled rich HTML + optional anonymized **Enterprise Admin SOP / Prompt / Checklist** templates.
   - **Xiaohongshu / RedNote (Hard-Locked `manual-handoff`)**: code-level policy guard (`PolicyViolationError` if automated publish is ever attempted); outputs 3:4 PNG cards and `发布粘贴卡.md` with 3 `<=20`-char titles, tags, and an explicit AI-disclosure reminder.
3. **Executable Safety & Quality Gates (`content_platform/studio/gates.py`)**:
   - `EnterprisePIIGate`: blocks or redacts phone numbers, IDs, emails, RFC1918/Tailscale IPs, secrets/tokens, internal paths, and custom host-local blocklist terms (`STUDIO_PII_BLOCKLIST_FILE`).
   - `AntiSlopGate`: rejects hollow AI clichés and enforces concrete numbers, source links, or verifiable checks.
   - `AIComplianceGate` (GB 45438-2025): appends platform-specific explicit disclosures and preserves implicit metadata (`-map_metadata 0` in FFmpeg, PNG `tEXt` chunks; rejects `-map_metadata -1`).
   - `PetSafetyGate` + Virtual Pet IP Short-Video Pipeline: fixed virtual pet anchors + royalty-free stock / AI visual specs + `edge-tts` + OpenCV/PySceneDetect QC pre-screen + veterinary disclaimer enforcement.
4. **Read-Only KMM Flywheel & 4-Metric Health Digest**: enforces source-level read-only guards (`assert_not_in_kmm_dir`) on personal notes, tracks SQLite FinOps/performance metrics, and summarizes 24h drafts, ready XHS packs, active blockers, and `<7d` cookie warnings.

### Studio v2 Quickstart (Zero Cookies Required)

```bash
git clone https://github.com/mage0535/ai-self-media-tools.git
cd ai-self-media-tools
python -m pip install Pillow requests

# 1. Run end-to-end offline demo
python -m content_platform.cli studio demo --output ./studio_demo_out --no-video

# 2. Run Studio v2 unit tests
python -m unittest discover -s tests/studio -v

# 3. Check & redact PII + AI compliance on any markdown draft
python -m content_platform.cli studio check-gates --platform wechat --file draft.md --redact
```

### Standalone MCP Server & Stdio Proxy

```bash
export STUDIO_WORKSPACE=./my_studio_workspace
export STUDIO_AUTH_TOKEN="replace-with-local-random-token"
python -m content_platform.cli studio serve
```

Connect from Claude Desktop, Cursor, Hermes, or any MCP client (`studio_scan_topics`, `studio_generate_bundle`, `studio_push_draft`, `studio_check_gates`, `studio_health_digest`, `studio_record_metrics`, `studio_build_video_pack`):

```json
{
  "mcpServers": {
    "media-studio": {
      "command": "python3",
      "args": ["-u", "scripts/media_studio_mcp_proxy.py"],
      "env": {
        "STUDIO_SERVICE_URL": "http://127.0.0.1:18862",
        "STUDIO_AUTH_TOKEN": "replace-with-local-random-token",
        "NO_PROXY": "127.0.0.1,localhost,::1"
      }
    }
  }
}
```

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
7. Draft or handoff: platform draft, scheduled post, postcheck, or manual publishing package.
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
| Kuaishou | Automated upload + postcheck | Knowledge-card videos, real-material shorts, microcases |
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

## Hermes / Agent Usage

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
