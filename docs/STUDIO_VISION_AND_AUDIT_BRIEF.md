# AI 自媒体工坊 — 项目愿景、核心需求与独立审查简报

**仓库：** `mage0535/ai-self-media-tools`  
**基线提交：** `7708168`（`main`）  
**日期：** 2026-12-31  
**用途：** 完整汇总本项目的构思、目标、约束、当前已验证状态及暴露出的真实结构性问题，供独立高级工程师（如 Claude）进行不留情面的全面审查并提出更优架构建议。

---

## 一、项目目的与核心构思

AI 自媒体工坊是一套面向个人创作者/小团队的多平台自动化内容生产流水线，目标是在**不降低内容与画面质量门禁**的前提下，稳定服务 **11 个自媒体账号**：

- **4 个图文 / 卡片账号**：掘金（`juejin`）、知乎（`zhihu`）、微信公众号（`wechat`）、小红书（`xiaohongshu`，3:4 HTML/CSS 轮播卡片）。
- **7 个视频账号（动态算力路由，严禁按账号固化）**：抖音 AI（`douyin_ai`）、抖音萌宠（`douyin_pet`）、视频号（`shipinhao`）、快手（`kuaishou`）、B 站横屏（`bilibili`）、YouTube Shorts（`youtube_shorts`）、TikTok（`tiktok`）。

### 不可妥协的工程红线
1. **绝不放宽质量门禁**：绝不为了提高出片率而降低视觉评分、OCR、安全区或合规门禁，所有失败必须从脚本、画面、提示词或架构根因解决。
2. **安全半自动交付**：默认输出草稿箱或人工发布三件套（成片/图集 + 封面 + 发布粘贴卡 + SRT 字幕 + 脚本 + 剪映草稿），严禁高封号风险的无人值守浏览器群发。
3. **内容驱动的算力路由与成本可控**：每条视频究竟采用**零 GPU 程序化/视觉包装**还是**算力 GPU 视频（Wan 2.2 / I2V）**，必须由 **「平台 + 赛道 + 选题 + 文案」** 联合动态决策（叠加预算与低峰排单护栏），**绝不能固化在账号名上**（例如萌宠清单/避坑表格题完全可以走零 GPU，其他视频账号遇到强实景动作/强叙事题也应允许走算力视频）。
4. **合规与可溯源**：强制 PII 过滤、平台合规、GB 45438-2025 AI 标识披露、100% 免费商用中文字体、以及带 `sha256` 和授权记录的合法 BGM 曲库。

---

## 二、核心创作与技术要求

创作者最核心的体验要求是 **“反套版、内容驱动的多样化导演表达”**：

> **每条视频和每篇图文都必须根据「选题 + 平台 + 文案」联动决定呈现方式，而不是永远用同一张 PPT 模板换个底色。**

全部 **9 个创作维度** 必须成套联动（导演风格包），而不是互相割裂的随机拼凑：
1. **视觉风格与配色**（质感、对比度、情绪基调）
2. **空间版面与构图**（真正不同的屏幕结构，而不是万年不变的三段式竖排框）
3. **镜头与景别**（生图/实拍镜头的机位与景别约束 + 画面推进节奏）
4. **光影氛围**（与选题情绪及平台调性一致）
5. **动效与转场**（克制优先：3 秒最多 1 个主视觉动效；每场 25% vs 72% 双帧具备清晰视觉演进）
6. **脚本与叙事结构**（痛点反问 / 翻车对比 / 实操清单 / 误区纠偏 / 原理拆解 / 场景观察）
7. **沟通口吻**（平实同行 / 犀利避坑 / 冷静拆解 / 温和陪伴 / 高能直给）
8. **排版与字幕样式**（与视觉皮肤成套匹配，严守多平台 UI 与 AI 标识安全区，手机缩略图清晰可读）
9. **BGM 选曲与混音**（贴合文案情绪、授权可溯源、人声闪避、按同平台周期防重）

### 同平台防重复硬约束
- **近 7 天同平台四维 LRU 避重**：同一账号连续 7 天内的交付，必须在 **空间版面/视觉皮肤**、**脚本叙事弧**、**镜头/转场组合** 与 **BGM 曲目 ID** 上自动轮换，杜绝连日撞车。
- 图文侧（公众号 + 小红书）已跑通多主题池 + 内容自动选型 + 7 天防重；零 GPU 视频侧必须达到同等水平的视觉版面差异度。

### 上游内容策略、同赛道情报与文案 / 关键字 / 提示词规范
创作流水线绝不只从渲染开始，而是完整的 **「同赛道情报 → 选题策略 → 文案/关键字/提示词 → 渲染交付 → 数据反哺」** 闭环：

