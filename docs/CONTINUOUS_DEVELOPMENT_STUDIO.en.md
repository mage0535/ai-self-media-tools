# AI Self-Media Tools v1.1.0 · Studio 5.3.1 development and handover guide

[中文版本](CONTINUOUS_DEVELOPMENT_STUDIO.zh.md) · [Documentation Index](index.md) · [Legacy Dev Log (v1.x)](CONTINUOUS_DEVELOPMENT.md) · [Main README](../README.en.md)

Each workspace reserves the final cover SHA-256 before review. A timeout cannot resubmit the same image. Redraws require a new digest and repeated scores invalidate cached evidence. Input/output checks compare the subject, both values and their order. Correction highlights follow the spoken replacement value.

## Unreleased: Studio architecture handover (2026-12-31, branch `feat/studio-architecture-overhaul`)

### Start here (2026-12-31)

**Status**: 0A, 0B and Step 2 (stock footage and lane feeds) are committed on the local branch. Nothing is pushed or deployed, and `main` is unchanged. 1A has not
started and needs the owner's separate approval. Scope and limits are in the [production plan](STUDIO_UNIFIED_PRODUCTION_PLAN.md).

| Commit | Content |
|---|---|
| `8c7d03c` | 0A: pilot budget gate, fact binding, review votes, GPU limit, external topic approval |
| `d9ec1a5` | 0B: hot lists blocked, scene evidence, stock rights, outside pack, Xiaohongshu 5-7 cards |
| `576c698` | 0B fix: two uncut takes can fill five scenes; a pilot pet film without footage waits |
| `282ef02` | Step 2: pet films find free uncut stock footage; login-free feeds added for all four lanes |
| `35dee93` | Three framings chosen scene by scene from the copy; late scene number and early caption fixed; shorter footage reserve |

**Tests**: `pytest -q tests/studio/` gives 1049 passed, 0 failed and 13 skipped (12 need Playwright, 1 needs the Remotion and Chromium variables and passes with them). The whole repository gives
3078 passed, 196 failed, 18 skipped and 8 expected failures. All 196 are in the failure list of the starting point `acefd24`, and
none is in Studio. After a change, run `pytest tests/studio`, then compare the whole-repository list. Nothing new may appear.

**Verified**: three films (vertical with mixed media, uncut pet footage, landscape Bilibili) were really rendered and passed the
local checks. Another pet film went the whole way from search through
two takes, five scenes and a finished film to the outside pack, with synthetic search results and pictures. Both Xiaohongshu
layouts were laid out in a real browser. Scripts, worked examples, cover, music and AI review
were stand-ins, and every picture except the screen recording was a placeholder.

**Not verified**: real scripts, cover scoring, AI review, licensed music, settling a real paid request, and a whole
film on real stock footage. The owner reports that search and download worked with real keys on the NEW sandbox (20 results each from
Pexels and Pixabay); this was not repeated here. All three framings were checked on synthetic pictures, so a person must still
judge how real pet footage is cropped. The plan names scenarios `01-41` and `P01-P06` but never lists them. Tests follow C1-C8, so
do not report all 41 as passed.

**Before 1A**
1. Get the owner's approval and a separate key capped by the provider at no more than CNY 28. Keep it in the runtime
   environment, never in the repository.
2. Set `STUDIO_PILOT_ID` and `STUDIO_PILOT_PRICES_FILE` with real prices. See "Price file" below and `studio/budget.py`. Use one
   `STUDIO_PILOT_ID` for all six works in both rounds, because a new one starts a new allowance.
3. Set `STUDIO_APPROVED_TOPICS_DB` and `STUDIO_APPROVED_TOPICS_DIR`, and confirm that the database has `verified_excerpts`.
4. Install `.[studio-media]`, Chromium and tesseract with `chi_sim` on the production host. Without tesseract, Xiaohongshu text
   gets only the browser check and `missing_contrast` is always a rejection.
5. Try one call to see whether the vision service accepts `max_output_tokens`, and test the speech connection. About half the
   connections failed on the development machine.
6. Set `PEXELS_API_KEY`, and preferably `PIXABAY_API_KEY` too (both are free). Try one pet topic first and have a person check
   that the footage fits the narration. The diptych still needs 3-5 photograph pairs of your own.

**Known limits**
- One scan on 2026-12-31 gave these fresh topics: office 2, open source 6, digital life 3, pets 4. Three scans merged gave 5, 6, 6
  and 4, with 48-52 evergreen ones. The numbers move with the day and the network. Plain RSS without counts never makes a topic
  fresh. Reddit and Jiqizhixin need approval, YouTube is not configured, Bilibili's technology board refused access, and its
  animal board stopped in 2025.
- Stock searches use a fixed word list that knows only cats, dogs and a few common actions. The picture may not match each line,
  and review then rejects it. Pexels has no AI-generated flag, so only its page titles can reveal one.
- Downloaded takes stay in the workspace, at most 80 MB each, with no automatic clean-up.
- `scene_media.capture_screen` and `jianying.export_external_pack` are Python functions only, with no CLI or MCP entry.
- The old offline generator `composer.py` still makes exactly five cards. Long WeChat, Zhihu and Juejin articles still need a
  flowchart.
- The freeze on fully automatic WeChat articles and image posts, and the limit of two whole-piece returns, are rules for
  people. The code does not enforce them.
- A failed or timed-out request keeps its budget forever, and a GPU retry uses one of the two nightly places.

### What changed

**0A implemented: leak-stop and hard budget gate**
- **Budget**: `studio/budget.py`, on only when `STUDIO_PILOT_ID` and `STUDIO_PILOT_PRICES_FILE` are set. Each paid
  request first reserves its worst price in whole fen inside a write transaction: at most 3000 per pilot and 800 per
  item. Reported usage settles the real price. A timeout, refusal or crash keeps the full hold forever. An unpriced
  model sends nothing. A pilot never retries or changes model, and does not use the Codex image bridge because that
  process retries out of sight.
- **Price file**: `"<provider>:<model>"` maps to `input_fen_per_mtok`, `output_fen_per_mtok`, `max_output_tokens`, plus
  `image_tokens` for a vision model. `"image:cloudflare"` maps to `per_call_fen`. Whole numbers only.
- **Facts**: the rules are in `claim_facts.py`. A high-risk claim needs an approved excerpt. The excerpt, its address and
  the approved version share one `quote_id`. Narration quotes it word for word inside quotation marks, with no number or
  claim outside. Titles, tags, cards and covers may drop words but never change a number, unit, negation or scope word.
  An example may not name a real organisation or product.
- **Review votes**: an approval that names a defect is a `contradictory_verdict` and final. Only `unclear_hierarchy`, or a
  `missing_contrast` where local OCR proves both sides complete and clear of the longest subtitle, gets two more votes.
  Without local OCR it is rejected.
- **Completion rate**: stored as 0-100 and divided by 100 once, when scoring. A snapshot value of 1 or less without
  `completion_rate_unit` is refused. WeChat looks back 14 days and identifies a work by message id plus article index.
- **GPU limit**: 2 films per approved batch and 2 per Beijing night (18:00-06:00), counting calendar, shared, individually
  approved, reserve and retried films, with no exception. Replaying the same film of the same workflow is not counted again.
- **External approvals**: `STUDIO_APPROVED_TOPICS_DB` is required. An approval may be at most 6 days 22 hours old at
  admission; later checks stop only revoked or superseded cards. The database column `verified_excerpts` (JSON with `url`
  and `quote`) must equal the exported file. Without that column, topics that carry excerpts are refused.
- **Review briefs**: `visual_sync.check_briefs` builds every video review brief before voice, pictures and rendering, and
  stops above 1800 characters. Nothing is cut any more.

**0B implemented: evidence, media and card contracts**
- **General hot lists**: `sources.is_broad_list` blocks Zhihu, Weibo, Baidu and similar lists, and services that collect
  them, before connecting and again after a redirect. Topics come only from sources for the four lanes. GitHub Trending
  and Bilibili category boards are lane sources and stay. Broad heat in an old strategy file earns no score.
  `recommendations.lane_supply` counts `fresh`, `evergreen` and `own_history` per lane after removing duplicates.
- **Scene evidence**: `scene_media.py`. Each scene states `schema_version=2`, `evidence_kind` (`worked_example`,
  `screen_recording`, `live_observation`, `illustration` or `story_motion`) and `asset_kind`. `compute` and
  `render_backend` still only say who renders. Deleting a new field fails and never reopens the old rules. Old receipts
  stay readable, but a new film without the contract cannot be archived.
- **Supplying media**: use `<workspace>/scene_media/<account>/<topic slug>/` with a `media.json` (format in the module).
  A recording needs the action box, the result box and their times, and the crop keeps both. Uncut footage may have no
  hard cut and no backward or missing timestamp. An illustration may hold no writing. Media that rests
  for more than 3.5 seconds stops when it is cut (`scene_media_too_still`). A pet film on real footage fills
  all five scenes and then uses no GPU. One uncut take may serve several scenes through `start_s`, but no stretch may
  show twice. In a pilot, a pet film without footage waits as
  `blocked_missing_continuous_footage`. Other scenes keep the native table. `scene_media.capture_screen` records a real page
  with Playwright.
- **Layout**: the forced progress bar and forced table are gone. Brand and step number stay, and media sits in the film's
  own skin. Counts and repeats are guidance, never a gate.
- **Stock rights**: author, id, address, licence and time of retrieval are kept, and a picture missing one is not used. An
  upload marked as AI-made cannot pass as real. An original photograph carries no AI label; a composed cover keeps the
  GB 45438-2025 label.
- **Outside pack**: `jianying.export_external_pack` writes only the finished picture without subtitles, licensed sound,
  de-identified caption JSON and a manifest, then reads the label back with `ffprobe`. The internal archive,
  `sources.json` and stock originals stay as they are because the final review needs them.
- **Xiaohongshu**: `xhs_pages.py` has two skeletons, `qa_checklist` (default) and `diptych` (used when
  `scene_media/xiaohongshu/` holds 3-5 pairs of photographs). Whole blocks are measured once fonts are ready and laid out
  on 5-7 cards, never split or shrunk. Flowchart and cover strip are no longer required. Cut text or anything over the
  bottom-right labels stops the pack. Local OCR reads the cards again; without it the gate records `browser_only`. Old
  five-card packs still replay.

**Implemented: framing chosen from the copy**
- **Choice**: `framing.py` scores the words of the narration and headline, the evidence kind, the picture's shape, the neighbouring
  scenes and the director recipe. The account is not an input. `full_bleed` suits observation, `split_focus` suits steps and
  comparisons, and `framed_editorial` suits explanation and screen recordings. One framing runs for two scenes at most.
- **Lists**: from scene 2 on, a pure list or set of amounts uses its native table instead of footage we searched for. Media that a
  person supplied is always shown.
- **Limits**: a screen recording is never full screen, because a title could hide the interface. Full screen must keep at least half
  of the picture. Split needs 2-3 points.
- **Rotation**: `recent_openings` lists each "opening framing:skin" used on the platform in 7 days, and the opening avoids them. A
  repeat is allowed only when every pair has been used.
- **Contract**: `board.media.framing` is optional and older films read as `framed_editorial`. An unknown value or a full-screen
  recording is refused.
- **Scene number and captions**: backgrounds no longer draw a scene number, so only the synchronised header shows it. A caption never
  starts before its voice. When two are less than one frame apart, the first stays up so that it does not flicker.
- **Footage length**: the automatic search reserves 1.4 times the planned scene, down from 1.5. That is 9.5 s for the pet account, so
  a "10 s" clip that lasts 9.78 s qualifies. `check_lengths` is unchanged.
- **Render test**: `Rendered` in `tests/studio/test_framing.py` needs `STUDIO_REMOTION_DIR` and `STUDIO_CHROMIUM`, and skips without them.

**Step 2 implemented: stock footage and lane feeds**
- **When it runs**: `scene_media.source`. A pet film with no supplied media, outside a preview and with a key set, searches Pexels,
  then Pixabay if five scenes are not filled. Searches are kept for 24 hours. One film downloads at most 8 takes within 240 seconds.
- **Safety**: only the libraries' fixed HTTPS hosts are contacted, after the private-address and hot-list checks. Redirects are not
  followed, and size and time are limited. Errors contain no address or key.
