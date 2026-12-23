# AI Self-Media Tools · Studio v2 → v3.0.0 连续开发与架构交接文档（中文版）

[English Version](CONTINUOUS_DEVELOPMENT_STUDIO.en.md) · [返回文档索引](index.md) · [历史开发记录（v1.x）](CONTINUOUS_DEVELOPMENT.md) · [项目主说明（中文）](../README.md)

> **当前公开主干版本：** `3.0.0-studio`（Git 提交 `8be7dfd` · 分支 `main`）  
> **核心包位置：** 仓库内 `content_platform/studio/`（`21` 个模块，`4,986` 行 Python）、`content_platform/video_qc_prescreen.py`（`269` 行）、`scripts/media_studio_mcp_proxy.py`（`75` 行），含 `tests/studio/` 下 `10` 个测试文件（`25` 项单元测试）。  
> **安全红线（SEC1）：** 本公开文档与仓库源码严禁写入任何内网路径、服务器主机别名、私有或公网 IP、Cookie、API Key 或真实客户隐私信息；所有配置示例均使用占位符。

---

## 一、初始开发目标与解决的问题

在 Studio v2 立项前，项目早期积累了大量面向特定定时宿主与单一脚本耦合的发布器与质检脚本（`content_platform/` 根目录与 `scripts/`）。面对同事协同维护与多端扩量需求，初期梳理出的五大核心研发目标为：

1. **Agent 底座中立与进程解耦（Zero Host Coupling）：**
   将内容生产能力从特定 Agent 框架中彻底抽离为独立的 `content_platform/studio/` 包与本地鉴权 HTTP/MCP 服务（`http_service.py`），再通过纯标准库、仅 `75` 行的 Stdio 代理（`scripts/media_studio_mcp_proxy.py`）接入任何支持 MCP 协议的宿主（Claude Desktop、Cursor、Hermes、OpenMausBot 等）。
2. **零 Cookie 1 分钟可运行与可测性（Zero-Cookie First-Run）：**
   同事克隆仓库后，无需配置任何平台 Cookie、代理或商业 API Key，执行单条 `studio demo` 与 `unittest` 命令即可离线跑通「选题 → 母稿 → 四端适配 → Excalidraw 架构图 → 小红书卡片 → 数字花园 → 播客脚本 → 短视频/剪映草稿 → 健康简报」全链路。
3. **质量真实性与反“AI 味”（Anti-Slop & Evidence Anchoring）：**
   从根本上消除四大早期痛点：① YAML frontmatter（如 `title:`/`category:`）泄露进正文；② 小红书标题机械截断导致英文词断裂；③ “总而言之/赋能抓手”式空话、无实证数据与虚假百分比；④ 多图短视频帧率静止、无字幕或丢失 AI 合规元数据。
4. **不可逾越的安全与合规底线（Hard Policy Invariants）：**
   - 小红书在代码层硬锁定 `XIAOHONGSHU_PUBLISH_MODE = "manual-handoff"`，严禁自动发帖；
   - 掘金/知乎/公众号严格执行 **Draft-Only**（仅进草稿箱或生成本地 `draft_packet.json`）；
   - 个人知识库目录（如 Obsidian `学习笔记` / `Study Notes`）严格只读，任何写入路径均受 `assert_not_in_kmm_dir` 阻断；
   - 遵循 **GB 45438-2025** 规范：平台显式声明自动补全 + PNG `tEXt` 与 FFmpeg `-map_metadata 0` 隐式元数据强制保留。
5. **高性能与顶级工程可维护性（v3.0.0 重构目标）：**
   针对 v2.x 快速迭代后出现的模块重复（Playwright/HTTP/字体/FFmpeg/原子写逻辑分散）、多线程 Chromium 隐患、大文档两阶段串行阻塞、视频多次转码与二次全片解码、以及潜在安全边界（SSRF、目录逃逸、子进程命令执行）进行全栈重构与 100% 代码审查收敛。

---

## 二、整体设计规划方案

Studio 采用「**共享安全基础层 + 媒体守护池层 + 领域流水线层 + 门禁合规层 + 统一 MCP/CLI 协议层**」五层解耦架构：

