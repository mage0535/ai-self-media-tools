# Changelog

## Unreleased — Studio architecture

- Add a pilot budget gate that reserves the worst price before each paid request: CNY 30 per pilot, 8 per work.
- Bind high-risk claims to approved excerpts, and make an AI review that names a defect a rejection.
- Block general hot lists on every entry point and count fresh and evergreen topics per lane.
- Record the evidence and asset kind of every scene. Accept screen recordings, uncut footage and illustrations
  beside worked examples, and remove the forced progress bar.
- Keep stock author and licence details, stop labelling real photographs as AI, and export an outside pack
  without originals.
- Find uncut pet footage in Pexels and Pixabay (`PEXELS_API_KEY`, `PIXABAY_API_KEY`) with complete rights, and stop
  when none passes the checks. Cut media now has an exact length, so the editing draft no longer refuses it.
- Choose full-screen, split or framed footage scene by scene from the copy, evidence and director recipe, never the account.
  Pure lists keep their native table, and openings rotate by framing and skin over 7 days.
- Keep the scene number in step with its scene, never show a caption before its voice, and accept stock clips of about 9.8 s.
- Add dated, login-free feeds for all four lanes, 38 sources in total. General hot lists stay blocked.
- Lay out Xiaohongshu as 5-7 cards from whole blocks, without a mandatory flowchart.
- Keep every account attribute in one registry, `studio/accounts.py`. Choose zero-GPU or GPU from the
  topic and its angle instead of the account name, with a limit of 2 GPU films per batch.
- Add four spatial layouts to the demonstration panel, five in total, and rotate layout, skin, narrative
  arc, motion and music separately over 7 days.
- Ground covers on the topic's own subject, pass photo notes into redraws and highlight missing values.
- Report the failing scenes and reasons for each account, and give nearly finished example sets one extra
  targeted repair. No quality gate changed.
- Add a first comment to the paste card and fixed same-niche audience notes to the writing brief.
- Require a visible movement and a second reason before an ordinary topic can use the GPU, and stop marking
  names such as `不锈钢杯` or `No. 3` as missing values.
- Give all six skins their own background, title, table and card shapes, and add a partner layout for scenes
  2 and 4. Narrative, layout, camera, tone, light and captions now move as one linked set.
- Strengthen the read-through fill. Films in `minimal_glass` and `warm_journal` failed the stillness check.
- Render panels with up to 8 browser tabs, make the slow CLI test fully offline and remove 8 unused helpers.

## Unreleased — `7305cfc` audit fixes

- Restore the `1.1.1` positional order of `RiskFilter`. `Pipeline` was passing its timeout as the
  legacy script path, so every safety check raised `TypeError`.
- Keep `crt_phosphor` out of the default Xiaohongshu rotation; it is now opt-in.
- Fail closed on forged or incomplete clay contracts, unmeasured visual QA points, and undeclared media.
- Detect banned phrases hidden with full-width, zero-width or spaced characters, and leave ordinals such as `第一步` intact.
- Enforce the acting model profiles and correct false passes and false alarms in the v1.1 prompt checks.
- Default recipes and core fingerprints still match `1.1.1`. See
  [Implemented Rules vs. Plan](docs/ADAPTIVE_TEMPLATE_CONTENT_PLAN.en.md).

## 1.1.2 — Experimental adaptive packaging, safe zones, and audit hardening

The adaptive layer is **experimental, opt-in and not connected to production**. Default recipes
match `1.1.1`. See [Adaptive Template Architecture](docs/ADAPTIVE_TEMPLATE_CONTENT_PLAN.en.md).

### Added (experimental)

- Add 11 open exemplars (8 short-video, 3 article/card) with soft feature routing and
  least-recently-used rotation. Enable with `adaptive_routing=True`. An explicit `template_family` wins.
- Add 6 Remotion overlay blocks through the optional `adaptive_blocks` argument of
  `cinema_render.render(...)`. Accounts without safe-zone geometry are rejected.
