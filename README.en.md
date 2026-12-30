# AI Self-Media Tools

[中文](README.md) · [Documentation](docs/index.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)

**Public release v1.1.1 · Studio engine 5.3.1 · Python 3.11+**

Plan different stories for 11 accounts, turn them into articles, image sets or videos, and verify what reached each destination.
Start with a local example before connecting any accounts.

**People decide what goes public.** The Studio workflow saves drafts for three article platforms.
It hands off an image set and seven video packages for manual use.
Approval to produce a piece does not grant permission to publish it.

## One note, one concrete demonstration

Suppose a meeting note reads “Poster delivered. Copy under revision. Waiting for the venue to reply.”
Which items belong under *Done* in the weekly report?

| Stage | Example |
| --- | --- |
| Topic | Why does the report say the venue is confirmed when nobody has replied? |
| Evidence | Separate the original note from assumptions and pending decisions. |
| Demonstration | Show the three tasks moving into Done, In progress and Awaiting confirmation. |
| Review | Check the table, narration and captions for any unsupported confirmation. |

This is a hypothetical example. Real figures and policy claims require sources.
A short animation can show this distinction without generating footage of a presenter.

## Try it locally

Start in an empty directory with a separate Python environment. The commands below use Bash.
Installation requires access to the dependencies, either online or through a local package mirror.

```bash
git clone https://github.com/mage0535/ai-self-media-tools.git
cd ai-self-media-tools
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
content-platform --version
content-studio demo --output ../studio-example --no-video
```

The last command works offline with a sample note and local data. It needs no account, API key or GPU.
Use a fresh output directory away from personal notes, production workspaces and databases.

- Look for `mode` equal to `offline_mock_demo`.
- Open `brief_path` and `bundle_dir` to compare the brief with the four adaptations.
- Inspect `gate_passed` and `gate_score` for content checks, then `deliveries` for simulated handoffs.
- `--no-video` skips the final render. A preview script or example subtitle file cannot establish live delivery.

To check an existing local draft, use the text gates separately.

```bash
content-studio check-gates --platform wechat --file draft.md --redact
```

## Choose a setup

| Goal | Included in the repository | What you supply |
| --- | --- | --- |
| Offline demo | Sample, text checks, workspace and SQLite ledger | Python and the basic dependencies |
| Articles | Briefs, adaptations, cover and illustration checks, draft verification | Models, licensed images, reliable sources and platform permissions |
| Knowledge videos | Remotion components, subtitles, composition and review | Browser, media tools, voice and review services, licensed music |
| Optional presenter or story footage | Local adapter contracts, resource limits and quality checks | Separately deployed, authorized presenter or inference service |
| Account operations | MCP tools, dashboard, strategy and schedule validation | Private workspace, host authentication and confirmation flow, timer and storage |

For full video production, install from source. The Python package does not bundle frontend dependencies,
a browser, licensed media or model weights.

```bash
python -m pip install -e '.[studio-media]' playwright
python -m playwright install chromium
npm ci --prefix remotion_studio
ffmpeg -version
ffprobe -version
node --version
rclone version
```

Covers and cards use the Playwright Chromium build. Install Chromium or Chrome for Remotion. If needed, point `STUDIO_CHROMIUM` at the browser executable
and `STUDIO_REMOTION_DIR` at the frontend project with its dependencies installed.
Configure fonts, model access and a private destination separately.
These installation checks do not start production. See [installation](docs/INSTALL.en.md).

## The 11 accounts

