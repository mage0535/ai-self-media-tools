# AI Self-Media Tools · Studio v2 → v3.0.0 Continuous Development & Handover Guide (English)

[中文版本](CONTINUOUS_DEVELOPMENT_STUDIO.zh.md) · [Documentation Index](index.md) · [Legacy Dev Log (v1.x)](CONTINUOUS_DEVELOPMENT.md) · [Main README](../README.en.md)

> **Current Public Mainline:** `3.0.0-studio` (Git commit `8be7dfd`, branch `main`)  
> **Core Package Location:** `content_platform/studio/` (`21` Python modules, `4,986` LOC), `content_platform/video_qc_prescreen.py` (`269` LOC), `scripts/media_studio_mcp_proxy.py` (`75` LOC), plus `10` test files (`25` unit tests) under `tests/studio/`.  
> **Public Repo Hygiene (SEC1):** Never commit internal filesystem paths, server host aliases, private/public host IPs, cookies, API keys, or confidential customer identifiers into this public repository. All configuration examples below use safe placeholders.

---

## 1. Initial Development Goals & Context

Before Studio v2, the codebase accumulated numerous host-coupled automation scripts under root `content_platform/` and `scripts/`. To make the toolkit maintainable by multiple engineers and portable across AI agent runtimes, five initial design goals were established:

1. **Agent-Neutral Decoupling:** Isolate the media workflow inside a clean, self-contained `content_platform/studio/` package served by an authenticated localhost HTTP/MCP daemon (`http_service.py`) and a zero-dependency 75-line Stdio proxy (`scripts/media_studio_mcp_proxy.py`), compatible with Claude Desktop, Cursor, Hermes, OpenMausBot, or CLI usage.
2. **Zero-Cookie 1-Minute Onboarding:** Allow any developer to clone the repo and run end-to-end offline tests and `studio demo` with zero cookies, proxies, or API keys.
3. **Evidence Grounding & Anti-Slop Quality:** Eliminate four systemic defects observed in earlier pipelines: (a) YAML frontmatter (`title:`, `category:`) leaking into drafted articles, (b) mid-word English truncation on mobile titles, (c) empty AI clichés and fabricated numbers, and (d) frozen static slideshow videos or stripped AI disclosure metadata.
4. **Non-Negotiable Safety & Policy Guardrails:**
   - Hard-lock Xiaohongshu to `XIAOHONGSHU_PUBLISH_MODE = "manual-handoff"` (auto-publish raises `PolicyViolationError`).
   - Strictly restrict Juejin, Zhihu, and WeChat publishers to **Draft-Only** / local packet output.
   - Enforce read-only isolation on personal Obsidian study notes (`assert_not_in_kmm_dir`).
   - Enforce **GB 45438-2025** compliance: explicit platform disclosures plus preserved PNG `tEXt` chunks and FFmpeg `-map_metadata 0`.
5. **v3.0.0 Performance, Footprint & Security Hardening:** Consolidate duplicated browser/HTTP/font/FFmpeg/atomic-I/O code paths, fix cross-thread Chromium hazards, parallelize independent LLM & export stages, unify single-pass FFmpeg + single-pass OpenCV/RapidOCR QC, and close security/reliability edge cases at top engineering quality.

---

## 2. Architecture & Design Plan

Studio uses a five-layer decoupled architecture: **Shared Runtime & Security Layer → Pooled Media Worker Layer → Domain Pipelines → Executable Gates → MCP/CLI Protocol Surface**.

```mermaid
flowchart LR
    U[Host Agent / CLI] -->|Stdio MCP Proxy 300s| HTTP[http_service.py<br/>Bearer + Persistent WAL Ledger]
    HTTP --> MCP[mcp_server.py · 10 Tools]
    MCP --> SRC[sources.py<br/>Read-only Notes + 8-Way TTL Radar]
    MCP --> CMP[composer.py<br/>Stage1 -> Stage2∥Excalidraw -> Gates]
    CMP --> GATE[gates.py<br/>PII / AntiSlop / Ads / GB45438 / Pet]
    CMP -->|3-Way Parallel| OUT1[publishers.py + cards.py<br/>Pooled BrowserWorker + rclone]
    CMP -->|Parallel Export| OUT2[garden.py<br/>GEO JSON-LD + Checklist Kit]
    CMP -->|Parallel Audio| OUT3[podcast.py<br/>Concurrent edge-tts + loudnorm]
    MCP --> VID[video.py + jianying.py<br/>Single-Pass FFmpeg + JianYing + Single-Pass QC]
```