1. **同赛道爆款作品分析（严守同赛道聚焦）**：
   - 只分析每个账号所属**同赛道**的高互动/爆款作品，**不要抓取其他赛道的泛热度噪音或无关爆款**；
   - 自动拆解爆款钩子、叙事骨架、观众高频痛点、视觉节奏与评论区追问（`viral_breakdown.py`、`hooks_library.json`、`trends.py`），沉淀为可复用模板与选题素材。
2. **赛道热度与账号数据自动化（拒绝手工导入 CSV/Excel）**：
   - 追踪本赛道热度趋势与本号作品表现（完播率、播放、点赞、收藏、评论），目标是**傻瓜化自动化采集**而非要求人工从创作者后台导出 CSV/Excel 再拖拽导入；
   - 将作品表现自动反哺到策略与风格包权重（`performance_aggregate.py`、`weekly_strategy.json`），持续强化有效打法。
3. **作品选题策略与规则（`topic_selection.py`、`trends.py`、`account_lane_gate.py`）**：
   - 综合本赛道热点、爆款痛点、常青支柱与账号定位合规门禁，产出主选 + 备选选题清单，并做 7 天选题/角度去重；
   - 选题阶段绝不把账号焊死为纯 GPU 或纯零 GPU，算力模式由下游结合「平台 + 赛道 + 选题 + 文案」动态决策。
4. **文案、关键字/标签与提示词规则**：
   - **文案规范（`gates.py`、`compliance.py`、`claim_ledger.py`）**：强制反 AI 腔（Anti-Slop）、平实易懂（Plain Language）、事实账本可核验（严禁编造数据）、分级合规自动改写与审计 diff，以及随平台+选题动态调整的沟通口吻。
   - **关键字与 4+1 宣发元数据（`video_recipe.py`、`adaptive_packaging.py`）**：成套产出封面主/副标、高检索匹配发布标题、核心关键字与标签、以及评论区首条置顶互动话术，全部通过安全区与合规校验。
   - **视觉与视频提示词（`prompt_compiler.py`、`director.py`、`poster.py`）**：严守文字与底图分离（无字底图）、10 维导演视觉 Schema、9 组光影互斥校验、5 条 AI 运镜防废片规矩、每镜独立防漂移约束，以及前景核心实物锁定（禁止次要场景词抢戏变形）。

---

## 三、当前已验证现状（`main` @ `7708168`）

- **测试基线**：`1133 passed, 16 skipped, 0 failed`（覆盖 `tests/studio/`、`tests/test_adaptive_template_plan.py`、`tests/test_audit_7305cfc_fixes.py`）。
- **导演风格包与 7 天避重已接入生产**：
  - `content_platform/studio/recipes.py` 落地 6 套皮肤标识、6 套字幕样式、6 类叙事弧、5 类口吻、6 套光影、5 套镜头与只读 7 天 `deliveries/<platform>` 历史扫描。
  - `music.py` 落地 `avoid_ids` 曲目避重与单曲兜底；`cinema_render.py` / `cinema_review.py` 落地白名单防篡改校验；`video.py` / `cinema_script.py` / `director.py` 透传导演指引与光影/镜头参数。
- **真实 Chromium 与现网端到端验证**：
  - 6 套皮肤在无头 Chromium 实帧渲染均通过 `stddev >= 12`（`21.3–107.2`）和双帧运动差值 `>= 1.2`（`4.065–7.023`）。
  - 现网零 GPU 实跑 `douyin_ai`（`dark_terminal`）一次通过全部 14 项 QC 门禁与画文终审并同步 OneDrive（30/30），随后再次调用 `resolve_recipe` 实测自动避开 `dark_terminal` 轮换至 `minimal_glass` + `frosted_glass` + `step_checklist`。

---

## 四、已实测暴露的 6 个核心问题（供独立审查）

### 问题 0（顶层架构固化缺陷）：零 GPU vs 算力视频及账号属性被硬编码锁死在账号名上
- **源码实证**：
  - `content_platform/studio/visual_sync.py:20-27`：`route(platform, choice)` 直接写死 `if platform == "douyin_pet" or (platform == "kuaishou" and choice["archetype"] in {"postmortem", "reversal"}):` 走 GPU/I2V，把其余 5 个视频账号（`douyin_ai`/`bilibili`/`shipinhao`/`youtube_shorts`/`tiktok`）永久锁死在 `remotion_demo`（零 GPU），也把 `douyin_pet` 永久锁死在 GPU。
  - `content_platform/studio/operations.py:276`：写死 `wan_accounts = platforms & {"douyin_pet", "kuaishou"}`。
  - 账号赛道、算力权限、人设、BGM 类别与模板 ID 大量散落在 `playbooks.py`、`visual_sync.py`、`operations.py`、`video.py`、`recipes.py` 的 `if platform == "..."` 硬编码分支中。
