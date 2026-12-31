# AI Self-Media Studio — Product Vision, Requirements & Independent Audit Brief

**Repository:** `mage0535/ai-self-media-tools`  
**Baseline Commit:** `7708168` (`main`)  
**Date:** December 31, 2026  
**Purpose:** Give an independent senior reviewer full context on what this project is trying to achieve, what is currently built and verified, where the real structural gaps still are, and what architectural decisions need a fresh, brutally honest critique.

---

## 1. Product Purpose & Vision

AI Self-Media Studio is an automated, multi-platform content production pipeline built to help a solo creator / small team consistently publish high-trust, practical content across **11 social media accounts**:

- **4 Article / Image-Card Accounts:**
  - Juejin (`juejin`), Zhihu (`zhihu`), WeChat Official Account (`wechat`), Xiaohongshu (`xiaohongshu`, 3:4 HTML/CSS card carousels).
- **7 Video Accounts (Dynamic Compute Routing — NOT Account-Locked):**
  - Douyin AI (`douyin_ai`), Douyin Pet (`douyin_pet`), WeChat Channels / Shipinhao (`shipinhao`), Kuaishou (`kuaishou`), Bilibili 16:9 (`bilibili`), YouTube Shorts (`youtube_shorts`), TikTok (`tiktok`).

### Core Operating Principles
1. **Quality Gates Are Non-Negotiable:** Never lower review thresholds, disable OCR/visual checks, or silently pass unverified claims just to boost completion rates. Fix the underlying script, visual, or prompt defect instead.
2. **Human-Safe Publishing:** Default to **draft-box / manual-handoff delivery packages** (video + cover + paste card + SRT subtitles + script + Jianying draft). No fragile, unattended browser auto-posting that risks account bans.
3. **Content-Driven Compute Routing & Cost Discipline:** Whether a video uses **zero-GPU procedural/visual packaging** or **GPU-accelerated video generation (I2V / Wan 2.2)** MUST be decided dynamically by **`Platform + Niche/Track + Topic + Script Copy`** (bounded by budget and off-peak scheduling policy)—**never hardcoded to specific account names**. For example, a checklist or table-driven pet topic should run zero-GPU, while a physical-action or high-immersion story on any other video account should be eligible for GPU video when justified.
4. **Compliance & Provenance:** Enforce PII scrubbing, platform compliance, GB 45438-2025 AI content disclosure, commercial-free CJK fonts, and licensed BGM provenance (`sha256` + license metadata).

---

## 2. Core Creative & Technical Requirements

The creator's central creative requirement is **anti-template, content-driven variety**:

> **Every video and article must look, sound, and read like it was intentionally directed for its specific `Topic + Platform + Script Copy`—never like the same PowerPoint template with swapped colors.**

Specifically, all **9 creative dimensions** should work together as a cohesive **Director Preset** (not random independent dice rolls):
1. **Visual Style & Palette** (surface texture, color contrast, mood)
2. **Spatial Layout / Composition** (genuinely different screen structures—not one fixed 3-box vertical stack)
3. **Camera & Framing** (lens/angle cues for generated/live visuals and motion rhythm)
4. **Lighting & Atmosphere** (aligned with topic mood and platform identity)
5. **Motion & Transitions** (restrained: at most 1 primary visual motion beat per 3 seconds; clear visual progression between 25% and 72% timestamps)
6. **Script & Narrative Arc** (pain-point question, contrast/mistake fix, step checklist, myth-busting, deep breakdown, or calm scene observation)
7. **Communication Tone** (pragmatic peer, sharp pitfall alert, calm analyst, warm companion, punchy direct)
8. **Typography & Caption Style** (matched to the visual skin, safe-zone compliant across Douyin/XHS/Shipinhao/TikTok/Shorts, readable on mobile thumbnails)
9. **BGM Selection** (emotionally matched to the topic/copy, licensed, stereo-ducked, and rotated)

### Hard Anti-Repetition Requirement
- **7-Day Same-Platform Anti-Repetition (LRU):** Within the same account, consecutive deliverables over a 7-day rolling window must rotate across **spatial layout / visual skin**, **narrative arc**, **camera/transition pack**, and **BGM track ID**.
- **Article / Card Accounts:** WeChat articles and Xiaohongshu carousels already use multi-theme pools with content-based routing and 7-day rotation. Zero-GPU videos must reach the same level of genuine visual variety.