```mermaid
flowchart LR
    U[宿主 Agent / CLI] -->|Stdio MCP Proxy 300s| HTTP[http_service.py<br/>Bearer + 持久 WAL Ledger]
    HTTP --> MCP[mcp_server.py · 10 Tools]
    MCP --> SRC[sources.py<br/>只读 KMM + 8路雷达 TTL缓存]
    MCP --> CMP[composer.py<br/>Stage1 -> Stage2∥Excalidraw -> 门禁]
    CMP --> GATE[gates.py<br/>PII / AntiSlop / 广告法 / GB45438 / Pet]
    CMP -->|ThreadPool 3路并行| OUT1[publishers.py + cards.py<br/>Pooled BrowserWorker + rclone]
    CMP -->|并行导出| OUT2[garden.py<br/>GEO JSON-LD + 清单包]
    CMP -->|并行合成| OUT3[podcast.py<br/>并发 edge-tts + loudnorm]
    MCP --> VID[video.py + jianying.py<br/>单遍 FFmpeg + 剪映3轨 + 单遍 CV QC]
```

### 2.1 五重可执行质量与安全门禁（`gates.py`）

| 门禁类 | 职责与拦截策略 | 阻断机制 |
| --- | --- | --- |
| `EnterprisePIIGate` | 拦截/脱敏手机号、身份证、邮箱、内网 IPv4、密钥凭据（`sk-`/`ghp_`/`AIza`/`Bearer`）、内部路径、主机别名、合同金额及宿主机自定义黑名单 `STUDIO_PII_BLOCKLIST_FILE` | 发现未脱敏项直接判定 `passed=False` 并附修复提示 |
| `AntiSlopGate` | 校验最起码字符数、拦截 AI 高频套话、检测 YAML frontmatter 泄露、英文半截词（如 `ESP3…`）、机械加粗过量、低句长方差（Burstiness）与**可核验证据缺失** | 套话/证据缺失/frontmatter 泄露/标题截断直接阻断，触发 LLM Critique-Refine 重修 |
| `PlatformComplianceGate` | 拦截中国广告法极限词（最/第一/100%/包治）及加微/二维码等硬引流触发词 | 直接阻断进草稿箱 |
| `AIComplianceGate` | 自动注入适配掘金/知乎/公众号/小红书/抖音的 GB 45438-2025 显式声明；强制校验 PNG `tEXt` 与 MP4/MP3 `ffprobe` 标签，拒绝 `-map_metadata -1` | 缺显式或隐式元数据即失败 |
| `PetSafetyGate` | 仅作用于 `douyin_pet` 赛道：拦截洋葱/葡萄/巧克力/人用退烧药等危险喂养及包治表述，强制追加非诊疗兽医免责声明 | 发现危险声明直接阻断 |

### 2.2 统一 MCP 工具矩阵（`mcp_server.py` · 共 10 个工具）

1. `studio_scan_topics`：只读扫描 KMM 笔记 + 多渠道热榜/GitHub Issues 痛点，结合近 30 天互动权重产出 `3-5` 条候选简报（支持 TTL 缓存）。
2. `studio_generate_bundle`：1 篇证据母稿 → 掘金/知乎/公众号 HTML/小红书 4 端适配 + Excalidraw 架构图，并并行触发小红书手工包、数字花园与双人播客导出。
3. `studio_push_draft`：严格 Draft-Only 投递（掘金 API + ImageX、知乎 Playwright 草稿、公众号代理草稿、小红书手工包 + OneDrive `rclone` 校验同步）。
4. `studio_check_gates`：独立执行五重脱敏与合规审计。
5. `studio_health_digest`：输出 24 小时 4 指标运行简报（区分远端真实草稿与本地待传包、小红书手工包数、阻塞项、`<7天` Cookie 预警）。
6. `studio_record_metrics`：按 `(platform, title)` 唯一索引 `UPSERT` 记录/查询发布后播放、点赞、收藏、评论与转发。
7. `studio_sync_metrics`：幂等导入外部效果快照并计算赛道动态加权分。
8. `studio_build_video_pack`：固定虚拟宠物 IP 设定卡 + 可选 Pexels/Pixabay 无版权竖屏 B-roll + 并发 `edge-tts` 词级时间轴 + 单遍 FFmpeg + 剪映 3 轨草稿 + 单遍 OpenCV/RapidOCR QC。
9. `studio_build_podcast`：提取母稿双人对谈脚本，并发 `edge-tts` + `loudnorm` 生成双声道主持 MP3。
10. `studio_export_garden`：生成 Quartz/Astro 兼容 Markdown（含 Schema.org `TechArticle` JSON-LD、TL;DR、Excalidraw 图、`checklist_kit.md` 与英文摘要线程）。

---

## 三、已经实施的部分与版本里程碑

