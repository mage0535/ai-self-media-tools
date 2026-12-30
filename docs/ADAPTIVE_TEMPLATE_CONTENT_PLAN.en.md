# Adaptive Template & Programmatic Packaging Architecture

[中文版](ADAPTIVE_TEMPLATE_CONTENT_PLAN.md) · [Docs Index](index.md) · [Changelog](../CHANGELOG.md)

> **Status:** Implemented locally on `main` (post-`v1.1.1`, commit `948a0ff`), offline-verified, pending independent peer review before `v1.2.0` release.

## 1. Design Philosophy & Non-Negotiables

This upgrade moves the content pipeline away from rigid template lock-in toward **content-driven, restraint-first programmatic packaging** across short-form video, 3:4 image carousels, and long-form articles:

1. **No Single-Template Lock-In:** Every piece of content is dynamically routed across **11 equal open exemplars** (8 short-video styles + 3 article/card styles) using soft multi-feature scoring on `title + script + prompt + visual_assets`, platform affinity, bounded performance feedback, and a **7-day anti-repetition penalty** (`-3.0`). A high-contrast comparison/CTA format is just one of 11 peers—never a hardcoded default.
2. **Restraint-First Visual Discipline:**
   - At most **1 primary visual motion per 3 seconds** (plus 3–6 frame breath buffers and subtle 110%–118% eye-lock zoom).
   - **Strict text/media separation:** Text is never baked into base images or generated video frames; overlays are composited programmatically.
   - **Color cap:** At most **3 colors per card** (background, ink, single accent).
   - **Subtle micro-SFX:** Royalty-free cues at `-16..-12 dB`, spaced `>= 3.0s`, guaranteed to preserve the speech clock (`preserves_speech_clock: true`).
3. **100% Commercial-Safe CJK Fonts:** Enforced whitelist (`Noto Sans CJK SC`, `Noto Serif CJK SC`, `Smiley Sans`, `Alibaba PuHuiTi 3.0`, `ZCOOL QingKe HuangYou`, plus Source Han fallbacks).
4. **Platform UI & Official AI Badge Safe Zones:** Dedicated normalized safe-zone geometry for Douyin (top 8%, right 16%, bottom 22%, bottom-left AI badge), Xiaohongshu (top 12% / top AI banner, right 14%, bottom 33%), and WeChat Channels / Shipinhao (top 10%, right 16%, bottom 24%, top-right AI badge).
5. **Single-Source Multi-Format Derivation:** One verified `claim_ledger` drives consistent short-video recipes, 3:4 Xiaohongshu carousels, and WeChat PREP long-form Markdown articles with zero factual drift.
6. **Elastic A/B Visual Asset Routing:** Automatically chooses `pure_programmatic` (¥0 GPU default for knowledge/listicle content), `hybrid_still_to_video` (multi-scene visual proofs), or `real_broll_first` (when real verified clips/assignments are supplied).

---

## 2. Implementation Map

| Area | File | What Was Added / Changed |
| --- | --- | --- |
| Registry & Policy | `config/video_effect_modules.json` | Upgraded to `video_effect_modules_v2` (preserving all 6 legacy `template_families` and 15 modules); added `restraint_policy`, `commercial_fonts`, `platform_safe_zones`, 13 modular capabilities, and 11 equal `adaptive_exemplars`. |
| Hook Framework | `config/hooks_library.json`, `content_platform/hooks_loader.py` | Added version-tracked `Hook-Retain-Reward` meta-framework (25-char sentence cap), 5 psychological hooks, fortune-cookie endings, and comment starters; `_merge_adaptive_hook_sections` auto-merges these into older runtime `data/hooks_library.json` files. |
| Adaptive Router & Gates | `content_platform/video_recipe.py` | Added `select_adaptive_exemplar`, `validate_safe_zone`, `validate_commercial_font`, `plan_micro_sfx`, and compiled registry caching (`_get_compiled_registry`); wired into `build_visual_recipe` while preserving legacy signatures, explicit `template_family` overrides, and `requires_visual_asset_resolution`. |
| Remotion Blocks | `remotion_studio/index.jsx` | Added `COMMERCIAL_FONT_STACK`, `SAFE_ZONES`, `eyeLockScale`, `withBreathBuffer`, and 6 modular blocks (`ThreeTierPosterFrame`, `BubbleBarrage`, `NumberedPipCompare`, `SplitViewCard`, `LandmarkBadge`, `CommentCtaBar`) mounted via `AdaptiveBlocksLayer` only when `props.adaptive_blocks` is supplied (zero impact on existing Studio renders). |
| Studio Render Wiring | `content_platform/studio/cinema_render.py` | Added optional keyword-only `adaptive_blocks=None` to `render(...)` (also falls back to `recipe["adaptive_blocks"]`) to forward blocks cleanly into Remotion `props.json`. |
| Article / Card Packaging | `content_platform/adaptive_packaging.py` | Implemented `render_xhs_carousel` (4 skins, 4–6 pages, 3:4 proportional safe-zone validation), `render_whiteboard_infographic` (distinct SVG layouts for `flow`, `matrix`, `cycle`, and `before_after`), `build_wechat_prep_article` (PREP Markdown), and `derive_cross_format_bundle` (`claim_ledger`-enforced multi-format derivation). |
| Feedback Aggregation | `content_platform/performance_aggregate.py` | Added `by_creative_key` aggregating `(template_id, hook_type, asset_mode, platform)` with bounded `feedback_weight` (`0.90..1.30`) ready to feed back into `video_recipe.py`. |
| Offline Test Suite | `tests/test_adaptive_template_plan.py` | Covers 5 diverse topic routes, 7-day anti-collision, 3-platform safe zones, commercial fonts, micro-SFX, 4 carousel skins, whiteboard layouts, `claim_ledger` enforcement, hooks merge, Studio render wiring, and edge-case regressions. |

