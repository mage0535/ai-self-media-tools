# `ai-self-media-tools` 自适应模板、图文/短视频范例池与程序化包装升级方案

> **适用会话**：`ai-self-media-tools` 项目独立开发会话  
> **基准仓库**：`ai-self-media-tools`  
> **制定/更新日期**：2026-12-30（已合并 `C:\1\优化` 竞品平台拆解与 16 篇实战技术/开源资料增量）  
> **性质**：架构与实施指导方案（请本会话先核对当前最新代码与测试基线，再分步实施与离线验证；未经负责人单独授权不执行生产部署或付费外发）。

> **当前状态：实验性，需显式开启，生产未启用。** 下文是设计目标，不代表已接入生产。
>
> - 除非调用方传入 `adaptive_routing=True`（或写入 plan），`build_visual_recipe` 的输出与 `v1.1.1` 相同；显式 `template_family` 始终优先。
> - 生产规划器总会设置 `template_family`，因此生产视频不使用该路由；`video_toolchain_runner.py` 也不渲染配方中的 Remotion 积木。
> - 生产中没有 `recent_templates`、`performance_weights`、`adaptive_blocks` 的数据来源，`adaptive_packaging.py` 也没有调用方。生产 7 天去重仍由 `video_toolchain_runner.py` 的配方复用门禁负责。
> - `prompt_compiler.py` 的导演/运镜/表演检查、`visual_qa.py`、`editorial_v2.py` 目前只有测试调用，未接入生产；`compile_shot_prompts` 也不调用 v1.1 运镜检查。
> - 第三至五节是设计目标，与代码不一致处以**第八节「实现对照」**为准。
> - 眼位锁定微推与呼吸帧尚未实现。安全区数值未与平台当前界面核对，尚无 Chromium 像素验收记录。
> - 实现细节、审计修复与离线验证命令见[英文版](ADAPTIVE_TEMPLATE_CONTENT_PLAN.en.md)。

---

## 一、核心设计原则（必须严格遵守）

1. **绝不锁死单模板，不固化僵硬规则**：
   - 本方案源自对“49 秒小红书数字人 3.0 对比引流爆款”的拆解以及全网开源/平台实操调研，但**该 49 秒结构仅作为开放范例池中的 1 个范例**，不得将其设为默认或唯一模板。
   - **所有脚本、版式、动效与素材策略一律基于「题目 + 文案 + 脚本 + 提示词 + 现有素材」动态自适应**，允许灵活组合，避免脆弱的“命中某关键词就强制套用某模板”硬编码。
2. **A/B 视觉素材策略弹性切换**：
   - 当文案/脚本本身偏口播观点、教程拆解、数据对比，且现有素材（实拍/录屏/图文卡片）已足够表达时，自动走 **纯程序化包装（Remotion 动效 / HTML-CSS 轮播卡片 / 白板信息图）**，零额外生图/生视频开销；
   - 当文案明确需要多场景视觉反差或抽象概念具象化且缺现成素材时，允许配方动态规划补充视觉素材（优先走现有免费/低成本生图链 + **先静图质检再微动 Still-to-Video**），不可用或超预算时优雅退回纯程序化包装，不中断流程。
3. **克制优先，反 AI 模板疲劳（Restraint-First）**：
   - 保持与现有 `avoid: ["same_template_as_last_7_days", "same_recipe_fingerprint"]` 同频；
   - **动效克制**：每 3 秒最多触发 1 个主要视觉动效，保留视觉呼吸感；
   - **文字与底层素材绝对分离**：严禁让生图/生视频模型将文字烧进底图，所有标题、字幕、编号卡、弹幕、CTA 一律由顶层 DOM / Remotion / HTML-CSS 渲染；
   - **配色与字体克制**：单张卡片/单屏主色 `<= 3` 种，100% 锁定免费可商用中文字体白名单。

---

## 二、现有代码接入点（先复核现状再改造）