| 版本 | Git 提交 | 核心里程碑摘要 | 状态 |
| --- | --- | --- | --- |
| **Studio v2.0.0** | `2ab076b` → `8df5115` | 新建 `content_platform/studio/` 12 模块与 `video_qc_prescreen.py`，落地 MCP 7 工具、`studio demo`、Playwright 小红书卡片、`rclone` 单向隔离、12 项单测与 CI | 已完成并上线 |
| **Studio v2.3.0** | `4f7530d` | 新增 `llm.py`（`/chat/completions` + `/v1/responses` SSE + 60s 熔断）、`diagrams.py`（Excalidraw）、`garden.py`、`podcast.py`、`jianying.py`；MCP 扩展至 10 工具；掘金/知乎/公众号真实草稿箱接口与 4×5 卡片体系 | 已完成并上线 |
| **Studio v2.3.1** | `fbc041f` → `134521f` | Stage 1/2 大模型拆包避免 8192 token 截断；全时段线性 `zoompan` 将 `frozen_ratio` 从 `0.875` 降至 `0.0`；修复卡片内联排版 `re` 缺失 | 已完成并上线 |
| **Studio v3.0.0** | **`8be7dfd`** | **全栈性能、代码精简与安全重构**：抽取 `runtime.py` & `media.py`、Chromium 单线程守护池、多处并发 DAG、单遍 FFmpeg + 单遍 QC、安全边界与 WAL 持久连接加固、25/25 单测、OCR 100% 审查及实盘压测 | **当前主干 · 已部署验证** |

---

## 四、具体完成的工作（源码明细、实测指标与修复清单）

### 4.1 模块架构与代码量清单（已核验实测行数）

本次 v3.0.0 重构在保留 100% 对外接口与功能的条件下，将 `content_platform/studio/*.py` 总代码量从 **`6,443` 行精简至 `4,986` 行**（净减少 **`1,457` 行 / `-22.6%`**）；计入 `video_qc_prescreen.py`（`269` 行）与 `media_studio_mcp_proxy.py`（`75` 行），总代码量从 **`6,808` 行降至 `5,330` 行**。

