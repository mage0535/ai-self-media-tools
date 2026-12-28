# AI Self-Media Tools

Studio `5.0.6` provides 16 MCP tools, a dashboard with monthly power estimates, optional shared GPU rendering under one exclusive lock, a 45-minute batch limit and three-frame motion review, weekly trend reports, seven account-specific video templates, topic-based music selection, optional WeChat cross-promotion and draft-only or manual delivery for 11 accounts. Older examples are archived. Equivalent requests share a workflow ID while queued or running and for ten minutes after completion. Poll `studio_job_status` with the original workflow `job_id`. A duplicate warning gives the content ID `original_job_id` for packet and receipt reconciliation.

This compatibility page links to the [maintained English README](README.en.md), [v5.0.6 handover](docs/CONTINUOUS_DEVELOPMENT_STUDIO.en.md) and [Studio operations guide](skills/studio-ops/SKILL.md).
## Release checks for 5.0.6

The same candidate and weekly plan must pass two consecutive preparation runs in separate workspaces, **11/11 accounts in each run**. Require fresh model responses and verify every preparation checkpoint. Check the master and platform copy for four editorial accounts. Check storyboards, measured narration timing and music category for seven video accounts. Stop on any failure and restart the two-run count after a fix.

Article leads must have 4–28 editorial units and at most 30 normalized characters. They may ask a question or state a concrete problem or benefit. The planner measures spoken narration and derives the initial pose from the structured prop and position. Stop before GPU use, rendering, draft creation, upload or publication. Record actual results separately.

## Production control and recovery

- Full acceptance uses `scope=all` and `mode=acceptance` by default. Prepare all eleven accounts before compute admission and finish every local review before the first external write. External systems cannot commit atomically. Count only `single_11` as a single-run acceptance. Report `resumed_11` separately.
- Use `scope=today` for scheduled daily work or `scope=all` with `mode=daily` for independent delivery across accounts. Report partial results explicitly. Zero eligible films means no compute lease.
- Only an explicit owner command in the private host can request cancellation. Disconnects do not cancel work. The sixteen MCP tools remain unchanged in number. Preserve existing drafts and cloud files. Reconcile ambiguous receipts read-only. Never resubmit while cancellation or reconciliation is pending.
- A new request needs a new originating message ID. Authorized preparation recovery uses `resume_from` with the `scope=all`, the same mode and sources. Daily recovery also requires an explicit list of affected `accounts`. Revalidate the strategy, approvals, asset digests and gates. Recreate temporary narration without restoring in-flight inference.
- Distinguish lease release from shutdown, shared reuse and unconfirmed cleanup. Attribute shared usage only to the observed lease interval. Correct only failed script fields and recheck the complete script. Unsupported first-person experiences remain blocked.

## Studio 5.0.6 production entry and receipts

1. Route an authorized direct request to one `studio_run_workflow` call with `scope=all` for all eleven accounts or `scope=today` for the Beijing daily schedule and `use_llm=true`. Omit topic overrides. Research and internal previews do not authorize production. Limit delivery to three draft inboxes with readback and eight manual packages. Never auto-publish.
2. Persist the original `client_request_id` and use the returned 32-character `workflow_id` for `studio_job_status`. Recover a lost receipt by request ID. Use `active=true` or `recent=true` for read-only discovery. Never guess the newest job or resubmit on timeout. Stable IDs survive the ten-minute equivalence window. A 12-character `content_id` identifies a work, and `external_id` identifies a platform draft. Legacy `job_id` depends on context. Check `ok` and `error` for business errors such as `code=-32004`.
3. Only an explicit topic override supplies `topic`, `topic_version` (e.g. `topic-8-v2`) and `evidence_urls`. Configure `STUDIO_APPROVED_TOPICS_DIR` and, in production, `STUDIO_APPROVED_TOPICS_DB`. A trusted approval service verifies official HTTPS articles and records separate production consent. Title, version, approval age and sources must match. Allow additional exact domains via private `STUDIO_TRUSTED_SOURCE_HOSTS`. Missing evidence stops work with `zhihu_evidence_required`. Keep the pet account on its own schedule.
4. Report only recorded `progress.events` by sequence and timestamp. Rendering, review, draft readback, manifest verification, lease release and power-off are distinct. Every 5 seconds the server checks closed metering windows for shutdown evidence. A busy ledger may skip an event so GPU teardown can proceed. Reconcile unknown receipts by their original identifiers.
5. Normal delivery records local SHA-256 and verifies the remote manifest. Independently check downloaded contents with `python -m content_platform.studio.audit_download 'platform/YYYY-MM-DD-topic'`. Require a zero exit status and `verified=true`. Chat previews and offline simulations cannot establish live delivery.

### Production and final review

Accept only current, account-specific Studio receipts and gate evidence. Never substitute chat cards, flat text graphics, locally assembled previews or a successful tool call for an approved deliverable. Keep internal reviews separate from delivery.

- All three article accounts check contrast, entropy and local detail in covers, original illustrations and exposed artwork. Only diagrams with the expected geometry, nodes and arrows qualify for diagram checks. Verify the visible image strips and diagram on carousel cards. Keep semantic, depth, privacy and visible AI disclosure checks.
- Use the scheduled workflow for daily production. An external topic for `studio_generate_bundle` requires `topic_version` and `evidence_urls`. The `generate` command accepts `--topic-version` and repeated `--url` arguments. Compare current sources and review evidence before reusing any archive.
- Require four inference steps and two motion shots per account for production. Six-step experiments are offline only. Check music before mixing, review the actual handoff text and media, and bind each upload to its final review evidence.
