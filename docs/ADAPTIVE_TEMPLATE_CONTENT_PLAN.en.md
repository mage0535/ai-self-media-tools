# Adaptive Template & Programmatic Packaging Architecture

[中文版](ADAPTIVE_TEMPLATE_CONTENT_PLAN.md) · [Docs Index](index.md) · [Changelog](../CHANGELOG.md)

> **Status: experimental, opt-in, not enabled in production.** Implemented in `948a0ff`, corrected after the pre-`v1.2.0` audit. Verified offline only. No Chromium pixel check has been recorded yet.

### What is and is not connected

- `build_visual_recipe` returns the same recipe as `v1.1.1` unless the caller passes `adaptive_routing=True` or sets it on the plan. An explicit `template_family` always wins.
- The production planner (`content_platform/video_toolchain.py`) always sets `template_family`, so production videos do not use the router.
- `video_toolchain_runner.py` does not render the Remotion blocks listed in an adaptive recipe. They appear only when a caller passes `adaptive_blocks` to the Studio `render(...)`.
- The director, camera and acting checks in `prompt_compiler.py`, plus `visual_qa.py` and `editorial_v2.py`, are called only by tests. `compile_shot_prompts` does not run the v1.1 camera checks.
- Nothing in production supplies `recent_templates`, `performance_weights` or `adaptive_blocks`, and nothing calls `adaptive_packaging.py`. The production 7-day check is still the recipe reuse gate in `video_toolchain_runner.py`.

Connecting any of these changes real output and needs its own acceptance pass (`v1.3+`).

## 1. Design Philosophy & Non-Negotiables

This upgrade moves the content pipeline away from rigid template lock-in toward **content-driven, restraint-first programmatic packaging** across short-form video, 3:4 image carousels, and long-form articles:

1. **No Single-Template Lock-In:** Every piece of content is dynamically routed across **15 equal open exemplars** (12 short-video styles, including 4 local-store ones, + 3 article/card styles) using soft multi-feature scoring on `title + script + prompt + visual_assets`, platform affinity, bounded performance feedback, and **least-recently-used rotation**: an unused exemplar always outranks one in the supplied 7-day history (oldest first), and once all were used the oldest is chosen. A high-contrast comparison/CTA format is just one of 15 peers—never a hardcoded default.
2. **Restraint-First Visual Discipline:**
   - At most **1 primary visual motion per 3 seconds**.
   - **Strict text/media separation:** Text is never baked into base images or generated video frames; overlays are composited programmatically.
   - **Color cap:** At most **3 colors per card** (background, ink, single accent).
   - **Subtle micro-SFX:** Royalty-free cues at `-16..-12 dB`, spaced `>= 3.0s`, guaranteed to preserve the speech clock (`preserves_speech_clock: true`).
3. **100% Commercial-Safe CJK Fonts:** Enforced whitelist (`Noto Sans CJK SC`, `Noto Serif CJK SC`, `Smiley Sans`, `Alibaba PuHuiTi 3.0`, `ZCOOL QingKe HuangYou`, plus Source Han fallbacks).
4. **Platform UI & Official AI Badge Safe Zones:** Dedicated normalized safe-zone geometry for Douyin (top 8%, right 16%, bottom 22%, bottom-left AI badge), Xiaohongshu (top 12% / top AI banner, right 14%, bottom 33%), and WeChat Channels / Shipinhao (top 10%, right 16%, bottom 24%, top-right AI badge). Other platforms have no recorded geometry and fail the check. These figures have not been verified against the platforms' current UI.
5. **Single-Source Multi-Format Derivation:** One verified `claim_ledger` drives consistent short-video recipes, 3:4 Xiaohongshu carousels, and WeChat PREP long-form Markdown articles. Every published row needs a source, and both the carousel and the article are audited again after rendering.
6. **Elastic A/B Visual Asset Routing:** When routing is enabled, suggests `pure_programmatic` (¥0 GPU default for knowledge/listicle content), `hybrid_still_to_video` (multi-scene visual proofs), or `real_broll_first` (when real verified clips/assignments are supplied).

---

## 2. Implementation Map