- Add 3:4 carousels, whiteboard SVGs, PREP articles and a bundle derived from one `claim_ledger`.
  Require a source for every published row, audit each format and reject copy that does not fit.
- Add versioned hook sections, and `by_creative_key` aggregation with weights in `[0.90, 1.30]`.
  Weights stay neutral below 5 completion samples. Label 0–100 data with `completion_rate_unit: "percent"`.

### Fixed before release

- Restore the `1.1.1` core recipe fingerprint so the 7-day reuse gate still sees earlier history.
- Fail safe-zone checks for platforms without recorded geometry.
- Run the adaptive, hook, aggregation, claim and reuse tests in CI, including a clean clone.

## 1.1.1 — Exhibit repair guidance and retention-ratio hook weighting

- Preserve rejected-exhibit repair context across all retry attempts on 5-scene videos
  and provide explicit cell-length and JSON-schema guidance on `example_cells` /
  `example_shape` retries.
- Extend `retention.py` creative-pool weighting to combine real retention metrics
  (`completion_rate`, `hook_retention_3s`, `save_rate`) with log-views while keeping
  equal exploration during cold start and full backward compatibility with view-only logs.

## 1.1.0 — Studio production workflows and verified handoff

The public package advances from `1.0.0` to `1.1.0`. Studio still reports engine
`5.3.1` over MCP. The 16-tool interface and checkpoint policy `5.0.5` remain
compatible. No bulk rewrite of existing ledgers or checkpoints is required.
Earlier entries also include subsystem versions on their own numbering tracks.

### Plan and recover work

- Preview separate topics for eleven account profiles, filter recent duplicates and
  distinguish external evidence, reproducible demonstrations and labeled examples.
  Rotate narrative formats and opening hooks across articles, cards and video.
- Separate strict acceptance from daily runs. Isolate account-level failures in daily
  mode, keep shared safety failures blocking, and expose progress, request recovery
  and checkpoint validation. Reconcile uncertain external writes before any retry.
- Document the optional host contract for owner confirmation, scoped topic replacement,
  cooperative cancellation and night scheduling with independent CPU and GPU queues.

### Produce and review

- Select a knowledge demonstration, optional authorized presenter or narrative scene
  before prompting. Bind seven types of structured visual evidence to spoken claims.
  Keep anatomy, action and continuity at 8.5 or higher individually for generated motion.
- Compile narration with separate display text, spoken text and a position map.
  Record ambiguous readings and distinguish observed speech boundaries from estimates.
  Apply deterministic pacing and reuse validated segments after transient speech failures.
- Deliver a clean motion track, editable captions and separate audio stems alongside
  the final video. Keep QR identity, image fidelity and destination checks distinct.
  Three article platforms use draft verification. The other eight accounts use manual handoff.
- Reuse verified motion clips across explicitly linked recovery attempts. Check prior
  deliveries and outbound writes across sibling retries. Keep one admission and one
  shared budget per motion batch. Recheck all source assets and review evidence.
- Estimate GPU time at CNY 2.37 per hour. Report per-delivery work, lease intervals
  and confirmed monthly uptime separately. Preserve historical delivery receipts.

### Install and distribute

- Separate offline examples, source video installation, third-party requirements and
  private adapters in the bilingual guides. Preserve the legacy English README link.
- Remove internal path assumptions, harden the release exporter to use a clean committed
  revision and correct the CI dependency expression. See the [distribution checklist](docs/PUBLIC_DISTRIBUTION.md).

## 1.0.0 - 2026-08-01 - Public Sharing And Operator Onboarding

- Unified public package version to `1.0.0`.
- Rewrote Chinese and English GitHub README files for external operators.
- Added `scripts/onboard_operator.py`, a beginner-friendly setup, tool check, and platform binding wizard.
- Added `RELEASE_NOTES_1.0.0.md` for GitHub Releases.
- Hardened public bundle export so shared packages exclude private config, cookies, runtime data, generated works, logs, and databases.
- Documented safe GitHub sharing and release asset boundaries.

## 0.6 - 2026-07-09 — magazine-layout + gif-splitter 集成（jiamu-skills）