- **What is accepted**: a short side of at least 360, preferably 720 or more and portrait. Footage without an author, number,
  address, licence or retrieval time is not used, nor is anything marked as AI or animation. Each take passes `continuity` and the
  stillness check, then is cut into stretches that do not overlap. Footage used in another film is not used again.
- **Without footage**: a pilot always stops with `blocked_missing_continuous_footage`. Otherwise an enabled GPU is used under the
  old rules and takes one of the two nightly places. With the GPU off, a topic that needs a moving animal stops, and a checklist
  topic keeps its native tables. With no key and the GPU off, the entry point still reports `wan_motion_required`.
- **Your own media comes first**: an existing folder under `scene_media` is neither searched for nor changed.
- **Lane feeds**: `vertical_feeds.py` has 38 sources. New ones are Lemmy, Stack Exchange, DEV, the OpenAI forum, new GitHub projects
  and subscriptions with comment counts. None needs a login, and one failing does not affect the rest. Undated items are not used
  and items older than 7 days are not fresh. The hot-list block is unchanged.

**Accounts and compute**
- `studio/accounts.py` is the only source of account attributes: niche, language, frame, skins, layouts,
  music, persona, speaking rate and compute lean. Add or change an account there first.
- `accounts.decide(platform, topic, angle and hook)` picks zero-GPU or GPU. Lists, tables, software and
  comparisons become diagrams. A GPU film needs a visible physical movement
  plus a second reason such as a setting or an emotion; one stray word is never enough. Pets are exempt.
- A batch films at most 2 accounts on the GPU, pets first. A topic a person approved for one account
  counts too. When `gpu_mode` is not `auto`, every account except pets falls
  back to zero-GPU. A pet story stays blocked.
- The decision is sealed as `retention.compute`. Older checkpoints without it replay the old rule.
- The full narration does not exist when a plan is confirmed, so "copy" means the angle and hook.

**Render speed and removed code**
- The panel render uses half the usable cores, 4 to 8 browser tabs, for one film at a time. Overlapping
  renders keep 4. On a 16-core machine a 45-second overlay went from 22.1 s to 12.5 s with identical frames.
- Eight unreferenced private helpers were removed from the legacy package. Unreferenced recovery entry
  points stay: people may call them by hand, and recovery proofs pin some files by hash.

**Layouts**
- `<Panel>` has five compositions: `editorial_sheet`, `chat_thread`, `evidence_hero`, `split_compare` and
  `vertical_timeline`. They rotate per account over 7 days.
- **Each skin is its own stage**, defined in `StageArt`, `SURFACE` and `ChapterBar`: background, title, table
  and card shapes all differ, not only colour. A new skin needs all of them.
- **The director package moves as one set.** `narrative_arc` picks the preferred layouts and opening camera
  move through `_ARC_STAGING`, and brings its tone and lens. The skin brings light and caption style. The
  topic's words refine the choice, and the 7-day rotation of the same account always wins.
- `partner_layout` carries scenes 2 and 4, so one film is not five copies of the same screen. Recipes
  without it use the lead layout throughout.
- Zero-GPU pictures also show light (`STAGE_LIGHT`), lens (`STAGE_LENS`) and tone (`TONE_TRAVEL`, the
  entrance distance). They affect the background and entrances only, never text contrast.
- The read-through fill must differ clearly from the cell colour. `prescreen` needs a frozen ratio below
  0.45, and pale fills once got `minimal_glass` and `warm_journal` rejected. After a colour change, retest
  a whole film. Single frames cannot show this.
- Films with a digital host always use `editorial_sheet`. Wan films do not count towards layout history.
- `narrative_arc` rotates only within the arcs its `archetype` allows, so the storyboard brief no longer
  receives two conflicting structures.
- The recipe is stored in the checkpoint and reused on resume, so an approved cover can be reused.

**Covers, recovery and handoff**
- The cover subject must come from the topic, and code checks that the scene opens on it. Reviewer notes
  reach the redraw, except sentences about typesetting. Values such as "Missing" get a high-contrast block.
- A malformed example review is asked once more. When only one or two of five panels still fail, and not
  for safety or facts, they get one extra targeted pass. The gates are unchanged.
- Batch results include `failures`, one card per failed account: code, scenes, cause, next step and whether
  a retry of that account alone can help. The dashboard shows them.
- The paste card has a first comment. Existing works keep their old card format.

**Same-niche signals**
- The viewer problem, mood and pacing from trend analysis reach the writer as fixed phrases in
  `audience_note`. Scraped titles and free text still never do.

**Still open**
- For non-pet accounts the GPU route can only animate one of six presenter gestures, not the action in the topic.
- `viral_breakdown.py`, `performance_aggregate.py`, `prompt_compiler.py`, `compliance.py`, `claim_ledger.py`
  and `adaptive_packaging.py` are not connected to Studio.
- Video platforms have no automatic metrics collector. They rely on manual import or a workspace snapshot.
- A host that only reads `kuaishou_compute` gets `plan_changed` when another account needs the GPU. Update
  it to read `compute`.
- Music rotation depends on how many licensed tracks are installed. One track per mood must repeat.
- Verify with real models, a real GPU and complete films before release. This branch has only had offline
  tests and local Chromium frame checks.

## Unreleased: v1.2.0 audit handover (2026-12-30, branch `fix/v1.2.0-audit`)

- The adaptive template layer is **experimental, opt-in and not enabled in production**. Default
  recipes match `v1.1.1`. See the [architecture guide](ADAPTIVE_TEMPLATE_CONTENT_PLAN.en.md) for its limits.
- `asset_strategy` is part of the core fingerprint. Changing its contents hides earlier rows from
  the 7-day reuse gate, so plan a migration first. `test_core_fingerprint_is_unchanged_since_v111` pins it.
- Before merging: check the 6 blocks against captions in real Chromium pixels, especially the CTA
  bar with two-line captions and the caption strip.
- Still open: `claim_ledger` does not recognise numbers such as "3 倍" or "1200 人"; an old local hook
  library beats newer config; the registry cache returns a mutable object; PREP Markdown keeps raw
  HTML; `tests/test_body_visual_gate.py` contains one host path.

## Public release 1.1.0 handover and verification

The package and dashboard identify release `1.1.0`. MCP initialization still identifies
Studio engine `5.3.1` with 16 tools. Checkpoint policy `5.0.5` has an independent lifecycle.
Keep historical ledgers intact and revalidate digests, authorization and current gates before reuse.
The sections below preserve engine history. Route-specific 5.3.1 checks supersede older fixed
questions, mandatory AI references in a specific scene and mandatory motion on every account.
Private chat authorization, scheduling and cloud compute control require a host integration.

### Motion batches and authorized recovery

1. Prepare topics, content and speech first. `run_batch` excludes articles, pure demonstrations
   and fully recovered films from GPU inference. A `wave_ready` event with `state=sealed` records
   the batch boundary. `total` counts batch tasks. In this event `completed` counts films still
   awaiting inference. Never infer completed deliveries from this event.
2. Up to seven motion accounts in the same mode share one admission and lease per batch. The
   waves share the time limit and redraw budget. With no motion work left, the batch skips GPU
   admission. Composition, music, final review and local export run outside the lease.
3. Use an authorized `resume_from` request. Check deliveries and outbound writes across the
   parent, descendants and sibling recovery attempts. In daily mode explicitly select undelivered
   accounts with no writes started. Prior delivery or outbound writes block strict recovery.
4. `studio_wave_receipts` stores approved clips by workflow, account and scene slot. Verify the
   account, mode, director digest, aspect ratio, topic and action inputs. Check the still, pose
   review, clip and three-frame strip against their digests and revalidate the motion gates.
   A `motion` event with `state=reused` confirms only that clip. Schedule only missing clips.
   Never infer a valid receipt from a legacy filename.
5. A conflict, damaged receipt or invalid asset blocks the affected task. Reconcile uncertain
   writes before proceeding. Drain active work before rollback and retain the table and assets.

### Compute estimates

New estimates use CNY 2.37 per hour. Keep delivery allocations, workflow leases and monthly
uptime separate. A linked workflow interval runs from the metered start through lease release.
The monthly view merges confirmed power intervals including recorded idle time. Never infer
savings from incomplete windows, shared reuse or missing receipts. Check the provider invoice.

### Verify speech and recovery

- Retain `display_text`, `spoken_text` and their span mapping `alignment_map` for every segment.
  Each mapping contains the start and exclusive end of a display span followed by the start
  and exclusive end of a spoken span, in Unicode code points. Render captions from the display text.
- Try “重新核对银行流水，逐行检查 15% 的变动是否可行”. Check the readings of 银行, 逐行 and 可行,
  number expansion, mixed-language terms and ambiguity diagnostics. Send engine-appropriate plain text to Edge-TTS.
- Reconcile measured durations, trimmed silence, word marks and display spans. Count only matched,
  observed boundaries as measured. Check `timing_source` for `word_boundary`, `pause_estimate`
  or `phrase_allocation`. Even with real word marks, a line break inside a word can use interpolation.
  See the [voice and presenter contract in Chinese](STUDIO_VOICE_BRIDGE.zh.md).
- Inject a single-segment timeout in isolation. Retry with identical inputs and verify that valid
  siblings require no new synthesis. Change voice, rate, dictionary, engine and authorization one
  at a time to check invalidation. For Edge-TTS, inspect `tts.segment_cache.hits` and `attempts`.
  Rotate `STUDIO_TTS_AUTHORIZATION_REVISION` when rights change and revoke access to unavailable
  voices. Changing that value does not grant rights. Recheck quality even on cache hits.

### Release acceptance criteria

Record lookups, concrete rework and invitations for viewer feedback are evaluated in context. Multipliers, health, earnings and personal measurement claims still require evidence.
All exhibits require an exact source or field paired with its value. Preserve record prefixes, case, times and units. A heading alone, a value alone, a crossed pair or a reviewer veto blocks approval.
A `contrast` exhibit cites only the two sides below its shared subject. A `diff` identifies the original, revision or reference and an optional correction. Mark absence in the affected field value so the item itself cannot be mistaken for missing. Require a substantive change.
Show the shared subject under both source headers, with each differing value directly below its subject. Split out a field only when both labels identify it. Otherwise keep both headers intact. Keep both rows visible and follow word or phrase timings for emphasis. Check long cells, wide and portrait layouts, and presenter insets for clipping and overlap.

Render each `diff` or `grid` record with its source, field and actual value or state. A viewer must be able to reproduce a comparison from the visible inputs. Show missing inputs explicitly. Reviewer instructions cannot supply missing evidence. Failed reviews retain controlled diagnostics, `subcause` and `failed_dimensions` without free-form review text.

Production `contrast`, `grid` and `diff` tables require three explicit `columns` and `rows` of `{field, values}`. Use Source, Item and Value for grid and diff. For contrast, show the common subject followed by the difference between the two sources. Citations derive from cells. Never infer columns from a label. Legacy records without a matrix require fresh structured input and independent review. Keep historical receipts unchanged.

Time table focus changes to spoken words and phrases, at most 26 frames apart at 12 fps. Subdivide a longer pause if necessary. Before model review, replay five locked films offline using authorized cached speech. Verify all 25 scenes, full duration, measured visual changes within 3.5 seconds, duplicate title detection and editor re-encoding. Stop on missing assets or evidence.


Check headline recall separately from duplicates. Disregard scattered matches only in a clearly smaller field/value row below a confidently identified title. Contiguous copies, near-copies and suspected background text still block approval.
Verify old seals and independently review the unchanged exhibits before resuming. Only new checkpoints carry the paired citation seal. Existing ledgers stay intact.
The final audit records frame order, a request digest and temperature evidence. Omit temperature for undeclared routes and keep missing reports null.

Freeze the candidate and weekly strategy. Test three topics on each of seven video accounts and
four written or carousel items. Require at least 18/21 first-pass complete video preparations,
21/21 after bounded automatic corrections and 4/4 written or carousel passes. Run an independent
11/11 weekly batch in a fresh workspace. Keep failures visible. Never substitute edited copy,
fixtures, stale caches or replacement topics for unsuccessful original attempts.

Review at least five real CPU-only videos covering Chinese terminology, a long horizontal Bilibili
explanation, English shorts and a WeChat Channels video. Verify visual evidence, subtitles, loudness
and editor timeline re-encoding for each. Record actual results independently of these criteria.