### Upstream Content Strategy, Same-Niche Intelligence & Copy/Keyword/Prompt Rules
The creative pipeline does not start at rendering—it must operate as a closed loop from **same-niche intelligence → topic selection → copy/keywords/prompts → rendering → performance feedback**:

1. **Same-Niche Viral Breakdown (Strict Niche Focus):**
   - Analyze viral / high-performing works **strictly within each account's own niche/track**—do **NOT** pull generic cross-niche trending noise or unrelated viral categories.
   - Extract reusable hook formulas, narrative arcs, audience pain points, visual pacing patterns, and comment-section questions (`viral_breakdown.py`, `hooks_library.json`, `trends.py`).
2. **Niche Heat & Automated Account Data (Zero Manual CSV Drag-and-Drop):**
   - Track same-niche heat trends and own-account performance metrics (completion rate, views, likes, saves, comments) through **hands-off automation** rather than forcing the creator to manually export and drag-and-drop CSV/Excel spreadsheets from creator portals.
   - Feed performance outcomes back into strategy and preset weights (`performance_aggregate.py`, `weekly_strategy.json`) to continuously prioritize what actually works per account.
3. **Topic Selection Rules (`topic_selection.py`, `trends.py`, `account_lane_gate.py`):**
   - Combine same-niche heat signals, viral pain points, evergreen pillars, and account lane compliance gates to generate primary + backup topics with 7-day topic/angle deduplication.
   - Topic selection must never hardcode an account to GPU-only or zero-GPU-only; compute mode is decided downstream from `Platform + Niche + Topic + Script Copy`.
4. **Copy, Keywords/Tags & Prompt Compilation Rules:**
   - **Copy (`gates.py`, `compliance.py`, `claim_ledger.py`):** Enforce Anti-Slop (no generic AI filler), plain language, factual provenance (no fabricated stats or unverified claims), tiered compliance rewriting with audit diffs, and dynamic communication tone matched to platform + topic.
   - **Keywords & 4+1 Distribution Metadata (`video_recipe.py`, `adaptive_packaging.py`):** Cohesively generate cover headline/subtitle, platform-optimized publish title, searchable/high-relevance keywords & hashtags, and a pinned first-comment engagement prompt—all safe-zone and compliance verified.
   - **Visual & Video Prompts (`prompt_compiler.py`, `director.py`, `poster.py`):** Enforce strict text-vs-background separation (text-free generated backgrounds), 10-dimension director visual schema, 9 lighting mutual-exclusion checks, 5 anti-waste camera motion rules, per-shot anti-drift constraints, and foreground subject grounding (no secondary context words hijacking the subject).

---

## 3. Current Verified State (`main` @ `7708168`)

### What Works and Is Verified
- **Test Baseline:** `1133 passed, 16 skipped, 0 failed` across `tests/studio/`, `tests/test_adaptive_template_plan.py`, and `tests/test_audit_7305cfc_fixes.py`.
- **Director Presets & 7-Day LRU Wired into Production (`7708168`):**
  - `content_platform/studio/recipes.py`: Added 6 `VISUAL_SKINS` (`editorial_magazine`, `dark_terminal`, `minimal_glass`, `blueprint_grid`, `pop_sticker`, `warm_journal`), 6 `CAPTION_THEMES`, 6 `NARRATIVE_ARCS`, 5 `TONE_STYLES`, 6 `LIGHTING_MOODS`, 5 `CAMERA_STYLES`, plus fail-open `load_recent_platform_history(config, platform, days=7)` scanning `deliveries/<platform>/*/receipt.json`.
  - `content_platform/studio/music.py`: Added `avoid_ids` LRU track rotation with graceful single-track fallback.
  - `content_platform/studio/cinema_render.py` & `cinema_review.py`: Strict allowlist validation in `validate_recipe` (preserving `TEMPLATES` and `bgm_mood` backward compatibility) and prop forwarding to Remotion.
  - `content_platform/studio/video.py`, `cinema_script.py`, `director.py`: Propagate director guidance (`narrative_arc`, `tone_style`, `lighting_mood`, `camera_style`) through PII/compliance gates into storyboarding and visual prompts.