- `config/video_effect_modules.json`：现有 `modules` 与 6 大 `template_families` 注册表 → 扩展为开放范例目录（含语义特征标签、平台亲和度、所需素材条件、可选模块栈）。
- `data/hooks_library.json`：现有标题/开场/结尾库 → 升级纳入 `Hook–Retain–Reward` 元框架、5 类心理钩子、幸运饼干自然收尾及评论区首条置顶引导话术（Comment Starter）。
- `content_platform/video_recipe.py`：现有 `build_visual_recipe` / `validate_visual_recipe` → 接入**题目+文案+脚本+提示词自适应软评分路由**与 A/B 弹性素材策略，并将选型依据写入 `selection_reason` / `differentiation_reason`。
- `remotion_studio/index.jsx`：现有 7 套 `layouts` + `Subtitle` / `Karaoke` / `ChatDemo` → 扩充可自由组合的模块化视觉积木与安全区护栏。
- 图文/长文链路（`content_platform/pipeline.py`、`content_recipe.py`、`claim_ledger.py` 等）：补齐小红书 3:4 HTML/CSS 轮播卡片、手绘白板/信息图卡片、公众号 PREP 长文及**同源 `claim_ledger` 一鱼多吃派生**。
- `content_platform/compliance.py` & `risk.py` & `viral_breakdown.py`：升级合规检查为“分级风险 + 自动合规改写 + 审计差异留痕”，并把同城场景与四维排比爆款结构纳入逆向拆解与文案库。
- `content_platform/performance_aggregate.py` & `metrics.py`：记录 `(template_id, hook_type, asset_mode, platform)` 维度数据，形成数据反哺选型的轻闭环。

---

## 三、详细升级内容

### 1. 内容与脚本编排层（元框架 + 开放范例池）
- **底层元框架（借鉴 Hormozi / Kallaway）**：
  - 统一采用 **`Hook（0–3s 留存钩子）→ Retain（节拍递进/信息交付）→ Reward（幸运饼干结论/自然转化）`**；
  - 5 类可组合钩子：`反常识反转`、`悬念缺口`、`具象结果/数字`、`行业内幕`、`精准身份直呼`；
  - 顺手生成 **评论区首条置顶引导话术（Comment Starter）**，拉高小红书/抖音互动率；
  - 口播单句尽量控制在 **20–25 字**，剔除冗余口头禅，开头 0–0.5s 叠加“首句+标题+轻动态”，杜绝慢热空拍。
- **平等候选范例（按内容自适应，不锁死）**：下列 11 类加第四节 P2 的 4 类同城门店范例，注册表共 **15 类**（12 短视频 + 3 图文/长文）：
  - **8 类短视频范例**：
    1. 简洁真诚口播（通用保底）
    2. 代际对比 + 弹幕自证 + 互动引流（吸收 49s 小红书 3.0 范例：旧方案立靶 → 质疑气泡 → 低门槛利益 → 编号实证 → 高潮 → 互动 CTA）
    3. 老板实诚说 / 行业内幕（本地/垂直人设 + 3 点标准）
    4. 避坑红黑榜 / 对错对照（❌ vs ✔️ 双栏分屏）
    5. 实测复盘 / Before-After 反差（结果前置 + 2–3 个关键动作/发现）
    6. 粉丝问答体（首帧 Q&A 提问弹窗 + 误区拆解 + 解法）
    7. 轻情景对话 / 价值锚点算账体（真实质疑开场 + 对比算账）
    8. 真实案例拆解 / 观点金句 IP（留白 + `quote` 金句卡）
  - **3 类图文/长文范例**：
    9. 小红书 3:4 HTML/CSS 轮播卡片（4–6 页结构：8–12 字封面 → 痛点/目录 → 一页一观点 → 结尾 CTA；支持 4 套封面皮肤：**杂志留白 / 色块冲击 / 复古拼贴 / 清爽手写**，Playwright/Canvas 输出 1080×1440 或 1242×1660，规避纯 AI 扩散图降权）
    10. 手绘白板 / 信息图拆解（借鉴 `baoyu-skills` 与 `Excalidraw`/`Excalimate`：流程图、矩阵、循环图、前后对比卡、手绘红下划线，专治高密度干货与技术/商业拆解）
    11. 公众号 PREP 深度信任长文（痛点标题 → 真实破冰 → 观点/理由/案例/总结 + H2/H3 呼吸感排版 + 引语框 + 私域福利钩子）

