# AI 自媒体工坊 — 最终定稿可实施落地方案（0A → 0B → 1A → 1B）

**仓库：** `mage0535/ai-self-media-tools` · 分支 `feat/studio-architecture-overhaul`  
**状态：** 四方（Claude / ChatGPT / Gemini / Antigravity）已达成最终一致，已合入 Gemini 5 条正式替换条文与 6 项立即删减项。**获准立即实施 0A 与 0B（纯离线、零 GPU、零外部模型费）；1A / 1B 按前置条件分项准入。**  
**进度（2026-12-31）：** 0A（`8c7d03c`）与 0B（`d9ec1a5`、`576c698`）已在本地提交，1A 未开始，待业主另批。验证范围与前置条件见[交接说明](CONTINUOUS_DEVELOPMENT_STUDIO.zh.md#接手先看2026-12-31)。

---

## 一、已拍板的 6 项核心前提与范围删减

1. **首批试点阵容**：抖音 AI + 抖音萌宠 + 小红书（两波共 6 件）+ 公众号 3 篇历史回流验证；快手与英文 TikTok 移至 Step 2 扩面。
2. **萌宠连续实拍熔断**：若 1A 前无 2 段自有或明确授权的无 AI 污染同源连续实拍视频，1A 先跑完抖音 AI + 小红书（4 件），抖音萌宠自动标 `blocked_missing_continuous_footage` 挂起，绝不用拼贴、多猫混剪或 AI 假动作顶替。
3. **隔离与双层硬控费（正式条文）**：
   - `1A`、`1B` 共用一笔 6 件外部付费调用总上限 **¥30（3,000 分）**，单件硬熔断上限 **¥8（800 分）**，自有 GPU 增量 **¥0**。
   - 开工前须同时落实两道防线：① 外部供应商侧绑定硬额度不超过 ¥28（或等值 $4）的独立隔离 API 子密钥；② 0A 在本地 SQLite 建立以整数“分”计价的静态单价预留账本，在 `llm.py`、`poster.py` 及生图/配音实际 HTTP 出站点前执行 `BEGIN IMMEDIATE` 原子预留（`已结算 + 未结占款 + 本次最坏上界 <= 3,000 分`，且单件 `<= 800 分`），试点期禁用 SDK 隐式重试（`max_retries=0`）与 `llm.py` 跨模型静默切换。
   - 单价未知、余额不足或存在超额未决占款时物理出站请求数为 0；进程崩溃遗留的在途占款（`inflight` → `unconfirmed_hold`）不得自动退回；更换 `workflow_id` / `client_request_id` 不重置试点余额。
   - “每件初稿后最多两轮修订”专指**业主审看成片后的整件退改（最多 2 次）**；代码内部阶段自动纠错维持原上限单列计数，两类调用均计入同一笔 ¥30 与单件 ¥8 限额。
4. **公众号真人创作红线与 30 天只读回流（正式条文）**：
   - 严格遵守《微信公众平台运营规范》第 3.27 条（禁止利用 AI/自动化替代真人创作）：`1B` 阶段公众号仅执行 `getarticletotaldetail` 历史已发表文章只读统计（回看窗口扩至 **14–30 天**以确保取满 3 篇已发表样本，按账号与复合 `msg_data_id + idx` 归因，遇 `48001/40164` 标未验，禁用快照文件冒充）。
   - 在未建立“主理人原创实操底稿输入 + 真人实质编辑留痕校验”前，冻结公众号长文与小绿书的全自动 AI 撰稿送草稿箱入口。
5. **连续专题收口边界（正式条文）**：
   - **本期立即删减**：① 6–15 集动态专题引擎、章节重排状态机与 28 天模拟；② 全部加长规格（6 分钟 B 站 / 120s 竖屏 / 9 图小红书 / 4500 字长文）；③ 多币种动态汇率换算引擎；④ C1 虚设“双语编辑”角色与 KB/KiB 自动换算；⑤ 首期新建 `studio_series` / `studio_series_episodes` 表及生产期跨工具 `experiment` 代码改造；⑥ `recap_bridge` / `next_question` / `withheld_for_next` 必填约束。
   - 仅保留 `1B` 验收通过后单独立项的“单账号（`douyin_ai`）、现行日常规格（35–45s）、3 张现有核准卡 + 1 份无状态 `series_dossier.json`”三集微专题试点（运行态/发表态 100% 从 SQLite 实时只读推导）。
6. **停用综合热榜与剪映接收方隔离**：
   - 彻底禁用综合热榜；某赛道无新热点时明示启用常青题库。
   - 剪映草稿维持工作区 `internal_archive`（含 `sources.json`）完成终审与 FFmpeg 关键帧核验；外发走独立 `export_external_pack` 仅打包合成无字幕画面轨 `picture.mp4`、获权音轨与脱敏字幕 JSON，物理剔除 `sources.json` 与所有无再分发权图库原片。

---

## 二、0A + 0B 必须落地的核心代码契约（不可降标）

> **既有不变量（严禁降标）**：封面 `>= 8.5`、画文相关性 `>= 0.72`、双帧运动 `>= 1.2`、切镜差值 `>= 4`、最大视觉变化间隔 `<= 3.5s`、静止比例 `< 0.45`、Wan 49 帧 16 fps 三项各 `>= 8.5`、保持 `checkpoints.py` `_POLICY = "5.0.5"` 与 16 个 MCP 工具接口不变。美学建议值一律为软引导，不作新增退稿硬门禁。

- **C1 事实可信度（`exposition.py`、`cinema_script.py`、`articles.py`、`gates.py`）**：高风险统计/幅度/收益/健康/政策/外部实测断言须绑定获批来源 `quote_id` 原文、出处与版本；`basis="fact"` 旁白改为**引号内原样完整内嵌核准摘录**（解除 `speech.strip() == quote.strip()` 死锁），引号外衔接句严禁新增任何数字、百分比或事实断言；其余字段仅放行数字一致、封闭单位换算表（时间 `s/min/h`、比例小数↔百分数）可复算等价、且否定极性词与极值/范围限定词（`最高/最多/平均/至少/部分/通常`）未被增删的表述；`basis="example"` 必须明示虚构且禁含真实机构/型号/现实统计。0A–1B 仅用同语种材料；不建通用 NLI 解析器；旧链 `claim_ledger.py` 单独修复不计入 Studio 验收。
- **C2 审片硬错误一票否决（`visual_sync.py`）**：先做回执结构校验（`approved` 为真时 `diagnostic` 与 `subcause` 必为 `"none"`，否则判 `contradictory_verdict` 拒绝）；`_needs_tiebreak` 必须同时校验 `failed_bools` 与 `subcause`——仅 `unclear_hierarchy` 及程序证实双侧数值完整可读且与字幕无像素遮挡的 `missing_contrast` 可进 2/3 有限仲裁（三票同 `instructions` 与 `response_format()`）；`insufficient_fit`、`wrong_value`、`wrong_unit`、`missing_source`、`reversed_change`、`unsubstantiated_claim` 等其余子因任一票即否决，不发起第 2、3 票重投。
- **C3 指标单位与部分刷新（`metrics.py`、`ledger.py`、`retention.py`）**：显式声明 `ratio`/`percent`/`percent_string`；入库统一 `0–100`，评分固定除以 `100` 一次，废除 `val > 1.0` 猜单位；解除 `m.recorded_at = f.recorded_at` 耦合防部分刷新丢完播率；删除无入库字段的 `hook_retention_3s`/`save_rate` 死分支；公众号 `getarticletotaldetail` 回看窗口扩至 14–30 天，按 `msg_data_id + idx` 防串账。
- **C4 算力路由与窗口级原子上限（`accounts.py`、`topic_selection.py`、`jobs.py`、`operations.py`、`nightly.py`）**：修复孤立动作词误判；在 `jobs.py` / `operations.py` 最终入队事务中按「同一批准批次 + 同一夜间窗口（18:00–次日 06:00）已占及在途重试 GPU 任务」用 SQLite 写事务原子计数 `<= 2`，普通预览、未封存日历、手动覆盖、替补与单号补做共享配额，仅同 `idempotency_key` 重发免重复计占。
- **C5 采集与外部核准防撤权（`vertical_feeds.py`、`trends.py`、`sources.py`、`mcp_server.py`、`articles.py`、`topic_selection.py`）**：出站前拦截综合热榜与重定向回退，入库前保留 4 赛道正向实体词硬校验，隔离 `weekly_strategy.json` 旧泛榜热度；除显式 `offline_only=True` 外，所有外部核准题强制连接只读 `STUDIO_APPROVED_TOPICS_DB`（废除 `articles.py:446` 默认返回 `True`），按 `card_id + topic_version` 主键精查（不受前 20 条截断），核对状态与 `verified_excerpts` 摘要一致；准入要求 `age <= 6d 22h`，执行中只拦显式 `revoked`/`superseded`。
- **C6 逐镜证据与介质解耦（`video.py`、`visual_sync.py`、`cinema_review.py`、`motion_review.py`、`delivery.py`、`remotion_studio/index.jsx`）**：保持 `compute`/`render_backend` 原义，每镜增 `evidence_kind`、`asset_kind` 与显式 `schema_version`（新记录删字段不可回落旧规则）；解除 `<Panel>` 每场强制进度条/例表、`cinema_review.py:304–345` 锁死 Wan、`video.py:466–483` 强制 CPU 每镜带例表；全局 `visual_skin` 保统一，逐镜按证据选介质，取消机械切镜硬计数。
- **C7 权利账本、连续实拍与外发工程隔离（`poster.py`、`video.py`、`jianying.py`、`delivery.py`、`motion_review.py`）**：保留图库作者/ID/链接/许可/取得时间全链路透传；删除 `poster.py:36,388–413` 对 `real_photo` 写入 `"AI-assisted visual"` 元数据；`live_observation` 经 OpenCV/PySceneDetect 零硬切与时间单调校验，剔除 Pixabay AI 标签上传物；重编码后 `ffprobe` 回读核验 GB 45438-2025 显隐式标识；实现独立 `export_external_pack` 剥离 `sources.json` 与图库原片。
- **C8 前置 1800 字检查、小红书骨架分页与抽帧（`visual_sync.py`、`poster.py`、`articles.py`、`art_pixels.py`、`gates.py`）**：在 TTS/生图/渲染前复用同一序列化函数拦截 `> 1800` 字符，删掉 `poster.py:148` 无 trace 路径的 `context[:1800]` 静默截断；解除 `articles.py:728` 固定五卡、`gates.py:670–685` 强制唯一流程图与 `art_pixels.py:99–116` 每页封面裁切条硬锁，按实际骨架（双联实景 / 问答清单，5–7 张弹性）经 `document.fonts.ready` + 原子 DOM 块高度分页并执行 `art_pixels.photo` 与角标零交集校验。

---

## 三、执行与验收波次

| 波次 | 范围 | 验收标准 |
|---|---|---|
| **0A 止漏与预算硬闸门** | C1、C2、C3、C4、C8 长度/抽帧修复 + SQLite 整数“分”预留账本（¥30 总限 / ¥8 单件 / 禁用静默重试）+ 审批库 Fail-Closed | `01–14, 16–18, 22–23, 31–34, 40` + 并发/崩溃/换号/未定价预算反例（`P01–P06`）在 `studio/` 真实入口全绿；既有套件 0 新增失败；SEC1 0 命中 |
| **0B 试点证据与素材接口** | C5、C6、C7、Playwright 录屏联合框、OpenCV/PySceneDetect 连续实拍核验、小红书 5–7 页语义分页与 `art_pixels.photo` 骨架校验、`export_external_pack` | 累计 `01–41` + `P01–P06` 契约夹具全绿；综合榜出站请求 `== 0`；旧检查点与旧交付重放通过；输出 4 赛道去重后时效/常青题计数表 |
| **1A / 1B（0B 后由业主另批隔离 Key 启动）** | 1A 首波 3 件（抖音 AI + 小红书 + 有实拍时的萌宠）→ 1B 次波 +3 件 + 5 条历史零 API 回归 + 公众号 14–30 天只读回流 | 真实成片全过原门禁（封面 `>=8.5`、画文 `>=0.72`、运动 `>=1.2`、静止 `<0.45`）、业主静音盲看确认差异与结果、费用 `<= ¥30`、GPU `¥0` |