| 文件路径 | 行数 | 核心职责（v3.0.0 当前实现） |
| --- | --- | --- |
| `content_platform/studio/__init__.py` | 42 | 包导出与版本声明（`__version__ = "3.0.0"`） |
| `content_platform/studio/runtime.py` | 219 | **v3 新增**：`assert_public_http_url` SSRF 校验、`http_fetch`（含报错 URL 查询串脱敏与 `HTTPError` 资源释放）、`assert_in_workspace`、`load_bundle_manifest`、`dir_lock`、`atomic_write_*`、`extract_json_object`、`slugify` |
| `content_platform/studio/media.py` | 310 | **v3 新增**：单线程持久化 Chromium `BrowserWorker`（`180s` 空闲关闭 + 异常重建）、`render_html_batch`、`find_cjk_font_path` 缓存、`inject_png_text_metadata`、`encode_solid_png`、`synthesize_tts_segments`（`asyncio.Semaphore(4)` 并发合成 + `asyncio.to_thread(probe_duration)`） |
| `content_platform/studio/config.py` | 241 | `StudioConfig`、环境解析（新增 `STUDIO_COOKIE_STATUS_FILE`）、KMM 只读红线与 XHS `manual-handoff` 硬锁 |
| `content_platform/studio/gates.py` | 407 | 五重安全/合规门禁与严格化 `_EVIDENCE_PATTERNS`（适配小红书 `1️⃣`/明确文档引用，继续拒绝“对比”空话） |
| `content_platform/studio/ledger.py` | 464 | SQLite WAL + 二级索引、`(platform, title)` 唯一约束 `UPSERT` 指标去重、`persistent` 持久连接模式与 `.close()`、只读解析 `STUDIO_COOKIE_STATUS_FILE`（禁任意子进程命令） |
| `content_platform/studio/llm.py` | 202 | 基于 `runtime.http_fetch(..., allow_loopback=True)` 的多模型回退链、Responses SSE 解析与 60s 熔断器 |
| `content_platform/studio/sources.py` | 413 | 只读 KMM 扫描、8 路并发痛点/热榜抓取、10 分钟 TTL 缓存（`clear_trend_cache`）、单条 HN 请求异常容错 |
| `content_platform/studio/templates.py` | 193 | 人设语气读取、精确长度预算词边界 `smart_xhs_title()`、行政脱敏 SOP、含 GFM Alert 调色表的公众号内联 HTML 渲染器 |
| `content_platform/studio/diagrams.py` | 121 | Excalidraw 手绘 SVG 渲染与 `render_html_batch` 2x PNG 导出 |
| `content_platform/studio/cards.py` | 234 | CSS 变量驱动 4 主题 × 5 版式统一模板，通过单次 `render_html_batch` 批量出图并加锁原子写盘 |
| `content_platform/studio/composer.py` | 312 | 两阶段 LLM 与 `ThreadPoolExecutor(2)` 并行 Stage 2 改写 + Excalidraw 绘图，Critique-Refine 第 0 轮即全检 4 端正文 + 小红书正文/标题 |
| `content_platform/studio/publishers.py` | 313 | 掘金 API + Playwright 上传、知乎 Playwright 草稿、公众号接口（均收拢至 `run_in_browser` 单线程安全执行 + 统一 `_finish` 落库），`load_bundle_manifest` 工作区逃逸阻断 |
| `content_platform/studio/video.py` | 373 | 宠物 IP 锚点卡、无版权 B-roll、`media.synthesize_tts_segments`、**单遍 `ffmpeg -filter_complex`**（消除中间 `_clip_*.mp4` 多次编解码）、Meta 保留与 `dir_lock` |
| `content_platform/studio/jianying.py` | 105 | 剪映 Pro 3 轨 `draft_content.json` + `draft_meta_info.json` 导出与原子写盘 |
| `content_platform/studio/podcast.py` | 99 | 基于 `load_bundle_manifest` + `synthesize_tts_segments(..., loudnorm=True)` 的双人播客生成（离线兜底亦通过门禁） |
| `content_platform/studio/garden.py` | 125 | Quartz/Astro 数字花园 `index.md` + `TechArticle` JSON-LD + `checklist_kit.md` + 英文线程 |
| `content_platform/studio/sync.py` | 94 | 限制仅同步至目标目录，校验 `rclone lsjson` 回读包含本地全部文件/子目录集合（`missing_files == []`） |
| `content_platform/studio/mcp_server.py` | 329 | `SERVER_INFO` `3.0.0`、10 工具分发、`studio_generate_bundle` 后处理 3 路并发执行、Stdio 复用持久 Ledger |
| `content_platform/studio/http_service.py` | 165 | 鉴权 HTTP 服务复用持久 `StudioLedger`，自定义 `_StudioHTTPServer.server_close()` 与 `main()` 自动回收连接及浏览器池 |
| `content_platform/studio/cli.py` | 225 | 统一 CLI 入口（`demo` / `scan` / `generate` / `push-draft` / `check-gates` / `health` / `wechat-health` / `sync-metrics` / `video-pack` / `podcast` / `garden` / `serve` / `mcp-stdio`） |
| `content_platform/video_qc_prescreen.py` | 269 | **单遍 OpenCV** 采样灰度帧差切镜判定（`opencv-singlepass+rapidocr`），移除重复全片 `scenedetect` 解码，Fail-Open 降级保留 |
| `scripts/media_studio_mcp_proxy.py` | 75 | 零依赖 Stdio-to-HTTP 代理，默认 `STUDIO_PROXY_TIMEOUT` 由 `180s` 提升至 `300s` |

配套测试覆盖 `tests/studio/` 下 `9` 个有效测试模块（`test_cards_and_publishers.py`、`test_diagrams_and_garden.py`、`test_gates.py`、`test_jianying_and_podcast.py`、`test_ledger_and_mcp.py`、`test_llm_and_critique.py`、`test_sources_and_composer.py`、`test_v3_security_perf.py`、`test_video_factory.py`），共 `25` 项单元测试。

### 4.2 安全、并发与逻辑缺陷修复汇总