### 2. 自适应软评分路由（`video_recipe.py` / 路由层）
- 输入：`title`、`script_body`、`prompt`（如有）、`platform`、已有素材摘要、近 7 天历史模板指纹、以及可选的历史表现权重（来自 `performance_aggregate.py`）。
- 软特征提取（可解释、可扩展，非死板硬映射）：对比反转度、步骤/清单结构度、问答/对话度、痛点引流 CTA 强度、情绪/叙事度、多场景视觉依赖度。
- 输出：最匹配范例 + 推荐模块化积木列表 + 弹性素材策略（`pure_programmatic` / `hybrid_still_to_video` / `real_broll_first`）+ 明确 `selection_reason`；受 `7-day avoid` 保护，绝不连续撞模板。

### 3. Remotion 视觉积木、安全区、声音微设计与字体规范
- **模块化积木（`remotion_studio/index.jsx`）**：
  - 按需组合：三段式海报框（顶部常驻标题栏 + 中部主画窗 + 底部双语高亮字幕）、质疑/认同气泡弹幕组、编号画中画对比卡（`01–04`）、多机位/多视角分屏卡、地标大字角标、结尾评论 CTA 条；
  - 词级 `timeline.json` 驱动（借鉴 `remotion-dev/skills`），意群结束后留 **3–6 帧**自然呼吸再切镜/弹窗；
  - 单机位口播支持**眼位锁定微推景（110%–118% 交替回退）**。
- **平台 UI + 官方 AI 标识安全区硬校验**：
  - 避开抖音右侧 16% 按钮 + 底部 22% 文案 + **左下角官方 AI 角标**；
  - 避开小红书底部 1/3 文案 + **顶部官方 AI 横幅**；
  - 避开视频号底部/右侧 + **右上角官方 AI 角标**；
  - 严禁遮挡或篡改平台 AI 声明。
- **声音微设计**：
  - 为视觉切换/弹窗节点提供可选的极轻量免版权微音效（低频 Whoosh / 轻机械 Thud，压在人声下 `-16dB ~ -12dB`，每 3–4 秒最多 1 次，遵循“听不见才算好”的克制美学，不改人声时钟）；BGM 在人声开口时自动闪避。
- **100% 免费商用字体白名单**：
  - 锁定 `Noto Sans CJK SC`（思源黑体）、思源宋体、`Smiley Sans`（得意黑）、阿里巴巴普惠体、站酷庆科黄油体等免费商用字体，渲染前检查字体可用性。
- **同源事实一鱼多吃**：
  - 支持同一选题复用 `claim_ledger` 已核实事实，同步派生抖音/小红书短视频 + 小红书 3:4 轮播图文 + 公众号 PREP 长文，确保跨形态口径 100% 一致。

---

## 四、竞品平台拆解增量升级（源自 `C:\1\优化` 超级IP智能体 V7.0 & 爆量智能体）

### P0（高回报、直接增强日更产能与去重抗风控）
1. **`AI 工序/内容自动打标分组` + `三维差异化批量派生`**：
   - 对上传或入库的零散素材自动按场景/工序打标签分类（借鉴实体门店洗鞋 6 道工序自动分组）；
   - 同一选题支持批量派生多条真正差异化成片：**`换开篇钩子/文案 × 换音色 × 换镜头顺序/包装皮肤`**，与现有 `same_recipe_fingerprint` 与 `same_template_as_last_7_days` 去重门控深度联动。