---

## 3. Verified Performance Hardening

Eliminated per-call disk I/O and JSON reparsing via an `(path, mtime_ns, size)` compiled index cache plus a 1-second monotonic fast path for the default registry (`N=200` before, `N=5000` warm after):

| Hot Path | Before | After | Speedup |
| --- | ---: | ---: | ---: |
| `validate_commercial_font` | 97.90 µs | 0.23 µs | **425.7×** |
| `validate_safe_zone` | 82.40 µs | 1.12 µs | **73.6×** |
| `render_xhs_carousel` | 193.90 µs | 8.93 µs | **21.7×** |
| `select_adaptive_exemplar` | 107.40 µs | 18.54 µs | **5.8×** |

*Note:* End-to-end wall-clock runtime in production is dominated by TTS, Chromium/Remotion rendering, and FFmpeg encoding—not Python microseconds. Real pipeline speedups come from zero-GPU programmatic routing and segment audio caching.

---

## 4. Edge Cases & Logic Bugs Found and Fixed

1. **Missing top safe-zone check:** `top_pct` was defined in config but omitted from `validate_safe_zone` forbidden zones; fixed (`top_safe_zone`).
2. **Out-of-bounds / malformed boxes silently passing:** Boxes with negative coordinates, zero dimensions, `x + w > 1`, or `NaN` now fail with `out_of_bounds` / `invalid_box`.
3. **Non-demoting feedback weights:** `performance_aggregate.py` previously used `1.0 + min(0.30, comp * 0.4)`, which could never drop below `1.0`; corrected to `clamp(0.90 + comp * 0.40, 0.90, 1.30)` with `math.isfinite` and `not isinstance(comp, bool)` guards.
4. **Composite key mismatch:** `select_adaptive_exemplar` now resolves both bare `template_id` keys and `performance_aggregate`'s `template|hook|asset|platform` keys, while sanitizing `NaN`/`inf`/`bool`.
5. **Hardcoded XHS safe-zone box:** `render_xhs_carousel` now derives CSS padding and the validated safe-zone box proportionally from `width`/`height` rather than hardcoding a static box.
6. **Empty-slides page-count violation:** `render_xhs_carousel` guarantees at least 4 pages even when `slides=[]`.
7. **Identical whiteboard SVG layouts:** `flow`, `matrix`, `cycle`, and `before_after` now render distinct SVG structures with escaped font names.
8. **Remotion runtime resilience:** Fixed `withBreathBuffer` clamping against the 1-arg `clamp` helper and added `Array.isArray` / non-negative `t` guards across adaptive blocks.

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
  tests/test_hooks_loader.py \
  tests/test_performance_aggregate.py \
  tests/test_claim_ledger.py \
  tests/test_d99_quality_and_ghost_dedup.py \
  tests/test_video_toolchain.py \
  -k "not media_bridge and not strategy_router_adds_auto_video_toolchain_plan"

# Full Studio offline regression suite (840+ tests)
pytest -q tests/studio/
```

*Baseline note:* Three pre-existing tests in `tests/test_video_toolchain.py` (`media_bridge` tests expecting an external delivery manifest and a legacy `strategy_router` literal assertion) predate this work and were intentionally left untouched.