### 2.1 Five Executable Gates (`gates.py`)

| Gate | Coverage | Enforcement Behavior |
| --- | --- | --- |
| `EnterprisePIIGate` | Phone numbers, national IDs, emails, private IPv4 ranges, API keys/tokens, internal server paths, host aliases, contract figures, plus host-local `STUDIO_PII_BLOCKLIST_FILE` | Blocks (`passed=False`) or redacts deterministically before LLM calls and publishing |
| `AntiSlopGate` | Minimum length, AI clichés, YAML frontmatter leaks, mid-word truncation (`ESP3…`), excessive bold formatting, low sentence-length variance, and **concrete verifiable evidence** | Blocking failures trigger LLM Critique-Refine pass 2 |
| `PlatformComplianceGate` | Advertising-law absolutes and hard-funnel triggers (QR codes, private messaging prompts) | Blocks draft submission |
| `AIComplianceGate` | Appends platform-tailored GB 45438-2025 disclosures; inspects PNG `tEXt`/`iTXt` and FFmpeg/ffprobe tags; rejects `-map_metadata -1` | Fails compliance check if missing |
| `PetSafetyGate` | Active for `douyin_pet`: rejects unsafe toxic food/OTC human-drug claims and cure guarantees; ensures non-diagnostic vet disclaimer | Blocks unsafe scripts immediately |

### 2.2 Standardized 10-Tool MCP Interface (`mcp_server.py`)

1. `studio_scan_topics`: Read-only knowledge scan + concurrent public trend/痛点 aggregation + 30-day engagement weights (`cache_hit` TTL support).
2. `studio_generate_bundle`: Master draft → 4 platform adaptations + Excalidraw diagram + parallel Xiaohongshu carousel PNGs, Digital Garden GEO page, and dual-host Podcast.
3. `studio_push_draft`: Draft-box delivery (Juejin API + ImageX, Zhihu Playwright, WeChat proxy/relay) or manual-handoff Xiaohongshu pack + `rclone` sync.
4. `studio_check_gates`: Standalone text audit and PII redaction.
5. `studio_health_digest`: 4-metric health digest distinguishing remote drafts vs local packets, ready XHS packs, active blockers, and `<7d` cookie warnings.
6. `studio_record_metrics`: Deduplicated SQLite `UPSERT` storage and listing per `(platform, title)`.
7. `studio_sync_metrics`: Idempotent external analytics import updating pillar weights.
8. `studio_build_video_pack`: Virtual Pet IP character sheet + optional stock B-roll + concurrent `edge-tts` + single-pass FFmpeg + JianYing 3-track draft + single-pass OpenCV/RapidOCR QC.
9. `studio_build_podcast`: Dual-host dialogue script + `loudnorm` normalized MP3.
10. `studio_export_garden`: Quartz/Astro page with Schema.org `TechArticle` JSON-LD, checklist kit, and English thread summary.

---

## 3. Implemented Milestones & Version Timeline

| Release | Git Commit | Summary | Status |
| --- | --- | --- | --- |
| **Studio v2.0.0** | `2ab076b` → `8df5115` | Created 12-module `content_platform/studio/` + `video_qc_prescreen.py`, 7-tool MCP, offline `studio demo`, Playwright cards, read-only `rclone` bounds, 12 unit tests, CI | Completed |
| **Studio v2.3.0** | `4f7530d` | Added multi-model `llm.py` (`Responses` SSE + 60s breaker), Excalidraw `diagrams.py`, `garden.py`, `podcast.py`, `jianying.py`, 10 MCP tools, live draft publishers | Completed |
| **Studio v2.3.1** | `fbc041f` → `134521f` | Two-stage LLM split avoiding 8192 truncation, full-duration linear `zoompan` reducing `frozen_ratio` from `0.875` to `0.0`, fixed `cards.py` inline formatting regex import | Completed |
| **Studio v3.0.0** | **`8be7dfd`** | **Full Performance, Consolidation & Security Overhaul**: `runtime.py` & `media.py` shared core, pooled `BrowserWorker`, DAG parallelism, single-pass FFmpeg & CV QC, WAL/SSRF/path hardening, 25/25 unit tests, 100% OCR review, live benchmarks | **Current Mainline · Deployed & Verified** |

---

## 4. Detailed Work Completed (Module Inventory, Benchmarks & Bug Fixes)

### 4.1 Module Inventory & Measured Line Counts

