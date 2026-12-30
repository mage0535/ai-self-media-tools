# AI Self-Media Tools

[中文](README.md) | Current version `5.3.1` | [Continuous Dev Guide (EN)](docs/CONTINUOUS_DEVELOPMENT_STUDIO.en.md) · [连续开发文档（中文）](docs/CONTINUOUS_DEVELOPMENT_STUDIO.zh.md)

Studio v5.3.1 produces platform-specific articles, carousels and videos for 11 accounts. Use MCP and a private dashboard to inspect topics, run schedules, review work and reconcile deliveries. A SQLite ledger tracks strategy versions, jobs and receipts.

## 5.3.1 Match each scene to its spoken line before allocating compute

### Account routing and delivery evidence

- Pick the topic, narrative and compute route before requesting a script. All four written formats use the creative rotation and filler checks alongside their own editorial and duplicate-draft checks. Daily runs isolate account failures. Storage, authority and global safety failures block the batch. Strict acceptance requires every selected account.
- Knowledge videos request demonstrations. An authorized presenter can add whole spoken clauses. Story shots bind a subject and emotion to a visible cause and the spoken line. Allow one local grounding correction before GPU admission.
- Each scene supplies ordered data for a source map, steps, comparison, metric, input and output, branch, or observation and response. Require independent checks for demos, explicit labels for hypothetical examples, and approved sources with matching excerpts for external claims. The first three seconds must establish value. Keep the account’s own engagement rules.
- Verify the final MP4, caption-free moving picture track, voice, music, effects and editable subtitles. The `draft_roundtrip` evidence checks timeline re-encoding and keyframes. Report native editor export separately.


Knowledge videos use Remotion to show steps, prompts, comparisons and sources. Keep `headline` for the screen, `narration` for complete punctuated speech and `anchor` for an exact phrase from that speech. Use only narration for voice and SRT. Name a consequence, contrast or missing detail in the first three seconds. Reject pasted titles, redundant passages, generic introductions and empty sign-offs. Both the picture and the explanation must advance within 3.5 seconds.

Run `studio_strategy` with `action=recommend` and inspect `pre_analysis_report.creative_pools`. Each account draws from six narrative structures and eight opening angles. Exclude its latest verified structure within 14 days. Only recent measured views linked to that account's work affect hook weights. Start with equal weights when data is missing. Check `retention` in the checkpoint and delivery evidence.

Edge-TTS is the default. Check pause trimming, word or phrase highlighting, transition sounds and a final mix targeting −14 LUFS. Expressive voices and presenters require separate authorization and working adapters. Busy, unconfigured or timed-out presenters leave the demonstration intact. Use the [voice and presenter integration guide (Chinese)](docs/STUDIO_VOICE_BRIDGE.zh.md) to check the actual engine and presenter state. Report simulations separately from live evidence.

### Requirements for native Wan shots

Use eye-level framing and specify the subject, starting pose, single action and final pose. Extreme viewpoints fail before rendering. For a rejected pose, check `pose_reason` in the frame receipt. Each redraw uses different guidance while the review brief stays fixed. Verify distinct `prompt_sha256` values and one `brief_sha256` across takes.

For new production, set `motion.prop_id` to `person` or `pet`. Specify the subject, the emotion behind the spoken problem and a visible cause in the setting. Reject unrelated head turns. Each shot needs one clear action. Hand and object displacement are unnecessary. Do not reuse legacy directions to push or lift props. Narration explains the topic. Remotion adds charts, text and software interfaces.

Each native Wan shot spans 49 frames at 16 fps (3.0625 seconds). Verify the starting pose at frame 0. Only `person` and `pet` shots allow a natural ease-out. Shoulders may follow the movement. By frame 24, the subject must show clear progress toward the target or have nearly reached it. Legacy object shots still require a distinct intermediate position at frame 24. Frame 48 must show a stable final pose. Also sample nine frames at six-frame intervals from frame 0. Check that the transition leaves the final action frame visible in the master. Reject movement in the wrong direction, reversal, flicker, deformation, drift or camera motion over a static subject. Three samples cannot rule out a reversal between frames. Anatomy, action and continuity must each score at least 8.5. Every Boolean check must pass.

When a daily batch has just one motion shot and it is a human head turn, allow one initial take and up to three directed redraws. Both eyes must settle on the lens at the end. Only the generation cue changes. Preserve the original review target. Other motion shots and starting frames each allow two redraws. Stop on success and respect the four-redraw motion pool and remaining time.