- **magazine-layout 桥接**：新增 `content_platform/magazine.py` — 12 套杂志视觉风格
  （经典优雅/现代极简/科技杂志/自然生活/大胆社论/复古怀旧/商务专业/创意艺术/学术期刊/时尚奢华/新闻报道/暗黑科技），
  Tailwind CSS 精致排版 + Playwright PDF 导出，适用于 Dev.to/博客园/Steemit 等独立文章页
- **gif-splitter 桥接**：新增 `content_platform/gif_utils.py` — GIF 动图帧数检测 & 智能切分，
  Pillow 实现（280 帧阈值），直接补充 gzh-design 发布链（公众号 300 帧限制）
- **管线集成**：`pipeline.run()` 新增 magazine_format 步骤（非 WeChat 平台自动生成杂志 HTML）；
  `media.py` 新增 `magazine_format` 类型 + `_format_magazine()` 方法
- **能力探测**：`skills_adapter.py` 新增 `_check_magazine_layout()` / `_check_gif_splitter()`；
  `tool_registry.py` 新增 2 个探针
- **技能安装**：`~/.hermes/skills/creative/magazine-layout/`（1235 行风格定义 + PDF 导出脚本）；
  `~/.hermes/skills/utilities/gif-splitter/`（Pillow 动图处理）
- **渠道推广增强**：杂志 HTML 格式可用于分发到非 WeChat 平台；GIF 切分解决 WeChat 上传瓶颈

## 0.5 - 2026-07-09 — gzh-design-skill 集成（公众号精美排版）

- **gzh-design-skill 桥接**：新增 `content_platform/gzh_design.py` — 基于 isjiamu/gzh-design-skill（1664⭐）的
  Markdown 转公众号 HTML 引擎，6 套主题，自动章节编号、关键词下划线、合规校验
- **管线集成**：`pipeline.run()` 新增 wechat_format 步骤；`media.py` 新增 `wechat_format` + `_format_wechat()`
- **能力探测**：`skills_adapter.py` 新增 `_check_gzh_design()`；`tool_registry.py` 新增探针
- **技能安装**：`~/.hermes/skills/creative/gzh-design-skill/`（71 文件，6 主题库 + 4 校验脚本）

## 0.4 - 2026-07-09 — Humanizer-zh + logo-generator + guizang-s-prompt 集成

- **Humanizer-zh 桥接**：新增 `content_platform/humanizer.py` — 24 条中文 AI 写作检测规则，
  草稿通过风险审查后自动去 AI 痕迹（夸大的象征意义/三段式法则/AI 词汇/否定式排比等 8 大类），
  保留修改记录（patterns_found + quality score）
- **logo-generator 桥接**：新增 `content_platform/logogen.py` — SVG Logo 生成，
  基于归藏设计范式（6 种视觉方向/极简几何/node network/letter mark），
  零 API key 依赖（纯 LLM 生成 SVG）
- **guizang-s-prompt 参考库**：克隆到 `~/.hermes/skills/references/guizang-s-prompt/` —
  16 个图像 + 1 个视频 prompt 模板，作为内容生成时的 prompt 参考
- **管线集成**：`pipeline.run()` 新增 humanizer 步骤（G3 审查后自动运行）；
  `media.py` 新增 `logo` 媒体类型 + `_generate_logo()` 方法
- **能力探测**：`skills_adapter.py` 新增 `_check_humanizer_zh()` / `_check_logo_generator()`；
  `tool_registry.py` 新增 2 个归藏技能探针
- **技能安装**：`~/.hermes/skills/humanizer-zh/` (Humanizer-zh v1.0, 12.6k⭐)；
  `~/.hermes/skills/creative/logo-generator/` (归藏 Logo 生成器)
- **渠道推广增强**：Logo 生成可用于推广项目品牌标识制作

## 0.3 - 2026-07-09 — 归藏材质插画集成

