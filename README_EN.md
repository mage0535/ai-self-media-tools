# AI Self-Media Tools

Studio `5.1.1` provides 16 MCP tools, a dashboard with monthly power estimates, optional shared GPU rendering under one exclusive lock, a 45-minute batch limit and three-frame motion review, weekly trend reports, seven account-specific video templates, topic-based music selection, optional WeChat cross-promotion and draft-only or manual delivery for 11 accounts. Older examples are archived. Equivalent requests share a workflow ID while queued or running and for ten minutes after completion. Poll `studio_job_status` with the original workflow `job_id`. A duplicate warning gives the content ID `original_job_id` for packet and receipt reconciliation.

This compatibility page links to the [maintained English README](README.en.md), [v5.1.1 handover](docs/CONTINUOUS_DEVELOPMENT_STUDIO.en.md) and [Studio operations guide](skills/studio-ops/SKILL.md).

## 5.1.1 Topic confirmation

1. In the owner's private Magic chat, “开始全平台自媒体” or “开始今日自媒体” requests a read-only list via `studio_strategy` with `action=preview`. Check each account, proposed topic, tier, source and alternative. Unranked calendar items stay unranked. This step creates no job, GPU lease or draft.
2. Reply “确认开始制作” to accept the list or “把公众号和知乎换成选题 #8，其余确认开始制作” to change only the two named accounts. Substitutions require a currently approved revision, verified official sources and separate production authorization. Reject missing evidence, expired authorization, unscheduled targets and pet overrides without silently reverting to the original topics.
3. Only the latest unconsumed list is valid, for 30 minutes within one Beijing business date. The host sends `plan_digest` and optional `account_overrides` to the existing workflow tool. Check the returned 32-character workflow ID before reporting a start. A disconnected chat does not cancel production.
4. Edge-TTS uses at most two simultaneous streams per process with exponential backoff and three attempts per segment. Queueing counts against the batch timeout. Real speech timing and silent fallback checks still apply. Inspect `prepare_error`, `body_chars`, `min_chars` and `max_chars` for length and unplanned continuation failures. Full article and video reviews remain mandatory.
5. Compare each draft account with saved, unconfirmed and in-flight drafts. Replace collisions from the same offline recommendation lane. Validate Zhihu sources. Block unresolved slots. Recheck on enqueue and execution, then retain the confirmed day and revalidate permissions. Keep the full title and body check before saving. Preview again for daily repairs and select only undelivered accounts.
6. The master requires 2,200–3,000 characters. WeChat requires 1,800–2,600 and Zhihu 1,800–2,800. Append complete sections for the shortfall within the original revision limit and review the entire text again. For transient still-review faults retry only the failed phase once on the same verified bytes. Log four pose checks. Use failed checks to guide a new seed without changing the review criteria. Allow two still redraws per shot independently of four motion redraws per batch and two per shot. Both consume the same 2,700-second window with mandatory work and cleanup reserved.
7. A separate owner authorization for a numbered topic verifies the approved card and official sources. It starts no production. Request a fresh preview before confirming.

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

Article leads must have 4–28 editorial units and at most 30 normalized characters. They may ask a question or state a concrete problem or benefit. The planner measures spoken narration and derives the initial pose from the structured prop and position. Stop before GPU use, rendering, draft creation, upload or publication. Record actual results separately.

## Production control and recovery