Table focus follows the spoken clause and may return to earlier rows. Independent review derives its test from the final exhibit and checks the actual frames. Background screening checks intersecting rules, aligned glyphs and local readings of uncertain short words.

## 5.3.1 Match each scene to its spoken line before allocating compute

### Account routing and delivery evidence

For knowledge videos the configured writer drafts a storyboard and a small, concrete example for each scene. The authoring passes prefer the configured visual reasoning model. An independent review must cite a cell from the submitted example. Reject duplicate labels, incorrect calculations, generic copy and unsupported figures. Repair only rejected examples. Report first-pass storyboard success separately from first-pass readiness across all preparation stages.

- Pick the topic, narrative and compute route before requesting a script. All four written formats use the creative rotation and filler checks alongside their own editorial and duplicate-draft checks. Daily runs isolate account failures. Storage, authority and global safety failures block the batch. Strict acceptance requires every selected account.
- Knowledge videos request demonstrations. An authorized presenter can add whole spoken clauses. Story shots bind a subject and emotion to a visible cause and the spoken line. Allow one local grounding correction before GPU admission.
- Each scene supplies ordered data for a source map, steps, comparison, metric, input and output, branch, or observation and response. Require independent checks for demos, explicit labels for hypothetical examples, and approved sources with matching excerpts for external claims. The first three seconds must establish value. Keep the account’s own engagement rules.
- Verify the final MP4, caption-free moving picture track, voice, music, effects and editable subtitles. The `draft_roundtrip` evidence checks timeline re-encoding and keyframes. Report native editor export separately.


Knowledge videos use Remotion to show steps, prompts, comparisons and sources. Keep `headline` for the screen, `narration` for complete punctuated speech and `anchor` for an exact phrase from that speech. Use only narration for voice and SRT. Name a consequence, contrast or missing detail in the first three seconds. Reject pasted titles, redundant passages, generic introductions and empty sign-offs. Both the picture and the explanation must advance within 3.5 seconds.

Run `studio_strategy` with `action=recommend` and inspect `pre_analysis_report.creative_pools`. Each account draws from six narrative structures and eight opening angles. Exclude its latest verified structure within 14 days. Only recent measured views linked to that account's work affect hook weights. Start with equal weights when data is missing. Check `retention` in the checkpoint and delivery evidence.

Edge-TTS is the default. Check pause trimming, word or phrase highlighting, transition sounds and a final mix targeting −14 LUFS. Expressive voices and presenters require separate authorization and working adapters. Busy, unconfigured or timed-out presenters leave the demonstration intact. Use the [voice and presenter integration guide (Chinese)](STUDIO_VOICE_BRIDGE.zh.md) to check the actual engine and presenter state. Report simulations separately from live evidence.

### Migration and acceptance from 5.2.7

1. `cinema_script.py` accepts legacy three-part narration. New scripts start with the complete spoken line and extract a verbatim anchor. Correct only failed fields and preserve approved scenes. Inspect `pasted_label`, `empty_hook`, `empty_filler` and `repeated_sentence` under `retention_required`. Check the original digest and fields before recompiling an old checkpoint.
2. `retention.py` reads verified archives by account. Compare `qc.retention` with the `recent_archetypes`, `measured_works` and `hook_weights` in `creative_pools`. Prefer less-used structures within 14 days and reject consecutive reuse. Apply bounded log weighting to recent views joined by account and work ID within 30 days. These are creative preferences. Audience retention still requires actual observations. For older weekly snapshots, use `recommend` for live advice until the next authorized review.
3. Compare the two versions on one topic, such as tracing a report cited by AI. Check every line against `script.md`, `captions.srt`, the soundtrack and the visible demonstration. Time the first question, copy the complete prompt and compare source wording with the conclusion. Inspect `visual_sync` in `cinema_evidence.json` against master frames, scores, legibility and new information in each scene. Reject unseen, irrelevant or below-0.72 visuals. Verify the downloaded package independently. One master cannot establish an improvement in audience retention.
4. New schedules bind `schedule_due` in whole Unix seconds aligned to the minute and `schedule_timezone` across both phases. Changing a time zone cannot replay claimed work. Accept local times from 18:00 through 04:55. Reject skipped and ambiguous times during daylight saving transitions. Older entries without these fields keep their existing window. Test defaults, custom times, explicit Beijing time, cancellation, busy deferral, expiry and duplicate claims offline.
5. Never submit a production job to probe presenter availability. Verify the voice adapter, presenter and final delivery separately. Read `presenter.state` before claiming presenter use. Reconcile the generation lock, lease and power state. Record legitimate avatar takeover as `shared_reused` and leave that session running.

### Requirements for native Wan shots

Use eye-level framing and specify the subject, starting pose, single action and final pose. Extreme viewpoints fail before rendering. For a rejected pose, check `pose_reason` in the frame receipt. Each redraw uses different guidance while the review brief stays fixed. Verify distinct `prompt_sha256` values and one `brief_sha256` across takes.

For new production, set `motion.prop_id` to `person` or `pet`. Specify the subject, the emotion behind the spoken problem and a visible cause in the setting. Reject unrelated head turns. Each shot needs one clear action. Hand and object displacement are unnecessary. Do not reuse legacy directions to push or lift props. Narration explains the topic. Remotion adds charts, text and software interfaces.

Each native Wan shot spans 49 frames at 16 fps (3.0625 seconds). Verify the starting pose at frame 0. Only `person` and `pet` shots allow a natural ease-out. Shoulders may follow the movement. By frame 24, the subject must show clear progress toward the target or have nearly reached it. Legacy object shots still require a distinct intermediate position at frame 24. Frame 48 must show a stable final pose. Also sample nine frames at six-frame intervals from frame 0. Check that the transition leaves the final action frame visible in the master. Reject movement in the wrong direction, reversal, flicker, deformation, drift or camera motion over a static subject. Three samples cannot rule out a reversal between frames. Anatomy, action and continuity must each score at least 8.5. Every Boolean check must pass.

Inspect the submitted image-to-video graph. At runtime, `_graph` sets `VAEDecodeTiled.temporal_size` to 64 to decode the 49 frames in one time window while retaining spatial tiling. The output still contains 49 frames. When investigating periodic flicker, compare a stationary background at frames 12, 24 and 36 with the preceding frame. Keep the review indices fixed. Redraws may change the generation prompt while the review brief stays fixed.

When a daily batch has just one motion shot and it is a human head turn, allow one initial take and up to three directed redraws. Both eyes must settle on the lens at the end. Only the generation cue changes. Preserve the original review target. Other motion shots and starting frames each allow two redraws. Stop on success and respect the four-redraw motion pool and remaining time.

Count the entire power window. Set aside the time from lease release to confirmed shutdown. Within the lease, reserve teardown once at 20% of the lease duration or 60 seconds, whichever is smaller. Admission, inference, review and the cutoff thread share that work deadline. Confirm shutdown separately from lease release.

## 5.3.1 Topic confirmation

1. In the owner's private chat, “开始全平台自媒体” or “开始今日自媒体” requests a read-only list via `studio_strategy` with `action=preview`. Check each account, proposed topic, tier, source and alternative. Unranked calendar items stay unranked. This step creates no job, GPU lease or draft.
2. Reply “确认开始制作” to accept the list or “把公众号和知乎换成选题 #8，其余确认开始制作” to change only the two named accounts. Substitutions require a currently approved revision, verified official sources and separate production authorization. Reject missing evidence, expired authorization, unscheduled targets and pet overrides without silently reverting to the original topics.
3. Only the latest unconsumed list is valid, for 30 minutes within one Beijing business date. The host sends `plan_digest` and optional `account_overrides` to the existing workflow tool. Check the returned 32-character workflow ID before reporting a start. A disconnected chat does not cancel production.
4. A separate owner authorization for a numbered topic verifies the approved card and official sources. It starts no production. Request a fresh preview before confirming.

### Immediate and overnight production

- **Start now.** In the owner's direct chat, reply “确认开始制作”, “好的，确认开始制作”, “可以，开始制作” or “立即开始制作”. One reply can assign different approved topics, for example “把公众号和知乎换成选题 #8，掘金换成选题 #9，其余确认开始制作”. Verify the revision, official sources and production authorization for each. Reject duplicate account assignments, pet overrides, negations, group messages, forwards and quotes.
- **Schedule.** Review the compute split. “确认今晚制作” starts articles and CPU videos now and schedules GPU work for 00:10 in `Asia/Shanghai`. “确认今晚全部制作” defers both groups. Use “确认今晚 00:30 制作” or “确认洛杉矶时间 00:10 制作” for a custom slot or `America/Los_Angeles`. Keep the Beijing editorial date and recheck assignments after overrides. Strict acceptance stays in one batch.
- **Admission.** Poll every five minutes. Accept valid local slots from 18:00 through 04:55. By default claim work from 00:10 until just before 05:00. CPU work proceeds independently. GPU work yields to the avatar service and rechecks budget, expected duration and the 06:00 safety boundary before starting. Never start a missed batch during the day.
- **Cancel and reconcile.** “取消今晚排单” withdraws only unclaimed work. Explicitly cancel a running job by its workflow ID and retain existing drafts and receipts. At 08:30 in the selected zone, or when work finishes if later, check the summary for draft links, OneDrive paths, shot scores, power and cost. Leave open billing windows unconfirmed. Deliver only drafts and manual packages. Never publish automatically.

### 5.3.1 video and topic checks

| Account or narrative | Daily `daily` | Strict `acceptance` |
| --- | --- | --- |
| Douyin AI, Bilibili, WeChat Channels, YouTube Shorts, TikTok and non-story Kuaishou | `remotion_demo` with zero Wan shots | Same route with scene-by-scene visual and pacing checks |
| Douyin Pet and Kuaishou `postmortem` or `reversal` | One opening Wan shot | Opening and penultimate Wan shots |

Verify the creative choice, actual backend and `visual_verbal_sync`. Each demonstration needs frames from the master, corresponding speech, components and beat evidence. Require `i2v_shots_count=0` and leave motion scores unset. Reserve `digital_24g_wan22` for real Wan footage. Both routes require full final review and verified manual packages.

Reserve Z-Image and Wan 2.2 for natural movement by a person or pet. Use Remotion vector animation for bar charts, sorting, comparisons and office interfaces. On `vector_layer_only`, move the data display into the animation layer and recheck the physical scene. Never substitute a blank chart card or count animation as Wan footage.

A batch with Wan shots uses one exclusive lease. In each phase, up to eight planned shots run in one round. Larger plans use two rounds. The entire batch shares four motion redraws and a hard limit of 2,700 seconds. Inference can overlap visual review of a previous shot. Require all evidence before delivery. After an explicit cloud rejection, wait five seconds and recheck. Retry the start only once if power is still off and no competing owner exists. Never retry an uncertain outcome, conflicting state or single-start acceptance run.

For each public source, distinguish topical matches (`matched`), items with qualifying evidence of momentum (`heat_qualified`) and actual pool entries (`selected`). Use RSS items with no verifiable engagement only as research leads. Report missing metrics, zero matches and pool shortfalls separately.

The host submits `production_part=articles` and `production_part=videos` with the same `plan_date`, `plan_digest`, private `schedule_id` and `account_overrides`. Register the article phase even for a video-only schedule to freeze the selection. Use distinct `client_request_id` values and poll each original workflow ID. Never expose the private schedule identifier or combine this path with `resume_from`. Reconcile uncertain writes read-only.

### Production checks and recovery