2. **标准 `4+1` 宣发元数据契约**：
   - 每次内容策划统一联动产出 5 个标准字段并向下游透传：`封面主标题（6–10字情绪/反常识钩子）` + `封面副标题（数字+解决方案）` + `平台发布标题` + `短视频检索话题标签` + `评论区首条置顶话术（Comment Starter）`，支持单字段手工覆写与一键重刷，统一喂给封面模板、小红书轮播首图与平台发布元数据。
3. **`compliance.py` / `risk.py` 升级为「风险分级 + 自动合规改写 + 差异留痕」**：
   - 将现有违禁词硬拦截升级为 `高 / 中 / 低风险` 分级报告，并在无人值守跑批时自动产出合规替代文案（设计示例：`“身体慢慢好了”` → `“状态逐步调整好了”`；**该句式当前未被检测**，已实现词表见第八节）并记录完整审计 diff，避免夜间流水线因单句风险词全线中断，同时保证可追溯审计。

### P1（视听质感与程序化渲染补强）
4. **字幕上下文 → 无文字电影感 B-roll 标准 Prompt 公式**（用于 B 路径弹性补图/补视频）：
   - 统一封装为：`[带入的目标字幕上下文] + [镜头序号与时长切分] + [明确运镜动词：推/跟/摇/拉/环绕/俯拍/特写] + [光影微细节] + [全局硬负向：全程无文字、无字幕、无水印，仅靠画面语言传递情绪，cinematic 电影级质感]`，严格保证文字层与底层视觉素材彻底分离。
5. **`BGM 高潮段自动裁剪（~25%–30% 音量）` + `Remotion fitted() 重点词放大防超框`**：
   - 支持 BGM 高潮区间自动截取与口播音量下压（默认 `25%–30%` 叠加人声闪避），规避前奏冷场；
   - `remotion_studio/index.jsx` 的 `fitted()` 在开启重点词变色放大时，同步计入放大倍数与字距校验最大行宽并强制安全断行，彻底消除长句超框裁切。

### P2（题材库与逆向拆解扩展）
6. **扩充同城/实体门店 4 套场景范例 + 爆款四维排比结构**：
   - 在开放范例池与 `data/hooks_library.json` 中补充 4 类同城到店模板（`门店发现 / 到店实录 / 招牌体验 / 同城团购`）；
   - 在 `content_platform/viral_breakdown.py` 吸收实测高转化排比归因模板（`反问痛点钩子 → 4 组“不是因为……而是……”归因重构 → 共鸣追问 → 留言区开放互动`）。

### 明确不抄的避坑项（Anti-Patterns）
- **严禁照搬无保护的本地 Playwright 浏览器群发**（竞品 `events.py` 直连 4 平台网页且无定时排期、无限流、无熔断，极易触发平台风控与页面改版崩溃）。`ai-self-media-tools` 坚持现有合规发布通道、错峰排期与 `delivery_health.py` 健康门控。

---

## 五、开源生态与实战技术增量补强（16 篇技术资料拆解）

### P0（直接补齐质检门禁、路由稳定性与视听硬参数）
1. **导出前「切换点自动截图视觉 QA 门禁」**：
   - 在 Remotion / FFmpeg 正式渲染成片前，于每个切镜/弹窗节点自动抽帧自检（**抽帧尚未实现**，当前仅校验调用方传入的测量值）：**挡脸、文字溢出、空白帧、首帧吸引力**，同时校验动效切换对齐关键词时间戳，补齐像素级自动验收闭环。
2. **模板与技能库引入 `RIA-TV++` 规范 + 正负样本路由回归**（借鉴 `geegl/directorskills`，MIT）：
   - 为每条范例/技能补齐 `判停条件` 与 `失败模式` 字段；为 `video_recipe.py` 自适应路由配套 `test-prompts.json` 风格的正负样本集（`should_trigger` / `should_not_trigger`），防止软评分路由漂移或误触发；按环节动态按需加载，严禁全量技能塞入上下文。