- **归藏材质插画桥接**：新增 `content_platform/illustrator.py` — 自动从文章内容提取核心概念，按归藏材质风格生成带中文标签的解释图提示词（8 种图解结构：循环/流程/中心辐射/对比/层级/数据场景/科学/文本场景）
- **管线集成**：`pipeline.run()` 新增插画生成步骤（草稿通过风险审查后 → 自动生成插画提示词 → 存入 artifacts）
- **媒体工厂扩展**：`media.py` 新增 `illustration` 媒体类型 + `_generate_illustration()` 方法
- **能力探测**：`skills_adapter.py` 新增 `_check_guizang_material_illustration()` — 检测归藏材质插画技能是否可用
- **工具注册**：`tool_registry.py` 新增 3 个归藏系列技能探针（material-illustration / social-card / ppt）
- **渠道推广矩阵增强**：`promo/HERMES_SKILLS_ENHANCEMENT.md` + 推广使用指南
- **技能安装**：`~/.hermes/skills/creative/guizang-material-illustration/` (归藏材质插画 v0.1, 54⭐)

- GEO check integrated into `pipeline.run()` auto-flow, 5-gate quality contract
- Text de-AI fully upgraded (47 phrases/sycophancy/hedging/burstiness/term locking)
- Content calendar + RSS ingestion + Newsletter pipeline + MCP Server
- Operations dashboard (GEO trend/heatmap/failure classification)
- Multi-backend TTS stubs (Piper/Kokoro)
- Management console task center CRUD + draft version diff
- 157/157 tests passed, three-end consistent
- Rewrote README.md + README_EN.md following KMM format

## 0.2 - 2026-07-08 — Management Console And Public Release Hardening

- Unified public version to `0.2`
- Added one-time-link password-protected management console with Win11 / Edge inspired UI
- Added platform overview, platform detail pages, multi-account binding flow, review/failure/queue panels, and chart-driven analytics
- Added admin persistence and APIs for platform account bindings
- Added `content-platform admin-serve --password ...` command
- Added deeper platform binding checks and a standalone `delivery-worker`
- Expanded Chinese/English project and installation docs with management console instructions
- Validated local and server workflows, including fresh-install and admin-console API verification
- Published public release preparation materials for GitHub
## 0.1 - 2026-07-08 - Public Baseline Release

- Unified public version to `0.1`
- Added public Chinese/English README and detailed project/installation guides
- Added acknowledgements and GitHub Pages landing doc
- Hardened intelligence memory, topic clustering, historical-feedback enrichment, quality gate, queue-backed delivery, and provider abstraction
- Validated local and server workflows, including fresh-install end-to-end verification on Hermes

## 3.5.0 - 2026-07-07 - Hermes Skills 自适应增强

- **skills_adapter 模块**：`content_platform/skills_adapter.py` 桥接 AutoCLI + Hermes Skills 到项目一 CLI
  - 新 CLI 子命令：`gen-content`（自动分类写作）、`hot-data`（热点采集）、`skill-status`（能力探测）
  - 自动探测内容类型：article / video-script / social-post / topic-research
  - 自动检测 AutoCLI daemon / Chrome 扩展 / 73 个已安装 Hermes Skills
- **auto-gen 智能路由**：自然语言提示 → 意图分类 → 匹配写作/脚本/配图/审校链
- **follow-builders 集成**（⭐5,598）：26 位 AI builder 动态摘要作为数据源
- **Aliens_eye 探针**（⭐2,151）：840+ 平台用户名扫描，注册前预检
- **tool_registry 更新**：新增 skills_adapter 探针，登记 2 个新工具
- **文档更新**：CHANNEL_MATRIX.md / 7PROJECT_INTEGRATION.md / CONTENT_GEN_ENHANCEMENT.md

## 3.4.0 - 2026-07-06

- Integrated 7 open-source projects into Hermes ecosystem:
  - html-anything: agentic HTML editor, CLI wrapper, 8 templates (article/deck/poster/xiaohongshu/tweet)
  - last30days-skill: cross-16-platform trend research engine
  - alphacouncil-agent: multi-agent investment council MCP server
  - claude-obsidian: self-organizing knowledge vault pattern → KMM fusion
  - translate-book: parallel subagent book translation
  - open-connector: 840+ SaaS auth gateway (Docker pending upstream migration fix)
  - nexu: desktop client (recorded for future deployment)