| Area | File | What Was Added / Changed |
| --- | --- | --- |
| Registry & Policy | `config/video_effect_modules.json` | Upgraded to `video_effect_modules_v2` (preserving all 6 legacy `template_families` and 15 modules); added `restraint_policy`, `commercial_fonts`, `platform_safe_zones`, modular capabilities, and 15 equal `adaptive_exemplars`. |
| Hook Framework | `config/hooks_library.json`, `content_platform/hooks_loader.py` | Added version-tracked `Hook-Retain-Reward` meta-framework (25-char sentence cap), 5 psychological hooks, fortune-cookie endings, and comment starters; `_merge_adaptive_hook_sections` auto-merges these into older runtime `data/hooks_library.json` files. |
| Adaptive Router & Gates | `content_platform/video_recipe.py` | Added `select_adaptive_exemplar`, `validate_safe_zone`, `validate_commercial_font`, `plan_micro_sfx`, and registry caching keyed on file mtime and size; available through `build_visual_recipe(adaptive_routing=True)`. |
| Remotion Blocks | `remotion_studio/index.jsx` | Added `COMMERCIAL_FONT_STACK` and 6 modular blocks (`ThreeTierPosterFrame`, `BubbleBarrage`, `NumberedPipCompare`, `SplitViewCard`, `LandmarkBadge`, `CommentCtaBar`) mounted via `AdaptiveBlocksLayer` only when `props.adaptive_blocks` is supplied (zero impact on existing Studio renders). Safe-zone geometry arrives in `props.safe_zone`. |
| Studio Render Wiring | `content_platform/studio/cinema_render.py` | Added optional keyword-only `adaptive_blocks=None` to `render(...)` (also falls back to `recipe["adaptive_blocks"]`) to forward blocks and the registry's safe zone into Remotion `props.json`. Accounts without geometry are rejected. |
| Article / Card Packaging | `content_platform/adaptive_packaging.py` | Implemented `render_xhs_carousel` (4 skins, 4–6 pages, upper-bound text height checked against the safe zone on every page), `render_whiteboard_infographic` (distinct SVG layouts for `flow`, `matrix`, `cycle`, and `before_after`), `build_wechat_prep_article` (PREP Markdown), and `derive_cross_format_bundle` (`claim_ledger`-enforced multi-format derivation). |
| Feedback Aggregation | `content_platform/performance_aggregate.py` | Added `by_creative_key` aggregating `(template_id, hook_type, asset_mode, platform)` with bounded `feedback_weight` (`0.90..1.30`), neutral below 5 completion samples. `completion_rate` is 0–1 unless `completion_rate_unit` is `percent`. |
| Editorial v2 (Stage 1) | `content_platform/editorial_v2.py` | Stdlib-only `score_hook`, `verify_closure`, and `salvage_json` helpers. |
| Viral Attribution (Stage 1) | `content_platform/viral_breakdown.py` | Added 4-way parallel attribution (`not_because_but_because`) extractor & template builder. |
| Tiered Compliance & Risk (Stage 2) | `content_platform/compliance.py`, `content_platform/risk.py` | Upgraded to `high`/`medium`/`low` risk tiers with automatic compliant rewrite (including medical efficacy hints) and structured `audit_diff` trail while preserving existing `.evaluate()` keys. Detection sees through full-width, zero-width and same-line spacing tricks. The rewrite is a suggestion that production does not use. |
| Visual & Sample-First QA (Stage 2) | `content_platform/visual_qa.py` | Switch-Point Visual QA gate (face occlusion, text overflow, blank frame, first frame) over caller-supplied measurements: it does not capture frames, and missing or malformed evidence fails. `validate_audio_mix_levels` (voice required, at least 6 dB above BGM), BGM chorus 25%-30% ducking planner, and `run_sample_first_gate`. |
| Prompt Compiler (Stage 3) | `content_platform/prompt_compiler.py` | 10-Dim Director Visual Schema, 9 Lighting Mutual-Exclusion validators, 5 AI Camera Anti-Waste rules, per-shot anti-drift compiler, and layered asset planner (`real_footage + remotion_diagram`, Ken Burns low-frequency fallback only). v1.1 adds the acting audit, 4-beat timeline and camera guardrails; see section 7. Also `surreal_metaphor_miniature` (`49f8a25`) and `halftone_dot_matrix` (`5a8cd78`) text-free background presets. |
| Packaging & Publish Kit (Stage 3) | `content_platform/adaptive_packaging.py` | Added `render_wechat_image_post` (小绿书), `build_fact_check_highlights`, `export_publish_kit` (draft-box semi-auto), loose `autoclip_mcp_command` (`uvx autoclip-mcp`, zero hard dependency), and `render_diptych_editorial_cover` (`5a8cd78`; embedded PNG/JPEG/WebP data URIs only). |
| Clay Motion Remake | `content_platform/video_recipe.py` | Opt-in `clay_motion_remake` contract (`02030bf`, `f3601e6`). It validates metadata only; no renderer reads it. See section 7. |
| Card Skins | `content_platform/studio/cards.py` | Cover title accents (`49f8a25`, offline previews only) and the `crt_phosphor` skin (`5a8cd78`). Default rotation covers the 16 standard skins; `crt_phosphor` needs an explicit theme name or `include_opt_in=True`. |
| Feedback & A/B Analysis (Stage 3) | `content_platform/performance_aggregate.py` | Added `summarize_comment_feedback_to_topics` and `compare_same_account_ab` (same-account viral vs non-viral cover/copy comparison). |
| Offline Test Suites | `tests/test_adaptive_template_plan.py`, `tests/test_adaptive_plan_stage1.py`, `tests/test_adaptive_plan_stage2.py`, `tests/test_adaptive_plan_stage3.py`, `tests/fixtures/routing_prompts.json` | Covers Stage 1–3 routing (including 4 local-store exemplars & RIA-TV++ fields), 4+1 metadata, 3D variants, schema validators, tiered compliance, Remotion `fitted()`/CJK wrap/cue hardening, visual QA, prompt compiler, publish kit, and A/B feedback loops. |