3. **量化混音电平、字幕断行与「单样本先验门禁（Sample-First Gate）」**：
   - 固化后期默认电平基准：**人声 `-6dB ~ -3dB`、BGM `-18dB ~ -12dB`、音效 `-15dB ~ -8dB`、环境音 `-22dB ~ -16dB`**（人声与 BGM 目标约 `9–12dB` 落差，**代码最低只要求 `6dB`**，降噪切忌拉满防人声机械失真）；字幕单行控制 **`12–16` 字**、置于画面下方 1/5 安全区（白字深描边或半透明底框）；
   - 批量生产前强制先跑通 **1 条单样本**（校验数据、文案、视觉与音字质量），通过后再批量扩量。

### P1（Prompt 编译器升级、真实素材分层与运营闭环）
4. **生图 / B-roll Prompt 编译器结构化升级**：
   - 吸收「**10 维导演视觉 Schema**」（画面类型/景别机位/构图锚点/主体占比/具体肌肉视线动作/前景调度/前中后层/光比色温/2 种具体材质/画幅颗粒，风格轴与内容轴解耦，剔除“8K/电影感/高级感”虚词）+ **9 组光影互斥校验**（以下两例为设计示例，**未包含在已实现的 9 组中**，见第八节；如窗纱柔光禁叠硬侧光、蓝调冷光禁叠烛光）；
   - 视频/B-roll 生成固化 **5 条实测防废片硬规矩**（设计目标，**代码实现的是另外 5 条，见第八节**；前景遮挡 `<1s` 且 `zero blackout`、禁招牌文字 `zero text, no signboards`、大环绕单主体单向 `unidirectional orbit`、甩镜同光区单向一次、侧面跟拍锁 `90°` + 前景参照物）与 **分秒时间戳轨迹（`0.0s→2.5s→5.5s`）+ `Single uncut take`**；
   - 多镜分镜遵循 **反漂移独立转译**（上镜末态 = 下镜初态、声桥跨切、关键音效不重复、**每镜独立写全身份/服装/道具约束，严禁写“沿用上镜”**）。
5. **素材分层去“纯 AI 拼凑味”**：
   - 优先「真实录屏/实拍素材 + Remotion 动态架构/原理图」分层组合，避免 100% 纯 AI 拼凑画面拉高 2 秒跳出率；参考 `xianyu110/ecommerce-video-skills`（MIT）的 `storyboard.json` 中间层与 `Ken Burns` 仅作低频兜底。
6. **草稿箱半自动发布 + 事实核验清单 + 评论反哺闭环**：
   - 发布前自动高亮稿件中的**数字/时间/结论表述**供人工核验，国内高风控平台默认支持「先送草稿箱、人工点发布」；
   - 借鉴 `hanliang97/MatrixMedia` 的“内容工厂与发布/评论采集解耦”分层思路，打通 **发布后拉评论 → LLM 归因总结 → 反哺下期选题**，并在选题分析支持同号「爆款 vs 未爆款」封面/配文 A/B 对比。

### P2（多画幅/多语言派生与轻量形态扩展）
7. **同母本双画幅（9:16 + 16:9）与多语言一键派生 + 公众号贴图**：
   - Remotion 支持锁原画面节奏仅切换配音与字幕快速派生海外版，并支持 16:9 横屏双栏重排；图文链路顺手兼容低成本「公众号贴图（小绿书）」输出形态；无版权 BGM 定制可借用 7 层音乐 Prompt 公式并强制加 `Instrumental / no vocals`。
8. **开源参考与松耦合上游（`zhouxiaoka/autoclip`，MIT）**：
   - **按需借鉴其 MIT 工程模式（不整仓合并）**：参考 `template-cloner`（`style_document.py` / `caption_spec.py` 可移植风格包 Schema 与安全/降级测试）、`caption_layout.py` / `subtitle_highlights.py`（重点词高亮防截断、防闪烁、防跨切错位、防孤立标点）、`qa/face.py`（人脸遮挡视觉 QA）、`editorial_v2`（`hook_scorer.py` / `closure_verifier.py` / `valleys.py` / `json_salvage.py`）与 `publish_kit.py`；
   - **可选松耦合长视频切片上游**：后续若扩展「长视频/播客/访谈/直播切片 → 二创工厂」产线，仅以 CLI/MCP（`uvx autoclip-mcp`）松耦合调用，严禁把 3,800+ 文件整仓塞入本项目，且合规与发布仍以本仓 `compliance.py` / `delivery_health.py` 为准。
