# AI 自媒体工坊 — 可实施落地终稿方案（0A → 0B → 1A → 1B）

**仓库：** `mage0535/ai-self-media-tools` · 分支 `feat/studio-architecture-overhaul`  
**状态：** 已融合 Claude、ChatGPT、Gemini 三方交叉复审结论 + Gemini 5 条必改红线 + 业主确认的 6 项默认前提，**0A / 0B 具备立即开工条件**，1A / 1B 按前置条件分项准入。

---

## 一、业主已确认的 6 项实施前提

1. **首批试点阵容**：抖音 AI + 抖音萌宠 + 小红书（两波共 6 件）+ 公众号 3 篇历史回流验证；快手与英文 TikTok 移至 Step 2 扩面。
2. **萌宠连续实拍熔断**：若短期无 2 段自有或明确授权的无 AI 污染同源连续实拍视频，1A 先跑完抖音 AI + 小红书（4 件），抖音萌宠如实标 `blocked_missing_continuous_footage` 挂起，绝不用拼贴、多猫混剪或 AI 假动作顶替。
3. **Step 1 隔离模型位置与费用硬上限**：在隔离沙盒环境运行（不碰生产库、不建真实草稿、零自有 GPU）；单批 6 件外部 API 费用硬上限 **¥30**、单件修订重试硬上限 **2 轮**、GPU 增量费用 **¥0**。
4. **公众号只读统计授权**：1B 实测已认证公众号 `getarticletotal` 3 篇历史文章回流（含 `msg_data_id + idx` 防串账）；若缺权限/白名单报 `48001/40164`，如实标“待授权”，严禁以快照文件冒充闭环。
5. **剪映工程接收方隔离**：代码同时实现 `delivery_scope`：`internal_archive`（本机工作区只读引用 + 完整溯源账本）与 `external_pack`（外发压缩包强制只打包合成画面轨，递归解析软链并剥离一切无独立再分发授权的图库原片）。
6. **停用综合热榜降级策略**：彻底禁用无垂类限制的综合热榜；若某垂直赛道当日无新热点，明示标注并启用常青实测/观察题库。

---

## 二、必须落地的 8 项核心代码契约（已合入 Gemini 5 条必改红线）

> **不可降标的既有红线**：封面 `>= 8.5`、画文相关性 `>= 0.72`、双帧运动 `>= 1.2`、切镜差值 `>= 4`、最大视觉变化间隔 `<= 3.5s`、静止比例 `< 0.45`、Wan 49 帧 16 fps 三项各 `>= 8.5`、保持 `checkpoints.py` `_POLICY = "5.0.5"` 与 16 个 MCP 工具接口不变。所有美学建议值（35% 留白、40% 标题重合度、35–75 英文词、叠层数、连续同类镜头次数）一律作为**生成软引导**，不作为新增退稿硬门禁。

### C1 事实可信度（`exposition.py`、`cinema_script.py`、`articles.py`、`gates.py`）
- 视频与图文的标题、标签、正文、旁白、图卡、封面与粘贴卡中，凡含统计数字、幅度（含“最高/最多/平均/至少/部分/up to”等量词）、收益、健康、政策或实测断言，须绑定获批来源 `quote_id` 的完整原文、出处与版本。
- `basis="fact"` 旁白保持逐字引用；其余字段仅放行数字一致、**封闭单位换算表**（时间 `s/min/h`、存储 `B/KB/MB/GB`、比例小数与百分数）可复算等价、且否定极性词（`未/不/无/并非/没有/not/never/no`）与极值量词未被增删的表述。
- `basis="example"` 必须明示虚构且禁止包含真实机构名、真实产品型号或现实统计口径。**不建通用语义/NLI 解析器**；旧链 `claim_ledger.py` 单独修复，不计入 Studio 验收。

### C2 审片硬错误一票否决（`visual_sync.py`）
- 先做回执结构校验：凡 `approved` 为真的票，`diagnostic` 与 `subcause` 必须均为 `"none"`，否则判矛盾回执直接拒绝。
- `_needs_tiebreak` 必须同时校验 `failed_bools` 与 `subcause`：仅当 `subcause == "unclear_hierarchy"`，或 `subcause == "missing_contrast"` 且程序已从渲染帧/DOM 证实对比双侧数值完整可读时，才允许进入 2/3 有限仲裁（全部三票使用完全相同的 `instructions` 与 `response_format()`）。
- `insufficient_fit`、`wrong_value`、`wrong_unit`、`missing_source`、`reversed_change`、`unsubstantiated_claim` 等其余子因任一票出现即独立否决，严禁发起第 2、3 票重投。

### C3 指标单位与部分刷新（`metrics.py`、`ledger.py`、`retention.py`）
- 来源显式声明 `ratio` / `percent` / `percent_string`；入库统一 `0–100`，评分固定除以 `100` 一次，彻底废除 `val > 1.0` 猜单位逻辑（保证 `0.8%` → `0.032`、`1%` → `0.04`、`1.01%` → `0.0404`、`80%` → `3.2` 连续单调）。
- 解除 `retention.py` 的 `m.recorded_at = f.recorded_at` 等值耦合，部分刷新播放量不丢失有效完播率；移除无入库字段的 `hook_retention_3s`/`save_rate` 死分支；公众号归因绑定 `msg_data_id + idx` 防止同日多图文串账。