---

## 3. Registry Caching

The compiled registry is cached by `(path, mtime_ns, size)`, so a config change is visible on the next call. An earlier 1-second fast path saved only 1–3 µs per call and could serve stale config, so it was removed.

These calls take microseconds. Production time goes to TTS, Chromium/Remotion rendering and FFmpeg encoding, so this caching does not shorten a run noticeably.

---

## 4. Edge Cases & Logic Bugs Found and Fixed

1. **Missing top safe-zone check:** `top_pct` was defined in config but omitted from `validate_safe_zone` forbidden zones; fixed (`top_safe_zone`).
2. **Out-of-bounds / malformed boxes silently passing:** Boxes with negative coordinates, zero dimensions, `x + w > 1`, or `NaN` now fail with `out_of_bounds` / `invalid_box`.
3. **Non-demoting feedback weights:** `performance_aggregate.py` previously used `1.0 + min(0.30, comp * 0.4)`, which could never drop below `1.0`; corrected to `clamp(0.90 + comp * 0.40, 0.90, 1.30)` with `math.isfinite` and `not isinstance(comp, bool)` guards.
4. **Composite key mismatch:** `select_adaptive_exemplar` now resolves both bare `template_id` keys and `performance_aggregate`'s `template|hook|asset|platform` keys, while sanitizing `NaN`/`inf`/`bool`.
5. **Hardcoded XHS safe-zone box:** `render_xhs_carousel` now derives CSS padding and the validated safe-zone box proportionally from `width`/`height` rather than hardcoding a static box.
6. **Empty-slides page-count violation:** `render_xhs_carousel` guarantees at least 4 pages even when `slides=[]`.
7. **Identical whiteboard SVG layouts:** `flow`, `matrix`, `cycle`, and `before_after` now render distinct SVG structures with escaped font names.
8. **7-day reuse gate blinded:** `948a0ff` changed `asset_strategy`, which is part of the core fingerprint. Rows written by `v1.1.1` stopped matching, and title keywords could change the fingerprint. The `v1.1.1` fingerprint is restored and pinned by a test. Rows written by a local build of `948a0ff` itself will not match.
9. **Vacuous safe-zone passes:** Unlisted platforms passed every check, and the carousel validated only its own padding. Both now fail closed.
10. **Claim-ledger gaps:** Verified rows without a source reached cards, the carousel was not audited, and character limits could cut a number off its unit. Copy is no longer truncated.
11. **Percent completion rates:** Studio's 0–100 values were clamped to the maximum weight. Percent data must now be labelled, and out-of-range values are dropped.
12. **Remotion blocks:** Null rows and non-text values no longer throw, and the CTA bar sits above captions.

---

## 5. Known Architectural Trade-Offs (Open for Peer Critique)

We intentionally kept this iteration small, modular, and zero-regression, leaving four higher-order areas open for independent review and future hardening:

