---
name: studio-ops
description: Studio 4.1.0 大众科普选题、前置数据分析、分平台图文与动态视频制作、草稿箱回读、OneDrive 手工交付、六类终审、周复盘与受控管理台操作。
---

# Studio 4.1.0 操作指南

使用 `media-studio` 的 MCP 工具。用 `initialize` 核对运行时版本 `4.1.0`，`tools/list` 应返回下列 16 项。客户端和代理请求预算均为 300 秒。先用 `studio_health_digest` 看阻断、账号会话和交付统计。检查公众号授权时通过该工具按需启用 `check_wechat_token`。不要展示鉴权值、原始授权响应、私有配置或整篇草稿。

## 接入预检

- 默认使用回环。仅在私有环境中设置 `STUDIO_EXTRA_BIND_HOST` 为本机 NetBird 的 RFC 6598 地址，并将网络访问限于授权设备。保留回环入口。两个入口共享账本和会话管理，分别验证 `/dashboard`、`/api/dashboard/*`、`/health`、`/mcp` 未认证返回 401，认证后版本与策略一致。跨源写请求应拒绝。禁止公网监听。
- 检查私有 `audio_plan_resolver` 配置和 `bgm_source.json` 的来源、授权、类别、风格。按[交接说明](../../docs/CONTINUOUS_DEVELOPMENT_STUDIO.zh.md)安装曲库，现代轻电子、办公 Lo-Fi、温暖原声或轻钢琴、流行鼓点每类至少四首。文件和解码音频均须去重。授权或质量不符时阻断。

## 触发与状态

- “开始今日自媒体”调用 `studio_run_workflow`，传 `scope=today`，按北京时间执行当日排期。时段供运营人员核对，任务在触发后开始。
- “开始全平台自媒体”调用 `studio_run_workflow`，传 `scope=all`，覆盖全部 11 个账号。指定通用 `topic` 也不能把办公、工程或 AI 题材覆盖到萌宠专号。
- 保存任务编号，用 `studio_job_status` 轮询，逐项核对状态、门禁、草稿与归档。断线或超时后先查原编号和 `studio_deliveries`。对可能已送达的请求，未核对平台结果前禁止重新写入。
- `studio_deliveries` 的 `list` 查看队列。只有收到人工发布确认，才可用 `mark_published` 标记本地状态。管理台 `/dashboard` 也只记录人工确认。

## 作品交付面板

- 默认查看全部日期的当前有效交付。按北京时间筛选 `created_at`，起止日均计入，未知日期仅在“全部”日期下可见。点选平台查看交付、核验和标记发布数量，再点取消。按平台和任务编号关联指标，无编号时仅用同平台唯一精确标题。曝光、点赞和收藏取各作品最新实测值求和，完播率和飞轮分仅对各自有值的作品求均值。
- 勾选“包含历史记录”排查未核验、退役或未就绪的作品。有归档路径时先核对本地 `receipt.json` 的平台和任务编号。缺封面时仅在面板显示平台色块，保留原有终审要求。移档前按[交接说明](../../docs/CONTINUOUS_DEVELOPMENT_STUDIO.zh.md)将 `archive_status` 标为 `retired`，保留回执和退役信息，禁止删除账本。未标记就移走的目录自动归入历史，恢复原位后刷新重检。

## 制作前先看周策略

1. 通过 `studio_strategy` 的 `current` 核对活动版本。若需新一轮复盘，先调用 `studio_sync_metrics`，再用 `studio_review_week` 提交，跟踪原任务至完成。查看“每周策略”里的 `pre_analysis_report`，检查来源状态与时间、样本量、匹配数、热点词、同类开场和本号近 30 天表现。缺测留空，遇到限流保留原因。不要把初始排期或离线复盘当成实时采集。知乎和微博没有可用的 DailyHot 时，先查 UAPI 署名、平台和两小时内的更新时间。两者均失败再检查 DataXAPI 昨日榜的归属、数据日和访问日，勿计作实时信号。按字段核对观测日期，批量生产沿用同版策略。降级视频只许本地预览。检查各片末句，弹幕、投币和三连只适用于 B 站。
2. 按账号核对选题、`topic_reason`、关键词和开场。掘金演示可运行的小工具。其他十个账号围绕新手常见问题，萌宠只讲养宠。正文或旁白前 30 个字符点明困扰、问题或收获。若 `PlainLanguageGate` 拦截标题黑话、难懂开场或密集术语，改用日常说法并补上生活类比和步骤，重新完整审核。
3. 视频检查 `visual_recipe`。抖音 AI、快手可用 `kinetic_pop` 弹跳字幕或 `bold_headline` 步骤徽章，视频号用步骤徽章。萌宠用 `warm_journal` 暖色手账，B 站用 `bili_explainer` 横屏分章。YouTube Shorts 用 `global_shorts` 英文逐词高亮，TikTok 可切换到快切弹跳模板。非视频账号不要求视频配方。

## 创作与交付