Studio v3.0.0 reduced `content_platform/studio/*.py` from **`6,443` lines to `4,986` lines** (`-1,457` lines / **`-22.6%`**) across `21` modules while preserving 100% of public APIs and test compatibility; total LOC including `content_platform/video_qc_prescreen.py` (`269`) and `scripts/media_studio_mcp_proxy.py` (`75`) dropped from **`6,808` to `5,330` lines**.

| File | LOC | Responsibility in Studio v3.0.0 |
| --- | --- | --- |
| `content_platform/studio/__init__.py` | 42 | Public package exports and `__version__ = "3.0.0"` |
| `content_platform/studio/runtime.py` | 219 | **New in v3**: `assert_public_http_url` SSRF check, `http_fetch` (with query-string redaction on `HTTPError` & clean handle closing), `assert_in_workspace`, `load_bundle_manifest`, `dir_lock`, `atomic_write_*`, `extract_json_object`, `slugify` |
| `content_platform/studio/media.py` | 310 | **New in v3**: Single-thread pooled Playwright `BrowserWorker` (`180s` idle close + auto-reset), `render_html_batch`, cached CJK font lookup, PNG `tEXt` metadata helper, concurrent `edge-tts` (`Semaphore(4)` + `asyncio.to_thread(probe_duration)`) |
| `content_platform/studio/config.py` | 241 | `StudioConfig`, env parsing (adds `STUDIO_COOKIE_STATUS_FILE`), read-only KMM & manual-handoff invariants |
| `content_platform/studio/gates.py` | 407 | All 5 compliance/safety gates; tightened `_EVIDENCE_PATTERNS` supporting Xiaohongshu keycap steps (`1️⃣`) & named official doc citations while rejecting vague filler |
| `content_platform/studio/ledger.py` | 464 | SQLite WAL + secondary indexes, unique `(platform, title)` `UPSERT` metrics dedup, optional persistent connection (`close()`), zero-subprocess read-only cookie status parsing |
| `content_platform/studio/llm.py` | 202 | Multi-endpoint client built over `runtime.http_fetch(..., allow_loopback=True)` + SSE error handling + 60s breaker |
| `content_platform/studio/sources.py` | 413 | Read-only KMM scanner, 8-thread concurrent trend aggregation, 10m TTL cache (`clear_trend_cache`), per-item HN error isolation |
| `content_platform/studio/templates.py` | 193 | Voice profile loader, strict-budget word-boundary `smart_xhs_title()`, admin SOP templates, palette-driven WeChat inline HTML + GFM alerts |
| `content_platform/studio/diagrams.py` | 121 | Excalidraw sketchy SVG + pooled `render_html_batch` 2x PNG export |
| `content_platform/studio/cards.py` | 234 | CSS-variable 4-theme × 5-layout XHS card engine using single pooled `render_html_batch` + atomic writes |
| `content_platform/studio/composer.py` | 312 | Concurrent Stage-2 LLM rewrite + Excalidraw rendering; Critique-Refine round 0 now validates all 4 long-form drafts plus Xiaohongshu body/titles |
| `content_platform/studio/publishers.py` | 313 | Workspace-validated Juejin/Zhihu/WeChat draft publishers (`run_in_browser` Playwright safety, unified `_finish` ledger logging) + hard-locked XHS pack delivery |
| `content_platform/studio/video.py` | 373 | Pet IP sheet, royalty-free stock download via `http_fetch`, concurrent TTS, **single-pass `ffmpeg -filter_complex`** (eliminates intermediate `_clip_*.mp4` encodes), JianYing integration, QC invocation |
| `content_platform/studio/jianying.py` | 105 | Pure-Python JianYing Pro multi-track `draft_content.json` + `draft_meta_info.json` exporter |
| `content_platform/studio/podcast.py` | 99 | Workspace-safe bundle loader + concurrent `loudnorm` `edge-tts` MP3 synthesis (offline fallback passes `AntiSlopGate`) |
| `content_platform/studio/garden.py` | 125 | Quartz/Astro GEO markdown exporter with Schema.org `TechArticle` JSON-LD, checklist kit, and English thread |
| `content_platform/studio/sync.py` | 94 | Scoped `rclone copy` + `lsjson` verification checking exact completeness against local file/directory names (`missing_files == []`) |
| `content_platform/studio/mcp_server.py` | 329 | `SERVER_INFO` `3.0.0`, 10-tool dispatch, 3-way parallel post-bundle execution (`xiaohongshu` / `garden` / `podcast`), persistent ledger in stdio mode |
| `content_platform/studio/http_service.py` | 165 | Authenticated HTTP + `/mcp` service reusing one persistent `StudioLedger`; custom `_StudioHTTPServer.server_close()` ensures clean ledger & browser shutdown |
| `content_platform/studio/cli.py` | 225 | Unified CLI entrypoints and zero-cookie offline `run_demo` |
| `content_platform/video_qc_prescreen.py` | 269 | **Single-pass OpenCV** sampled grayscale shot-cut detector + freeze/black-frame check + RapidOCR (`opencv-singlepass+rapidocr`), removing redundant second full-video `scenedetect` pass |
| `scripts/media_studio_mcp_proxy.py` | 75 | Pure-stdlib MCP stdio-to-HTTP proxy with default `STUDIO_PROXY_TIMEOUT` increased `180s -> 300s` |