- **必须改造的方向**：将算力模式（零 GPU vs 算力 GPU）改造为由 **「平台 + 赛道 + 选题 + 文案」** 动态评分决策（受预算/低峰策略约束），并将账号属性收口为**可配置的账号画像数据**，彻底解耦对账号名的硬编码依赖。

### 问题 1（最核心体验痛点）：`<Panel>` 只“换皮不换骨”，版面骨架依然雷同
- **实测证据**：对比刚生成的 `douyin_ai`（深蓝黑 `dark_terminal`）与之前的 `shipinhao`（米白），配色确实变了，但观众一眼看到的**依然是完全相同的三段式竖屏 PPT 骨架**：顶栏标题（`top: 96..260`）+ 中部竖排 `<Diagram>` 矩形框 + 下部 `864×454` `<Example>` 矩形表格 + 底部 `<Karaoke>` 字幕。
- **根因**：`remotion_studio/index.jsx` 中所有零 GPU 讲解视频走 `remotion_demo` → `<Panel>`，6 套皮肤共用写死的空间位置与组件形态。
- **难点**：`cinema_review.py` 的 `specific_visual` 终审要求画面清晰展示可核验证据。必须在**彻底改变空间构图**的同时，保持视觉终审高通过率与双帧运动差值达标。

### 问题 2（封面损耗）：`poster.py` 生图主体跑偏 + 缩略图对比词不够醒目
- **实测证据**：`youtube_shorts` 实跑选题（国内航班充电宝标识核查）已过脚本（100 分）、示例表、Edge-TTS 和 4 首 BGM 避重，却连续 3 次卡在封面终审（`7.25 / 7.50 / 7.50 < 8.0`，`integrity: 6`）。
- **终审评语**：生图模型被题面里的 `flights` 带偏，画出了畸形玩具飞机而非清晰充电宝；同时示例区里的 `"Missing"` 在缩略图尺寸下对比度不够突出，且重试时未能强约束屏蔽已失败主体。

### 问题 3（前置损耗）：`stage=demonstrations` 频繁以 `ValueError` 拦截有效选题
- **实测证据**：`douyin_ai` 与 `youtube_shorts` 在日常合规选题上通过 LLM 分镜后，仍在 `stage=demonstrations` 抛出泛化的 `demonstrations:ValueError` 中断，既拉低批交付率，也缺乏结构化子因定位与有界自动修复。

### 问题 4（双套架构割裂）：`video_recipe.py` 与 `studio/recipes.py` 并行分裂
- **现状**：仓内并存两套配方系统——`content_platform/video_recipe.py` + `adaptive_packaging.py`（实验性 `adaptive_routing=True`、`AdaptiveBlocksLayer` 仅挂在非 demo 的 `<Layout>` 分支）与实际出片的 `content_platform/studio/recipes.py` + `<Panel>`，概念重复且增加维护心智负担。

### 问题 5（批交付稳健性与可观测性）
- 遇到上游生图瞬态报错、封面拒稿或 `demonstrations` 失败时，仍存在整条任务中断、需人工排查重跑的问题，缺少清晰的失败归因面板与有界自动降级/换备选闭环。

### 问题 6（上游策略与规则端到端一致性核查）
- 需由独立审查核对：当前代码里的同赛道爆款分析（`viral_breakdown.py`）、赛道热度与选题（`trends.py`、`topic_selection.py`、`performance_aggregate.py`）、文案/关键字/4+1 元数据（`gates.py`、`compliance.py`、`claim_ledger.py`）以及提示词编译（`prompt_compiler.py`、`director.py`、`poster.py`），是否真正按上述规划在生产链路端到端生效，还是存在未接线、过于僵硬或仍依赖手工导入/桩代码的问题。

---

## 五、待审查的下一步改进构想

我们计划重点推进 3 件事（欢迎独立审查直接质疑、精简或给出更优方案）：
1. **将 `<Panel>` 单一三段式骨架重构为 5 套真正不同的空间版面结构**：`chat_thread`（对话气泡流）、`evidence_hero`（示例主角放大 + 精简进度胶囊）、`split_compare`（强对比分屏）、`vertical_timeline`（左侧竖向时间轴 + 无框排版）、`editorial_sheet`（精简杂志页），并评估零 GPU 视频安全引入实景/插画底图 + 浮层卡的可行性；
2. **加固 `poster.py`**：锁定封面核心实物主角、禁止背景词抢戏变形、把上轮审片 `advice` 强注入重绘提示词，并为封面示例区的否定/缺失关键词加高对比徽章；
3. **打通 `demonstrations` 结构化子因与有界修复，并梳理 `video_recipe.py` 与 `studio/recipes.py` 的长期收口边界**。