- **Real Chromium + Live End-to-End Verification:**
  - All 6 `<Plate>` + `<Panel>` skins rendered cleanly in headless Chromium (`stddev` `21.3–107.2 >= 12`, 25% vs 72% dual-frame motion diff `4.065–7.023 >= 1.2`, min pairwise pixel diff `17.75`).
  - Live zero-GPU `douyin_ai` run (`dark_terminal` + `code_terminal`) passed all 14 QC & live visual review gates (`gate_score=100`, `acceptance.passed=true`) and immediately triggered 7-day LRU rotation to `minimal_glass` + `frosted_glass` + `step_checklist` on the next `resolve_recipe` call.

---

## 4. Verified Open Problems & Structural Gaps

Despite passing unit tests and live QC gates, code inspection and real visual review of delivered videos exposed **6 substantive problems** that need an honest architectural solution:

### P0 (Architectural Lock-In): GPU vs. Zero-GPU & Account Attributes Are Hardcoded by Account Name
- **Evidence in Code:**
  - `content_platform/studio/visual_sync.py:20-27`: `route(platform, choice)` hardcodes `if platform == "douyin_pet" or (platform == "kuaishou" and choice["archetype"] in {"postmortem", "reversal"}):` to use GPU/I2V, locking all 5 other video accounts (`douyin_ai`, `bilibili`, `shipinhao`, `youtube_shorts`, `tiktok`) permanently to `remotion_demo` (zero-GPU), and locking `douyin_pet` permanently to GPU.
  - `content_platform/studio/operations.py:276`: hardcodes `wan_accounts = platforms & {"douyin_pet", "kuaishou"}`.
  - Account attributes (niche/track, compute eligibility, visual persona, BGM mood, template ID) are scattered across hardcoded `if platform == "..."` branches in `playbooks.py`, `visual_sync.py`, `operations.py`, `video.py`, and `recipes.py`.
- **Why This Must Change:** Compute mode (`zero_gpu` vs. `gpu_video`) should be a **content-driven routing decision** based on `Platform + Niche/Track + Topic + Script Copy` (plus budget/off-peak guardrails), and account profiles should be **data-driven/configurable** rather than baked into scattered Python conditionals.

### P1 (Primary UX Blocker): `<Panel>` Reskinned Colors & Chrome, Not Actual Spatial Layout
- **Evidence:** Comparing the newly rendered `douyin_ai` (`dark_terminal`, dark navy background `RGB [15, 24, 47]`) against earlier `shipinhao` (`RGB [254, 241, 218]`) confirms the palette changed, **but the viewer still sees the exact same 3-tier vertical PowerPoint skeleton**:
  1. Top header + headline + anchor (`top: 96..260`)
  2. Middle `<Diagram>` (same stacked rectangular step boxes at `dx, dy`)
  3. Bottom `<Example>` (same `864×454` rectangular table at `ex, ey`)
  4. Bottom `<Karaoke>` caption band
- **Root Cause:** In `remotion_studio/index.jsx`, every zero-GPU explainer scene routes to `s.board?.route === "remotion_demo"` → `<Panel>`, which hard-codes the exact same 3-zone spatial geometry for all 6 skins.
- **Tension to Solve:** The visual review gate (`cinema_review.py` / `specific_visual`) strictly requires concrete, legible evidence on screen (steps + verifiable example values). Any new spatial layout must be **unmistakably different in composition** while still scoring `>= 0.85` on `specific_visual` and `>= 1.2` on 25%/72% dual-frame motion diff.

### P2 (Cover Gate Attrition): `poster.py` Subject Drift & Weak Thumbnail Contrast
- **Evidence:** Live `youtube_shorts` run (`How do you check power bank markings for domestic flights in China?`) passed storyboard (`100/100`), demonstrations, Edge-TTS, and 4-track BGM avoidance, then failed all 3 cover attempts (`7.25`, `7.50`, `7.50 < 8.0`, `integrity: 6`).
- **Reviewer Feedback (`cover.review.json`):**
  > *"Replace the oddly shaped toy plane with a clear power-bank photo. Keep the title hierarchy and matching example, but highlight 'Missing' so the key contrast reads at thumbnail size."*
- **Root Cause:**
  1. Image prompt generation let a secondary context word (`flights`) hijack the foreground subject into a distorted toy airplane instead of grounding the core physical object (`power bank`).
  2. Retry attempts did not forcefully inject the prior attempt's `advice` to ban the failed subject.
  3. Contrast/negation tokens (`Missing`, `Not stated`, `缺失`) inside the cover's example panel lack a high-contrast thumbnail-scale badge.