### C4 算力路由与窗口级原子上限（`accounts.py`、`topic_selection.py`、`jobs.py`、`operations.py`、`nightly.py`）
- 修复 `accounts.py` 孤立动作词误判（“雨天跑 Python 脚本”与“执行 Python 脚本”均走 CPU）。
- 在 `jobs.py` / `operations.py` 最终执行入队事务中，按「同一批准批次 + 同一夜间授权窗口的已占及在途重试 GPU 任务」使用 SQLite 写事务原子计数，硬上限 `<= 2` 条 GPU 影片；普通预览、未封存日历、手动覆盖、替补与单号补做均共享该配额，仅相同 `idempotency_key` 断线重发免重复计占。

### C5 4 赛道采集白名单边界（`vertical_feeds.py`、`trends.py`、`sources.py`、`mcp_server.py`）
- 所有入口出站前拦截无垂类限制的综合热榜、禁用重定向回退泛榜，入库前保留 4 赛道正向实体词硬校验，隔离 `weekly_strategy.json` 持久化旧泛榜热度，并按赛道披露剩余时效题与常青题数量。

### C6 逐镜证据与介质解耦（`video.py`、`visual_sync.py`、`cinema_review.py`、`motion_review.py`、`delivery.py`、`remotion_studio/index.jsx`）
- 保持 `compute` 与 `render_backend` 原义；每镜新增 `evidence_kind` 与 `asset_kind`，绑定台词、源摘要、时间区间与核验任务，靠显式 `schema_version` 区分新旧产物（旧记录按旧规则重放，新记录删字段不可伪装旧版）。
- 解除 `<Panel>` 每场强制画顶部进度条与例表、`cinema_review.py:304–345` 锁死 Wan 镜头、`video.py:466–483` 强制 CPU 片每镜带例表；全局 `visual_skin` 保统一质感，逐镜按证据任务选介质（真实录屏 / 连续实拍 / 原生对照 / 无字插画 / 非证明镜大字过渡），取消机械切镜硬计数。

### C7 素材权利、连续实拍与双标识（`poster.py`、`video.py`、`jianying.py`、`delivery.py`、`motion_review.py`）
- 补全 `video.py:60–67` 图库字段（作者/ID/链接/许可/取得时间）全链路透传；删除 `poster.py:36,388–413` 对 `asset_kind="real_photo"` 写入 `"AI-assisted visual"` 的错误元数据。
- 实拍观察片段（`evidence_kind="live_observation"`）经 OpenCV/PySceneDetect 零硬切与时间单调性校验，剔除 Pixabay 标记为 AI 的上传物；成片重编码后调用 `ffprobe` 回读核验 GB 45438-2025 显隐式标识存在性；外发工程按 `delivery_scope="external_pack"` 剥离原片。

### C8 前置审片上下文检查、动态分页与抽帧（`visual_sync.py`、`poster.py`、`articles.py`、`art_pixels.py`、`gates.py`）
- 在 TTS、生图与 Remotion 渲染前，复用与最终审片完全一致的上下文序列化函数核对长度 `<= 1800` 字符，超限在文本阶段定点精简后重过 C1；同步删除 `poster.py:148` 在 `audit_trace is None` 下的 `context[:1800]` 静默截断，改为显式报错。
- 双帧抽样时刻避开未稳态入场帧，对齐结果就绪与字幕在屏峰值时刻；小红书采用 Playwright `document.fonts.ready` + 原子语义块 DOM 高度自动分页（5–7 张弹性），解除 `articles.py:728` 固定五卡、`gates.py:814–820` 强制唯一流程图、`art_pixels.py:107–121` 每页强制封面图条的旧约束，同时校验正文与右下角角标零交集。

---

## 三、分波执行与准入清单

| 阶段 | 准入状态 | 交付内容 | 硬验收证据 |
|---|---|---|---|
| **0A 止漏** | **立即启动（¥0 GPU）** | 落地 C1、C2、C3、C4 与 C8 长度/抽帧前置修复 | 附录 `01–14, 16–18, 22–23, 31–34, 40` 在 `studio/` 真实入口全绿；既有核心套件 0 新增回归；SEC1 0 命中 |
| **0B 接口** | **0A 全绿后启动（¥0 GPU）** | 落地 C5、C6、C7、录屏联合框与 Playwright 语义块分页、PySceneDetect/OpenCV 连续性门禁 | 累计 `01–41` 契约夹具全绿；综合榜出站请求 `== 0`；旧检查点与旧交付重放通过；输出 4 赛道候选统计表 |
| **1A 首波** | **0B 全绿 + 隔离 API 确认后启动** | 抖音 AI（录屏+对照）、小红书（动态分页图集）、抖音萌宠（若有连续实拍则跑，无则标 `blocked`）各 1 件 | 真实编码 MP4/PNG 全过既有门禁（封面 `>=8.5`、画文 `>=0.72`、运动 `>=1.2`、静止 `<0.45`）；业主静音能指出结果/行为；单件平均修订 `<=2` 轮且总费 `<=¥30` |
| **1B 次波** | **1A 通过后启动** | 同账号各加 1 件（换开场与表现方式）+ 5 条历史样片离线零 API 回归 + 公众号 3 篇历史 `getarticletotal` 回流（缺权限单列未验） | 累计 6/6（或无宠物素材时 4/4 + 1 挂起）；业主盲看确认同号两件明显不同；历史回归 5/5；公众号 3 篇权重复算一致 |
| **Step 2 / 3** | **1B 验收后另行授权** | 扩面全部 11 账号（含快手、B 站、视频号、Shorts、TikTok、公众号长短图文、掘金、知乎）+ 自动化管理后台 + 旧链分模块退役 | 另行按全量 11 账号验收矩阵执行 |