Unit test suite in `tests/studio/` covers `25` tests across `9` test modules (`test_cards_and_publishers.py`, `test_diagrams_and_garden.py`, `test_gates.py`, `test_jianying_and_podcast.py`, `test_ledger_and_mcp.py`, `test_llm_and_critique.py`, `test_sources_and_composer.py`, `test_v3_security_perf.py`, `test_video_factory.py`).

### 4.2 Security, Concurrency & Reliability Defects Fixed

1. **Cross-Thread Playwright Elimination:** Consolidated ad-hoc `sync_playwright().start()` calls into a single dedicated daemon `BrowserWorker`, preventing OOM spikes and greenlet thread-affinity crashes under `ThreadingHTTPServer`.
2. **Removed Arbitrary Cookie Shell Subprocess Execution:** Deprecated `subprocess.run(shlex.split(cookie_health_cmd))` in `ledger.py`; reads `STUDIO_COOKIE_STATUS_FILE` directly (with safe `cat <path>` compatibility only).
3. **Workspace Escape & SSRF Guards:** Enforced `assert_in_workspace` across all bundle loaders/writers (`cards.py`, `composer.py`, `publishers.py`, `garden.py`, `podcast.py`) and `assert_public_http_url` on RSS/relay/stock fetches (plus query-string stripping in raised `HTTPError` URLs to prevent credential leakage).
4. **Rclone Incomplete Sync Blindspot:** Updated `sync.py` so `synced=True` only when every expected local entry is confirmed in remote `rclone lsjson` (`missing_files == []`).
5. **SQLite Deduplication & Handle Lifecycle:** Added unique `(platform, title)` index with `UPSERT` in `ledger.py`, thread-safe persistent connection closing in `_StudioHTTPServer.server_close()`, and query-level indexing.
6. **Async Loop Blocking, ResourceWarning & Title Truncation:** Offloaded blocking `probe_duration` inside `edge-tts` coroutines via `asyncio.to_thread`, closed synthesized `HTTPError` wrappers to silence Python 3.14 `ResourceWarning`, fixed `smart_xhs_title` budget math so suffixes never clip, and ensured offline podcast fallback passes `AntiSlopGate`.

### 4.3 Verified Reviews & Live Production Benchmarks

- **Code Review & Unit Tests:**
  - Open Code Review delegation (`ocr delegate`): **`23/23` modified/new `.py` files reviewed (`100%` coverage, `0` skipped)**; fixed 5 concurrency/security/gate defects surfaced during review; `SEC1` diff check clean.
  - Unit tests: **`25/25 OK`** on local dev environment (`4.345s`) and **`25/25 OK`** inside the production runtime venv (`5.892s`), zero warnings; offline `studio demo --no-video` passed all gates.
- **Measured Timings (v2.3.1 → v3.0.0 on Dedicated Linux Production Host):**
  - `studio_scan_topics` (20 knowledge notes + live feeds): cold **`5.054s`** → cached **`0.019s`** (**266× speedup**).
  - `studio_generate_bundle` (live LLM 2-stage + parallel Excalidraw Playwright + parallel 5x Playwright `1080x1440` cards + Garden + dual-host `edge-tts` MP3): **`26.737s` total** (LLM calls **`15.70s`** vs `53.63s` in v2.3.1 — **3.4× faster**; visual card typography & layout manually inspected and verified clean).
  - `studio_build_video_pack` + single-pass QC: **`13.215s` total** (`single_pass_filter_complex`, `27.917s` `2,260,427B` MP4, `metadata_ok: true`, JianYing 3 tracks; single-pass QC **`6.276s`** vs `7.017s`, `frozen_ratio: 0.0`, `ocr_avg_conf: 0.9793`, `warnings: []`).
  - `studio_health_digest`: **`0.001s`** via zero-subprocess status file read.

---

## 5. Future Roadmap & Engineering Recommendations