1. **Topics.** Check past deliveries separately for all 11 accounts. Include saved, unconfirmed and in-flight drafts for draft accounts. Confirmation binds up to two alternatives in the same subject area per account. A `topic_fallback` event marked `planned` identifies a collision or evidence gap resolved in the preview. During preparation only eligible content failures, collisions or missing evidence can trigger a `retry` with the next confirmed alternative. Rerun all checks. Never replace an explicitly authorized topic. Reconcile uncertain writes by original ID only. Before saving, recheck the full title and body. For daily repairs, preview again and select only undelivered accounts.
2. **Articles.** Target 2,200–3,000 body units for the master, 1,800–3,200 for WeChat and 1,800–2,800 for Zhihu. Add complete sections to short drafts. Condense only whole prose paragraphs, preserve the opening, tables, examples and citations, then review the entire article again. For WeChat, allocate cuts per paragraph. Keep the original if the proposed length is below 80 units, below half the original length or above the original length. Reject the full set of edits on number, unit or structure errors. Check `article / length_check` events for measured counts after overshoots and repairs. The landscape overlay retains shadow detail and remains subject to the background pixel checks. For WeChat, verify the fixed bottom-row JPEG crop against the whole cover structure and the full text column. For 1080-wide inline images, use the area-resampled text reference only if every channel differs by at most one level. Reconcile uncertain receipts by their original IDs only. Text generation limits the read time per route. A heartbeat-only stream or a truncated chunk triggers fallback without submitting partial text for review. Base the WeChat cover on the topic and full title. The subsection adds context only. When relevance fails, replace both lines and the photograph, then repeat crop, thumbnail and visual checks. Increase subject contrast on landscape Zhihu covers and recheck thumbnails, OCR and visual scores.
3. **Shots.** Check the approved scene and subject at frame zero. Require relevance of at least 0.72, a clear view of the moving body region, sound anatomy and no pseudo-text. Check the starting pose, subject match, room to move and a pending target independently. Use structured feedback for redraws and preserve the review brief. Allow two still redraws per shot. On `TransientVisionError`, review the same MP4 again without rendering or consuming a redraw. Apply the per-shot and batch limits above. Review native frames 0, 24 and 48 together. Require anatomy, action and continuity each to reach 8.5 and every boolean check to pass.
4. **GPU safety.** Monitor only workflow progress, health status and aggregate telemetry from the lease watchdog. Never run additional GPU probes. For transient polling or download failures, retry the same read at most twice. Never resubmit. Cancel only the original `prompt_id` and block further work until termination is confirmed. Keep exclusive admission, the 2,700-second cap, the 5 GiB floor and the cleanup reserve.
5. **Progress.** The dashboard audit timeline refreshes every 5 seconds. The host reports every two shots and sends a heartbeat after 3 minutes of silence. Verify progress by sequence in `progress.events`. A heartbeat, completed render or lease release cannot establish review approval, delivery or shutdown.

Edge-TTS uses at most two simultaneous streams per process with exponential backoff and three attempts per segment (up to six connections only for disconnects or connect timeouts before any audio, within the same batch deadline). Queueing counts against the batch timeout. Real speech timing and silent fallback checks still apply. Inspect `prepare_error`, `body_chars`, `min_chars` and `max_chars` for length and unplanned continuation failures. Full article and video reviews remain mandatory.

Speech synthesis retains two global slots and a 64-second total deadline. Disconnects before the first audio release the slot before backoff. Only consecutive pre-audio disconnects can use all six connections. Completed segments are retained.

## Topic recommendations and morning brief in 5.1.0

Use `studio_strategy`, one of the existing 16 tools. Start with `{"action":"recommend","offline_only":true}` for an offline check. Set `offline_only` to `false` for read-only public retrieval. Inspect `pre_analysis_report.recommendations` and `account_topics`. Neither query saves a strategy, starts a GPU, creates a draft or transfers a package. The active schedule stays in place until the next normal `studio_review_week` refresh.

The morning brief targets three ideas each for AI office work, open-source utilities, everyday tips and pet education. Check the 14-day deduplication window, source links, plain-language gate, separate 0–100 scores for momentum, reader need and evidence, plus two distinct three-second opening hooks for A/B testing. Try a new idea as an article or carousel before considering video. Production needs separate approval.

A 20-idea pool targets 6 timely topics, 10 seasonal or evergreen needs and 4 follow-ups to strong first-party work (30% / 50% / 20%). Fill gaps only with sourced evergreen ideas. Report the actual mix and any shortfall. Keep evergreen topics distinct from current trends and require real account results for follow-ups.

### Provider requirements and verification

