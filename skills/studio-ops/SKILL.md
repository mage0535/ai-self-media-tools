---
name: studio-ops
description: Studio 3.1 每日选题、图文草稿、七账号视频人工交付、指标和周策略。用于“开始今日自媒体”或“开始全平台自媒体”。
---

# Studio 3.1 运营

只使用 media-studio 的 MCP 工具。先通过 initialize 确认版本，tools/list 应含以下 16 项。每次 RPC 的代理和客户端预算均为 300 秒。长任务返回编号，不在会话里等待整条流水线。

## 一句话执行

- “开始今日自媒体” 调用 studio_run_workflow，scope 传 today。按北京时间选当天的自动生效日历。排期时间供人工核对，没有自动发帖。
- “开始全平台自媒体” 用同一工具，scope 传 all。对 11 个账号各执行一次。用户指定了公开选题才传 topic。不要把办公题目硬套给萌宠账号。
- 保存 job_id，通过 studio_job_status 查询到终态。断线后复查旧编号和 studio_deliveries。外部写入不明确时先查草稿箱，不重投。blocked 要按门禁原因修稿。只有 draft_saved 代表远端已存草稿，另查 archive_status 为 verified。draft_packet_ready 只是本地稿件。
- 返回每个账号的状态、草稿入口或交付路径。人工渠道附精简标题、正文、标签三件套和 AI 标识提醒。只给用户必要信息，不输出凭据、原始鉴权响应、内部目录或整份文稿。

## 分步与维护

- studio_health_digest 查看平台授权、阻断与开销。check_wechat_token 仅在需要时启用。studio_scan_topics 只读选题。studio_generate_bundle 生成四端图文，studio_check_gates 复核实际内容，studio_push_draft 只进草稿箱或生成小红书人工包。先 dry_run 核对。已在生成时同步的卡片不重复推送。
- studio_build_video_pack 按 platform 制作视频。保留配音、成片、质检、剪映和归档。studio_build_podcast 与 studio_export_garden 为可选扩展。
- studio_deliveries 查询交付。收到人工发布确认后才使用 action=mark_published，仅作本地记录。studio_record_metrics 录入或查询作品累计值。studio_import_metrics 批量导入 records。未知项留空，完播率为 0 到 100。studio_sync_metrics 从可用来源增量更新，检查各来源状态，不推测缺失数据。
- studio_strategy 读 current、history 或以 save 带原 version 覆盖。每周一北京时间 06:10 定时刷新表现并复盘，即刻更新 weekly_strategy.json 和周历史。studio_review_week 可手动触发，按编号查询结果。保留排期、支柱比例、选题角度、风格标题、A/B 实验五项。

## 交付红线

交付目录为 OneDrive/自媒体工坊/<platform>/<YYYY-MM-DD-主题>/，只单向复制并校验回执与全部素材。知识库只读。任何门禁未通过都不允许绕过、改阈值或补造证据。

- juejin、zhihu、wechat 只进草稿箱，禁止发布。微信凭草稿 ID 在公众号后台核对。
- xiaohongshu 只生成 5 张 1080×1440 PNG 与发布粘贴卡，绝不自动上传。
- douyin_ai、douyin_pet、shipinhao、kuaishou、bilibili、youtube_shorts、tiktok 只交付竖版成片、封面、字幕、粘贴卡和剪映草稿。海外账号保留双语信息。严禁自动上传。