Count the entire power window. Set aside the time from lease release to confirmed shutdown. Within the lease, reserve teardown once at 20% of the lease duration or 60 seconds, whichever is smaller. Admission, inference, review and the cutoff thread share that work deadline. Confirm shutdown separately from lease release.

## 5.3.1 Topic confirmation

1. In the owner's private Magic chat, “开始全平台自媒体” or “开始今日自媒体” requests a read-only list via `studio_strategy` with `action=preview`. Check each account, proposed topic, tier, source and alternative. Unranked calendar items stay unranked. This step creates no job, GPU lease or draft.
2. Reply “确认开始制作” to accept the list or “把公众号和知乎换成选题 #8，其余确认开始制作” to change only the two named accounts. Substitutions require a currently approved revision, verified official sources and separate production authorization. Reject missing evidence, expired authorization, unscheduled targets and pet overrides without silently reverting to the original topics.
3. Only the latest unconsumed list is valid, for 30 minutes within one Beijing business date. The host sends `plan_digest` and optional `account_overrides` to the existing workflow tool. Check the returned 32-character workflow ID before reporting a start. A disconnected chat does not cancel production.
4. A separate owner authorization for a numbered topic verifies the approved card and official sources. It starts no production. Request a fresh preview before confirming.

### Immediate and overnight production

- **Start now.** In the owner's direct Magic chat, reply “确认开始制作”, “好的，确认开始制作”, “可以，开始制作” or “立即开始制作”. One reply can assign different approved topics, for example “把公众号和知乎换成选题 #8，掘金换成选题 #9，其余确认开始制作”. Verify the revision, official sources and production authorization for each. Reject duplicate account assignments, pet overrides, negations, group messages, forwards and quotes.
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

### Production checks and recovery

1. **Topics.** Check past deliveries separately for all 11 accounts. Include saved, unconfirmed and in-flight drafts for draft accounts. Confirmation binds up to two alternatives in the same subject area per account. A `topic_fallback` event marked `planned` identifies a collision or evidence gap resolved in the preview. During preparation only eligible content failures, collisions or missing evidence can trigger a `retry` with the next confirmed alternative. Rerun all checks. Never replace an explicitly authorized topic. Reconcile uncertain writes by original ID only. Before saving, recheck the full title and body. For daily repairs, preview again and select only undelivered accounts.
2. **Articles.** Target 2,200–3,000 body units for the master, 1,800–3,200 for WeChat and 1,800–2,800 for Zhihu. Add complete sections to short drafts. Condense only whole prose paragraphs, preserve the opening, tables, examples and citations, then review the entire article again. Increase subject contrast on landscape Zhihu covers and recheck thumbnails, OCR and visual scores.
3. **Shots.** Check the approved scene and subject at frame zero. Require relevance of at least 0.72, a clear view of the moving body region, sound anatomy and no pseudo-text. Check the starting pose, subject match, room to move and a pending target independently. Use structured feedback for redraws and preserve the review brief. Allow two still redraws per shot. On `TransientVisionError`, review the same MP4 again without rendering or consuming a redraw. Apply the per-shot and batch limits above. Review native frames 0, 24 and 48 together. Require anatomy, action and continuity each to reach 8.5 and every boolean check to pass.
4. **GPU safety.** Monitor only workflow progress, health status and aggregate telemetry from the lease watchdog. Never run additional GPU probes. For transient polling or download failures, retry the same read at most twice. Never resubmit. Cancel only the original `prompt_id` and block further work until termination is confirmed. Keep exclusive admission, the 2,700-second cap, the 5 GiB floor and the cleanup reserve.
5. **Progress.** The dashboard audit timeline refreshes every 5 seconds. The host reports every two shots and sends a heartbeat after 3 minutes of silence. Verify progress by sequence in `progress.events`. A heartbeat, completed render or lease release cannot establish review approval, delivery or shutdown.

Edge-TTS uses at most two simultaneous streams per process with exponential backoff and three attempts per segment. Queueing counts against the batch timeout. Real speech timing and silent fallback checks still apply. Inspect `prepare_error`, `body_chars`, `min_chars` and `max_chars` for length and unplanned continuation failures. Full article and video reviews remain mandatory.

## Topic recommendations and morning brief in 5.1.0