9. **可选高端视频产线：「预制绿幕白模动作库 + 虚拟 IP 三视图/首帧翻拍」（P1/P2 扩展，不拖慢日常低成本产线）**：
   - **定位**：用于爆款动作复刻与矩阵号合规去重（通过「FFmpeg 拆镜 → 标准绿幕白模去除原主肖像/衣物/背景 → 绑定自有 IP 三视图与首帧 → 多参考 V2V/R2V 重绘 → 接回 Remotion 字幕/安全区/切换点 QA」实现 100% 身份与背景解耦）；
   - **降本架构**：严禁每条视频都重跑完整白模生成，必须将高转化开场/手势/展示动作**预先沉淀为平台共享的「标准绿幕白模动作库」**反复复用（可借鉴 `alchaincyf/seedance-skill` MIT 的 `scene.json` 几何校验防漂移思路与 `wangcanyu/daihuo-fanpai` MIT 的爆款反推编排，以及离线本地 3D 白模思路）；
   - **质量与合规底线**：保留首帧确认与抽帧 QA 防手指/快动作畸变；严禁照搬原视频配音、版权 BGM、原文案或受保护编舞，成片强制保留 AI 标识。

### 补充避坑项（严禁引入生产主线）
- **不绑定闭源 SaaS 或非官方易失效工具**：不依赖 `ChatCut`（闭源按积分）、`gflow-cli`（非官方社区 CLI）、商业收费数据源 `红狐数据`（仅可作可选外接调研）。
- **不照搬浏览器自动化无人值守群发**：`MatrixMedia` 等工具虽开源且含 MCP，但小红书已高频触发「AI 托管警告」且强依赖桌面 GUI + 真实 Chrome 登录态，**不适合无头 Linux 服务器无人值守发布**，切忌无审核全自动群发。
- **不生搬长片教材与低质兜底**：`directorskills` 不可全量塞入上下文，好莱坞长片结构需裁剪适配 15–60s 短视频；`Ken Burns` 不可高频滥用。

---

## 六、实施顺序与离线验收标准

1. **阶段 1（目录、自适应路由、正负样本单测与 4+1 元数据契约）**：更新 `config/video_effect_modules.json`、`data/hooks_library.json` 与 `content_platform/video_recipe.py`；为范例补齐判停/失败模式并新增 `should_trigger / should_not_trigger` 路由回归集；离线单测覆盖 5 组不同题材，验证软评分路由自然分流、7 天不撞车、`4+1` 元数据完整透传及三维差异化派生指纹互异。
2. **阶段 2（合规自动改写 + Remotion 积木 + 切换点截图 QA + 音字/安全区硬校验）**：升级 `compliance.py`/`risk.py` 分级改写与 audit diff；扩展 `remotion_studio/index.jsx` 积木、三平台 AI 角标安全区校验、BGM 高潮段与人声 `-6~-3dB`/BGM `-18~-12dB` 混音基准、单行 12–16 字及 `fitted()` 重点词放大防超框护栏，以及导出前切换点抽帧视觉 QA 门禁（挡脸/溢出/空帧）；跑通单样本先验门禁验收。
3. **阶段 3（图文轮播 + 信息图 + 10 维/5 规矩 Prompt 编译器 + 评论/数据反哺闭环）**：补齐 3:4 HTML/CSS 轮播 4 皮肤 + 手绘信息图范例 + 10 维视觉/光影互斥/5 条运镜防废片 Prompt 编译器 + 事实核验清单与草稿箱模式 + `claim_ledger` 同源派生 + `performance_aggregate.py` 维度记账；跑通全量离线回归与代码复核（`ocr`）。