### P0 (Near-Term High Value)
1. **Multi-Account Draft Adapters & Automated Analytics Feedback:** Support named multi-account profiles in `publishers.py` and wire periodic analytics collectors into `studio_sync_metrics` to keep 30-day pillar weights current.
2. **WeChat Draft IP Allowlist / Relay Starter:** Provide a signed minimal relay template for dynamic-IP hosts hitting WeChat Official Account IP allowlist restrictions (`errcode: 40164`).
3. **Adaptive Shot-Cut Calibration (`video_qc_prescreen.py`):** Tune shot-cut detection thresholds for same-background animated template cards vs heterogeneous stock B-roll cuts while keeping freeze detection strict.

### P1 (Medium-Term Enhancements)
4. **Pluggable `VideoAssetProvider`:** Abstract royalty-free stock and AI visual asset providers behind one interface integrated with fixed Pet IP reference sheets.
5. **SQLite FTS5 / Semantic Topic Deduplication:** Check candidate topics against past `studio_jobs` using local FTS5 similarity before composing.
6. **Automated Playwright Card Visual Regression Tests:** Add CI checks verifying bounding boxes and text non-overflow across all 4 card themes and 5 layouts.

### P2 (Long-Term Maintainability)
7. **Legacy Script Consolidation:** Gradually retire or migrate pre-v2 scripts outside `content_platform/studio/` into Studio modules covered by `tests/studio/`.
8. **HTTP Service Observability:** Emit structured JSON access/latency logs and per-tool error counters from `http_service.py`.
9. **Cross-OS CI Matrix:** Expand GitHub Actions to run full tests on Linux and Windows (including Playwright container smoke checks).

---

## 6. Operational Guardrails & Onboarding Checklist

### 6.1 Non-Negotiable Rules
- Never configure any write path inside the read-only Obsidian study notes tree (`STUDIO_KMM_NOTES_DIR`).
- Never relax `AntiSlopGate`, `EnterprisePIIGate`, `PlatformComplianceGate`, `AIComplianceGate`, or `PetSafetyGate` thresholds to force failing drafts through.
- Never commit live cookies, tokens, internal host paths, or IP addresses into `ai-self-media-tools` (`SEC1`).

### 6.2 Core Environment Variables Quick Reference

| Variable | Default / Placeholder | Purpose |
| --- | --- | --- |
| `STUDIO_WORKSPACE` | `~/.local/share/ai-self-media-studio` | Studio output root (`01-候选选题` .. `05-数字花园与模板库`, `studio_ledger.db`) |
| `STUDIO_KMM_NOTES_DIR` | `/path/to/readonly_notes` | Optional read-only Markdown knowledge base |
| `STUDIO_PII_BLOCKLIST_FILE` | `/path/to/pii_blocklist.txt` | Line-separated host-private terms to redact |
| `STUDIO_COOKIE_STATUS_FILE` | `/path/to/cookie-health/status.json` | Recommended read-only cookie expiry JSON (`<7d` warning threshold) |
| `STUDIO_AUTH_TOKEN_FILE` | `/path/to/token` | Bearer token file for `http_service.py` (`/mcp` & `/v1/tools/*`) |
| `STUDIO_LLM_ENABLED` | `1` / `true` | Enable LLM composition & Critique-Refine loop |
| `STUDIO_LLM_BASE_URL` / `STUDIO_LLM_API_KEY` / `STUDIO_LLM_MODEL` | `https://api.example.com/v1` / placeholder | Primary LLM provider; optional `STUDIO_LLM_FALLBACKS` JSON chain |
| `STUDIO_RCLONE_REMOTE` | `onedrive:Obsidian/自媒体工坊` | Scoped remote base for `sync.py` |
| `STUDIO_PROXY_TIMEOUT` | `300` | Request timeout (seconds) for `scripts/media_studio_mcp_proxy.py` |

### 6.3 1-Minute Verification Commands

```bash
# 1. Run full unit tests (25 tests, zero cookies or network needed)
python3 -m unittest discover -s tests/studio -v

# 2. Run zero-cookie end-to-end offline demo
python3 -m content_platform.cli studio demo --output /tmp/studio-demo --no-video

# 3. Start authenticated localhost HTTP / MCP server
python3 -m content_platform.cli studio serve
```

> **Fail-Open Behavior:** Missing optional packages (`playwright`, `Pillow`, `edge-tts`, `ffmpeg`, `cv2`, `rapidocr_onnxruntime`) never crash Studio APIs; affected stages gracefully degrade (stdlib PNG cards, silent WAV fallback, or skipped render/QC) and surface explicit `degraded_reason` / `reason` fields.