- “开始全平台自媒体” and “开始全平台日常制作” both send `scope=all` and `mode=daily` for all eleven accounts. “开始今日自媒体” sends `scope=today` and `mode=daily` for today's Beijing schedule.
- Daily production keeps the same quality checks and rendering process. Isolate account-specific content failures and continue with eligible accounts. Report `daily_complete` for full delivery or `partial` with the missing accounts. Shared preflight, authorization, admission and cost limits apply to the batch. Request no GPU lease without eligible videos.
- Of these four commands, only “开始全平台验收” sends `scope=all` and `mode=acceptance`. Prepare all eleven accounts before compute admission and finish every local review before the first external write. External systems cannot commit atomically. Count only `single_11` as a single-run acceptance. Report `resumed_11` separately.
- Only an explicit owner command in the private host can request cancellation. Disconnects do not cancel work. The sixteen MCP tools remain unchanged in number. Preserve existing drafts and cloud files. Reconcile ambiguous receipts read-only. Never resubmit while cancellation or reconciliation is pending.
- A new request needs a new originating message ID. The four chat commands take no recovery parameters. Authorized Studio MCP recovery uses `resume_from` with `scope=all`, the original mode and the same sources. For daily recovery, list only undelivered `accounts` with no external writes started. Never resume a strict run in daily mode. Revalidate the strategy, approvals, asset digests and gates. Recreate temporary narration without restoring in-flight inference.
- Distinguish lease release from shutdown, shared reuse and unconfirmed cleanup. Attribute shared usage only to the observed lease interval. Correct only failed script fields and recheck the complete script. Unsupported first-person experiences remain blocked.

## Studio 5.1.1 production entry and receipts

1. Only the host may submit `studio_run_workflow` once after explicit confirmation. Supply the reviewed scope, mode, plan digest and `use_llm=true`. A direct MCP call with `scope=all` still defaults to strict acceptance when `mode` is omitted. Research and internal previews do not authorize production. Limit delivery to three draft inboxes with readback and eight manual packages. Never auto-publish.
2. Bind `client_request_id` to the confirmation message and use the returned 32-character `workflow_id` for `studio_job_status`. Recover a lost receipt by request ID. Use `active=true` or `recent=true` for read-only discovery. Never guess the newest job or resubmit on timeout. Stable IDs survive the ten-minute equivalence window. A 12-character `content_id` identifies a work, and `external_id` identifies a platform draft. Legacy `job_id` depends on context. Check `ok` and `error` for business errors such as `code=-32004`.
3. Account-specific changes must never set global topic fields. Only a separately authorized global override supplies `topic`, `topic_version` (e.g. `topic-8-v2`) and `evidence_urls`. Configure `STUDIO_APPROVED_TOPICS_DIR` and, in production, `STUDIO_APPROVED_TOPICS_DB`. A trusted approval service verifies official HTTPS articles and records separate production consent. Title, version, approval age and sources must match. Allow additional exact domains via private `STUDIO_TRUSTED_SOURCE_HOSTS`. Missing evidence stops work with `zhihu_evidence_required`. Keep the pet account on its own schedule.
4. Report only recorded `progress.events` by sequence and timestamp. Rendering, review, draft readback, manifest verification, lease release and power-off are distinct. Every 5 seconds the server checks closed metering windows for shutdown evidence. A busy ledger may skip an event so GPU teardown can proceed. Reconcile unknown receipts by their original identifiers.
5. Normal delivery records local SHA-256 and verifies the remote manifest. Independently check downloaded contents with `python -m content_platform.studio.audit_download 'platform/YYYY-MM-DD-topic'`. Require a zero exit status and `verified=true`. Chat previews and offline simulations cannot establish live delivery.

### Production and final review

Accept only current, account-specific Studio receipts and gate evidence. Never substitute chat cards, flat text graphics, locally assembled previews or a successful tool call for an approved deliverable. Keep internal reviews separate from delivery.

- All three article accounts check contrast, entropy and local detail in covers, original illustrations and exposed artwork. Only diagrams with the expected geometry, nodes and arrows qualify for diagram checks. Verify the visible image strips and diagram on carousel cards. Keep semantic, depth, privacy and visible AI disclosure checks.
- Use the scheduled workflow for daily production. An external topic for `studio_generate_bundle` requires `topic_version` and `evidence_urls`. The `generate` command accepts `--topic-version` and repeated `--url` arguments. Compare current sources and review evidence before reusing any archive.
- Require four inference steps and two motion shots per account for production. Six-step experiments are offline only. Check music before mixing, review the actual handoff text and media, and bind each upload to its final review evidence.
