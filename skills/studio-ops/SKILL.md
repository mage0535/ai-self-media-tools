---
name: studio-ops
description: Studio 4.0 账号选题、深度图文与视频制作、草稿箱回读、OneDrive 手工交付、六类终审、周复盘与受控管理台操作。
---

# Studio 4.0 操作指南

使用 `media-studio` 的 MCP 工具。用 `initialize` 核对运行时版本 `4.0.0`，`tools/list` 应返回下列 16 项。客户端和代理请求预算均为 300 秒。先用 `studio_health_digest` 看阻断、账号会话和交付统计。检查公众号授权时通过该工具按需启用 `check_wechat_token`。不要展示鉴权值、原始授权响应、私有配置或整篇草稿。

## 触发与状态

- “开始今日自媒体”调用 `studio_run_workflow`，传 `scope=today`，按北京时间执行当日排期。时段供运营人员核对，任务在触发后开始。
- “开始全平台自媒体”调用 `studio_run_workflow`，传 `scope=all`，覆盖全部 11 个账号。指定通用 `topic` 也不能把办公、工程或 AI 题材覆盖到萌宠专号。
- 保存任务编号，用 `studio_job_status` 轮询，逐项核对状态、门禁、草稿与归档。断线或超时后先查原编号和 `studio_deliveries`。对可能已送达的请求，未核对平台结果前禁止重新写入。
- `studio_deliveries` 的 `list` 查看队列。只有收到人工发布确认，才可用 `mark_published` 标记本地状态。管理台 `/dashboard` 也只记录人工确认。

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
| `juejin` | 封面 1280 × 720，1800–2800 字 | 可执行代码、命令与结果核查，至少 3 幅正文图 |
| `zhihu` | 封面 1280 × 720，1800–2800 字 | 结论先行、对比表和可核对引用，至少 3 幅正文图 |
| `wechat` | 封面 900 × 383，1800–2600 字 | 居中裁切安全区、杂志式排版和排查清单，至少 3 幅正文图 |
| `xiaohongshu` | 1080 × 1440，5–7 张 | 电影海报封面、步骤、流程图、对比和核查要点 |
| `bilibili` | 1920 × 1080，60–120 秒 | 中文横屏拆解，`tech_pulse` |
| `douyin_ai` | 1080 × 1920，35–60 秒 | 中文技术演示，`tech_pulse` |
| `douyin_pet` | 1080 × 1920，30–50 秒 | 萌宠专属，含执业兽医免责，`pet_warm` |
| `shipinhao` | 1080 × 1920，45–75 秒 | 中文职场场景，`office_lofi` |
| `kuaishou` | 1080 × 1920，30–55 秒 | 中文动手示范，`tech_pulse` |
| `youtube_shorts` | 1080 × 1920，30–55 秒 | 英文配音与动态英文字幕，`global_upbeat` |
| `tiktok` | 1080 × 1920，25–45 秒 | 英文快节奏配音与动态英文字幕，`global_upbeat` |

- 母稿 2200–3000 字。每端独立改写，至少三节，含真实可执行代码、对比表或排查清单。每篇长文配一幅手绘架构图和两幅章节图，逐图去重、核对小节语义。封面必须单独制作。
- 封面审核要求目标尺寸、对比度、OCR 安全区、图像实审和至少 8.5/10。最多两次重绘。小红书使用审核通过的原封面。不得用纯色图、占位卡或竖版卡代替横封面。
- 视频检查 4–6 镜、真实背景、多种转场和运镜、字幕、44.1 kHz 立体声、配乐来源、人声闪避及 −14 LUFS 响度目标。检查 Remotion 或增强 FFmpeg 的实际渲染记录。海外成片脚本、配音与字幕全英文，双语只在粘贴卡。
- 保留隐私脱敏、AI 套话、平台用语、GB 45438-2025 显隐式标识和萌宠健康红线。任何硬门禁不通过时先修正内容，再完整复审。禁止调低阈值、把离线样例交付或替未通过的作品补写证明。

## 指标与复盘

用 `studio_record_metrics` 录入或查询累计值，`studio_import_metrics` 批量导入 `records`，`studio_sync_metrics` 刷新只读来源。未知值留空，完播率为 0 至 100。核对每个来源的状态。

`studio_strategy` 读取 `current`、`history`，或以 `save` 携带原版本号提交五要素变更。每周一北京时间 06:10 自动复盘，检查活动排期、支柱比例、选题角度、风格标题、A/B 实验及 `trend_intelligence.accounts` 的开场、长尾词、标签与互动引导。用 `studio_review_week` 手动复盘后按任务编号查询。

对话中按账号简报真实结果，区分已确认、阻断和待验收。图文说明字数、插图数、封面评分、草稿入口与归档路径。人工渠道附标题、正文、标签三件套摘要和 AI 标识提醒。视频另报尺寸、时长、语言、曲目、渲染器和转场。