1. 用 `studio_scan_topics` 读取只读知识资料和公开趋势。公开热榜、RSSHub 和同赛道视频分析均不得使用主号会话。抖音、小红书只接受独立来源提供且通过证据核验的七天内快照。无数据时说明缺失。
2. 用 `studio_generate_bundle` 准备图文。传 `topic`、公开 `evidence_urls` 与可复现的 `summary`。只制作某一端时传 `platforms`，例如 `["zhihu"]`。保留制品编号和门禁结果。`studio_check_gates` 只用于文本复查，不能替代视觉、媒体或平台终审。
3. `studio_push_draft` 先用 `dry_run=true` 核对，实际执行必须禁用公开发布。掘金、知乎、公众号只写草稿。`draft_packet_ready` 只表示本地准备完成。`draft_saved` 还需独立回读核对字数、三幅以上远端有效插图与封面。公众号按草稿标识核对。
4. 小红书保持 `manual-handoff`。检查 `01_封面.png`、对应审图文件、其余卡片与 `发布粘贴卡.md`。生成时已同步的卡片无需重复交付。禁止自动上传。
5. `studio_build_video_pack` 按账号生成视频，检查成片、封面、SRT、粘贴卡、剪映三轨及回执。禁止自动上传到视频平台。`studio_build_podcast`、`studio_export_garden` 仅按需使用。
6. 归档根为 `OneDrive/自媒体工坊/<platform>/<YYYY-MM-DD-主题>/`。只单向复制，核对 `verified`、`missing_files=[]`、`size_mismatch=[]`。知识库和 Obsidian 树始终只读。云盘校验与草稿回读分别报告。

## 终审要点

| 账号 | 成品规格 | 要点 |
| --- | --- | --- |
| `juejin` | 封面 1280 × 720，1800–2800 字 | 实用 AI 小工具、可执行短代码和结果核对，至少 3 幅正文图 |
| `zhihu` | 封面 1280 × 720，1800–2800 字 | 从生活疑问入手、对比表和可核对引用，至少 3 幅正文图 |
| `wechat` | 封面 900 × 383，1800–2600 字 | 职场小困扰、安全裁切和排查清单，至少 3 幅正文图 |
| `xiaohongshu` | 1080 × 1440，5–7 张 | 摄影封面、每卡一步、流程图和对照核查 |
| `bilibili` | 1920 × 1080，60–120 秒 | 中文横屏科普，动手做小实验，`tech_pulse` |
| `douyin_ai` | 1080 × 1920，35–60 秒 | 零基础 AI 演示与常见误区，`tech_pulse` |
| `douyin_pet` | 1080 × 1920，30–50 秒 | 新手养宠与陪伴，含执业兽医免责，`pet_warm` |
| `shipinhao` | 1080 × 1920，45–75 秒 | 上班族当天能照做的技巧，`office_lofi` |
| `kuaishou` | 1080 × 1920，30–55 秒 | 用家中常见物品示范生活技巧，`tech_pulse` |
| `youtube_shorts` | 1080 × 1920，30–55 秒 | 英文生活 AI 演示与逐词英文字幕，`global_upbeat` |
| `tiktok` | 1080 × 1920，25–45 秒 | 英文生活妙招、快节奏配音和动态英文字幕，`global_upbeat` |

- 母稿 2200–3000 字。每端独立改写，至少三节，含真实可执行代码、对比表或排查清单。每篇长文配一幅手绘流程图和两幅章节图，逐图去重、核对小节语义。封面必须单独制作。
- 封面审核要求目标尺寸、对比度、OCR 安全区、图像实审和至少 8.5/10。最多两次重绘。小红书使用审核通过的原封面。不得用纯色图、占位卡或竖版卡代替横封面。
- 视频检查 4–6 镜、真实背景、多种转场和运镜、字幕、44.1 kHz 立体声、配乐来源、人声闪避及 −14 LUFS 响度目标。从视频 `receipt.json` 查 `visual_recipe` 的模板、节奏、运镜、转场、高亮、配乐类别和理由，核对 `bgm.id`、`bgm.category`、`bgm.style`。对照 `cinema_evidence.json` 和实际抽帧。仅 `renderer=remotion+ffmpeg` 可确认为 Remotion 实渲，若降级则说明原因并执行相同终审。海外成片脚本、配音与字幕全英文，双语只在粘贴卡。
- 保留隐私脱敏、AI 套话、平台用语、GB 45438-2025 显隐式标识和萌宠健康红线。任何硬门禁不通过时先修正内容，再完整复审。禁止调低阈值、把离线样例交付或替未通过的作品补写证明。

## 指标与复盘

用 `studio_record_metrics` 录入或查询累计值，`studio_import_metrics` 批量导入 `records`，`studio_sync_metrics` 刷新只读来源。未知值留空，完播率为 0 至 100。核对每个来源的状态。

`studio_strategy` 读取 `current`、`history`，或以 `save` 携带原版本号提交五要素变更。每周一北京时间 06:10 自动复盘，检查活动排期、支柱比例、选题角度、风格标题、A/B 实验及 `trend_intelligence.accounts` 的开场、长尾词、标签与互动引导。用 `studio_review_week` 手动复盘后按任务编号查询。

对话中按账号简报真实结果，区分已确认、阻断和待验收。图文说明字数、插图数、封面评分、草稿入口与归档路径。人工渠道附标题、正文、标签三件套摘要和 AI 标识提醒。视频另报尺寸、时长、语言、实际模板与选型理由、曲目与风格、渲染器和转场。