1. **Playwright 跨线程安全与冷启动：** 消除多处重复 `sync_playwright().start()` 与在 `ThreadingHTTPServer` 并发请求下的线程不安全隐患，收拢为单一守护线程 `BrowserWorker` 复用浏览器实例。
2. **Cookie 检查命令注入面消除：** 弃用 `subprocess.run(shlex.split(cookie_health_cmd))` 任意命令执行；优先直接读取 `STUDIO_COOKIE_STATUS_FILE`，仅兼容 `cat <path>` 只读路径解析，其它命令直接拒绝。
3. **路径逃逸与 SSRF 防护：** `cards.py`/`composer.py`/`publishers.py`/`garden.py`/`podcast.py` 统一经过 `assert_in_workspace` 验证工作区边界；`rss_urls`、`wechat_relay_url` 与素材下载经 `assert_public_http_url` 校验（拦截回环/内网/链路本地/`*.internal`/`*.local` 及 DNS 解析私网 IP），报错时自动剥离 URL 查询参数以防凭据泄露。
4. **`rclone` 同步完整性：** 修复 `sync.py` 仅检查远程文件数 `len(entries) > 0` 的假阳性，改为对照本地目录全量集合核验 `missing_files`。
5. **SQLite 并发锁与指标重复计数：** 为 `studio_metrics` 增加迁移去重与 `(platform, title)` 唯一索引 + `UPSERT` 原地更新；持久连接配合 `RLock` 及 `ThreadingHTTPServer` 退出自动 `.close()`；修复 Windows 下临时目录句柄未关问题。
6. **Async 事件循环阻塞 & Python 3.14 资源告警：** 将 `edge-tts` 异步协程内同步 `probe_duration` 改为 `await asyncio.to_thread(...)`；在 `http_fetch` 中立即关闭原异常与重建 `HTTPError` 实例消除 `ResourceWarning`；修复 `smart_xhs_title` 预算超长截断后缀的问题。

### 4.3 实盘测试与基准验证（独立 Linux 生产宿主实测）

- **代码审查与单测：**
  - `ocr delegate` 对全部 `23` 个变更 `.py` 文件完成 `100%` 审查（`skipped_files = 0`），当轮发现并修复 `media.py` 异步探测阻塞、`sources.py` HN 单点失败、`runtime.py` URL 查询串脱敏、`http_service.py` 句柄回收与 `podcast.py` 兜底门禁 5 处细节；`SEC1` 扫描清洁。
  - 本地 WSL 环境 `25/25 OK`（`4.345s`）；生产运行虚拟环境 `25/25 OK`（`5.892s`）；离线 `studio demo --no-video` 通过（`gate_passed: true`、`podcast.gate_passed: true`、`garden.ok: true`）。
- **实时性能对比（v2.3.1 → v3.0.0）：**
  - `studio_scan_topics`（20 篇 KMM 笔记 + 公网热榜）：冷启动 **`5.054s`** → TTL 缓存命中 **`0.019s`**（提速 **266×**）。
  - `studio_generate_bundle`（实时 DeepSeek 两阶段 + 并行 Excalidraw Playwright + 并行 5 张小红书 1080×1440 Playwright 卡片 + 数字花园 GEO + `edge-tts` 双人 MP3 播客）：**全链路总计 `26.737s`**（其中 DeepSeek Stage 1+2 合计 **`15.70s`**，较 v2.3.1 实测 `53.63s` 提速 **3.4×**；`gate_score: 100`；生成卡片与结构图经人工目视复核无截断）。
  - `studio_build_video_pack` + 单遍 QC：`27.917s` 视频全包生成与质检总计 **`13.215s`**（`single_pass_filter_complex`，`2,260,427B`，`metadata_ok: true`，剪映 3 轨）；单遍 QC 耗时 **`6.276s`**（v2.3.1 为 `7.017s`），`frozen_ratio: 0.0`、`ocr_avg_conf: 0.9793`、`warnings: []`。
  - `studio_health_digest`：`0.001s`（只读文件解析，`0` 预警/`0` 阻塞）。

---

## 五、未来方向构思与演进建议

### P0（近期高价值落地）
1. **多账号与实发后置数据闭环：** 在 `publishers.py` 扩展多账号档案映射，定时采集掘金/知乎/B站/公众号已发布作品真实指标写入 `studio_sync_metrics`，形成 30 天选题动态加权闭环。
2. **公众号草稿链路弹性：** 针对固定出口 IP 白名单限制（如 `errcode: 40164`），补充带签名校验的轻量 `STUDIO_WECHAT_RELAY_URL` 部署模板与一键联调脚本。
3. **同底色卡片视频切镜阈值调优：** 当前 `video_qc_prescreen.py` 单遍灰度 `cut_thresh` 面向真实 B-roll 镜头切换设计；当全片采用同深灰底色卡片时，相邻幕切换帧差低于阈值可能记为 `shots_adaptive=1`。可增加 ROI 局部/直方图对比分支区分“真卡死静帧”与“同底多页动画卡片”。

### P1（中期能力增强）
4. **可插拔视觉素材路由（`VideoAssetProvider`）：** 在 `video.py` 与 `cards.py` 抽象统一资产接口，接入合规无水印图库、AI 绘图模型与既有萌宠 IP 角色设定卡一致性锁定。
5. **发布历史语义查重：** 在 `studio_scan_topics` 与 `ledger.py` 中引入 SQLite FTS5 / 轻量向量相似度查重，主动降权近期已覆盖或同质化选题。
6. **Playwright 卡片自动化视觉回归测试：** CI 中引入关键尺寸裁剪与文字溢出校验，防止调整 CSS 主题后出现正文截断或底部页脚溢出。