### P3 (Pre-Render Attrition): `stage=demonstrations` `ValueError` Drops Valid Topics
- **Evidence:** Live zero-GPU runs on `douyin_ai` (`AI 周报把同一件事算了两次，怎么查？`) and `youtube_shorts` (`Where can you see your missing phone's last location?`) passed LLM storyboarding cleanly, then aborted at `stage=demonstrations` with an opaque `demonstrations:ValueError` before reaching TTS or rendering.
- **Impact:** Causes silent batch drop-offs (e.g., 8/11 delivered instead of 11/11) and makes root-cause diagnosis slow because the structured failure sub-reason is collapsed into a generic `ValueError` label in the pack output.

### P4 (Parallel Architecture Drift): `video_recipe.py` vs `studio/recipes.py`
- **Evidence:** The repository now carries two separate recipe/template systems:
  1. `content_platform/video_recipe.py` + `content_platform/adaptive_packaging.py` + `config/video_effect_modules.json` (opt-in `adaptive_routing=True`, `AdaptiveBlocksLayer` only mounted on the non-demo `<Layout>` branch of `remotion_studio/index.jsx`).
  2. `content_platform/studio/recipes.py` + `cinema_render.py` + `<Panel>` (the actual production zero-GPU video path).
- **Risk:** Ongoing maintenance burden, duplicated concepts (`caption_theme`, `visual_skin`, `safe_zone`, 7-day rotation), and confusion over which layer owns production behavior.

### P5 (Batch Completion & Recovery UX)
- **Evidence:** Transient upstream errors (e.g., Cloudflare image errors, occasional HTTP 502s, cover rejections, or `demonstrations` failures) still require manual inspection or ad-hoc re-runs rather than structured, bounded self-recovery with clear per-account failure cards.

### P6 (Upstream Strategy & Rule Alignment Audit)
- **Audit Target:** Verify whether the existing implementations of same-niche viral breakdown (`viral_breakdown.py`), niche heat & strategy (`trends.py`, `topic_selection.py`, `performance_aggregate.py`), copy/keyword/4+1 metadata (`gates.py`, `compliance.py`, `claim_ledger.py`), and prompt compilation (`prompt_compiler.py`, `director.py`, `poster.py`) actually fulfill the rules above end-to-end in production—or if parts of them are disconnected, overly rigid, or still relying on manual/stubbed flows.

---

## 5. Proposed Direction (For Independent Challenge & Critique)

Our current draft plan—which we want Claude to critically evaluate, simplify, or improve—has three pillars:

1. **Replace `<Panel>`'s Single 3-Tier Skeleton with 5 Distinct Spatial Layout Archetypes** (all gate-safe and WCAG `>= 4.5:1`):
   - `chat_thread`: Left/right conversational chat bubbles (user prompt → AI reply → compact verification card) for AI workflow accounts (`douyin_ai`).
   - `evidence_hero`: Large centered `<Example>` matrix/comparison as the visual hero, with steps compressed into a sleek top/bottom progress pill bar.
   - `split_compare`: Bold top-vs-bottom or side-by-side mistake/fix contrast split with an inline evidence strip.
   - `vertical_timeline`: Left glowing rail with numbered nodes + borderless editorial typography on the right + slide-in evidence card.
   - `editorial_sheet`: Refined version of the classic structured sheet (used at most 1 out of 5 runs).
   - *(Optional exploration)*: Allowing safe stock/illustrated scene backgrounds + translucent glass overlay cards for zero-GPU videos where appropriate without tripping visual/OCR gates.
2. **Harden `poster.py` Subject Grounding & Retry Feedback Loop:**
   - Extract and lock the primary concrete physical subject in cover prompts; ban secondary scene words from becoming deformed foreground props; feed prior `advice` verbatim into retry prompts; add high-contrast callout pills for negation/missing tokens in cover examples.
3. **Surface Structured `demonstrations` Diagnostics & Consolidate the Two Recipe Layers:**
   - Preserve exact sub-reasons on `demonstrations` failures (and add bounded targeted repair before aborting), and decide on a clean long-term boundary (or consolidation) between `video_recipe.py` and `studio/recipes.py`.
