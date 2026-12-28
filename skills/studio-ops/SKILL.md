---
name: studio-ops
description: Studio 5.0.4 大众科普选题、前置数据分析、共享显卡排他准入、按批推理、三帧审片与月度核账、微信自有账号互导、七平台独立模板与题材选曲、草稿箱回读、OneDrive 手工交付、六类终审、周复盘与受控管理台操作。
---

# Studio 5.0.4 操作指南

使用 `media-studio` 的 MCP 工具。用 `initialize` 核对运行时版本 `5.0.4`，`tools/list` 应返回下列 16 项。客户端和代理请求预算均为 300 秒。先用 `studio_health_digest` 看阻断、账号会话和交付统计。检查公众号授权时通过该工具按需启用 `check_wechat_token`。不要展示鉴权值、原始授权响应、私有配置或整篇草稿。

## Studio 5.0.4 生产入口与回执

1. 业主直聊“开始全平台自媒体”或“开始今日自媒体”时，唯一调度者按周排期调用一次 `studio_run_workflow`，分别传 `scope=all` 和 `scope=today`、`use_llm=true`，不附单题。全平台覆盖 11 个账号，今日只取北京时间当日排期。研究、预览、内部审稿不提交。制作授权只允许预算内算力、三平台草稿及独立回读、八套云盘人工包，禁止自动公开发布。
2. 将原始请求的稳定编号放入 `client_request_id`。以返回的 32 位 `workflow_id` 查 `studio_job_status`。缺号时按同一请求编号找回，或只读查询 `active=true`、`recent=true`。禁止猜最新一条或改题重发。跨十分钟也复用同一请求编号，参数冲突须先对账。12 位 `content_id` 用于作品，`external_id` 用于原平台回读。旧 `job_id` 仅在原上下文兼容。查错类型或缺记录返回业务错误 `code=-32004`，客户端应检查 `ok` 与 `error`。
3. 明确指定单题才传 `topic`、`topic_version`（如 `topic-8-v2`）和 `evidence_urls`。配置 `STUDIO_APPROVED_TOPICS_DIR`，生产同时设置 `STUDIO_APPROVED_TOPICS_DB`。核准标题、来源、有效期和单独制作授权须一致。版本化的交接文件由受信任的选题服务写入，官方文章使用无重定向的 HTTPS 正文页。默认只收政府来源，可在私有环境通过 `STUDIO_TRUSTED_SOURCE_HOSTS` 补充精确域名。缺证返回 `zhihu_evidence_required`，不切换题目。萌宠号保留本赛道。采纳选题本身不授权花费或建稿。
4. 根据 `progress.events` 的 `seq` 和时间播报，区分渲染与过审、原编号与回读、清单核对与下载复算、释放租约与关机。账单观察器每 30 秒核对已闭合的算力区间，没看到覆盖释放时刻的关机记录就保持待确认。进度写入遇数据库锁可能省略个别事件，优先保证任务清退。回执不明时仅按原编号只读对账。
5. 常规归档记录本地 SHA-256 与云端清单核验。独立验收时运行 `python -m content_platform.studio.audit_download 'platform/YYYY-MM-DD-主题'`，下载并比对内容摘要，只有返回 `verified=true` 且退出码为零才算回读通过。聊天预览不算交付。离线模拟无法证明真实平台、支付或生成效果。

`video_review/local_passed` 只代表本地检查，`cinema_final/passed` 才是成片终审。交付还须核验归档及平台专属回执。

### 生成与终审边界

自媒体制品只能由 Studio v5.0.4 正式工作流生成。严禁自行出图、调用旧版脚本、生成纯色文字图或用 HTML、组件、机器人文稿冒充公众号、知乎、掘金、小红书、视频制品。内部研究只能交建议或审稿意见，必须标记内部未验收。工具运行成功、预览可见、历史台账、单项勾选不等于本次审核通过。没有同一工作流、账号、作品版本的 Studio 正式回执和对应门禁证明，禁止声称审核通过、已完成或已交付。草稿须有原平台独立回读，人工包须有云盘清单回读。严禁自动公开发布。