---

## 七、本轮实施、深度复核与部署记录（2026-12-31）

- **提交记录（`main`，已通过旧机同步至 GitHub `main`）**：
  - `02030bf`：`feat(video_recipe): add opt-in prebaked white-clay motion remake contract and tests`
  - `f3601e6`：`fix(video_recipe): enforce clay_motion_remake in validate_visual_recipe and harden asset/bool checks`
- **后续提交（部署状态未在本文档核实）**：
  - `49f8a25`：新增 `surreal_metaphor_miniature` 无字背景预设与封面标题点缀（点缀仅出现在离线预览；正式交付直接使用已审核封面图）。
  - `5a8cd78`：新增 `crt_phosphor` 卡片皮肤、`halftone_dot_matrix` 预设、双联封面。该提交曾让 `crt_phosphor` 进入小红书默认轮换，修复分支已改为仅显式启用。
  - `7305cfc`：Prompt Compiler v1.1（见本节末）。
  - 分支 `fix/audit-7305cfc`：修复 `7305cfc` 审计的 H1–H3、M1–M6、L1–L6 与文档差异（见第八节）。
- **实际改动文件**：
  - `content_platform/video_recipe.py`：新增 `validate_clay_motion_remake_contract` 与 `_is_safe_asset_ref`；在 `build_visual_recipe` 中仅对显式传入 `plan["clay_motion_remake"]` 生效（含显式 `plan["visual_recipe"]` 路径），且在 `validate_visual_recipe` 中强制联动复检。`f3601e6` 当时仍可被篡改或漏填绕过，已由 `fix/audit-7305cfc` 改为：版权/抽帧 QA/AI 标识字段必须显式声明，`valid` 非 `True`、`failures` 非空或契约外出现多余字段一律拒绝；常规配方与 `core_fingerprint` 零变化。
  - `tests/test_adaptive_plan_stage3.py`：补充正反例、路径穿越、非布尔真值、`validate_visual_recipe` 联动拦截及 `core_fingerprint` 不变性单测。
  - `docs/ADAPTIVE_TEMPLATE_CONTENT_PLAN.md`：合并 `C:\1\优化` 10 视频、16 篇实战技术资料、`zhouxiaoka/autoclip`（MIT）与白模动作库可选产线方案。
- **离线验证与安全审计**：
  - 离线测试：`/tmp/dh_offline_venv/bin/pytest -q tests/test_adaptive_template_plan.py tests/test_adaptive_plan_stage1.py tests/test_adaptive_plan_stage2.py tests/test_adaptive_plan_stage3.py tests/test_hooks_loader.py tests/test_performance_aggregate.py tests/test_claim_ledger.py tests/studio/test_self_healing_recovery.py` → **90 passed, 4 skipped**（4 项 JSX 需 Node/Remotion，0 失败）。
  - `ocr delegate preview`：覆盖 `1/1` 源码文件，深度复核修复 4 项缺陷后残余 `0 Critical / 0 High / 0 Medium`。
  - `SEC1` 密钥扫描：`SEC1_CLEAN_0_HITS`。
- **新机部署与远端核验（`heros` `/srv/media-studio/app`）**：
  - 隔离验证：在 `/tmp/stage-video-recipe-20261231` 用 `/srv/media-runtime/venv/bin/python3` 通过全部校验后清空临时目录；
  - 备份路径：`/srv/media-studio/backups/video-recipe-clay-20261231/`；
  - 线上验证：`ASM_HARDENED_SMOKE_OK`，已平滑重启 `media-studio.service` 并确认 `active`，`hermes-pin-drift` 保持 `{"edges": 519, "stale": 2, "missing": 0}`（OLD `312/2/0`）；GitHub `main` 已推至 `f3601e6`。
  - 未触碰项：新机既有 8 个无关失败单元保持原状；未触发任何付费模型或真实社媒外发。