Use `studio_strategy`, one of the existing 16 tools. Start with `{"action":"recommend","offline_only":true}` for an offline check. Set `offline_only` to `false` for read-only public retrieval. Inspect `pre_analysis_report.recommendations` and `account_topics`. Neither query saves a strategy, starts a GPU, creates a draft or transfers a package. The active schedule stays in place until the next normal `studio_review_week` refresh.

The morning brief targets three ideas each for AI office work, open-source utilities, everyday tips and pet education. Check the 14-day deduplication window, source links, plain-language gate, separate 0–100 scores for momentum, reader need and evidence, plus two distinct three-second opening hooks for A/B testing. Try a new idea as an article or carousel before considering video. Production needs separate approval.

A 20-idea pool targets 6 timely topics, 10 seasonal or evergreen needs and 4 follow-ups to strong first-party work (30% / 50% / 20%). Fill gaps only with sourced evergreen ideas. Report the actual mix and any shortfall. Keep evergreen topics distinct from current trends and require real account results for follow-ups.

[Provider requirements and verification](docs/CONTINUOUS_DEVELOPMENT_STUDIO.en.md#provider-requirements-and-verification)

## Narration checks for 5.0.7

Use the same per-scene character or word targets for drafting and revision. Compare observed counts with their ranges and recheck the full script. Allow a third round only when all remaining errors after the first revision concern narration. Edit just the affected lines and preserve accepted scenes and visual fields. Measure speech with Edge-TTS and check final film duration separately.

The 5.0.7 targeted preparation run uses fresh model responses for Bilibili, Douyin AI and Kuaishou. Record first-round `pace_the_story` issues, revision counts and measured speech duration per account. Stop before GPU use, draft creation or cloud writes. Report this three-account check separately from full preparation acceptance.

## Full preparation acceptance

The same candidate and weekly plan must pass two consecutive preparation runs in separate workspaces, **11/11 accounts in each run**. Require fresh model responses and verify every preparation checkpoint. Check the master and platform copy for four editorial accounts. Check storyboards, measured narration timing and music category for seven video accounts. Stop on any failure and restart the two-run count after a fix.

Article leads must have 4–28 editorial units and at most 30 normalized characters. They may ask a question or state a concrete problem or benefit. The planner measures spoken narration and derives the initial pose from the structured subject and orientation. Stop before GPU use, rendering, draft creation, upload or publication. Record actual results separately.

## Production control and recovery

- “开始全平台自媒体” and “开始全平台日常制作” both send `scope=all` and `mode=daily` for all eleven accounts. “开始今日自媒体” sends `scope=today` and `mode=daily` for today's Beijing schedule.
- Daily production keeps the same quality checks and rendering process. Isolate account-specific content failures and continue with eligible accounts. Report `daily_complete` for full delivery or `partial` with the missing accounts. Shared preflight, authorization, admission and cost limits apply to the batch. Request no GPU lease without eligible videos.
- Of these four commands, only “开始全平台验收” sends `scope=all` and `mode=acceptance`. Prepare all eleven accounts before compute admission and finish every local review before the first external write. External systems cannot commit atomically. Count only `single_11` as a single-run acceptance. Report `resumed_11` separately.
- Only an explicit owner command in the private host can request cancellation. Disconnects do not cancel work. The sixteen MCP tools remain unchanged in number. Preserve existing drafts and cloud files. Reconcile ambiguous receipts read-only. Never resubmit while cancellation or reconciliation is pending.
- A new request needs a new originating message ID. The four chat commands take no recovery parameters. Authorized Studio MCP recovery uses `resume_from` with `scope=all`, the original mode and the same sources. For daily recovery, list only undelivered `accounts` with no external writes started. Never resume a strict run in daily mode. Revalidate the strategy, approvals, asset digests and gates. Recreate temporary narration without restoring in-flight inference.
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

## Start with Studio v5.3.1

- Run the local tests below and consult the [operations guide](skills/studio-ops/SKILL.md) and [handover](docs/CONTINUOUS_DEVELOPMENT_STUDIO.en.md). Offline examples exercise the workflow only and are ineligible for production delivery.
- Check Zhihu evidence before writing. Retry review on the original clip and track inference, transfer and review separately. The owner initiates live acceptance.
- Read the plan with `python -m content_platform.studio.cli strategy`. Monday reviews use first-party performance, public trends and comparable work. Never use publishing account sessions to research other creators.
- “开始今日自媒体” previews today’s scheduled accounts before confirmation. “开始全平台自媒体” covers all 11. Both can create real drafts and cloud files. Poll `studio_job_status` with the returned identifier and inspect each result before any retry.
- Sign in at `/dashboard` over loopback or an authorized NetBird connection for health, deliveries, trends, strategy and job audits. Marking an item as published only records human confirmation.
- In Deliveries, select a Beijing date range and click an account to see its work and performance. Click again to clear it. Include history to review retired, unverified or unfinished work.

## Shared GPU and motion video

Studio v5.3.1 retains the 16 MCP tools, seven account templates, WeChat cross-promotion and topic-based music. Shared compute defaults to off. Before enabling `STUDIO_GPU_MODE=auto`, require every GPU entry point to use the same `STUDIO_GPU_ADMISSION_LOCK` file. The shutdown watchdog still requires a separate lease.

- The batch limit is 45 minutes from lock acquisition. A shorter budget wins. The controller must reject writes below 5 GiB of available space. On completion, error or timeout, clean the batch’s temporary artifacts, release admission and the lease, and check shutdown independently.
- Decode the official account QR in the source, resized copy and three positions in the encoded outro. Register the Channels card, owner, version and code region privately. Check the dots and sharpness. Keep `qr_destination_verified=false` without independent confirmation.
- Studio compares saved and unresolved drafts automatically. Use `STUDIO_EXCLUDE_DRAFT_JOBS` only for additional mandatory checks. If five-character runs cover at least 80% of the shorter title or body, reconcile the original content job without another write. Equivalent requests share a workflow ID while queued or running and for ten minutes after completion. Poll `studio_job_status` with the original workflow `job_id`. A duplicate warning gives the content ID `original_job_id` for packet and receipt reconciliation.
- Monthly GPU estimates combine confirmed power windows in Beijing time at CNY 2.05 per hour. Configure a private log using `STUDIO_GPU_BILLING_PATH`. Investigate missing, open or invalid records and check actual charges with the provider.

- Verify starting frames and shot counts on the Wan route only. Default `STUDIO_WAN_STEPS=4`, with 6 reserved for comparisons. Inspect native frames 0, 24 and 48 of each 49-frame clip at 16 fps. Require every dimension ≥8.5 and all booleans. Allow four motion redraws per batch under the per-shot limits above. Each still has two separate redraws.
- Check the overview and delivery details for the actual backend, motion shot count, review score, fallback reason and estimated cost allocation. Only `digital_24g_wan22` identifies reviewed motion. Fallback edits must pass every existing gate.
- See the [deployment and acceptance guide](docs/CONTINUOUS_DEVELOPMENT_STUDIO.en.md) for Linux service isolation, license checks and power records. Offline tests cannot confirm live ComfyUI output or automatic shutdown.

**Delivery boundaries**　Juejin, Zhihu and WeChat accept drafts only. Xiaohongshu and all seven video accounts receive manual handoff packages. Cloud archives go under `OneDrive/自媒体工坊/<platform>/<YYYY-MM-DD-topic>/`. Knowledge notes remain read-only. Missing final evidence or a failed mandatory gate blocks delivery.

| Account | Output | Editorial requirements |
| --- | --- | --- |
| `juejin` | 1280 × 720 cover, 1800–2800 body units | Practical AI tools, short runnable code and output checks, at least three in-body figures |
| `zhihu` | 1280 × 720 cover, 1800–2800 units | Everyday question, comparison table and traceable citations, at least three figures |
| `wechat` | 900 × 383 cover, 1800–3200 units | Workplace problem, safe center crop and checklist, at least three figures |
| `xiaohongshu` | 1080 × 1440, 5–7 cards | Photographic cover, one step per card, diagram and comparison |
| `bilibili` | 1920 × 1080, 60–90 seconds | `bili_explainer` · Landscape chapters with a left outline and a right demo |
| `douyin_ai` | 1080 × 1920, 35–45 seconds | `ai_chat_demo` · Copyable prompts, worked examples and comparisons |
| `douyin_pet` | 1080 × 1920, 30–50 seconds | `warm_journal` · Warm photo frames, soft dissolves and a veterinary disclaimer |
| `shipinhao` | 1080 × 1920, 45–75 seconds | `light_magazine_split` · Light editorial split comparing a workplace mistake with its fix |
| `kuaishou` | 1080 × 1920, 30–45 seconds | `street_bold_sticker` · Everyday scenes with bold yellow and black step stickers |
| `youtube_shorts` | 1080 × 1920, 30–55 seconds | `yt_clean_tech` · Airy layout, highlighted English keywords and a fine progress bar |
| `tiktok` | 1080 × 1920, 25–45 seconds | `tiktok_kinetic_pop` · Fast English cuts and bouncing words in the lower half |

Three independent rewrites start from a 2200–3000-unit master. Each Chinese character or contiguous alphanumeric word counts as one unit. Image markup and link destinations are excluded. Every article receives its own landscape cover, sketched flow diagram and two section illustrations. A cover needs a score of at least 8.5 out of 10. Videos use multiple visual scenes, transitions, embedded captions and voice-triggered music ducking. International videos use English throughout. Bilingual notes stay in the handoff card.

### From a reader question to a verified handoff

1. Juejin explains practical tools with short runnable code. The other ten accounts serve beginners, with pet care kept separate. For a piece on missed meeting tasks, show readers how to check owners and dates against three sample notes. For general audiences, `PlainLanguageGate` checks the first 30 characters of the body or narration for a problem, question or benefit. It also flags technical jargon in titles and clusters of unexplained terms.
2. Refresh first-party metrics with `studio_sync_metrics`, then run `studio_review_week`. Open the weekly strategy panel to inspect the `pre_analysis_report` for source status, sample counts, trends, patterns in comparable work and 30-day account performance. Compare relevant samples for popular science, mobile and office tips, household tasks, AI curiosities and pets. Exclude gossip and sensitive content. Keep missing values empty and identify restricted sources.
3. Each video account uses its own template in the table above. Compare frames from the finished video with the planned layout, captions and transitions. Verify `visual_recipe.template_id`, `visual_recipe.reason` and the actual renderer in `receipt.json`.
4. Follow the [handover guide](docs/CONTINUOUS_DEVELOPMENT_STUDIO.en.md) to install the four base music categories plus bright lifestyle and playful pet recordings. The topic and narration determine which tracks qualify. Exclusions apply before rotation. Open the delivery card’s visual and music details and check `bgm.id`, `bgm.semantic_pool` and `bgm_match_reason`.
5. Verify ownership of both official WeChat images. Set `STUDIO_SHIPINHAO_QR_FILE` privately for the Official Account article footer and `STUDIO_WECHAT_MP_QR_FILE` for the separate Channels end card. Missing images use text guidance. Keep originals and evidence containing codes out of the public repository.
6. Fetch the saved Official Account draft independently. Check the last image against the official original and verify `cross_promo_qr_embedded`. Inspect the actual Channels end frame and `outro_qr_embedded`. Verify cloud files and final review separately. Offline tests cannot certify external delivery.

This public repository contains source code, rules, example configuration, and helper scripts only. It does not include cookies, browser profiles, API keys, proxy nodes, account data, generated works, screenshots, logs, or databases.

### Studio offline quickstart (Zero Cookies Required)

```bash
git clone https://github.com/mage0535/ai-self-media-tools.git
cd ai-self-media-tools
python -m pip install -e .

# 1. Run end-to-end offline demo
python -m content_platform.studio.cli demo --output ./studio_demo_out --no-video

# 2. Run Studio unit tests
python -m unittest discover -s tests/studio -v

# 3. Check & redact PII + AI compliance on any markdown draft
python -m content_platform.studio.cli check-gates --platform wechat --file draft.md --redact
```

### MCP server and clients

Set `STUDIO_AUTH_TOKEN_FILE` privately for both the service and proxy. Restrict the file to the service account, configure a separate `STUDIO_WORKSPACE` and run from the repository root. Studio listens on loopback by default. SSH local forwarding remains available. The proxy defaults to local port `18862`. Set the client timeout to 300 seconds too. Keep credentials out of commands, client examples and source control.

For direct NetBird access, set `STUDIO_EXTRA_BIND_HOST` privately to the device’s RFC 6598 interface address and retain loopback. Restrict access to approved peers. Both listeners share session handling and the ledger. Unauthenticated dashboard, dashboard API, health and MCP requests should all return 401. Never expose the service publicly.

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

The following general utilities, channel tables, onboarding and overnight examples provide historical context. Some publishing modes are obsolete. Use the 11-account table and operations guide above for Studio v5.3.1. Never invoke legacy publishing or upload scripts from Studio.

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