- 三个图文账号对封面、两张插图的原始底图和成图可见区域复核熵、对比度和分区纹理。只允许经过尺寸、节点、连线核验的受控流程图使用专门规则。小红书逐卡检查真实图带与流程图。照片检查属于必要条件，仍须通过语义审核、深度、隐私和可见的 AI 声明等门禁。
- 日常排期走统一工作流。使用 `studio_generate_bundle` 处理指定外部选题时传入 `topic_version` 和 `evidence_urls`，命令行 `generate` 对应 `--topic-version` 和可重复的 `--url`。单件工具不授权绕行。归档复用前逐件比对本次来源及审核记录。
- 生产视频只接受四步推理、每账号两镜。六步对照仅用于离线测试。混音前复核曲目，终审核对账号文案、AI 标识、平台安全、音视频与素材清单。云盘交付须绑定本次终审证据，任一项缺失都需阻断。

## 接入预检

- 默认使用回环。仅在私有环境中设置 `STUDIO_EXTRA_BIND_HOST` 为本机 NetBird 的 RFC 6598 地址，并将网络访问限于授权设备。保留回环入口。两个入口共享账本和会话管理，分别验证 `/dashboard`、`/api/dashboard/*`、`/health`、`/mcp` 未认证返回 401，认证后版本与策略一致。跨源写请求应拒绝。禁止公网监听。
- 检查私有 `audio_plan_resolver` 配置和 `bgm_source.json` 的来源、授权、类别、风格。按[交接说明](../../docs/CONTINUOUS_DEVELOPMENT_STUDIO.zh.md)安装曲库，现代轻电子、办公 Lo-Fi、温暖原声或轻钢琴、流行鼓点每类至少四首。建议在 16 首基础录音外增加 3 首 `lifestyle_bright` 和 2 首 `pet_playful`，新增类别仅限 CC0。检查 `mood_tags`、`energy` 和 `avoid_topics`，用 `music.install_library(config, sources=sources)` 校验完整清单。文件和解码音频均须去重。授权或质量不符时阻断。
- 核对公众号原图、缩放副本及视频尾帧前中后三次解码。视频号太阳码须登记原图、账号、版本和码区。比对点阵与清晰度，未独立确认扫码落地时保留 `qr_destination_verified=false`。

## 共享显卡与动态视频验收

1. 按[部署与控制器协议](../../docs/CONTINUOUS_DEVELOPMENT_STUDIO.zh.md)检查独立环境、回环隧道和模型许可。默认 `STUDIO_GPU_MODE=off`。启用 `auto` 前，所有推理入口必须共用 `STUDIO_GPU_ADMISSION_LOCK`，先取排他锁，再取守护锁并登记租约。分别验证双方持锁时对方不能进入、释放后可获取。冷启动控制器不得接管正在运行的实例。
2. 空闲时健康检查须返回 `ok=true`、`busy=false`、`active_jobs=0`。Studio 持锁时须显示忙碌、占用数 1、`owner=studio`，且 `owner_pid` 与本进程一致。状态不明、锁失效或 `preflight` 未通过时禁止推理。
3. 在就绪后和每次渲染前检查目标盘，低于 5 GiB 时以 `disk_low` 拒绝写入。`STUDIO_GPU_MAX_BATCH_SECONDS` 与 `STUDIO_GPU_BUDGET_SECONDS` 中较短者生效，取锁后最多 2700 秒，超时记录 `gpu_batch_timeout_capped`。正常回传核验后或异常退出时，核实本批已停止且隔离的 ComfyUI `output/`、`temp/` 内本批文件已清理。不得触碰数字人目录与权重。检查本批锁和租约释放，空闲 300 秒后记录监控动作与独立确认的 `Stopped`。
4. 全平台动态任务在开卡前核准全部必需输入。每号开场及倒数第二幕各一镜。先集中生成 14 份必要首帧，验收姿态和摘要，按账号轮转两轮。全批最多重绘四次，每镜最多两次。默认 `STUDIO_WAN_STEPS=4`，6 仅用于对照。每段 65 帧、16 fps，竖屏 480×832，横屏 832×480。等比中心裁切并叠加原生 1080p 信息层，复查转场后真实尾帧。
5. 逐段对照 `evidence/*.triptych.png` 和 `cinema_evidence.json`。首、中、尾三帧须经 `gpt-6.2-sol` 确认见图、肢体自然、动作对应、角色连续，三个维度均需通过且各不低于 8.5。仅按合规反馈重绘，每段最多两次。缺证、畸变或未达标片段禁止进入成片。
6. 查看 `receipt.json`、`cinema_evidence.json` 和交付详情。开启共享算力后，`scope=all` 强制要求七个账号均为 `digital_24g_wan22`，各有两个经审片的独立动作。常规封面和背景不使用该批显卡配额。检查分镜字段诊断、起始姿态、原生 0/32/64 三帧和均匀取样证据。
- 历史已保存及未确认草稿自动参与排重，`STUDIO_EXCLUDE_DRAFT_JOBS` 仅补充指定任务。标题或正文的五字符片段覆盖较短文本的 80% 时停止写入，按原内容编号核查。相同请求在排队、运行及结束后 10 分钟内复用工作流编号。超时后只用原 `job_id` 查询 `studio_job_status`。排重提示中的 `original_job_id` 是内容编号，供查原包及外部回执。
7. `gpu_24h` 按作品分摊工作秒数，不含关机等待。“本月 GPU 算力”读取 `STUDIO_GPU_BILLING_PATH` 中已确认的开关机区间，按北京时间自然月合并重叠时段，按每小时 2.05 元估算。镜头统计含当月已核验和已退役的 Wan 作品。遇到未闭合、缺失或冲突记录须核账，禁止把缺测报为零。最终金额以供应方账单为准。