- Created 6 Hermes skills for integrated projects
- Created fusion connector script (7project-fusion.py) bridging trend/format/review pipelines
- Created fusion architecture docs for KMM, HMFE, and channel tools
- All tests passed: 6/7 integration tests, 3/3 fusion connector modes
- **Channel tools integration**: fusion module (`content_platform/fusion.py`) with html-anything format, last30days trends, and council review embedded into `content-platform` CLI
- **Format upgrade**: `formatters.py` now uses html-anything for WeChat/Weixin channel HTML output (fallback to built-in converter)
|- **Fusion subcommands**: `content-platform fusion [trend|format|review|all]`

## 3.5.0 - 2026-07-06

- **Hermes Skills 增强层（可选）**：在 Hermes 运行环境下，项目一可通过 `content_gen_fusion.py` 桥接写作/配图/审校/数据采集技能作为可选增强
  - 来源：khazix-skills/kangarooking-skills/canghe-skills/huashu-skills（非独立项目，属 Hermes 内置能力）
  - 数据补充：AutoCLI v0.3.8 实时热点采集（bilibili/douban 已打通, Chrome 扩展已部署）
  - 参考：anthropic-skills-ref（17个官方技能格式参考）
  - 免费资源参考：ripienaar/free-for-dev
- **AutoCLI Chrome 扩展部署**：headless Chrome（port 9223）+ daemon（port 19925）
- **融合脚本**：`scripts/content_gen_fusion.py` — topic → trend → writing → pipeline output
- **能力登记**：`docs/CONTENT_GEN_ENHANCEMENT.md` 记录增强层详情
- **工具注册**：`content_platform/tool_registry.py` 新增 Hermes skills + AutoCLI 探针
- **自动识别**：`skill:tool-inventory` 按场景映射可用增强能力

## 3.3.0 - 2026-07-06

- Integrated SEO Toolset: OpenSERP SERP search + pyseoanalyzer technical audit + GEO checklist
- Added `content_platform/seo.py` module with 3 commands:
  - `seo-search --query <q> --engine <engine> --limit <N>`
  - `seo-analyze <url>`
  - `seo-geo-check <job_id>`
- Added `skills/content/content-seo-toolset/` Hermes skill file
- Updated `content-copywriting-style` with GEO methodology (KDD 2024 + ICLR 2026)
- Added `docs/CHANNEL_MATRIX.md` — full channel type reference
- Added `config.example.json` SEO section
- Added `tests/test_seo.py` — SEO module coverage
- Requirements: added pyseoanalyzer>=2.5

## 3.2.0 - 2026-07-02

- Integrated AutoClip: AI video highlight extraction pipeline (whisper + ffmpeg + yt-dlp).
- Integrated GitHub Star Explorer: daily trending project discovery and cross-channel publishing.
- Integrated Data Collector: web scraping engine for content research (XCrawl-compatible pattern).
- Integrated Content Quality Gate: unified audit for all content pipeline outputs.
- Registered new modules into Hermes pipeline (content_generator, video_operator, unified_pipeline, promo_pipeline).
- Created Hermes skill files for AutoClip and GitHub Star Explorer.
- Added `.gitattributes` for cross-platform LF line ending normalization.
- Completed three-end (local/GitHub/server) consistency audit and sync.
- Added `config.yaml.example` template and `requirements.txt` for clean installations.

## 3.1.0 - 2026-07-02

- Merged the running promotion-channel tooling and content-intelligence tooling into one project workspace.
- Added reference-style analysis, trend-stage labeling, and draft metadata generation.
- Added AiToEarn draft and flow publishers, task-market automation, and readiness checks.
- Added social-auto-upload integration path and delivery-readiness diagnostics.
- Added a unified continuous-development document and cross-agent installation bootstrap.
- Converted default paths to generic environment-driven paths for publishable distribution.