| Group | Access and interpretation |
| --- | --- |
| A · Reddit | Requires [approved access and registered OAuth](https://support.reddithelp.com/hc/en-us/articles/16160319875092-Reddit-Data-API-Wiki). Set `STUDIO_REDDIT_APPROVED` to `1` only after approval. Supply a dedicated read-only `STUDIO_REDDIT_ACCESS_TOKEN` and `STUDIO_REDDIT_USER_AGENT`. Otherwise report `approval_required` and skip anonymous access. Check seven communities for questions from the past seven days with a score of at least 50 or at least 20 comments. Preserve the permalink, observation time, upvote ratio and comments per positive score. Scores do not represent exact upvote counts. |
| B · Public feeds | Bilibili knowledge, technology and animal rankings, SSPAI, QbitAI, Jiqizhixin, 36Kr AI, weekly GitHub Trending and topical Hacker News search. General hot lists are never read. Filter gossip and funding announcements. Report throttling, stale boards and missing metrics separately. When Bilibili refuses access, skip that provider’s remaining boards. The [Jiqizhixin](https://www.jiqizhixin.com/data-service) free reader plan excludes agent integration. Use `STUDIO_JIQIZHIXIN_RSS_URL` only under an appropriate license. |
| C · Local evergreen library | Select by month, retain public references and label seasonal topics. Offline checks cover shape, scoring and deduplication. They cannot establish current network access. |
| D · YouTube | Data API v3 returns no samples when `STUDIO_YOUTUBE_API_KEY` is absent. Studio reports `not_configured`. Set `STUDIO_YOUTUBE_DERIVED_METRICS_APPROVED` to `1` only after accepting the [derived metrics terms](https://developers.google.com/youtube/terms/derived-metrics-policy). For videos from the past seven days, Studio divides views by public subscribers. Flag ratios of at least 3 for review. Leave ratios unknown for missing views or hidden, missing or zero subscribers. |

Set authorized credentials in the private runtime only. Never send a primary account session, log request headers or treat a source headline as a production instruction. Compare fetched, eligible and matched counts by provider. Require at least three sourced, plain-language candidates in each lane before read-only preflight for all eleven accounts. Check Zhihu evidence and keep pet topics isolated. Scores cannot override production authorization, evidence verification or quality gates.

## Narration checks for 5.0.7

Use the same per-scene character or word targets for drafting and revision. Compare observed counts with their ranges and recheck the full script. Allow a third round only when all remaining errors after the first revision concern narration. Edit just the affected lines and preserve accepted scenes and visual fields. Measure speech with Edge-TTS and check final film duration separately.

The 5.0.7 targeted preparation run uses fresh model responses for Bilibili, Douyin AI and Kuaishou. Record first-round `pace_the_story` issues, revision counts and measured speech duration per account. Stop before GPU use, draft creation or cloud writes. Report this three-account check separately from full preparation acceptance.

## Full preparation acceptance

Full preparation acceptance requires **11/11 accounts in each of two consecutive runs** on the same candidate and weekly plan. Use a fresh workspace and ledger for each run. Invoke the production preparation function `_prepare_account` with `deferred=True` and `use_llm=True`. Require fresh responses. Do not combine successes from separate runs, replay checkpoints or substitute offline fixtures. Stop on any failure. After a fix, start again with run one.

| Scope | Evidence required per run |
| --- | --- |
| Juejin, Zhihu, WeChat and Xiaohongshu | Real model responses for each master and platform adaptation. Check article or carousel copy, executable examples for Juejin, and credible sources and a comparison table for Zhihu. |
| Seven video accounts | Generated storyboards, a render plan for the selected route and mode, measured speech durations, a valid timeline and a matching music category. Rendering remains pending. |
| Eleven preparation checkpoints | Verify each payload, its context digest, asset locations and file digests. Record the strategy version, candidate identifier, per-account call counts, corrections and verdicts. |
| Operating boundary | Close all preparation objects. Verify zero GPU leases or starts and no new outbound intents, drafts, cloud files or delivery receipts. |

Record the two runs separately. Neither counts as `single_11` or `resumed_11`. Images, motion shots, three-frame review, final codes, draft readback and cloud verification require a separately authorized production run.

### Historical editorial and storyboard checks for 5.0.7

- Open with one concrete question, problem or benefit. Count 4–28 units, one per Chinese character or contiguous alphanumeric group. The normalized sentence may contain up to 30 characters including spaces and punctuation. Accept Chinese commas, list separators and colons. Give the writer measured lengths and specific repair reasons. Preserve approved copy and recheck the whole draft. Only the exact old lead instruction is eligible for 5.0.5 source digest compatibility. Repeat all source and quality checks.
- Normalize heading indentation and full-width spaces outside code blocks. Require an executable example for Juejin. Check Zhihu tables for headers, column separators and at least two data rows. Outer pipes are optional. Privacy, authenticity, sources and AI disclosure remain independent gates.
- Count the complete spoken line once, excluding the headline and the separate anchor. When the total is outside its limits, reopen the outlying scenes and recheck the full script after correction. Scene three must name AI in the spoken line for non-pet accounts. Keep the pet channel separate with its safety guidance.
- Describe what the frame should show. Normalize camera notation, curly quotes and full-width punctuation. Use the same subject, action and poses in the first frame and motion brief. Keep blocking contradictory poses, extra actions, visible text, watermarks, identity changes, control characters and links. Model settings, the 8.5 minimum for each three-frame review criterion, code checks and pixel checks stay unchanged.

## Production control and recovery

- “开始全平台自媒体” and “开始全平台日常制作” both send `scope=all` and `mode=daily` for all eleven accounts. “开始今日自媒体” sends `scope=today` and `mode=daily` for today's Beijing schedule.
- Daily production keeps the same quality checks and rendering process. Isolate account-specific content failures and continue with eligible accounts. Report `daily_complete` for full delivery or `partial` with the missing accounts. Shared preflight, authorization, admission and cost limits apply to the batch. Request no GPU lease without eligible videos.
- Of these four commands, only “开始全平台验收” sends `scope=all` and `mode=acceptance`. Prepare all eleven accounts before compute admission and finish every local review before the first external write. External systems cannot commit atomically. Count only `single_11` as a single-run acceptance. Report `resumed_11` separately.
- Only an explicit owner command in the private host can request cancellation. Disconnects do not cancel work. The sixteen MCP tools remain unchanged in number. Preserve existing drafts and cloud files. Reconcile ambiguous receipts read-only. Never resubmit while cancellation or reconciliation is pending.
- A new request needs a new originating message ID. The four chat commands take no recovery parameters. Authorized Studio MCP recovery uses `resume_from` with `scope=all`, the original mode and the same sources. For daily recovery, list only undelivered `accounts` with no external writes started. Never resume a strict run in daily mode. Revalidate the strategy, approvals, asset digests and gates. Revalidate cached speech segments and regenerate only expired or absent segments. Never resume in-flight inference.
- Distinguish lease release from shutdown, shared reuse and unconfirmed cleanup. Attribute shared usage only to the observed lease interval. Correct only failed script fields and recheck the complete script. Unsupported first-person experiences remain blocked.

## Studio 5.3.1 production entry and receipts

1. Only the host may submit `studio_run_workflow` once per batch after explicit confirmation. Supply the reviewed scope, mode, plan digest and `use_llm=true`. A direct MCP call with `scope=all` still defaults to strict acceptance when `mode` is omitted. Research and internal previews do not authorize production. Limit delivery to three draft inboxes with readback and eight manual packages. Never auto-publish.
2. Bind `client_request_id` to the confirmation message and use the returned 32-character `workflow_id` for `studio_job_status`. Recover a lost receipt by request ID. Use `active=true` or `recent=true` for read-only discovery. Never guess the newest job or resubmit on timeout. Stable IDs survive the ten-minute equivalence window. A 12-character `content_id` identifies a work, and `external_id` identifies a platform draft. Legacy `job_id` depends on context. Check `ok` and `error` for business errors such as `code=-32004`.
3. Account-specific changes must never set global topic fields. Only a separately authorized global override supplies `topic`, `topic_version` (e.g. `topic-8-v2`) and `evidence_urls`. Configure `STUDIO_APPROVED_TOPICS_DIR` and, in production, `STUDIO_APPROVED_TOPICS_DB`. A trusted approval service verifies official HTTPS articles and records separate production consent. Title, version, approval age and sources must match. Allow additional exact domains via private `STUDIO_TRUSTED_SOURCE_HOSTS`. Missing evidence stops work with `zhihu_evidence_required`. Keep the pet account on its own schedule.
4. Report only recorded `progress.events` by sequence and timestamp. Rendering, review, draft readback, manifest verification, lease release and power-off are distinct. Every 5 seconds the server checks closed metering windows for shutdown evidence. A busy ledger may skip an event so GPU teardown can proceed. Reconcile unknown receipts by their original identifiers.
5. Normal delivery records local SHA-256 and verifies the remote manifest. Independently check downloaded contents with `python -m content_platform.studio.audit_download 'platform/YYYY-MM-DD-topic'`. Require a zero exit status and `verified=true`. Chat previews and offline simulations cannot establish live delivery.

### Production and final review

Accept only current, account-specific Studio receipts and gate evidence. Never substitute chat cards, flat text graphics, locally assembled previews or a successful tool call for an approved deliverable. Keep internal reviews separate from delivery.

- All three article accounts check contrast, entropy and local detail in covers, original illustrations and exposed artwork. Only diagrams with the expected geometry, nodes and arrows qualify for diagram checks. Verify the visible image strips and diagram on carousel cards. Keep semantic, depth, privacy and visible AI disclosure checks.
- Use the scheduled workflow for daily production. An external topic for `studio_generate_bundle` requires `topic_version` and `evidence_urls`. The `generate` command accepts `--topic-version` and repeated `--url` arguments. Compare current sources and review evidence before reusing any archive.
- Require four inference steps and the shot count specified for the account and mode. Six-step experiments are offline only. Check music before mixing, review the actual handoff text and media, and bind each upload to its final review evidence.

> The following sections preserve historical implementations and acceptance procedures. Use the 5.3.1 rules above for current shot counts, admission, review and confirmation.

## 5.0.3 historical notes


Only offline tests and read-only production checks are in scope. Live speed, review pass rates, external receipts, billing and idle shutdown still need measurement. This section takes precedence over older notes.

### WeChat verification

- Decode the official account QR in the source, resized copy and three positions in the encoded outro. Register the Channels card, owner, version and code region privately. Check the dots and sharpness. Keep `qr_destination_verified=false` without independent confirmation. Check the fixed call to action in the article HTML. Card OCR is advisory.
- Register `STUDIO_WECHAT_MP_TARGET_SHA256` for the approved UTF-8 destination, `STUDIO_SHIPINHAO_QR_SHA256`, `STUDIO_SHIPINHAO_QR_ACCOUNT` and `STUDIO_SHIPINHAO_QR_VERSION` in private settings. The default `STUDIO_SHIPINHAO_QR_KIND=solar` requires `STUDIO_SHIPINHAO_QR_BOX` as a square in original pixels, given as comma-separated left, top, right and bottom edges. Legacy square codes need explicit `standard` mode and decoding. Approve replacements independently. Keep private images and registration values out of source control.
- Leave `STUDIO_SHIPINHAO_QR_CONFIRMATION` unset without an actual scan. A confirmation JSON record binds sha256, account, version, observed_account and a timezone-aware confirmed_at. Check `trusted_source_verified`, `image_integrity_verified` and `qr_destination_verified` individually in delivery records and `receipt.json`. The first two permit card image acceptance. The last one reports independent destination evidence. Leave unknown historical fields unset.

### Requests and acceptance

- Equivalent requests share a workflow ID while queued or running and for ten minutes after completion. Poll `studio_job_status` with the original workflow `job_id`. A duplicate warning gives the content ID `original_job_id` for packet and receipt reconciliation.
- Studio compares saved and unresolved drafts automatically. Use `STUDIO_EXCLUDE_DRAFT_JOBS` only for additional mandatory checks. If five-character runs cover at least 80% of the shorter title or body, reconcile the original content job without another write. Preserve unresolved receipts. Zhihu blocks unsupported topics before composition with `zhihu_evidence_required`. Supply relevant evidence or choose a supported topic.
- Track `gpu_inference_s` including queue and polling, `gpu_transfer_s` and `vlm_review_s` separately. Each on-card review has at most 40 seconds, subject to remaining first passes and cleanup. Retry the original clip on transport failure. Seven accounts share 14 segments and four motion redraws per batch, at most two per shot. Each still has two separate redraws. Keep four steps, 49 frames at 16 fps, the 2,700-second limit and the 5 GiB floor. Require each native three-frame score to reach 8.5 and all boolean checks to pass.
- After the owner confirms the preview, the host submits `studio_run_workflow` once with the confirmed `scope`, `mode`, `plan_digest`, `use_llm=true`, confirmation `client_request_id` and optional `account_overrides`. Read back three drafts. Deliver the carousel and seven videos as manual packages only. Check three tracks, cloud completeness, cleanup and shutdown. Never publish automatically.

---

## Studio v5.0.2 historical handover

This rollout covers offline tests, installation and read-only connectivity checks. Live speed, quality, cost and completion across all 11 accounts are unmeasured. Previous clips belong to earlier runs. See the [design review and budget examples in Chinese](REVIEW_STUDIO_5_0_2.zh.md). The following rules supersede the historical notes.

### Before a run

- Keep exclusive admission and renewable leases. With shared compute enabled, the full workflow requires two real actions per video. Validate draft access, delivery tools, both source codes, cloud storage, scripts, narration timing and music rights before admission. An unreadable Channels code blocks the run with `channels_code_unreadable`. Use a standard QR for the owned destination that can be independently decoded.
- Identify each invalid field and its reason. Allow one focused revision and run all checks again. Freeze the approved action and starting pose. Never insert private model responses in diagnostics.
- Use the opening and penultimate scene of each account, exactly 14 physical segments. Regular illustrations and other backgrounds use separate routes. Prepare all starting images before two rounds of motion across accounts. Allow four motion redraws per batch under the per-shot limits above. Each still has two separate redraws. Recompute remaining time from observations. Keep the 2,700 second cap and the 5 GiB floor. Reconcile interrupted jobs against the original lease and directory ownership before new inference.
- Wan 2.2 I2V-A14B uses FP8 experts, LightX2V, Euler/simple, CFG 1, shift 5 and tiled decoding. Default `STUDIO_WAN_STEPS=4` splits 2+2. Reserve 6 (3+3) for controlled comparisons. Use 49 frames at 16 fps, 480×832 or 832×480, aspect-preserving scale and centered crop. Keep 98 frames at 24 fps for each action and native 1080p graphics.
- Verify starting pose and digest, native frames 0/24/48 and uniform samples. Require all three scores ≥8.5 and every boolean. Apply feedback only to generation. Retry review transport on the same artifact. Check actual terminal-frame visibility after transitions and alignment of all three editable tracks.
- WeChat uses the larger 64-bit hash distance for triage. At most 4 is a candidate, 5–10 needs extra scrutiny, above 10 fails. Require correct origin, order, geometry, local structure, critical text and numbers, and decoded destinations. Preserve all independent Zhihu cover verdicts. Reconcile uncertain drafts by original handle only, with no duplicate write.

### Owner acceptance

Verify both codes, draft permissions, topics and prior exclusions. Confirm the topic preview before the host submits `studio_run_workflow` once with the confirmed `scope`, `mode`, `plan_digest`, `use_llm=true`, confirmation `client_request_id` and optional `account_overrides`. Poll the original ID with `studio_job_status`. Require three independently verified drafts, one carousel and seven manual video packages, two approved actions per film, complete three-track exports and cloud readback. Verify cleanup, zero leases, idle shutdown and actual billing separately. Never publish automatically.

---

## Studio v5.0.1 historical handover

Studio v5.0.1 adds exclusive GPU admission, a batch deadline, storage checks and monthly metering. It retains seven templates, owned WeChat links, topic-based music, final checks and the 16 MCP tools. The instructions below describe deployment and acceptance. Offline tests and older receipts cannot establish live motion generation or automatic shutdown.

### Shared GPU prerequisites

- Separate Studio, the private controller, headless ComfyUI and the existing avatar service into distinct Linux service roles. Give ComfyUI its own user, virtual environment, model and cache directories, supervised startup and tunnel. Listen only on loopback. Leave avatar ports and working directories alone. Keep cloud management privileges out of Studio. Limit the controller to the operations below.
- `STUDIO_GPU_MODE` defaults to `off`. Only explicit `auto` attempts shared inference. Privately configure `STUDIO_GPU_CONTROL`, `STUDIO_GPU_LEASE_DIR` and `STUDIO_GPU_ACTIVITY_FILE` with absolute paths free of symlinks. The controller must be executable with group and other writes disabled. Share the lease directory and activity file with the shutdown watchdog, outside read-only knowledge storage. Use loopback HTTP origins with explicit ports and no credentials for `STUDIO_GPU_AVATAR_URL` and `STUDIO_COMFY_URL`.
- `STUDIO_GPU_BUDGET_SECONDS` and `STUDIO_GPU_MAX_BATCH_SECONDS` both default to 2700. The smallest of the two settings and 2700 seconds wins. Zero or invalid settings prevent wake-up. The deadline runs from lock acquisition through startup, generation and review. Expiry stops further GPU work, initiates release and records `gpu_batch_timeout_capped`. Cleanup and idle shutdown can extend billable time beyond 45 minutes.
- The private controller must check the target data volume after startup and before rendering. Refuse writes below 5 GiB with `disk_low`. Refuse inference if capacity is unknown. Reserve space for avatar work, base weights and caches. If less than 55 GB remains, skip the optional poster model and keep `STUDIO_GPU_POSTER=z_image`. Use `qwen_image` only with sufficient capacity and validated weights.
- Official model cards for [Z-Image-Turbo](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo), [Qwen-Image](https://huggingface.co/Qwen/Qwen-Image) and [Wan2.2-I2V-A14B](https://huggingface.co/Wan-AI/Wan2.2-I2V-A14B) specify Apache-2.0. [ComfyUI](https://github.com/Comfy-Org/ComfyUI/blob/master/LICENSE) uses GPL-3.0. Independently verify sources, licenses and checksums for the actual converted weights, encoders, VAEs, acceleration LoRAs, nodes and assets. Record versions. Model licenses alone cannot establish rights to the finished work.

### Private controller and shutdown protection

Provision a regular `.lock` file at the absolute path in `STUDIO_GPU_ADMISSION_LOCK`. Disallow symlinks, additional hard links, and writes by group or others. Every avatar, direct inference and Studio entry point must acquire an exclusive `flock` on that same file before taking the watchdog lock and registering its lease. Never remove or replace the lock file. A health check alone cannot enforce mutual exclusion.

- An idle `/health` response requires `ok=true`, `busy=false` and integer `active_jobs=0`. When locked it must report `busy=true` and the actual occupancy. Studio holding admission requires `ok=true`, `busy=true`, integer `active_jobs=1`, `owner=studio` and an integer `owner_pid` matching its own process. Reject unknown states, other owners and invalidated locks.
- Test contention in both directions. While one process holds admission, the other must fail to acquire it and the watchdog must remain busy. Verify acquisition after release. The cold-start controller leaves already-running instances to their current users.

`gpu_worker.py` invokes `<controller> <action> <lease_id>`. Success requires exit code zero and a single accepted response on stdout.

| Action | Response | Requirement |
|---|---|---|
| `preflight` | `ready` | Check admission coverage and service isolation. A bypass or unknown condition must prevent wake-up. |
| `state` | `Stopped` or `Running` | Check other leases and cloud state under admission. A cold-start controller must decline an existing running instance. |
| `start`, `ready` | `starting` or `Running` for start, `starting` or `ready` for readiness | Start only from stopped after creating a lease. Allow up to 480 seconds for cold start, background warm-up, verified native cache release and renderer readiness within the batch budget. |
| `reserve`, `check` | `exclusive` | Verify identity, service readiness and free space. Recheck on heartbeats and before submissions. Stop submitting on failure. |
| `release` | `released` | Ensure this batch has stopped. After verifying downloads, remove its artifacts from isolated ComfyUI `output/` and `temp/` directories. Also clean up on errors. Never touch other workloads or weights. |

The lease records the process, batch and timestamps. Renew every 15 seconds with 90 seconds of validity. Use `finally` to release this batch, remove its own lease, update activity and unlock, including on errors. Reconcile any unconfirmed cleanup before the next batch. With no other work, the watchdog uses a 300-second idle threshold. Record release, watchdog action and independent confirmation of `Stopped` separately to account for polling delays.

### From five acts to three-frame review

1. In `auto`, `studio_run_workflow` with `today` or `all` first prepares copy, character and setting notes, narration and shots. Plan the first three seconds, problem, solution, payoff and call to action. Separate `keyframe_prompt`, `motion_prompt` and `negative_prompt`. Keep AI pitches out of pet stories. After text and platform gates, `production.run_batch` processes waiting items sequentially in one shared session.
2. Under `workflows/`, use `t2i_keyframe.json`, `t2i_poster.json` and `i2v_action_clip.json` for keyframes, optional posters and motion. Douyin Pets, Kuaishou, YouTube Shorts and TikTok animate all shots. Douyin AI, WeChat Channels and Bilibili animate the hook, problem and payoff, retaining instructional sections and platform endings. Shoot 81 frames at 16 fps in 720p per clip. Extend from each preceding last frame to cover narration and transitions, then conform to the 24 fps timeline. Never pad with loops, freezes or slow motion.
3. `motion_review.py` decodes each source clip's first, middle and last frames. Require `gpt-6.2-sol` to confirm image observation and explicitly pass anatomy, action match and character continuity, each at 8.5 or above. Only privacy- and platform-screened feedback may revise the motion, subject to the current per-shot limits. Reject incomplete clips, missing evidence, static frames and failed scores. Strict mode blocks video delivery if the complete motion set fails. Normal operation permits fallback under all existing checks.
4. Release the lease before finishing up to four items concurrently, subject to the configured limit. Check `cinema_evidence.json`, `evidence/*.triptych.png` and delivered assets for hashes, captions, audio, actual motion and the three-track JianYing project. A v4.2 fallback still requires all final gates. If Remotion template composition fails, keep the result for local preview only.

### Receipts and deployment acceptance

- Compare `receipt.json` with delivery details. `render_backend` distinguishes `digital_24g_wan22` motion, `digital_24g_t2i` illustrated articles and `v42_fallback` edits. `gpu_images_count` counts images. `i2v_shots_count` counts approved motion shots without counting continuations separately. `vlm_motion_score` is the lowest clip mean across its three dimensions. `gpu_fallback_reason` explains fallback.
- Overview `gpu_24h` sums recorded allocations and costs for verified deliveries in the past 24 hours. New estimates use `gpu_elapsed_s × 2.37 ÷ 3600` and exclude idle shutdown time. Prior receipts retain their original values.
- The monthly card uses `gpu_month`. Point `STUDIO_GPU_BILLING_PATH` at a private, read-only JSONL feed with a unique `window_id` per power window and Unix timestamps `started_at` and `stopped_at` in seconds. A start event may use `null` for the end. Append a confirmed end with the same identifier and start. The meter clips closed intervals to the Beijing calendar month, merges overlaps and estimates CNY 2.37 per hour including recorded startup and idle time. Motion shots come from verified or retired Wan deliveries created this month. Investigate `pending` for open windows and `unavailable` or `invalid` for missing or conflicting data. Never infer missing uptime from receipt allocations. Check actual charges with the provider.
- For live motion acceptance, set `STUDIO_GPU_MODE=auto` and `STUDIO_REQUIRE_WAN_MOTION=true` in an isolated process. Submit `studio_run_workflow` once with `scope=all` and `use_llm=true`. Poll `studio_job_status` using the original identifier. Prepare up to four scripts and narrations concurrently, allowing one bounded correction for a generated storyboard. In one GPU window, prioritize Douyin AI, WeChat Channels and Bilibili, then the remaining videos and articles. Verify a positive motion shot count, the Wan backend, review score and source evidence per video. A blocked local receipt may have a null backend when no film was rendered. On network failure after obtaining a WeChat draft ID, retry the read once using that same ID. Never resubmit an uncertain remote write.
- For a separately authorized rerun, select new article topics. Set `STUDIO_EXCLUDE_DRAFT_JOBS` in that process only to a comma-separated list of saved or unresolved article job IDs. Before upload, Studio checks the original packets and intents. It blocks unverifiable evidence, normalized title duplicates and five-character overlap covering at least 80% of the shorter body. Keep and account for each run separately.
- Deploy through `deploy_files.py` and verify service health, protected file baselines and read-only notes. Test denied starts, busy status, budget exhaustion and release on failure first. Then run one authorized all-account batch. Record startup, watchdog busy status, peak VRAM below 24 GB, review strips, seven templates, music ducking, WeChat end card, draft readback, complete cloud handoffs and shutdown. Mark fallback, blocked and unverified items individually when live evidence is missing. Never publish. To revert, disable strict mode, restore `STUDIO_GPU_MODE=off` and reload Studio. Reconcile in-flight jobs and receipts before retrying. Back up and hash-check old test artifacts before retirement as described below. Preserve the ledger.

### Account contracts and boundaries

Generation and acceptance both use `playbooks.get_playbook(platform)`. Juejin, Zhihu and WeChat accept drafts only. Xiaohongshu and all video accounts are manual handoffs, with no automatic uploads. Keep working files outside the read-only knowledge and Obsidian trees. Legacy scripts cannot replace final Studio checks.

| Account | Output | Editorial requirements |
| --- | --- | --- |
| `juejin` | 1280 × 720 cover, 1800–2800 body units | Practical AI tools, short runnable code and output checks, at least three in-body figures |
| `zhihu` | 1280 × 720 cover, 1800–2800 units | Everyday question, comparison table and traceable citations, at least three figures |
| `wechat` | 900 × 383 cover, 1800–3200 units | Workplace problem, safe center crop and checklist, at least three figures |
| `xiaohongshu` | 1080 × 1440, 5–7 cards | Photographic cover, one step per card, diagram and comparison |
| `bilibili` | 1920 × 1080, 60–120 seconds | `bili_explainer` · Landscape chapters with a left outline and a right demo |
| `douyin_ai` | 1080 × 1920, 35–60 seconds | `ai_chat_demo` · Dark chat bubbles for AI edits and corrections |
| `douyin_pet` | 1080 × 1920, 30–50 seconds | `warm_journal` · Warm photo frames, soft dissolves and a veterinary disclaimer |
| `shipinhao` | 1080 × 1920, 45–75 seconds | `light_magazine_split` · Light editorial split comparing a workplace mistake with its fix |
| `kuaishou` | 1080 × 1920, 30–55 seconds | `street_bold_sticker` · Everyday scenes with bold yellow and black step stickers |
| `youtube_shorts` | 1080 × 1920, 30–55 seconds | `yt_clean_tech` · Airy layout, highlighted English keywords |
| `tiktok` | 1080 × 1920, 25–45 seconds | `tiktok_kinetic_pop` · Fast English cuts and bouncing words in the lower half |

Juejin shows readers how to use a practical tool with a short runnable example, expected output and limits. The other ten accounts serve beginners. Choose one question from work or everyday life, demonstrate a solution and show how to check the source. Keep citations, figures, depth and compliance checks. Reserve the pet account for everyday pet care.

`PlainLanguageGate` covers the master and general-audience accounts. State a problem, benefit or question in the first 30 characters of the body or opening narration. Titles, image markup and links cannot supply the hook. A title containing a flagged engineering term, an unexplained term in the opening or two unexplained terms within 100 characters block delivery. Follow necessary terms with familiar analogies and reproducible steps. Check all visible Xiaohongshu card text. Juejin is exempt only from this readability check.

### Configuration and preflight

- Use Python 3.11 or later. Install the project with `studio-media`, Playwright, Chromium, Chinese fonts, rclone, yt-dlp, FFmpeg 8 and ffprobe. The video enhancement layer needs Node.js and the dependencies listed in `remotion_studio/package.json`. Use `STUDIO_REMOTION_DIR` for a separate template directory and `STUDIO_CHROMIUM` for the browser. Verify that FFmpeg supports subtitles, transitions, compression and loudness filters.
- Configure the text model privately. Visual review requires an image-capable `gpt-6.2-sol` model on a loopback `openai-responses` route whose base URL ends with `/responses`. Keep credentials, private service addresses, sessions, internal paths and raw runtime evidence out of the public repository.
- Test in a separate workspace. Use explicit `offline_only=True` only for isolated testing. Unavailable production models, missing images, incomplete visual evidence or failed reviews block delivery. Passing text checks still requires final artifact review.

### Private access and dual listeners

1. Configure `STUDIO_WORKSPACE` and `STUDIO_AUTH_TOKEN_FILE` privately and restrict read access to the credential file. The default listener uses loopback. For direct NetBird access, set `STUDIO_EXTRA_BIND_HOST` to the device’s assigned RFC 6598 interface address. Admit only authorized peers through network policy. The second listener requires authentication and accepts only loopback or RFC 6598 addresses. Wildcard and public binds are rejected. A valid address alone cannot establish peer authorization.
2. Distinct addresses share a port, process, ledger, session manager, dashboard and concurrency limit. If the second address is unavailable, the service retries binding every 15 seconds while loopback remains usable. To disable direct access, remove the extra setting and restart the service.
3. Test loopback and an authorized peer separately. Unauthenticated requests to `/dashboard`, `/api/dashboard/*`, `/health` and `/mcp` should return 401. A signed-in browser can use a dashboard session. Health and MCP require request authentication. Writes must match the active listener’s `Host` and use a same-origin `Origin` when supplied. Authenticated cross-origin writes should return 403. Compare active strategy versions across both listeners. Confirm `5.0.1` via MCP `initialize` and 16 tools via `tools/list`. Loopback tests cannot establish peer reachability.

### WeChat cross-promotion and readback

Verify ownership and the destination account of each official image. Replace these placeholders with private absolute paths readable by the service account. Use restrictive file permissions such as `0600`. Keep originals, screenshots and videos containing codes, remote image links and raw receipts private.

| Private setting | Original image | Placement |
| --- | --- | --- |
| `STUDIO_SHIPINHAO_QR_FILE=<CHANNELS_IMAGE>` | Official Channels code | Official Account article footer |
| `STUDIO_WECHAT_MP_QR_FILE=<OFFICIAL_ACCOUNT_IMAGE>` | Square Official Account code | Separate Channels end card |

1. **Official Account draft**. Check `wechat.html` for `<!-- studio:wechat-ecosystem-cta -->`. When saving the draft, upload the Channels image separately through `cgi-bin/media/uploadimg` and put the WeChat CDN image at the end. For images wider than 1080 pixels, send a temporary PNG scaled proportionally to 1080 pixels wide to avoid resizing by the editor. Delete that copy after upload. Keep the private original and all image comparisons intact. Fetch the draft independently through `cgi-bin/draft/get`. Check the single invitation, last image position and remote image details against the original. WeChat may strip comments or rewrite image URLs. Exclude the footer from both the body length and the three required illustrations. Verify `cross_promo_qr_embedded=true` in the archived `receipt.json` and check `verified`, `cross_promo_qr_at_end` and `cross_promo_qr_pixels_sha256` under `qc.readback`. Reconcile a failed readback with the existing draft before retrying.
2. **Channels handoff**. Use a clear square Official Account image between 320 and 4096 pixels per side. Reserve 2.75 seconds after the main content, narration and captions for a centered 640 × 640 code and a music fade. Verify `outro_qr_embedded=true`, `outro_qr_size`, `outro_duration_s` and `outro_evidence`. Compare frames near the start, middle and end of the encoded outro with `evidence/shot_outro.png` and the original. Check the actual scan destination separately in WeChat. Image similarity verifies only the artwork.
3. **Missing files and compliance**. A missing setting or file selects fixed text guidance and sets the corresponding flag to `false`. Never fabricate a code or count text guidance as a verified code. Only the exact approved copy inside the corresponding platform’s structured block is eligible. Continue blocking contact requests and external promotion in article or narration text. A failed upload, readback or final review must block acceptance.

### Music installation and matching

In the private configuration identified by `STUDIO_LEGACY_CONFIG`, set `sources`, `license_grants`, `native_quality_script` and `native_quality_sha256` under `audio_plan_resolver`. Prefer local CC0 1.0 recordings with verified provenance. The four base categories also accept CC BY 4.0 with attribution details. The two additional categories require CC0 1.0. In both cases, the grant record must cover the target platform, commercial use, derivatives and embedded background music. A royalty-free label alone is insufficient. Each source specifies `audio_path`, `record_path` and `category`. The corresponding `bgm_source.json` should document source, title, artist, licensing evidence, the same category and an allowed `style`. Catalog order carries no style information.

| Category | Sound | Allowed styles |
| --- | --- | --- |
| `tech_pulse` | Light electronic pulse | `synth_pop_electronic`, `light_electronic` |
| `office_lofi` | Relaxed office beats | `lofi_chillhop`, `lofi`, `chillhop` |
| `pet_warm` | Acoustic guitar or light piano | `acoustic_guitar`, `soft_piano` |
| `global_upbeat` | Upbeat pop drums | `upbeat_power_pop`, `pop_beat` |
| `lifestyle_bright` | Bright lifestyle and food | `acoustic_pop`, `ukulele`, `light_electronic`, `pop_beat`, `acoustic_guitar`, `lofi_chillhop` |
| `pet_playful` | Playful pet scenes | `playful_acoustic`, `ukulele`, `pizzicato`, `acoustic_guitar`, `soft_piano`, `playful_instrumental`, `lofi_chillhop` |

1. **Prepare the library**. Keep at least four recordings in each of the first four categories. A recommended 21-track setup adds three `lifestyle_bright` and two `pet_playful` recordings to the 16 base tracks. Pass the complete list to `content_platform.studio.music.install_library(config, sources=sources)` or omit `sources` to use the private configuration. The installer checks rights, spectral quality, file hashes and decoded audio fingerprints from the first 40 seconds before replacing `instrumentals/library.json`. Keep recordings, rights records and the catalog private.
2. **Describe the sound**. Listen to each recording and set `mood_tags`, `energy` and `avoid_topics` in its `bgm_source.json`. Use arrays of lowercase tags and an energy level of `low`, `medium` or `high`. Example moods include `["bright", "food", "lifestyle"]` for a lively kitchen demo and `["warm", "playful", "pet"]` for pet play. Use `[]` for no exclusions. Category defaults fill missing fields in older records while preserving the original rights evidence.
3. **Verify selection**. Both topic and narration inform the scene. Apply exclusions before rotating the closest matches via `rotation.sqlite`. Cooking and household tips favor bright music. Playful pet scenes favor warm, lively music and resting pets favor gentle tracks. Exclude dark electronic music from household, food and pet topics. Automatic rotation omits `Strange Signal` and `Nocturne Op. 15 No. 1`. Recheck platform rights and audio and provenance hashes at selection. Stop on `no_matching_music` when no suitable track remains.

### Topic selection, orchestration and tracking

1. `trends.py` reads sources for the four lanes, RSSHub and public technical sources, with the optional `STUDIO_WECHAT_RSS_URLS` setting. It filters and deduplicates by lane and records new, rising, steady or cooling signals. General hot lists are blocked before connecting. A batch keeps its strategy version. Each account metric tracks its own observation date. Preview renders without Remotion cannot enter final delivery. Only Bilibili uses on-screen comment and coin invitations. Other accounts check for misplaced calls to action at storyboard and final review.
2. Public video research uses yt-dlp without publishing account sessions to analyze title patterns, tags and opening structures. Bilibili probes run serially. On rejection, throttling or a login requirement, further active probes stop for that run and Studio checks public ranking evidence. Never attach publisher cookies, sign-in state or private browser profiles to competitor research.
3. Optional `viral-snapshot.json` belongs in the workspace root. It contains `source_statuses` and `samples`. Eligible `douyin` and `xiaohongshu` samples have timezone-aware `published_at` and `observed_at` timestamps. Publication cannot follow observation. Observations must be less than seven days old and cannot be in the future. Only native evidence accepted by `hot_viral_intelligence` contributes to ranking. Leave missing, stale, insufficient or failed sources unmeasured.
4. The weekly review combines 30-day first-party weights, comparable content structures and current heat. `trend_intelligence.accounts` in `weekly_strategy.json` holds each account’s topic, hook, long-tail terms, tags and engagement prompt. The dashboard reads the active version. Refresh counters with `studio_sync_metrics` before a manual review when needed.

**Check rankings.** Compare `status`, `count` and `matched` under `pre_analysis_report.sources`. Sample titles for popular science, mobile and office productivity, household tips, AI curiosities and everyday pet care. Keep gossip and sensitive topics out. Preserve zero matches when no collected titles qualify. Report throttling and unavailable sources separately.

**Verify the analysis.** After refreshing metrics manually, call `studio_review_week` and track the job to completion. Compare the active SQLite strategy with `weekly_strategy.json` and open `pre_analysis_report` in the weekly strategy panel. Check observation time, cache status, source availability, sample counts, matches, `keywords`, `patterns` and `snapshot_status`. First-party results cover 30 Beijing calendar days. Views, likes and saves are separate sums. Completion rate is the mean across measured works. Check each field’s sample count and leave missing values empty. Initial setup and offline reviews skip live collection.

**Verify the choice.** Inspect the topic, `topic_reason`, hook, keywords and results under `accounts`. The four non-video accounts have a null `visual_recipe`. Each video account has its own template in the table above. The active report and topic guide pacing, transitions, camera moves and highlights. Compare representative frames from all seven finished videos side by side. Pay special attention to the backgrounds, brightness, caption placement and motion of Channels versus Kuaishou and Shorts versus TikTok.

Inspect each video’s `receipt.json` for `template_id`, `pacing`, `transitions`, `camera_moves`, `highlight`, `accent`, `bgm_mood` and `reason` under `visual_recipe`. `bgm.category` identifies the account’s planned category. `bgm.semantic_pool` identifies the actual recording family. Check `bgm.id`, `bgm.style` and `bgm_match_reason`. Compare the shots and transitions in `cinema_evidence.json` with sampled frames. Only count a Remotion render when `renderer=remotion+ffmpeg`. For a fallback, preserve the cause, actual renderer and full review.

For long jobs, start `studio_run_workflow` and poll `studio_job_status`. To prepare just one platform, pass a single-item `platforms` array such as `["juejin"]` to `studio_generate_bundle`. Include traceable public `evidence_urls` and reproduction details. Select only the required accounts to avoid unnecessary rendering. A global topic must never override the pet-only lane.

### Six mandatory checks and their evidence

1. **Account and language**. Inspect lane, dimensions and language. International video scripts, visible copy, narration and subtitles are English only. Keep bilingual notes in the handoff card. Bilibili requires landscape. Pet content must retain a veterinary disclaimer.
2. **Article depth**. The master requires 2200–3000 units. `gates.body_chars` counts each Chinese character or contiguous alphanumeric word and excludes image markup and URLs. Require three distinct level-two sections and a runnable example, comparison table or diagnostic checklist. Additional rules apply to code and citations. Allow two revisions. For a short article that passes the other checks, request independent analysis sections to fill the measured gap. Drop repeated passages and preserve complete sections and the original ending. Rewrite other rejections using specific feedback. Repeat the full review each time. Reject unresolved failures before generating illustrations.
3. **In-body illustrations**. `articles_visuals.py` uses `article_illustrator` to identify key passages and generates one sketched flow diagram plus two targeted section images from English visual briefs. `asset_cache` keys include platform, topic, section and prompt. Cache hits undergo review again. Compare file digests and decoded pixels for duplication. `asset_semantic_review` validates observations, subjects, relevance explanations and scores. Missing observations or scores below 0.72 require regeneration. Reject after a failed retry.
4. **Cover**. Standard channels try licensed stock, Cloudflare and OpenAI Codex in order. Juejin and Zhihu start with Cloudflare. Generate a text-free background and use Chromium for typography. Check contrast, crop safety, OCR, composition, lighting, legibility and distortions. Require at least 8.5/10, allowing up to two redraws. Match `cover.review.json`, the final SHA-256 and the archive receipt.
5. **Video and sound**. Check 4–6 scenes, background reviews, camera movement, transitions and captions. Remotion concurrency is capped at four. Record any overlay failure and keep fallback renders for local preview only. Verify voice ducking with `sidechaincompress`, a `loudnorm` target of −14 LUFS, 44.1 kHz stereo, music provenance and sampled frames. The three-track JianYing draft follows each platform's canvas. Desktop opening and re-export require independent verification.
6. **Compliance**. Retain privacy redaction, platform restrictions, anti-slop checks, visible and embedded AI disclosures under GB 45438-2025, and pet health safeguards. Fix content and repeat review after any mandatory rejection.

### Readback and incident handling

- Article bundles contain `<platform>.md`, `<platform>/cover.png`, the platform's `diagram.png` and section illustrations. WeChat also uses `gzh_design` to format `wechat.html`. Verify title, article, image and HTML digests before pushing. Independently fetch saved drafts to check body length, at least three valid remote illustrations in order, and the cover. Missing platform evidence leaves acceptance pending.
- Require `01_封面.png` and its review file to match the approved Xiaohongshu cover. Video packages include the final render, cover, SRT, handoff copy and three-track JianYing draft. Use `OneDrive/自媒体工坊/<platform>/<YYYY-MM-DD-topic>/`. Check expected files, byte sizes, omissions and archive status separately from platform readback.
- Preserve `receipt.json`, per-account quality evidence, representative covers and sampled frame paths. For `blocked`, `failed`, `interrupted` or uncertain receipts, distinguish production failures, remote acceptance and archive failures. Reconcile the external outcome before attempting a new draft. Store runtime evidence, external links and measurements in private operations records.

---

## v3.1 compatibility notes and history

> The connection and ledger reference below is retained for migration. Earlier workflows, aspect ratios, tool examples and measurements do not establish v5.0.1 acceptance.

## Studio v3.1.0 handover

Check `content_platform.studio.__version__` and MCP `initialize` → `serverInfo.version` for the runtime version. Distribution packaging has an independent version. Studio retains the original ten tools and adds six. See the [Studio skill](../skills/studio-ops/SKILL.md) for the operator workflow.

### From local tests to a shared workspace

1. Use Python 3.11 or later. Core article tools use Pillow and requests. Video installations also need `.[studio-media]`, FFmpeg, ffprobe and Chinese fonts. Install browser dependencies for the rendering workflow and configure rclone for cloud archives. Offline tests cannot establish access to live accounts.
2. Set `STUDIO_WORKSPACE` and point `STUDIO_KMM_NOTES_DIR` to the read-only knowledge tree. The default database is `studio_ledger.db` under the workspace. Override it with `STUDIO_DB_PATH` if needed. Keep all outputs, the ledger and the cloud archive outside the knowledge tree. Keep runtime data, private addresses, account sessions and private configuration out of the public repository.
3. Before migration, pause new writes, drain active jobs, take a consistent SQLite backup using the backup API and preserve artifacts and strategy history. Copying a live main database file alone can omit WAL changes. First open adds metric columns, daily observations and strategy versions. Conflicting legacy rows are preserved in `studio_metric_legacy_duplicates`. Before rollback, preserve new data and reconcile remote drafts to avoid accidental replay.
4. A single HTTP service holds a persistent WAL ledger. Browsers and MCP proxies connect on loopback port `18862`. Use SSH local forwarding for remote access. Provide a restricted `STUDIO_AUTH_TOKEN_FILE`. A configured `STUDIO_AUTH_TOKEN` environment variable takes precedence. Restart affected processes after rotating private configuration. Set both client and proxy budgets to 300 seconds. Keep authentication values out of commands, logs and source control.

```bash
python -m unittest discover -s tests/studio -v
python -m content_platform.studio.cli strategy
python -m content_platform.studio.cli strategy --history
python -m content_platform.studio.cli serve
```

### Orchestration and receipts

| Tool | Behavior |
| --- | --- |
| `studio_run_workflow` | After topic confirmation, submit the selected Beijing calendar slots for today or all eleven accounts. Scheduled times are advisory. Drafts and manual delivery packages require production consent. |
| `studio_job_status` | Poll the returned `job_id` to a terminal state. Check delivery, gates and archive status for each account. |
| `studio_strategy` | Use `preview` for the confirmation list. `recommend` evaluates topics read-only. `current` reads the active plan. `history` returns up to 52 versions. `save` submits editorial changes with the original version number. |
| `studio_review_week` | Start an asynchronous review of existing ledger data. For current counters run `studio_sync_metrics` first. |
| `studio_import_metrics` | Submit an array of cumulative observations in `records`. Invalid rows are identified by zero-based indices. |
| `studio_deliveries` | `list` retrieves the queue. After human confirmation, `mark_published` records local status and optional metrics without contacting a publishing API. |

The retained tools are `studio_scan_topics`, `studio_generate_bundle`, `studio_push_draft`, `studio_check_gates`, `studio_health_digest`, `studio_record_metrics`, `studio_sync_metrics`, `studio_build_video_pack`, `studio_build_podcast` and `studio_export_garden`. Expect 16 entries in `tools/list`.

`jobs.py` tracks work in `studio_workflow_jobs`. Identical requests with the same action and parameters share a queued or running job ID. Terminal states are `succeeded`, `failed` and `interrupted`. Reconcile deliveries before retrying interrupted work. There is no automatic replay. `delivery.py` records draft intent by platform, title and body. If the platform may have accepted a draft without returning a local receipt, check the platform console or a read-only endpoint first.

### Quality gates and delivery boundaries

`operations.py` reads the active plan. `publishers.py` and the video pipeline retain `EnterprisePIIGate`, `AntiSlopGate`, `PlatformComplianceGate`, `AIComplianceGate` and `PetSafetyGate`. Xiaohongshu must clear the gates before rendering or copying cards. Fix rejected content and preserve gate thresholds. Knowledge notes and the Obsidian tree stay read-only.

| Accounts | Successful delivery |
| --- | --- |
| `wechat`, `zhihu`, `juejin` | Drafts only. Archive the article, applicable HTML and illustrations, and `receipt.json`. Juejin and Zhihu provide editor links. Use the WeChat draft ID in the account console. The console URL only opens the account home. |
| `xiaohongshu` | Manual handoff only. Five 1080 × 1440 PNG cards, `发布粘贴卡.md` and a receipt. |
| `douyin_ai`, `douyin_pet`, `shipinhao`, `kuaishou`, `bilibili`, `youtube_shorts`, `tiktok` | Manual handoff only. A 1080 × 1920 MP4, cover, SRT, paste-ready copy, `jianying_draft/` and a receipt. International accounts include English or bilingual copy. |

An empty `STUDIO_RCLONE_REMOTE` disables upload. A remote name followed by a colon selects `OneDrive/自媒体工坊/<platform>/<YYYY-MM-DD-topic>/`. A dedicated root may be specified instead. `STUDIO_RCLONE_CONFIG` points to private configuration. Different jobs with the same topic on the same day get a short ID suffix. `sync.py` uses `rclone copy --immutable`, then recursive `lsjson` to compare expected paths and byte sizes. `verified` requires a nonempty manifest, `missing_files=[]` and `size_mismatch=[]`. Content hashes and platform draft readback require separate checks. `pending`, `local` and historical `unverified` receipts remain unverified.

`video.py` includes branded 1.5-second intros and outros in a single FFmpeg composition. Narration, burned-in captions and SRT share the shifted timeline. `jianying.py` exports a video track, audio track, text track and local assets. Structural tests cover references and time ranges. Opening and rendering in JianYing Pro 10.8 require a separate desktop test. Media dependencies use edge-tts 7.4 and RapidOCR 3.10.1. `video_qc_prescreen.py` accepts the modern result object and legacy tuple. Compare warmed-up `elapsed_s` and `avg_conf` on the same PNG and MP4 frame. If CPU performance lags, test `STUDIO_OCR_MODEL=mobile` and compare missed detections.

### Weekly strategy and measurement

- Schedule `python -m content_platform.studio.cli review-week --automatic` every Monday at 06:10 Asia/Shanghai through a system timer with the same environment and workspace as the service. Each weekly run refreshes observations and activates the new week immediately. Repeated automatic calls preserve an existing review or manual override for that week. Use `review-week` for a manual review and `--no-llm` for local rules.
- The first read creates a local baseline. `strategy.py` sends only aggregate signals and public topic seeds to the model. Missing routes, timeouts or invalid output fall back to documented rules. Baseline shares are 30% enterprise administration, 30% technical and open-source practice, 25% manufacturing and 15% pet knowledge. Reserved channels and discrete slots may cause rounding differences.
- The five editable fields are `calendar`, `pillar_mix`, `topic_pool`, `styles` and `experiments`. Shares must total 100. Each day has unique slot times and accounts. Pass versioned JSON to `strategy --save <file>`. Reload and merge after a version conflict. `studio_strategies` holds effective versions, mirrored to `weekly_strategy.json` and `weekly_strategy_history/<monday>-v<version>.json`. Avoid editing generated files.
- `metrics.py` concurrently reads `STUDIO_PERF_SNAPSHOT_PATH` and three statistics sources. Juejin and Zhihu use valid sessions from `STUDIO_LEGACY_CONFIG` or public identifiers from `STUDIO_JUEJIN_USER_ID` and `STUDIO_ZHIHU_USER_ID`. Each pass requests up to 30 and 20 recent articles respectively. WeChat uses `STUDIO_WECHAT_ENV_FILE` and optional `STUDIO_WECHAT_PROXY` for articles published on the previous seven complete Beijing dates, taking the latest cumulative detail. `40164` calls for an outbound allowlist check. Missing and timed-out sources do not block production. Inspect individual `collectors` statuses and keep draft receipts separate from engagement.
- `import-metrics <file>` accepts a JSON array. Each row needs `platform`, a work identity and one measured counter. Identity preference is `external_id`, then `job_id`, then title. The platform plus job ID or a unique exact title supplies missing delivery dimensions. Optional fields include `recorded_at` (ISO date or timestamp), `pillar`, `content_style` and `title_pattern`. Use cumulative `views`, `likes`, `saves`, `comments` and `shares`. Express `completion_rate` as a percentage from 0 to 100. Omit unknown values. The limit is 5000 rows for CLI/MCP or 500 per dashboard request.
- The 30-day view groups works by platform, pillar, style and title pattern. Each work contributes its last daily observation, without adding cumulative totals across dates. The score is `0.02 × views + likes + 2.5 × saves + 2 × comments + 3 × shares + 0.05 × completion_rate`. The pillar adjustment is `5 × (pillar mean / overall mean − 1)`, bounded to −4 through 6, or zero for a zero overall mean. Multiply baseline shares by `1 + adjustment / 10` and normalize. Exposure, reader and play counts have different definitions across platforms. These weights guide experiments and cannot establish causal effects.

### Dashboard verification

Unauthenticated requests to `/dashboard` and `/api/dashboard/*` should return 401. The login page exchanges a Bearer header for a session lasting at most eight hours with HttpOnly and SameSite=Strict. Logout invalidates it immediately. Session writes require same-origin requests and the `X-Studio-Request` header. MCP still requires its own Bearer header.

| Panel | Routes under `/api/dashboard/` and checks |
| --- | --- |
| Overview | `overview` shows the last successful calls from three clients, session days left, WeChat health, seven-day task counts and 30-day usage. Highlight fewer than seven days remaining. Missing rates mean unknown cost. Last-seen timestamps cannot establish live connectivity. |
| Delivery | `deliveries`, `thumbnail/<job_id>/<platform>` and `published` for local confirmation. |
| Metrics | `metrics` provides four-dimensional trends, weights, top and bottom five, plus batch entry. |
| Strategy | `strategy` reads the current plan and history and supports version-checked saves. |
| Actions and audit | `jobs` accepts `today`, `all`, `review` or `sync_metrics`. Poll `jobs/<job_id>` and inspect gate results via `audit`. |

**Delivery panel checks**

1. The panel defaults to all dates and current deliveries only. Filter by the Beijing calendar date of `created_at`. Today and the last 7 or 30 days include today. Custom ranges include both endpoints. Undated entries appear only with all dates selected.
2. Change the dates or toggle history and check the counts on all 11 platform buttons. Select a platform and verify that the list and summary update together. Check the total, verified and marked-as-published counts. Select the same platform again or choose All to clear the selection.
3. Match metrics by platform and `job_id`. If a metric lacks a job ID, require an exact title unique across all deliveries on that platform. Use the latest observation per work and field. Sum views, likes and saves. Average completion rates and flywheel scores separately over works with values. Count measured zeros and show “—” for missing data.
4. For ready deliveries with an archive path and status `verified`, `local` or `pending`, check that the local `receipt.json` matches the platform and job ID. A missing cover alone leaves a delivery current. When `has_cover=false`, show a platform color tile and skip the thumbnail request. Include history to inspect unverified legacy receipts, retired deliveries and unfinished work with their reasons. Load up to two previews at a time near the viewport. Each is bounded to 192 × 256 pixels and the original is preserved.
5. Check `today` in `deliveries` and inspect each entry’s `created_day`, `is_current`, `history_reason`, `metrics` and `has_cover`. Open the visual and music details to verify `template_id`, `bgm.id`, `bgm.semantic_pool` and `bgm_match_reason`. WeChat badges use `cross_promo_qr_embedded` and `outro_qr_embedded`. Treat absent legacy fields as unverified.

**Moving and restoring archives.** Before moving an old test directory, set `archive_status` to `retired` in its `studio_archives.detail`. Keep the original status, receipt, retirement time and reason. Never delete ledger records. The panel classifies unmarked moves as historical on the next read without modifying the ledger. Restore the directory in place and refresh to recheck. Explicitly retired entries stay in history.

Run the full test suite and secret scan before release. Separately verify platform drafts, cloud manifests, media timing, database restore and unchanged knowledge manifests. Keep deployment details, account receipts and measured production results in private operations records.

---

## Historical record · Studio v2 through v3.0.0

> The following sections preserve earlier architecture, milestones, settings and measurements. Tool counts, deployment examples and roadmap entries may be obsolete. Use the v3.1 guide above for current setup and verification.

> **Historical Public Mainline:** `3.0.0-studio` (Git commit `8be7dfd`, branch `main`)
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
| **Studio v3.0.0** | **`8be7dfd`** | **Full Performance, Consolidation & Security Overhaul**: `runtime.py` & `media.py` shared core, pooled `BrowserWorker`, DAG parallelism, single-pass FFmpeg & CV QC, WAL/SSRF/path hardening, 25/25 unit tests, 100% OCR review, live benchmarks | **Historically deployed and verified** |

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
| `STUDIO_RCLONE_REMOTE` | `onedrive:自媒体工坊` | Scoped remote base for `sync.py` |
| `STUDIO_PROXY_TIMEOUT` | `300` | Request timeout (seconds) for `scripts/media_studio_mcp_proxy.py` |

### 6.3 1-Minute Verification Commands

```bash
# 1. Run full unit tests (25 tests, zero cookies or network needed)
python3 -m unittest discover -s tests/studio -v

# 2. Run zero-cookie end-to-end offline demo
python3 -m content_platform.cli studio demo --output ./studio-demo --no-video

# 3. Start authenticated localhost HTTP / MCP server
python3 -m content_platform.cli studio serve
```

> **Fail-Open Behavior:** Missing optional packages (`playwright`, `Pillow`, `edge-tts`, `ffmpeg`, `cv2`, `rapidocr_onnxruntime`) never crash Studio APIs; affected stages gracefully degrade (stdlib PNG cards, silent WAV fallback, or skipped render/QC) and surface explicit `degraded_reason` / `reason` fields.

### Comparison playback and offline verification

English covers use the approved opening example. Later repairs and conditional exceptions cannot replace it. The full table stays visible as attention moves once from the baseline to the difference and conclusion. Independent visual vetoes retain failed dimensions and enumerated causes. Missing or malformed causes yield `missing_subcause` or `invalid_subcause`. Never infer the reviewer's intent.

Before model review, verify all five locked edits offline. Measure the encoded subject region at 25% and 72% of each scene (minimum difference 1.2), cuts (minimum 4) and cadence (target at most 2.2 seconds, delivery limit 3.5 seconds). Check duration, loudness, captions, covers, English OCR, three independent outro decodes where applicable and editable timeline re-encoding. Semantic review remains mandatory.

### Demo artwork and spoken focus

All demo covers use the approved opening example. A wordless photograph supplies the subject. Native type supplies the title and values. Inspect the photo for text, glyph clusters and grids before checking the composite for legibility, hierarchy and visual quality. Reuse requires a matching opening-example digest. Existing ledgers and checkpoint policy stay intact.

Match unique cells at speech boundaries across caption pages. Show a shared attribute and a changed attribute in separate rows with both source values. Offline regression includes actual row focus and negative photo fixtures. Motion alone cannot establish semantic agreement.