## 触发与状态

实际制作由业主发起。知乎来源不足时停止选题，禁止编造引用。超时仅重审原件，按回执分别核对推理、传输与审片耗时。视频号码须核对 trusted_source_verified 和 image_integrity_verified，同时单列 qr_destination_verified。未扫码时保留未确认状态。

- “开始今日自媒体”调用 `studio_run_workflow`，传 `scope=today`，按北京时间执行当日排期。时段供运营人员核对，任务在触发后开始。
- “开始全平台自媒体”调用 `studio_run_workflow`，传 `scope=all`，覆盖全部 11 个账号。指定通用 `topic` 也不能把办公、工程或 AI 题材覆盖到萌宠专号。
- 保存任务编号，用 `studio_job_status` 轮询，逐项核对状态、门禁、草稿与归档。断线或超时后先查原编号和 `studio_deliveries`。对可能已送达的请求，未核对平台结果前禁止重新写入。公众号保存返回编号后遇到网络读取错误，仅按原编号重读一次，不能重新创建。
- `studio_deliveries` 的 `list` 查看队列。只有收到人工发布确认，才可用 `mark_published` 标记本地状态。管理台 `/dashboard` 也只记录人工确认。

## 作品交付面板

- 默认查看全部日期的当前有效交付。按北京时间筛选 `created_at`，起止日均计入，未知日期仅在“全部”日期下可见。点选平台查看交付、核验和标记发布数量，再点取消。按平台和任务编号关联指标，无编号时仅用同平台唯一精确标题。曝光、点赞和收藏取各作品最新实测值求和，完播率和飞轮分仅对各自有值的作品求均值。
- 勾选“包含历史记录”排查未核验、退役或未就绪的作品。有归档路径时先核对本地 `receipt.json` 的平台和任务编号。缺封面时仅在面板显示平台色块，保留原有终审要求。移档前按[交接说明](../../docs/CONTINUOUS_DEVELOPMENT_STUDIO.zh.md)将 `archive_status` 标为 `retired`，保留回执和退役信息，禁止删除账本。未标记就移走的目录自动归入历史，恢复原位后刷新重检。
- 在 `deliveries` 检查 `today`、`created_day`、`is_current`、`history_reason`、`metrics` 和 `has_cover`。无图时不请求缩略图。展开“画面与选曲理由”核对 `template_id`、`bgm.id`、`bgm.semantic_pool` 和 `bgm_match_reason`，微信徽标须对应实际回读或尾帧证据。

## 制作前先看周策略