### P2（长期工程治理）
7. **历史旧版脚本渐进收编或退役：** 对 `content_platform/` 根目录与 `scripts/` 下早期耦合脚本制定清理与迁移清单，统一收拢至 `content_platform/studio/` 测试体系。
8. **HTTP 服务可观测性增强：** 为 `http_service.py` 增加结构化 JSON 日志、慢工具直方图指标与按工具粒度的熔断降级统计。
9. **跨系统 CI 矩阵：** 在 GitHub Actions 中同时验证 Linux/Windows（含 Playwright 容器场景与本地 SQLite 锁清理回归）。

---

## 六、其他事项与同事接手指南

### 6.1 重要约束与注意事项
- **绝对只读知识库：** `STUDIO_KMM_NOTES_DIR`（如笔记仓库）只能读写其外部索引或做只读摘要提取，严禁任何直接写入。
- **绝不绕过或下调门禁：** 如遇 `anti_slop`、`enterprise_pii`、`platform_compliance` 或 `pet_safety` 拦截，应通过补全实证来源、完善脱敏或修正措辞解决，严禁删除门禁条款。
- **双机 / 环境变量隔离：** 如同时维护早期遗留任务与 Studio v3.0.0，切勿直接覆盖或破坏已有生产环境的文件校验基线与独立服务目录；推荐通过独立虚拟环境与 `STUDIO_WORKSPACE` 部署 Studio。

### 6.2 关键环境变量速查表

| 变量名 | 默认值 / 示例占位符 | 用途 |
| --- | --- | --- |
| `STUDIO_WORKSPACE` | `~/.local/share/ai-self-media-studio` | 工作区根目录（输出选题简报、草稿包、小红书手工包、视频、数字花园及 `studio_ledger.db`） |
| `STUDIO_KMM_NOTES_DIR` | `/path/to/readonly_notes` | 可选只读个人知识笔记根目录 |
| `STUDIO_PII_BLOCKLIST_FILE` | `/path/to/pii_blocklist.txt` | 每行一个需要脱敏的机构/项目/内部专有名词 |
| `STUDIO_COOKIE_STATUS_FILE` | `/path/to/cookie-health/status.json` | 推荐使用的只读 Cookie 状态 JSON（`<7 天` 自动预警，无子进程开销） |
| `STUDIO_AUTH_TOKEN_FILE` | `/path/to/token` | HTTP `/mcp` Bearer 鉴权令牌文件（优先于 `STUDIO_AUTH_TOKEN`） |
| `STUDIO_LLM_ENABLED` | `1` / `true` | 是否启用大模型两阶段改写与 Critique-Refine |
| `STUDIO_LLM_BASE_URL` / `STUDIO_LLM_API_KEY` / `STUDIO_LLM_MODEL` | `https://api.example.com/v1` / 占位 Key | 主力大模型配置；可选 `STUDIO_LLM_FALLBACKS` JSON 链 |
| `STUDIO_RCLONE_REMOTE` | `onedrive:Obsidian/自媒体工坊` | `sync.py` 单向同步远端根目录（受子路径安全白名单限制） |
| `STUDIO_PROXY_TIMEOUT` | `300` | `scripts/media_studio_mcp_proxy.py` 请求超时时间（秒） |

### 6.3 新同事 1 分钟上手命令

```bash
# 1. 运行全量 Studio 单元测试（25 项，无需 Cookie 或联网）
python3 -m unittest discover -s tests/studio -v

# 2. 离线跑通完整流水线示例
python3 -m content_platform.cli studio demo --output /tmp/studio-demo --no-video

# 3. 启动本地 MCP HTTP 服务并配合 Stdio 代理调试
python3 -m content_platform.cli studio serve
```

> **可选依赖优雅降级说明：** 若测试机未安装 `playwright`、`Pillow`、`edge-tts`、`ffmpeg`、`opencv-python-headless` 或 `rapidocr_onnxruntime`，所有入口均按 `Fail-Open` 自动回退（如 stdlib PNG 卡片占位、`silent_wav_fallback`、跳过视频合成或跳过 CV QC）并在返回字典中显式标注 `degraded_reason` 或 `reason`，不会静默伪造成功。