| Account | Editorial focus | Output |
| --- | --- | --- |
| Juejin `juejin` | Runnable code and reproducible results | Draft with independent readback |
| Zhihu `zhihu` | Verifiable references and a comparison table | Draft with independent readback |
| WeChat Official Account `wechat` | A workplace problem, illustrations and a checklist | Draft with independent readback |
| Xiaohongshu `xiaohongshu` | A photographic cover and one step per card | 5–7 portrait images for manual handoff |
| Douyin AI `douyin_ai` | An input to copy, its output and a correction | 35–45 s portrait |
| Douyin Pets `douyin_pet` | Safe observations and care responses | 30–50 s portrait |
| Kuaishou `kuaishou` | A practical household test | 30–45 s portrait |
| WeChat Channels `shipinhao` | Workplace tips in large type | 45–75 s portrait |
| Bilibili `bilibili` | A chaptered comparison | 60–90 s landscape |
| YouTube Shorts `youtube_shorts` | An English walkthrough for beginners | 30–55 s portrait |
| TikTok `tiktok` | A fast English demonstration | 25–45 s portrait |

All seven video accounts receive manual handoff packages. The two English accounts use English narration and captions.
The table gives duration targets. Acceptance uses the measured output.

## From preview to confirmation

1. Use `studio_strategy` with `action=preview` to inspect each topic, source, alternative and compute route.
2. Review the list. A targeted replacement affects only the selected accounts. It requires an approved revision,
   reliable evidence and production authorization. Keep the pet account separate.
   See [provider requirements](docs/CONTINUOUS_DEVELOPMENT_STUDIO.en.md#provider-requirements-and-verification).
3. After confirmation the host passes `plan_digest`, scope, mode and a stable `client_request_id` to `studio_run_workflow`.
4. Wait for a 32-character `workflow_id` before reporting a start. Read actual events with `studio_job_status`.
5. If the response is lost, recover the workflow by request ID. Reconcile uncertain draft writes using the original external ID.

In `daily` mode, a problem with one account's authorization, evidence or content can leave other eligible accounts running.
Shared storage, safety or execution authority failures still stop the batch.
In `acceptance` mode every selected account must pass together.
Set the mode explicitly. Direct all-account requests default to strict acceptance.

### Optional host scheduling

These actions require a trusted host integration. Installing the CLI does not create a chatbot or system timer.

| Confirmation | Execution |
| --- | --- |
| Start now | Run the approved list immediately. |
| Schedule tonight | Start written work and CPU videos now. Defer GPU jobs. |
| Schedule everything tonight | Defer both groups. Dispatch CPU and GPU work independently when due. |
| Cancel tonight's queue | Withdraw only items that have not started. |

The reference host starts at 00:10 Beijing time by default and checks every five minutes.
It supports custom overnight times and an explicit Los Angeles time zone.
Under the default policy, claiming ends at 05:00. GPU work must also fit its budget and the 06:00 safety boundary.
Expired work cannot silently start a GPU during the day. Disconnecting from chat does not cancel a job.

## What review checks

### Editorial review

- Four written formats and seven video accounts draw from six story structures and eight opening angles.
  Avoid repeating an account's last verified structure within 14 days. Only attributable performance can change weights.
- Establish a consequence, contrast or information gap in the first three seconds.
  Distinguish sourced facts, reproducible demonstrations and clearly labeled hypotheticals.
- Check personal data, fabricated experience, platform rules, AI disclosures, pet safety and duplicate drafts.
- Check both image content and pixels. The two WeChat accounts require their respective official code images.
  Missing images block the affected account. Track trust in the original, image integrity and destination verification separately.

### Three video routes

| Route | What viewers see | Key check |
| --- | --- | --- |
| Knowledge demo | A source map, steps, comparison, metric, input/output, branch or observation/response | Each spoken claim has matching evidence on screen. |
| Authorized presenter | A circular inset over complete spoken clauses | Verify rights, identity, lip sync and timing. Keep the plain demo when unavailable. |
| Narrative footage | A subject reacting to a visible cause, using Wan where needed | Check the initial pose, action, end state and safety. |

Choose the route before writing the storyboard. Knowledge demos require no pose instructions.
A presenter must leave key content visible. Native Wan shots use 49 frames at 16 fps.
Review frames 0, 24 and 48. Anatomy, action and continuity must each score at least 8.5 and every Boolean check must pass.
Shared compute also requires disk space, time limits, leases and exclusive admission.

Authorized recovery rechecks approved clips and asset digests for the same account and storyboard.
A fully recovered batch skips GPU admission. Estimates use CNY 2.37 per hour. Review delivery
allocations and monthly uptime separately and confirm actual charges with the provider.

### Speech, captions and editable output

Keep screen titles separate from narration. `display_text` preserves the original text.
`spoken_text` carries the pronunciation and `alignment_map` points back to the original positions.
Distinguish measured word boundaries, pause-based estimates and clause timing.
Check authorization, engine, dictionary, voice and rate before reusing a segment after a failure.

Review the actual voice, music ducking, effects, pacing and the final mix targeting −14 LUFS.
WeChat Channels also checks the code at three points in the encoded end card.
The editable Jianying project includes a moving picture track without burned-in narration captions,
separate voice, music and effects tracks, and editable subtitles.
`draft_roundtrip` checks a timeline re-encode against keyframes. Native editor export requires a separate test.

### Experimental adaptive templates & programmatic packaging (opt-in)

Alongside the default 11-account Studio workflow, the repository now includes an **opt-in, experimental** adaptive packaging layer (`adaptive_routing=True` / `adaptive_blocks`) that leaves existing production renders and the 7-day core fingerprint dedup gate unchanged by default:

- **11 equal open exemplars (8 short-video + 3 article/card):** Registered in `config/video_effect_modules.json` (`video_effect_modules_v2`) with soft feature scoring, least-recently-used (LRU) rotation, per-platform bounded feedback weights (requiring `n >= 5` samples), and a 100% commercial-safe CJK font whitelist.
- **Platform safe zones & restraint-first Remotion blocks:** Douyin, Xiaohongshu, and WeChat Channels safe zones are defined in a single JSON source (platforms without safe-zone geometry fail explicitly); `remotion_studio/index.jsx` adds 6 opt-in overlay blocks (with the CTA bar positioned at 63% bottom edge to clear two-line captions and caption strips), wired via optional `adaptive_blocks` in `cinema_render.render(...)`.
- **Programmatic cards & single-source `claim_ledger` derivation:** `content_platform/adaptive_packaging.py` provides 3:4 Xiaohongshu HTML/CSS carousels (4 skins, per-page estimated text-height overflow checks), 4 distinct whiteboard SVG layouts, WeChat PREP long-form Markdown, and single-source sourced-claim auditing across both articles and carousels.
- **Versioned hooks & creative feedback:** `config/hooks_library.json` tracks the `Hook-Retain-Reward` framework and 5 psychological hooks; `performance_aggregate.py` adds `by_creative_key` aggregation normalizing both `0–100` and `0–1` completion rates.

See the [Adaptive Template Architecture guide](docs/ADAPTIVE_TEMPLATE_CONTENT_PLAN.en.md) ([中文版](docs/ADAPTIVE_TEMPLATE_CONTENT_PLAN.md)).

## Connect an agent

`content-studio mcp-stdio` starts the local MCP server. `initialize` reports engine version 5.3.1.
`tools/list` should return 16 tools. Keep service and proxy credentials in private configuration.
Public package versions do not govern checkpoint compatibility. Back up before upgrading and test recovery in isolation.

- [Operator skill and tool contracts (Chinese)](skills/studio-ops/SKILL.md)
- [Development, recovery and verification](docs/CONTINUOUS_DEVELOPMENT_STUDIO.en.md)
- [Voice and presenter contract (Chinese)](docs/STUDIO_VOICE_BRIDGE.zh.md)
- [Distribution checklist](docs/PUBLIC_DISTRIBUTION.md) · [Acknowledgements](docs/ACKNOWLEDGEMENTS.md)

Source code uses the [MIT license](LICENSE). Music, models, voices, likenesses and access to platform accounts require separate permission.