1. 通过 `studio_strategy` 的 `current` 核对活动版本。若需新一轮复盘，先调用 `studio_sync_metrics`，再用 `studio_review_week` 提交，跟踪原任务至完成。查看“每周策略”里的 `pre_analysis_report`，检查来源状态与时间、样本量、匹配数、热点词、同类开场和本号近 30 天表现。对比各来源 `count` 和 `matched`，抽查大众科普、手机和办公效率、生活妙招、AI 趣闻、萌宠日常，排除娱乐八卦和敏感内容。零命中按实记录，缺测留空，遇到限流保留原因。不要把初始排期或离线复盘当成实时采集。知乎和微博没有可用的 DailyHot 时，先查 UAPI 署名、平台和两小时内的更新时间。两者均失败再检查 DataXAPI 昨日榜的归属、数据日和访问日，勿计作实时信号。按字段核对观测日期，批量生产沿用同版策略。Remotion 模板渲染失败的视频只许本地预览。检查各片末句，弹幕、投币和三连只适用于 B 站。
2. 按账号核对选题、`topic_reason`、关键词和开场。掘金演示可运行的小工具。其他十个账号围绕新手常见问题，萌宠只讲养宠。正文或旁白前 30 个字符点明困扰、问题或收获。若 `PlainLanguageGate` 拦截标题黑话、难懂开场或密集术语，改用日常说法并补上生活类比和步骤，重新完整审核。
3. 用下表核对七套独立模板和 `visual_recipe`。检查实际镜头和字幕，尤其比较视频号与快手、YouTube Shorts 与 TikTok 的构图和动效。非视频账号不要求视频配方。
4. 结合选题与完整旁白检查配乐理由。餐饮和家务优先明快生活配乐，宠物玩耍优先俏皮暖调，休息镜头宜舒缓。先排除禁配曲目，再在最合适的候选中轮换。生活、美食、萌宠禁配暗调电子乐。自动排除 `Strange Signal` 与 `Nocturne Op. 15 No. 1`。遇到 `no_matching_music` 时补足合规候选再制作。

## 创作与交付

1. 用 `studio_scan_topics` 读取只读知识资料和公开趋势。公开热榜、RSSHub 和同赛道视频分析均不得使用主号会话。抖音、小红书只接受独立来源提供且通过证据核验的七天内快照。无数据时说明缺失。
2. 独立授权的操作员才可用 `studio_generate_bundle` 准备指定主题图文。传 `topic`、`topic_version`、公开 `evidence_urls` 与可复现的 `summary`。只制作某一端时传 `platforms`，例如 `["zhihu"]`。保留制品编号和门禁结果。`studio_check_gates` 只用于文本复查，不能替代视觉、媒体或平台终审。
3. 单件操作须有独立授权。总管与协作机器人禁止自行调用此工具。操作员用 `studio_push_draft` 先用 `dry_run=true` 核对，实际执行必须禁用公开发布。掘金、知乎、公众号只写草稿。`draft_packet_ready` 只表示本地准备完成。`draft_saved` 还需独立回读核对字数、三幅以上远端有效插图与封面。公众号按草稿标识独立调用 `cgi-bin/draft/get`，检查通过 `cgi-bin/media/uploadimg` 上传的视频号卡片位于文末，核对末图像素与原图、`cross_promo_qr_embedded` 及 `qc.readback.cross_promo_qr_at_end`。互导卡片不计入正文字数或正文插图。
4. 小红书保持 `manual-handoff`。检查 `01_封面.png`、对应审图文件、其余卡片与 `发布粘贴卡.md`。生成时已同步的卡片无需重复交付。禁止自动上传。
5. `studio_build_video_pack` 按账号生成视频，检查成片、封面、SRT、粘贴卡、剪映三轨及回执。视频号核对 2.75 秒独立尾帧、配乐淡出和 `evidence/shot_outro.png`，实际解码成片尾帧前中后三个时刻，检查 640 × 640 的公众号方码与原图一致，核对 `outro_qr_embedded`、`outro_qr_size`、`outro_duration_s` 和 `outro_evidence`。微信扫码落地单独核验。禁止自动上传到视频平台。`studio_build_podcast`、`studio_export_garden` 仅按需使用。
6. 归档根为 `OneDrive/自媒体工坊/<platform>/<YYYY-MM-DD-主题>/`。只单向复制，核对 `verified`、`missing_files=[]`、`size_mismatch=[]`。知识库和 Obsidian 树始终只读。云盘校验与草稿回读分别报告。