- **Prompt Compiler v1.1 增量补强（2026-12-31 本地实现；审计发现的漏判/误判已在 `fix/audit-7305cfc` 修复，未接入生产、未部署）**：
  - `content_platform/prompt_compiler.py`：新增 `OVERACTING_RESULT_WORDS`（13 个表情/情绪翻车词替换表）、`MODEL_ACTING_PROFILES`（`jimeng/kling/h3/wan` 四模型；各自生成不同的强度指令，并强制 `max_signals` 与 `require_part_and_second`。`wan` 为保守起步值，无实测数据）、`audit_acting_prompt`（翻车词/单段多情绪转折/收尾必须写明 ≥1 秒/呼吸堆砌/无台词闭嘴锁/静音镜头含台词；仅支持中文，英文返回 `unsupported_language`）、`build_micro_acting_timeline`（起/转/释/收四段波形 + 无台词负向锁）及 `validate_camera_v11_guardrails`（禁同运镜中英双写、禁单镜推+拉冲突、环绕必点圆心主体）。
  - `tests/test_adaptive_plan_stage3.py`：新增 `test_prompt_compiler_v11_acting_and_camera_guardrails` 离线边界回归。

---

## 八、实现对照（以代码为准，`fix/audit-7305cfc`）

| 主题 | 实际实现 |
| --- | --- |
| 范例数量 | 注册表 15 类：12 短视频（含 4 类同城门店）+ 3 图文/长文 |
| 10 维 Schema | `subject`、`environment`、`composition`、`camera_movement`、`lens_focal`、`lighting`、`color_palette`、`texture_material`、`atmosphere_motion`、`negative_constraints`，只检查是否填写 |
| 9 组光影互斥 | 正午×黄金时刻、正午×蓝调/夜景、高调×低调、阴天柔光×硬聚光、暖钨丝×冷荧光、自然窗光×赛博霓虹、烛光×强泛光、剪影×正面平光、月光×直射阳光。「窗纱柔光×硬侧光」「蓝调冷光×烛光」未实现 |
| 5 条运镜防废片 | 禁叠加运镜、禁甩镜/360 狂转/剧烈晃动、禁画面内生成文字、禁单 prompt 多切、单镜 ≤6 秒。前景遮挡时长、招牌文字、单向环绕、90° 侧跟未实现 |
| v1.1 运镜检查 | 同一运镜中英双写、推拉冲突、环绕缺圆心主体、空文本或非文本字段 |
| 切换点视觉 QA | 只校验调用方给出的 `at_sec`、`mean_luma`、`luma_std`、`face_boxes`、`overlay_boxes`；缺失、非有限数或非 0–1 坐标一律失败。不自动抽帧，不校验关键词时间戳 |
| 混音 | 必须有人声；各轨需在目标区间内；人声与 BGM 至少相差 6 dB |
| 单样本门禁 | `risk_tier` 必须是 `none/low/medium/high` 之一，不接受首尾空格；`high` 拒绝 |
| 合规检测 | 识别全角、零宽字符与同行空格混淆。医疗词仅限：包治百病、药到病除、根治、彻底治愈、立竿见影消炎、抗癌防癌、替代药物治疗、治愈、治疗功效、疗效显著、降血压降血糖 |
| 合规改写 | `rewritten_text` 只是建议，生产未使用；「第一步」等序数不改写，但 `risk.py` 仍会提示复核 |
| AI 标识 | 未声明或无法识别的素材标为 `unknown_media`，默认需要 AI 标识；TTS 配音目前不触发该标记 |
| 发布包安全区 | 仅当传入 `overlay_boxes` 且校验通过时，清单项才标记完成 |
| 小红书皮肤 | 默认轮换 16 套；`crt_phosphor` 需显式指定主题名或 `include_opt_in=True` |
| 风险过滤参数 | `9b325e1` 曾改变 `RiskFilter` 位置参数顺序，导致 `Pipeline` 每次安全检查抛 `TypeError`；已恢复 `v1.1.1` 顺序 |