1. **Soft regex feature scoring vs. LLM-emitted semantic scores:** `_extract_content_features` is fast and deterministic, but sarcasm or implicit hooks can flatten scores. A two-stage funnel (fast rules for hard constraints + structured 6-dim scores emitted during the existing script-generation LLM call) could improve routing accuracy at zero extra API calls.
2. **Declared vs. DOM-measured safe zones:** Python validates declared normalized boxes; long CJK wraps in Chromium/Remotion could still expand downward. Exporting `getBoundingClientRect()` during browser render and feeding it back into `validate_safe_zone()` would close the pixel-truth loop.
3. **Dual Remotion visual layers:** `AdaptiveBlocksLayer` sits beside the legacy `Panel` layer for zero-regression safety. Unifying both into a single declarative Scene Layout IR would reduce long-term maintenance overhead.
4. **Linear feedback weight vs. Bayesian smoothing:** Small sample sizes (`n=1..3`) can cause noisy weight swings; Beta/Thompson smoothing with a minimum sample threshold (`n >= 5`) and platform-specific metric weighting (completion + saves + comments) is worth evaluating before enabling automated weight feedback at scale.

---

## 6. Offline Verification Commands

```bash
# Core adaptive packaging, hooks, claim ledger, performance aggregation, and recipe regression tests
pytest -q \
  tests/test_adaptive_template_plan.py \
  tests/test_adaptive_plan_stage1.py \
  tests/test_adaptive_plan_stage2.py \
  tests/test_adaptive_plan_stage3.py \
  tests/test_audit_7305cfc_fixes.py \
  tests/test_hooks_loader.py \
  tests/test_performance_aggregate.py \
  tests/test_claim_ledger.py \
  tests/test_d99_quality_and_ghost_dedup.py \
  tests/test_video_toolchain.py \
  -k "not media_bridge and not strategy_router_adds_auto_video_toolchain_plan"

# Full Studio offline regression suite (840+ tests)
pytest -q tests/studio/
```

The JSX tests are skipped unless Node and the Remotion packages are present. Run `npm ci --prefix remotion_studio` first, or point `STUDIO_REMOTION_DIR` at an existing install. Set `REQUIRE_JSX_TESTS=1` to fail instead of skip.

*Baseline note:* Three pre-existing tests in `tests/test_video_toolchain.py` (`media_bridge` tests expecting an external delivery manifest and a legacy `strategy_router` literal assertion) predate this work and were intentionally left untouched.

---

## 7. Implemented Rules vs. Plan (`fix/audit-7305cfc`)

The Chinese plan describes design goals. Where they differ, this is what the code does.

| Topic | Implemented |
| --- | --- |
| 10 dimensions | `subject`, `environment`, `composition`, `camera_movement`, `lens_focal`, `lighting`, `color_palette`, `texture_material`, `atmosphere_motion`, `negative_constraints`. Presence only. |
| 9 lighting conflicts | Noon × golden hour, noon × blue hour/night, high-key × low-key, overcast × hard spotlight, tungsten × fluorescent, window light × neon, candle × floodlight, silhouette × flat front light, moonlight × direct sun. The plan's "sheer-curtain light × hard side light" and "cool blue × candle" examples are not covered. |
| 5 anti-waste rules | No stacked moves, no whip-pan/360 spin/violent shake, no text generated in frame, no multi-cut prompt, at most 6 s per shot. The plan's occlusion time, signboard, one-way orbit and 90° side-tracking rules are not implemented. |
| v1.1 camera checks | Same move in Chinese and English, push with pull, orbit without a named subject, empty or non-text fields. |
| v1.1 acting audit | Overacting words, more than one emotion in 4 s, a settle that does not state at least 1 s, stacked breathing cues, missing mouth lock, dialogue in a silent shot. Chinese only: other languages return `unsupported_language`. |
| Model profiles | `jimeng`, `kling`, `h3`, `wan` each add their own directive and enforce `max_signals` and `require_part_and_second`. The `wan` values are a conservative starting point, not measured. |
| Audio mix | Voice is required and must sit at least 6 dB above BGM. The plan's 9–12 dB is a target. |
| Sample-first gate | `risk_tier` must be exactly `none`, `low`, `medium` or `high`; `high` is refused. |
| Medical wording | A fixed word list. The plan's "身体慢慢好了" example is not detected. |
| Clay contract | Copyright, frame-QA and AI-disclosure fields must be stated. `valid` other than `True`, any recorded failure, or a stray field beside `contract` fails. The contract changes the instance fingerprint, never the core one. |
| AI disclosure | Undeclared or unrecognized media is tagged `unknown_media` and needs disclosure. TTS voice-over does not trigger it. |
| Publish kit safe zone | Marked done only when `overlay_boxes` are supplied and pass. |

`9b325e1` had inserted `low_words` into `RiskFilter`'s positional arguments, so every `Pipeline` safety check raised `TypeError`. The `v1.1.1` order is restored and covered by a test.