## 终审要点

| 账号 | 成品规格 | 要点 |
| --- | --- | --- |
| `juejin` | 封面 1280 × 720，1800–2800 字 | 实用 AI 小工具、可执行短代码和结果核对，至少 3 幅正文图 |
| `zhihu` | 封面 1280 × 720，1800–2800 字 | 从生活疑问入手、对比表和可核对引用，至少 3 幅正文图 |
| `wechat` | 封面 900 × 383，1800–2600 字 | 职场小困扰、安全裁切和排查清单，至少 3 幅正文图 |
| `xiaohongshu` | 1080 × 1440，5–7 张 | 摄影封面、每卡一步、流程图和对照核查 |
| `bilibili` | 1920 × 1080，60–120 秒 | `bili_explainer` · 横屏章节条，左侧大纲树，右侧实操 |
| `douyin_ai` | 1080 × 1920，35–60 秒 | `ai_chat_demo` · 暗色聊天气泡演示 AI 改写与纠错 |
| `douyin_pet` | 1080 × 1920，30–50 秒 | `warm_journal` · 暖光相纸与柔和溶解，保留兽医免责 |
| `shipinhao` | 1080 × 1920，45–75 秒 | `light_magazine_split` · 米白职场杂志分屏对照误区与做法 |
| `kuaishou` | 1080 × 1920，30–55 秒 | `street_bold_sticker` · 生活实景配黄黑步骤贴纸 |
| `youtube_shorts` | 1080 × 1920，30–55 秒 | `yt_clean_tech` · 通透留白、英文关键词高亮和细进度条 |
| `tiktok` | 1080 × 1920，25–45 秒 | `tiktok_kinetic_pop` · 英文快切，逐词弹跳字幕落在画面下半部 |

- 母稿 2200–3000 字。每端独立改写，至少三节，含真实可执行代码、对比表或排查清单。每篇长文配一幅手绘流程图和两幅章节图，逐图去重、核对小节语义。封面必须单独制作。
- 封面审核要求目标尺寸、对比度、OCR 安全区、图像实审和至少 8.5/10。最多两次重绘。小红书使用审核通过的原封面。不得用纯色图、占位卡或竖版卡代替横封面。
- 视频检查 4–6 镜、真实背景、多种转场和运镜、字幕、44.1 kHz 立体声、配乐来源、人声闪避及 −14 LUFS 响度目标。从视频 `receipt.json` 查 `visual_recipe` 的模板、节奏、运镜、转场、高亮、配乐类别和理由，核对 `bgm.id`、`bgm.style` 和 `bgm_match_reason`。`bgm.category` 是账号编排类别，`bgm.semantic_pool` 是实际曲库类别。对照 `cinema_evidence.json` 和实际抽帧。仅 `renderer=remotion+ffmpeg` 可确认为 Remotion 实渲，若模板合成失败则说明原因，仅供本地预览。海外成片脚本、配音与字幕全英文，双语只在粘贴卡。
- 保留隐私脱敏、AI 套话、平台用语、GB 45438-2025 显隐式标识和萌宠健康红线。任何硬门禁不通过时先修正内容，再完整复审。禁止调低阈值、把离线样例交付或替未通过的作品补写证明。

## 指标与复盘

用 `studio_record_metrics` 录入或查询累计值，`studio_import_metrics` 批量导入 `records`，`studio_sync_metrics` 刷新只读来源。未知值留空，完播率为 0 至 100。核对每个来源的状态。

`studio_strategy` 读取 `current`、`history`，或以 `save` 携带原版本号提交五要素变更。每周一北京时间 06:10 自动复盘，检查活动排期、支柱比例、选题角度、风格标题、A/B 实验及 `trend_intelligence.accounts` 的开场、长尾词、标签与互动引导。用 `studio_review_week` 手动复盘后按任务编号查询。

对话中按账号简报真实结果，区分已确认、阻断和待验收。图文说明字数、插图数、封面评分、草稿入口与归档路径。人工渠道附标题、正文、标签三件套摘要和 AI 标识提醒。视频另报尺寸、时长、语言、实际模板与选型理由、曲目与风格、渲染器和转场。
